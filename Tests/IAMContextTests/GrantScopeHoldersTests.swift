import Testing
import Foundation
import EmployeeAccessAggregate
import IAMContextShared
import IAMPermissionCatalog
@testable import IAMContextServer

// 第二、三階段（歸屬、註記、移除組長；分配、負責的所）的純函式測試，不需要 KurrentDB：權限清單上的範圍化權限、
// 合併時間軸的「直接持有」、反查讀模型的折疊（跟 PermissionTimeline 逐案比對）。
// 設計：docs/discussions/2026-11-25-scoped-permission-grant.md。

@Suite struct GrantScopeHoldersTests {}

private let editBelongedMember = "OpportunityContext.Handover.EditBelongedMember"
private let assignDepartment = "OpportunityContext.Handover.AssignDepartment"
/// 負責的所（第三階段新增，6 個 AllocateFor<所> 收成一個）。
private let allocateFor = "OpportunityContext.Handover.AllocateFor"
private let assignStaffMember = "OpportunityContext.Handover.AssignStaffMember"
private let getAnnotations = "OpportunityContext.Annotating.GetAnnotations"
private let deleteOthersAnnotations = "OpportunityContext.Annotating.DeleteOthersAnnotations"
private let retiredAllocate: [String] = ["Main", "Taipei", "Taoyuan", "Taichung", "Changhua", "Chiayi"].flatMap {
    ["OpportunityContext.Handover.AllocateFor\($0)", "OpportunityContext.Handover.AllocateTo\($0)"]
}

/// 權限清單上這個權限的範圍類型與允許的種類；nil＝不是範圍化的權限。
private func grantScope(_ permission: String) -> (type: String, kinds: Set<String>)? {
    PermissionCatalog.grantScopes[permission].map { ($0.type, Set($0.kinds)) }
}

private func expectError(_ expected: EmployeeAccessError, _ body: () throws -> Void, sourceLocation: SourceLocation = #_sourceLocation) {
    let error = #expect(throws: ContextError<EmployeeAccessError>.self, sourceLocation: sourceLocation) { try body() }
    #expect(error?.error == expected, sourceLocation: sourceLocation)
}

// MARK: - 權限清單

extension GrantScopeHoldersTests {
    @Test func catalog_scoped_permissions_for_belonging_and_annotating() {
        #expect(grantScope(editBelongedMember)?.type == "organization")
        #expect(grantScope(editBelongedMember)?.kinds == ["ownDepartment", "departments", "ownFirm", "firms"])
        #expect(grantScope(getAnnotations)?.type == "organization")
        #expect(grantScope(getAnnotations)?.kinds == ["ownDepartment"])
        #expect(grantScope(deleteOthersAnnotations)?.type == "organization")
        #expect(grantScope(deleteOthersAnnotations)?.kinds == ["ownDepartment"])
        // 新的一條在權限清單裡（rawValue 由 slot＋operationId 組出來）
        #expect(PermissionCatalog.allRawValues.contains(deleteOthersAnnotations))
    }
}

// 第三階段：分配（範圍＝可分到的所）可選全公司、本人的所、指定所；負責的所（新）只能選本人的所、指定所。
extension GrantScopeHoldersTests {
    @Test func catalog_scoped_permissions_for_allocation() {
        #expect(grantScope(assignDepartment)?.type == "organization")
        #expect(grantScope(assignDepartment)?.kinds == ["company", "ownFirm", "firms"])
        #expect(grantScope(allocateFor)?.type == "organization")
        #expect(grantScope(allocateFor)?.kinds == ["ownFirm", "firms"])
        #expect(PermissionCatalog.allRawValues.contains(assignDepartment))
        #expect(PermissionCatalog.allRawValues.contains(allocateFor))
        #expect(PermissionCatalog.all.first { $0.rawValue == allocateFor }?.slot == "Handover")
    }
}

extension GrantScopeHoldersTests {
    @Test func catalog_other_annotating_permissions_stay_unscoped() {
        let annotating = PermissionCatalog.permissions(inSlot: "Annotating").filter { $0.context == "OpportunityContext" }
        #expect(annotating.count >= 10)
        let scoped = Set(annotating.filter { $0.grantScope != nil }.map(\.rawValue))
        #expect(scoped == [getAnnotations, deleteOthersAnnotations])
    }
}

// 退版要用到：停用的組長權限（第二階段）、12 個 AllocateTo<所>／AllocateFor<所>（第三階段）還在權限清單、
// 不是範圍化的權限，說明寫明已停用。
extension GrantScopeHoldersTests {
    @Test func catalog_keeps_retired_permissions_unscoped_and_marked() {
        #expect(retiredAllocate.count == 12)
        for permission in [assignStaffMember] + retiredAllocate {
            let info = PermissionCatalog.all.first { $0.rawValue == permission }
            #expect(info != nil, "\(permission) missing")
            #expect(info?.grantScope == nil, "\(permission) must stay unscoped")
            #expect(info?.description?.hasPrefix("已停用（穩定後撤銷並從權限清單移除）") == true, "\(permission) must be marked retired")
        }
    }
}

extension GrantScopeHoldersTests {
    @Test func policy_from_catalog_enforces_allowed_kinds_of_new_scoped_permissions() throws {
        // 正式組裝用的那一份（IAMContextServer 從權限清單建）
        let rules = GrantScopeCatalog.policy.rules(
            for: [getAnnotations, deleteOthersAnnotations, editBelongedMember, assignDepartment, allocateFor, assignStaffMember] + retiredAllocate
        )
        #expect(Set(rules.keys) == [getAnnotations, deleteOthersAnnotations, editBelongedMember, assignDepartment, allocateFor])

        // 看註記、刪別人的註記這一版只能選本人的組
        for permission in [getAnnotations, deleteOthersAnnotations] {
            #expect(try GrantScopeRules.validatedGrant(permissions: [permission], grantScopes: [permission: [.ownDepartment]], rules: rules)
                    == [permission: [.ownDepartment]])
            for scope in [GrantScope.company, .ownFirm, .firms(["47575385"]), .departments(["47575385/審1"])] {
                expectError(.grantScopeKindNotAllowed) {
                    _ = try GrantScopeRules.validatedGrant(permissions: [permission], grantScopes: [permission: [scope]], rules: rules)
                }
            }
            expectError(.grantScopeRequired) {
                _ = try GrantScopeRules.validatedGrant(permissions: [permission], grantScopes: [:], rules: rules)
            }
            // 別的類型：拒絕
            expectError(.grantScopeKindNotAllowed) {
                _ = try GrantScopeRules.validatedGrant(permissions: [permission],
                                                       grantScopes: [permission: [GrantScope(type: "tag", kind: "ownDepartment")]], rules: rules)
            }
        }
        // 歸屬不能選全公司；指定所、指定組、本人的所、本人的組都可以，存成組織類型
        expectError(.grantScopeKindNotAllowed) {
            _ = try GrantScopeRules.validatedGrant(permissions: [editBelongedMember], grantScopes: [editBelongedMember: [.company]], rules: rules)
        }
        let belonging = try GrantScopeRules.validatedGrant(
            permissions: [editBelongedMember],
            grantScopes: [editBelongedMember: [.firms(["47575385"]), .ownDepartment, .departments(["82576039/審2"]), .ownFirm]],
            rules: rules
        )
        #expect(belonging[editBelongedMember]?.allSatisfy { $0.type == "organization" } == true)
        #expect(belonging[editBelongedMember]?.count == 4)
        // 停用的組長權限、12 個 AllocateTo<所>／AllocateFor<所>：不帶範圍
        for permission in [assignStaffMember] + retiredAllocate {
            expectError(.grantScopeNotApplicable) {
                _ = try GrantScopeRules.validatedGrant(permissions: [permission], grantScopes: [permission: [.ownFirm]], rules: rules)
            }
        }
    }
}

extension GrantScopeHoldersTests {
    @Test func policy_from_catalog_enforces_allowed_kinds_of_allocation_permissions() throws {
        let rules = GrantScopeCatalog.policy.rules(for: [assignDepartment, allocateFor])

        // 分配：全公司、本人的所、指定所都可以；本人的組、指定組不行；一定要帶範圍
        for scope in [GrantScope.company, .ownFirm, .firms(["47575385"])] {
            #expect(try GrantScopeRules.validatedGrant(permissions: [assignDepartment], grantScopes: [assignDepartment: [scope]], rules: rules)
                    == [assignDepartment: [scope]])
        }
        for scope in [GrantScope.ownDepartment, .departments(["47575385/審1"])] {
            expectError(.grantScopeKindNotAllowed) {
                _ = try GrantScopeRules.validatedGrant(permissions: [assignDepartment], grantScopes: [assignDepartment: [scope]], rules: rules)
            }
        }
        expectError(.grantScopeRequired) {
            _ = try GrantScopeRules.validatedGrant(permissions: [assignDepartment], grantScopes: [:], rules: rules)
        }

        // 負責的所：本人的所、指定所可以；全公司、指定組、本人的組不行；一定要帶範圍
        let responsible = try GrantScopeRules.validatedGrant(
            permissions: [allocateFor], grantScopes: [allocateFor: [.firms(["47575385", "88183980"]), .ownFirm]], rules: rules
        )
        #expect(responsible[allocateFor]?.count == 2)
        #expect(responsible[allocateFor]?.allSatisfy { $0.type == "organization" } == true)
        for scope in [GrantScope.company, .departments(["47575385/審1"]), .ownDepartment] {
            expectError(.grantScopeKindNotAllowed) {
                _ = try GrantScopeRules.validatedGrant(permissions: [allocateFor], grantScopes: [allocateFor: [scope]], rules: rules)
            }
        }
        expectError(.grantScopeRequired) {
            _ = try GrantScopeRules.validatedGrant(permissions: [allocateFor], grantScopes: [:], rules: rules)
        }
    }
}

// MARK: - 時間軸的直接授予（改範圍、撤銷的合併判斷用）

private func entry(_ commit: UInt64, _ event: TimelineEvent) -> TimelineEntry {
    TimelineEntry(position: LogPosition(commit: commit, prepare: commit), event: event)
}

extension GrantScopeHoldersTests {
    @Test func replay_tracks_direct_permissions_separately_from_roles() {
        let access = PermissionTimeline.replayAccess([
            entry(1, .roleCreated(roleId: "r")),
            entry(2, .rolePermissionsAdded(roleId: "r", permissions: ["viaRole", "both"])),
            entry(3, .profileCreated(permissions: ["initial"], roles: ["r"])),
            entry(4, .privilegeGranted(permissions: ["granted", "both"])),
            entry(5, .privilegeGranted(permissions: ["revoked"])),
            entry(6, .privilegeRevoked(permissions: ["revoked"])),
        ])
        #expect(access.permissions == ["viaRole", "both", "initial", "granted"])
        #expect(access.directPermissions == ["initial", "granted", "both"])
        #expect(access.holdsDirectly("granted"))
        #expect(!access.holdsDirectly("viaRole"))    // 只經角色持有
        #expect(!access.holdsDirectly("revoked"))
    }
}

extension GrantScopeHoldersTests {
    @Test func replay_direct_grant_lapsed_by_role_revocation_is_direct_but_not_held() {
        let access = PermissionTimeline.replayAccess([
            entry(1, .roleCreated(roleId: "r")),
            entry(2, .rolePermissionsAdded(roleId: "r", permissions: ["p"])),
            entry(3, .profileCreated(permissions: [], roles: [])),
            entry(4, .privilegeGranted(permissions: ["p"], grantScopes: ["p": [.company]])),
            entry(5, .rolesAssigned(roleIds: ["r"])),
            entry(6, .rolesRevoked(roleIds: ["r"])),   // 撤銷不論來源：直接授予的 p 也失效
        ])
        #expect(access.directPermissions == ["p"])
        #expect(!access.permissions.contains("p"))
        #expect(!access.holdsDirectly("p"))
    }
}

// 兩條員工 stream 合併：後一次建檔重設直接授予；之後寫在任一條的授予都算。
extension GrantScopeHoldersTests {
    @Test func replay_two_profiles_merged_by_position() {
        let access = PermissionTimeline.replayAccess([
            entry(1, .profileCreated(permissions: ["fromFirstImport"], roles: [])),   // 舊 stream
            entry(2, .privilegeGranted(permissions: ["beforeSecondImport"], grantScopes: ["beforeSecondImport": [.company]])),
            entry(3, .profileCreated(permissions: [], roles: [])),                     // 新 stream：重設
            entry(4, .privilegeGranted(permissions: ["p"], grantScopes: ["p": [.ownDepartment]])),   // 寫在舊 stream
            entry(5, .privilegeScopeChanged(permission: "p", grantScopes: [.firms(["47575385"])])), // 寫在新 stream
        ])
        #expect(access.permissions == ["p"])
        #expect(access.directPermissions == ["p"])
        #expect(access.grantScopes == ["p": [.firms(["47575385"])]])
    }
}

// MARK: - 反查讀模型（PermissionGrantScopeHoldersReadModel）

/// 折疊用的事件（帶 userId）。測試同時把它轉成 TimelineEvent 給 PermissionTimeline 重播比對。
private enum HolderEvent {
    case created(String, Set<String>)
    case granted(String, Set<String>, [String: [GrantScope]]?)
    case revoked(String, Set<String>)
    case scopeChanged(String, String, [GrantScope])

    var userId: String {
        switch self {
        case let .created(u, _), let .granted(u, _, _), let .revoked(u, _), let .scopeChanged(u, _, _): return u
        }
    }

    var timelineEvent: TimelineEvent {
        switch self {
        case let .created(_, permissions): return .profileCreated(permissions: permissions, roles: [])
        case let .granted(_, permissions, scopes): return .privilegeGranted(permissions: permissions, grantScopes: scopes ?? [:])
        case let .revoked(_, permissions): return .privilegeRevoked(permissions: permissions)
        case let .scopeChanged(_, permission, scopes): return .privilegeScopeChanged(permission: permission, grantScopes: scopes)
        }
    }

    func apply(to readModel: PermissionGrantScopeHoldersReadModel) {
        switch self {
        case let .created(u, permissions): readModel.profileCreated(userId: u, permissions: permissions)
        case let .granted(u, permissions, scopes): readModel.privilegeGranted(userId: u, permissions: permissions, grantScopes: scopes)
        case let .revoked(u, permissions): readModel.privilegeRevoked(userId: u, permissions: permissions)
        case let .scopeChanged(u, permission, scopes): readModel.privilegeScopeChanged(userId: u, permission: permission, grantScopes: scopes)
        }
    }
}

private func fold(_ permission: String, _ events: [HolderEvent]) -> PermissionGrantScopeHoldersReadModel {
    let readModel = PermissionGrantScopeHoldersReadModel(permission: permission)
    for event in events { event.apply(to: readModel) }
    return readModel
}

/// 改格式前（2026-11-27 以前 .55 寫過）的 `{kind, firms}` 解碼後沒有類型：不完整，讀取端略過。
private let incomplete = GrantScope(type: "", kind: "firms", values: ["47575385"])
/// 日後新增的類型：IAM 不解讀，照樣回，由消費端略過。
private let unknownType = GrantScope(type: "tag", kind: "label", values: ["x"])

/// 同一串事件用 PermissionTimeline 逐人重播：持有＝直接持有而且有效，範圍＝重播出的範圍（沒有就是空陣列）。
private func expectedHolders(_ permission: String, _ events: [HolderEvent]) -> [String: [GrantScope]] {
    var byUser: [String: [TimelineEntry]] = [:]
    for (index, event) in events.enumerated() {
        byUser[event.userId, default: []].append(entry(UInt64(index + 1), event.timelineEvent))
    }
    var result: [String: [GrantScope]] = [:]
    for (userId, entries) in byUser {
        let access = PermissionTimeline.replayAccess(entries)
        if access.holdsDirectly(permission) {
            result[userId] = access.grantScopes[permission] ?? []
        }
    }
    return result
}

extension GrantScopeHoldersTests {
    @Test func holders_fold_grant_change_revoke_and_listing() {
        let p = "P.Scoped"
        let events: [HolderEvent] = [
            .created("a", []), .created("b", []), .created("c", [p]), .created("d", []), .created("e", []),
            .granted("a", [p, "other"], [p: [.ownDepartment]]),
            .granted("b", [p], [p: [.company]]),
            .scopeChanged("b", p, [.firms(["47575385"])]),
            .granted("d", [p], [p: [incomplete, .ownFirm, unknownType]]),   // 不完整的略過；不認得的類型照樣回
            .granted("e", [p], [p: [incomplete]]),                          // 只有不完整的項目＝等於沒有範圍
            .revoked("a", ["other"]),
        ]
        let readModel = fold(p, events)
        #expect(readModel.holders == expectedHolders(p, events))
        #expect(GetPermissionGrantScopeHoldersApplicationService.listing(readModel) == [
            PermissionGrantScopeHolder(userId: "a", grantScopes: [.ownDepartment]),
            PermissionGrantScopeHolder(userId: "b", grantScopes: [.firms(["47575385"])]),
            PermissionGrantScopeHolder(userId: "d", grantScopes: [.ownFirm, unknownType]),
            // c：建檔帶的、沒有範圍 → 不列；e：只有不完整的項目 → 不列
        ])
        // 回傳的每一項都帶類型
        #expect(GetPermissionGrantScopeHoldersApplicationService.listing(readModel).allSatisfy { $0.grantScopes.allSatisfy(\.isComplete) })

        let revoked = fold(p, events + [.revoked("b", [p])])
        #expect(revoked.holders["b"] == nil)
        #expect(!GetPermissionGrantScopeHoldersApplicationService.listing(revoked).contains { $0.userId == "b" })
    }
}

extension GrantScopeHoldersTests {
    @Test func holders_fold_scope_change_when_not_held_is_ignored_and_regrant_overwrites() {
        let p = "P.Scoped"
        let events: [HolderEvent] = [
            .created("a", []),
            .granted("a", [p], [p: [.ownDepartment]]),
            .revoked("a", [p]),
            .scopeChanged("a", p, [.company]),            // 已不持有：不理
            .granted("a", [p], nil),                      // 重新授予、沒帶範圍（舊版／範圍化之前）
        ]
        let readModel = fold(p, events)
        #expect(readModel.holders == ["a": []])
        #expect(readModel.holders == expectedHolders(p, events))
        #expect(GetPermissionGrantScopeHoldersApplicationService.listing(readModel).isEmpty)
    }
}

// 後一次建檔重設：先前持有的不再持有（兩條員工 stream 的人）。
extension GrantScopeHoldersTests {
    @Test func holders_fold_second_profile_created_resets() {
        let p = "P.Scoped"
        let events: [HolderEvent] = [
            .created("a", []),
            .granted("a", [p], [p: [.ownDepartment]]),
            .created("a", ["other"]),
        ]
        #expect(fold(p, events).holders.isEmpty)
        #expect(expectedHolders(p, events).isEmpty)
    }
}

/// 決定性的亂數（不同機器、每次執行都一樣）。
private struct SeededGenerator: RandomNumberGenerator {
    var state: UInt64
    mutating func next() -> UInt64 {
        state = state &* 6364136223846793005 &+ 1442695040888963407
        return state
    }
}

// 隨機事件序列逐案比對：讀模型的折疊＝PermissionTimeline 只看這個權限、不看角色。
extension GrantScopeHoldersTests {
    @Test func holders_fold_matches_permission_timeline_on_random_sequences() {
        var rng = SeededGenerator(state: 20261126)
        let users = ["u1", "u2", "u3"]
        let permissions = ["p", "q"]
        let scopeChoices: [[GrantScope]] = [[.ownDepartment], [.company], [.firms(["47575385"])], [incomplete], [unknownType], []]
        func pick<T>(_ items: [T]) -> T { items[Int.random(in: 0..<items.count, using: &rng)] }
        func subset() -> Set<String> { Set(permissions.filter { _ in Bool.random(using: &rng) }) }
        func scopes() -> [String: [GrantScope]]? {
            guard Bool.random(using: &rng) else { return nil }
            var result: [String: [GrantScope]] = [:]
            for permission in permissions where Bool.random(using: &rng) {
                result[permission] = pick(scopeChoices)
            }
            return result
        }
        for _ in 0..<2000 {
            var events: [HolderEvent] = []
            for _ in 0..<Int.random(in: 1...14, using: &rng) {
                let user = pick(users)
                switch Int.random(in: 0..<4, using: &rng) {
                case 0: events.append(.created(user, subset()))
                case 1: events.append(.granted(user, subset(), scopes()))
                case 2: events.append(.revoked(user, subset()))
                default: events.append(.scopeChanged(user, pick(permissions), pick(scopeChoices)))
                }
            }
            for permission in permissions {
                let actual = fold(permission, events).holders
                let expected = expectedHolders(permission, events)
                #expect(actual == expected, "\(permission): \(events.map(\.timelineEvent))")
                if actual != expected { return }
            }
        }
    }
}

// MARK: - 反查確認投影狀態：stream 存在要在跑，stream 不存在還要已追上

/// 假的投影狀態（記下被問了幾次）。`status` 為 nil＝投影不存在；`failure` 有值＝查詢本身失敗。
/// `respond(with:failure:)` 換掉之後的回答（測快取時模擬投影狀態改變、查詢從失敗變成功）。
actor StubProjectionStatusReader: ProjectionStatusReader {
    struct QueryFailed: Error {}

    private var result: ProjectionStatus?
    private var failure: (any Error)?
    private(set) var queried: [String] = []

    init(_ result: ProjectionStatus?, failure: (any Error)? = nil) {
        self.result = result
        self.failure = failure
    }

    static var missing: StubProjectionStatusReader { .init(nil) }
    static var stopped: StubProjectionStatusReader { .init(.stopped) }
    static var faulted: StubProjectionStatusReader { .init(.faulted) }
    static var deleting: StubProjectionStatusReader { .init(.deleting) }
    static var catchingUp: StubProjectionStatusReader { .init(.catchingUp) }
    static var justStarted: StubProjectionStatusReader { .init(.justStarted) }
    static var caughtUp: StubProjectionStatusReader { .init(.caughtUp) }
    static var unreachable: StubProjectionStatusReader { .init(nil, failure: QueryFailed()) }

    func respond(with result: ProjectionStatus?, failure: (any Error)? = nil) {
        self.result = result
        self.failure = failure
    }

    func status(ofProjection name: String) async throws -> ProjectionStatus? {
        queried.append(name)
        if let failure { throw failure }
        return result
    }
}

extension ProjectionStatus {
    static let stopped = ProjectionStatus(isRunning: false, progress: 100, status: "Stopped")
    static let faulted = ProjectionStatus(isRunning: false, progress: 42.5, status: "Faulted")
    static let deleting = ProjectionStatus(isRunning: false, progress: 100, status: "Deleting/Faulted")
    static let catchingUp = ProjectionStatus(isRunning: true, progress: 42.5, status: "Running")
    static let justStarted = ProjectionStatus(isRunning: true, progress: -1, status: "Running")
    static let caughtUp = ProjectionStatus(isRunning: true, progress: 100, status: "Running")
}

extension GrantScopeHoldersTests {
    @Test func require_caught_up_throws_unless_projection_exists_runs_and_caught_up() async throws {
        let name = GetPermissionGrantScopeHoldersApplicationService.projectionName
        #expect(name == "IAM_PermissionGrantScopeHolders")

        let cases: [(StubProjectionStatusReader, ProjectionNotReadyError)] = [
            (.missing, .missing(projection: name)),
            (.stopped, .notRunning(projection: name, status: "Stopped")),
            (.faulted, .notRunning(projection: name, status: "Faulted")),
            (.deleting, .notRunning(projection: name, status: "Deleting/Faulted")),
            (.catchingUp, .catchingUp(projection: name, progress: 42.5)),
            (.justStarted, .catchingUp(projection: name, progress: -1)),
        ]
        for (reader, expected) in cases {
            let error = await #expect(throws: ProjectionNotReadyError.self) {
                try await reader.requireCaughtUp(projection: name)
            }
            #expect(error == expected)
            #expect(await reader.queried == [name])
        }

        // 查不到投影狀態（連線等）照原樣丟錯，不當成已追上
        await #expect(throws: StubProjectionStatusReader.QueryFailed.self) {
            try await StubProjectionStatusReader.unreachable.requireCaughtUp(projection: name)
        }

        let caughtUp = StubProjectionStatusReader.caughtUp
        try await caughtUp.requireCaughtUp(projection: name)
        #expect(await caughtUp.queried == [name])
    }

    @Test func require_running_throws_unless_projection_exists_and_runs_regardless_of_progress() async throws {
        let name = GetPermissionGrantScopeHoldersApplicationService.projectionName
        let cases: [(StubProjectionStatusReader, ProjectionNotReadyError)] = [
            (.missing, .missing(projection: name)),
            (.stopped, .notRunning(projection: name, status: "Stopped")),
            (.faulted, .notRunning(projection: name, status: "Faulted")),
            (.deleting, .notRunning(projection: name, status: "Deleting/Faulted")),
        ]
        for (reader, expected) in cases {
            let error = await #expect(throws: ProjectionNotReadyError.self) {
                try await reader.requireRunning(projection: name)
            }
            #expect(error == expected)
            #expect(await reader.queried == [name])
        }
        await #expect(throws: StubProjectionStatusReader.QueryFailed.self) {
            try await StubProjectionStatusReader.unreachable.requireRunning(projection: name)
        }
        // 在跑就好，還沒追上（寫入密集時 progress 短暫不到 100）、剛啟動都不擋
        for (reader, expected) in [(StubProjectionStatusReader.caughtUp, ProjectionStatus.caughtUp), (.catchingUp, .catchingUp), (.justStarted, .justStarted)] {
            #expect(try await reader.requireRunning(projection: name) == expected)
            #expect(await reader.queried == [name])
        }
    }

    // 反查依 stream 存不存在要求投影的狀態：存在＝在跑（不看 progress）；不存在＝在跑而且已追上。每次只問一次狀態。
    @Test func holders_require_running_projection_when_stream_exists_and_caught_up_when_missing() async throws {
        let name = GetPermissionGrantScopeHoldersApplicationService.projectionName
        typealias Service = GetPermissionGrantScopeHoldersApplicationService
        let cases: [(reader: StubProjectionStatusReader, streamExists: Bool, expected: ProjectionNotReadyError?)] = [
            (.caughtUp, true, nil),
            (.catchingUp, true, nil),
            (.justStarted, true, nil),
            (.stopped, true, .notRunning(projection: name, status: "Stopped")),
            (.faulted, true, .notRunning(projection: name, status: "Faulted")),
            (.deleting, true, .notRunning(projection: name, status: "Deleting/Faulted")),
            (.missing, true, .missing(projection: name)),
            (.caughtUp, false, nil),
            (.catchingUp, false, .catchingUp(projection: name, progress: 42.5)),
            (.justStarted, false, .catchingUp(projection: name, progress: -1)),
            (.stopped, false, .notRunning(projection: name, status: "Stopped")),
            (.faulted, false, .notRunning(projection: name, status: "Faulted")),
            (.deleting, false, .notRunning(projection: name, status: "Deleting/Faulted")),
            (.missing, false, .missing(projection: name)),
        ]
        for (reader, streamExists, expected) in cases {
            if let expected {
                let error = await #expect(throws: ProjectionNotReadyError.self, "streamExists: \(streamExists)") {
                    try await Service.requireProjectionReady(streamExists: streamExists, projectionStatus: reader)
                }
                #expect(error == expected, "streamExists: \(streamExists)")
            } else {
                try await Service.requireProjectionReady(streamExists: streamExists, projectionStatus: reader)
            }
            #expect(await reader.queried == [name])
        }
        for streamExists in [true, false] {
            await #expect(throws: StubProjectionStatusReader.QueryFailed.self) {
                try await Service.requireProjectionReady(streamExists: streamExists, projectionStatus: StubProjectionStatusReader.unreachable)
            }
        }
    }
}
