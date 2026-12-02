import DDDKit
import Foundation
import KurrentDB
import IAMContextShared

package struct PermissionTimelineService: EffectivePermissionsReader {
    private let kdbClient: KurrentDBClient
    private let roleDirectory: RoleDirectory

    package init(kdbClient: KurrentDBClient, roleDirectory: RoleDirectory) {
        self.kdbClient = kdbClient
        self.roleDirectory = roleDirectory
    }

    package func effectivePermissions(userIds: [String]) async throws -> [String: Set<String>] {
        var employeeEntries: [String: [TimelineEntry]] = [:]
        for userId in userIds {
            let streamName = GetPermissionsPresenter.getStreamName(id: userId)
            if let entries = try await readEmployeeEntries(streamName: streamName, resolveLinks: true) {
                employeeEntries[userId] = entries
            }
        }
        return try await replayAll(employeeEntries)
    }

    package func effectivePermissions(userId: String) async throws -> Set<String>? {
        try await effectivePermissions(userIds: [userId])[userId]
    }

    /// `effectivePermissions(userIds:)` 的有界並行版：員工側 stream 以 TaskGroup 並行讀取（同時最多
    /// `maxConcurrentReads` 條），之後的角色歷史讀取與重播共用 `replayAll`，規則與序列版完全相同。
    /// 序列版維持原樣（`getPermissionHolders` 仍用它）；這裡給「只判斷指定幾個人」的呼叫端用（持有者判斷）。
    /// - 重複的 userId 只讀一次。
    /// - stream 不存在的 userId 不出現在結果字典裡（與序列版相同）。
    /// - 錯誤語意相同（fail-closed）：任一人讀取或重播拋錯即整批失敗，其餘讀取隨 TaskGroup 取消，不回部分結果。
    package func effectivePermissionsConcurrently(userIds: [String], maxConcurrentReads: Int) async throws -> [String: Set<String>] {
        var seen: Set<String> = []
        let uniqueUserIds = userIds.filter { seen.insert($0).inserted }
        let limit = max(1, maxConcurrentReads)

        let read: @Sendable (String) async throws -> (userId: String, entries: [TimelineEntry]?) = { userId in
            let entries = try await self.readEmployeeEntries(userId: userId)
            return (userId, entries)
        }
        let employeeEntries = try await withThrowingTaskGroup(of: (userId: String, entries: [TimelineEntry]?).self) { group in
            var pending = uniqueUserIds.makeIterator()
            // 先開 limit 條；之後每完成一條就補一條，同時在跑的讀取維持不超過 limit。
            for _ in 0..<limit {
                guard let userId = pending.next() else { break }
                group.addTask { try await read(userId) }
            }
            var collected: [String: [TimelineEntry]] = [:]
            while let result = try await group.next() {
                if let entries = result.entries {
                    collected[result.userId] = entries
                }
                if let userId = pending.next() {
                    group.addTask { try await read(userId) }
                }
            }
            return collected
        }
        return try await replayAll(employeeEntries)
    }

    package func effectivePermissions(employeeAccessId: String) async throws -> Set<String> {
        try await effectiveAccess(employeeAccessId: employeeAccessId).permissions
    }

    /// 以員工原始 stream（強一致、不經 projection）重播出的有效權限與授權範圍。stream 不存在回空結果。
    package func effectiveAccess(employeeAccessId: String) async throws -> EffectiveAccess {
        let streamName = EmployeeAccess.getStreamName(id: employeeAccessId)
        guard let entries = try await readEmployeeEntries(streamName: streamName, resolveLinks: false) else { return .init(permissions: []) }
        return try await replayAllAccess([employeeAccessId: entries])[employeeAccessId] ?? .init(permissions: [])
    }

    /// 寫入前置檢查（改範圍、撤銷）用：這個人所有員工 stream 合併重播（2026-11-25 設計文件 D20）。
    ///
    /// 一個人可能有兩條員工 stream（兩次匯入建檔；`UserAccessProfileCreated` 是重設起點，見 `PermissionTimeline`），
    /// 授權可能寫在任一條。查詢端（getPermissions、範圍查詢）以 userId 合併，寫入檢查也要用同一份，否則在新 stream
    /// 上改範圍、撤銷舊 stream 上的授權會被擋成「沒有這個權限」。
    ///
    /// 做法：從 `IAM_GetPermissions-<userId>` link stream 找出這個人有哪些員工 stream，加上這次要寫入的那條，
    /// 每條都讀**原始 stream**（強一致）再合併重播。只有「新建的另一條 stream 投影還沒連到」這種情況是最終一致；
    /// 已知的 stream 上剛寫入的事件都讀得到。讀取或重播失敗一律丟錯（fail-closed）。
    package func mergedAccess(userId: String, employeeAccessId: String) async throws -> EffectiveAccess {
        var streamNames = try await employeeStreamNames(userId: userId)
        streamNames.insert(EmployeeAccess.getStreamName(id: employeeAccessId))
        var entries: [TimelineEntry] = []
        for streamName in streamNames.sorted() {
            entries += try await readEmployeeEntries(streamName: streamName, resolveLinks: false) ?? []
        }
        return try await replayAllAccess([userId: entries])[userId] ?? .init(permissions: [])
    }

    /// `IAM_GetPermissions-<userId>` link stream 連到的原始員工 stream 名稱。link stream 不存在回空集合；
    /// link 指向的事件解不開時丟錯（跟 `readEmployeeEntries` 一樣 fail-closed）。
    private func employeeStreamNames(userId: String) async throws -> Set<String> {
        let streamName = GetPermissionsPresenter.getStreamName(id: userId)
        var names: Set<String> = []
        do {
            let responses = try await kdbClient.streams(specified: streamName).read {
                $0.direction = .forward
                $0.revision = .start
                $0.resolveLinks = true
            }
            for try await response in responses {
                // 解不開的 link（原始事件已不存在）、或連到的不是員工 stream：都不猜，丟錯。
                guard case let .event(readEvent) = response,
                      readEvent.record.streamIdentifier.name.hasPrefix("\(EmployeeAccess.category)-") else {
                    throw PermissionTimelineError.unresolvableEvent(stream: streamName)
                }
                names.insert(readEvent.record.streamIdentifier.name)
            }
        } catch KurrentError.resourceNotFound(_) {
            return []
        }
        return names
    }

    package func candidateUserIds(permission: String) async throws -> [String] {
        let holdersPresenter = GetPermissionHoldersPresenter(
            coordinator: .init(client: kdbClient, eventMapper: EmployeeAccessAggregateEventMapper())
        )
        var granted: [String] = []
        if let fetched = try await holdersPresenter.coordinator.fetchEvents(byId: permission) {
            for case let event as PrivilegeGranted in fetched.events where !granted.contains(event.userId) {
                granted.append(event.userId)
            }
        }

        let roleIds = try await roleDirectory.rolesEverContaining(permission: permission)
        var viaRoles: Set<String> = []
        if !roleIds.isEmpty {
            let roleHoldersPresenter = GetRoleHoldersPresenter(
                coordinator: .init(client: kdbClient, eventMapper: EmployeeAccessAggregateEventMapper())
            )
            for roleId in roleIds.sorted() {
                guard let fetched = try await roleHoldersPresenter.coordinator.fetchEvents(byId: roleId) else { continue }
                for case let event as RolesAssigned in fetched.events where event.roles.contains(roleId) {
                    viaRoles.insert(event.userId)
                }
            }
        }
        return granted + viaRoles.subtracting(granted).sorted()
    }

    /// 這個人持有的範圍化權限與各自的授權範圍（範圍原樣，含不認得的種類）。stream 不存在回 nil。
    /// 跟 `effectivePermissions(userId:)` 讀同一條 stream、同一套重播規則。
    package func effectiveGrantScopes(userId: String) async throws -> [String: [GrantScope]]? {
        guard let entries = try await readEmployeeEntries(userId: userId) else { return nil }
        return try await replayAllAccess([userId: entries])[userId]?.grantScopes
    }

    private func replayAll(_ employeeEntries: [String: [TimelineEntry]]) async throws -> [String: Set<String>] {
        try await replayAllAccess(employeeEntries).mapValues(\.permissions)
    }

    private func replayAllAccess(_ employeeEntries: [String: [TimelineEntry]]) async throws -> [String: EffectiveAccess] {
        let mentioned = employeeEntries.mapValues { PermissionTimeline.mentionedRoleIds(in: $0) }
        let allRoleIds = mentioned.values.reduce(into: Set<String>()) { $0.formUnion($1) }
        var roleEntries: [TimelineEntry] = []
        if !allRoleIds.isEmpty {
            roleEntries = try await roleDirectory.history(ofRoles: allRoleIds)
        }
        var result: [String: EffectiveAccess] = [:]
        for (key, entries) in employeeEntries {
            let mine = mentioned[key] ?? []
            let relevant = roleEntries.filter { entry in entry.event.roleId.map { mine.contains($0) } ?? false }
            result[key] = PermissionTimeline.replayAccess(entries + relevant)
        }
        return result
    }

    /// 以 userId 讀員工側 link stream（`IAM_GetPermissions-<userId>`），與 `effectivePermissions(userIds:)` 讀同一條。
    private func readEmployeeEntries(userId: String) async throws -> [TimelineEntry]? {
        try await readEmployeeEntries(streamName: GetPermissionsPresenter.getStreamName(id: userId), resolveLinks: true)
    }

    private func readEmployeeEntries(streamName: String, resolveLinks: Bool) async throws -> [TimelineEntry]? {
        let mapper = EmployeeAccessAggregateEventMapper()
        var entries: [TimelineEntry] = []
        var sawEvent = false
        do {
            let responses = try await kdbClient.streams(specified: streamName).read {
                $0.direction = .forward
                $0.revision = .start
                $0.resolveLinks = resolveLinks
            }
            for try await response in responses {
                guard case let .event(readEvent) = response else {
                    throw PermissionTimelineError.unresolvableEvent(stream: streamName)
                }
                sawEvent = true
                let record = readEvent.record
                guard let event = try mapper.mapping(eventData: record) else {
                    throw PermissionTimelineError.unmappedEvent(stream: streamName, eventType: record.eventType)
                }
                let position = LogPosition(commit: record.position.commit, prepare: record.position.prepare)
                switch event {
                case let created as UserAccessProfileCreated:
                    entries.append(.init(position: position, event: .profileCreated(permissions: created.permissions, roles: created.roles)))
                case let granted as PrivilegeGranted:
                    entries.append(.init(position: position, event: .privilegeGranted(permissions: Set(granted.permissions), grantScopes: granted.grantScopes ?? [:])))
                case let changed as PrivilegeScopeChanged:
                    entries.append(.init(position: position, event: .privilegeScopeChanged(permission: changed.permission, grantScopes: changed.grantScopes)))
                case let revoked as PrivilegeRevoked:
                    entries.append(.init(position: position, event: .privilegeRevoked(permissions: Set(revoked.permissions))))
                case let assigned as RolesAssigned:
                    entries.append(.init(position: position, event: .rolesAssigned(roleIds: Set(assigned.roles))))
                case let revokedRoles as RolesRevoked:
                    entries.append(.init(position: position, event: .rolesRevoked(roleIds: Set(revokedRoles.roles))))
                case is UserPromoted, is DepartmentTransferred, is EmployeeAccessDeleted:
                    continue
                default:
                    throw PermissionTimelineError.unhandledEvent(stream: streamName, eventType: record.eventType)
                }
            }
        } catch KurrentError.resourceNotFound(_) {
            return nil
        }
        return sawEvent ? entries : nil
    }
}
