import Testing
import Foundation
import DDDKit
import KurrentDB
import TestUtility
import EmployeeAccessAggregate
import RoleAggregate
import IAMContextShared
import IAMPermissionCatalog
@testable import IAMContextServer

// 第二、三階段的整合測試（需要 KurrentDB；用 ESDB_TEST_URL 指到測試用的 DB）。
// 設計：docs/discussions/2026-11-25-scoped-permission-grant.md（D14 反查、D20 兩條員工 stream）。
//
// 需要的投影：IAM_GetPermissions、IAM_PermissionHolders、IAM_PermissionGrantScopeHolders（CI 由 scripts/projection.sh 部署）。
// 投影是非同步的，以 userId／權限讀的查詢用 `eventually` 重試到結果出來（最多幾秒），不靠固定的 sleep。
// 每個測試用自己的權限名稱，反查的結果可以整份比對。
// 反查每次都會問 IAM_PermissionGrantScopeHolders 的狀態（沒在跑回 503；stream 還不存在時還沒追上也回 503）；
// 這裡只讀這支共用投影的狀態，不停用、不刪除（別的 suite 也在用）。投影不存在、停掉、Faulted、還沒追上的情況用假的狀態測。
@Suite(.serialized)
struct GrantScopeHoldersIntegrationTests {
    let kdbClient: KurrentDBClient = makeTestKurrentDBClient()
    let repository: EmployeeAccessRepository

    init() {
        self.repository = EmployeeAccessRepository(coordinator: .init(client: kdbClient, eventMapper: EmployeeAccessAggregateEventMapper()))
    }

    private var timeline: PermissionTimelineService {
        PermissionTimelineService(kdbClient: kdbClient, roleDirectory: FakeRoleDirectory())
    }

    /// 這個測試自己的範圍化權限（組織類型，五種範圍都允許）。
    private static func scopedPermission() -> String { "Test.ScopedHolders.\(UUID().uuidString)" }

    private func handler(_ scoped: [String] = [], directory: any RoleDirectory = FakeRoleDirectory()) -> EmployeeAccessAggregate.ApiHandler {
        handler(policy: StaticGrantScopePolicy(Dictionary(uniqueKeysWithValues: scoped.map { ($0, OrganizationScope.rule()) })), directory: directory)
    }

    private func handler(policy: StaticGrantScopePolicy, directory: any RoleDirectory = FakeRoleDirectory()) -> EmployeeAccessAggregate.ApiHandler {
        EmployeeAccessAggregate.ApiHandler(kdbClient: kdbClient, roleDirectory: directory, grantScopePolicy: policy)
    }

    /// 反查查投影狀態時用假的狀態。
    private func handler(projectionStatus: any ProjectionStatusReader) -> EmployeeAccessAggregate.ApiHandler {
        EmployeeAccessAggregate.ApiHandler(kdbClient: kdbClient, roleDirectory: FakeRoleDirectory(), grantScopePolicy: StaticGrantScopePolicy.none,
                                           projectionStatusReader: projectionStatus)
    }

    private func dto(_ scopes: [GrantScope]) -> [EmployeeAccessAggregate.Components.Schemas.GrantScope] {
        scopes.map(EmployeeAccessAggregate.Components.Schemas.GrantScope.init(domain:))
    }

    private func grant(
        _ handler: EmployeeAccessAggregate.ApiHandler, _ employeeAccessId: String, _ userId: String,
        _ permissions: [String], _ grantScopes: [String: [GrantScope]]? = nil
    ) async throws -> EmployeeAccessAggregate.Operations.grantPrivilege.Output {
        try await handler.grantPrivilege(.init(
            path: .init(employeeAccessId: employeeAccessId),
            headers: .init(operatorId: "grant-scope-holders-test"),
            body: .json(.init(userId: userId, permissions: permissions,
                              grantScopes: grantScopes.map { .init(additionalProperties: $0.mapValues(dto)) }))
        ))
    }

    private func change(
        _ handler: EmployeeAccessAggregate.ApiHandler, _ employeeAccessId: String, _ userId: String,
        _ permission: String, _ grantScopes: [GrantScope]
    ) async throws -> EmployeeAccessAggregate.Operations.changeGrantScope.Output {
        try await handler.changeGrantScope(.init(
            path: .init(employeeAccessId: employeeAccessId),
            headers: .init(operatorId: "grant-scope-holders-test"),
            body: .json(.init(userId: userId, permission: permission, grantScopes: dto(grantScopes)))
        ))
    }

    private func revoke(
        _ handler: EmployeeAccessAggregate.ApiHandler, _ employeeAccessId: String, _ userId: String, _ permissions: [String]
    ) async throws -> EmployeeAccessAggregate.Operations.revokePrivilege.Output {
        try await handler.revokePrivilege(.init(
            path: .init(employeeAccessId: employeeAccessId),
            headers: .init(operatorId: "grant-scope-holders-test"),
            body: .json(.init(userId: userId, permissions: permissions))
        ))
    }

    /// 反查端點的結果（userId → 範圍）。不是 200 就丟錯。
    private func holders(_ permission: String) async throws -> [String: [GrantScope]] {
        let output = try await handler().getPermissionGrantScopeHolders(.init(query: .init(permission: permission)))
        guard case .ok(let ok) = output else { throw Unexpected(description: "expected 200, got \(output)") }
        var result: [String: [GrantScope]] = [:]
        for holder in try ok.body.json {
            result[holder.userId] = holder.grantScopes.map(GrantScope.init(dto:))
        }
        return result
    }

    private func permissions(_ userId: String) async throws -> Set<String> {
        let output = try await handler().getPermissions(.init(path: .init(userId: userId)))
        guard case .ok(let ok) = output else { throw Unexpected(description: "expected 200, got \(output)") }
        return Set(try ok.body.json)
    }

    private func grantScopes(_ userId: String) async throws -> [String: [GrantScope]] {
        let output = try await handler().getPermissionGrantScopes(.init(path: .init(userId: userId)))
        guard case .ok(let ok) = output else { throw Unexpected(description: "expected 200, got \(output)") }
        var result: [String: [GrantScope]] = [:]
        for item in try ok.body.json {
            result[item.permission] = item.grantScopes.map(GrantScope.init(dto:))
        }
        return result
    }

    /// 投影非同步：重試到條件成立（每 100ms，最多 8 秒），逾時回最後一次的值給呼叫端斷言。
    /// 讀取丟錯也重試（反查的 stream 還沒建、投影正在處理剛寫入的事件時會回 503）；最後一次的錯照樣丟給呼叫端。
    private func eventually<T: Sendable>(_ read: () async throws -> T, until done: (T) -> Bool) async throws -> T {
        for _ in 0..<80 {
            if let value = try? await read(), done(value) { return value }
            try await Task.sleep(for: .milliseconds(100))
        }
        return try await read()
    }

    private func eventTypes(_ employeeAccessId: String) async throws -> [String] {
        var types: [String] = []
        for try await response in try await kdbClient.streams(specified: EmployeeAccess.getStreamName(id: employeeAccessId)).read() {
            if case let .event(readEvent) = response { types.append(readEvent.record.eventType) }
        }
        return types
    }

    private func expectOK(_ output: EmployeeAccessAggregate.Operations.grantPrivilege.Output, sourceLocation: SourceLocation = #_sourceLocation) {
        guard case .ok = output else { Issue.record("expected 200, got \(output)", sourceLocation: sourceLocation); return }
    }

    private func expectOK(_ output: EmployeeAccessAggregate.Operations.changeGrantScope.Output, sourceLocation: SourceLocation = #_sourceLocation) {
        guard case .ok = output else { Issue.record("expected 200, got \(output)", sourceLocation: sourceLocation); return }
    }

    private func expectOK(_ output: EmployeeAccessAggregate.Operations.revokePrivilege.Output, sourceLocation: SourceLocation = #_sourceLocation) {
        guard case .ok = output else { Issue.record("expected 200, got \(output)", sourceLocation: sourceLocation); return }
    }

    private func expect422(_ output: EmployeeAccessAggregate.Operations.changeGrantScope.Output, _ expected: EmployeeAccessAggregate.Components.Schemas.EmployeeAccessApiError, sourceLocation: SourceLocation = #_sourceLocation) throws {
        guard case .unprocessableContent(let response) = output else {
            Issue.record("expected 422 \(expected), got \(output)", sourceLocation: sourceLocation)
            return
        }
        #expect(try response.body.json.error == expected, sourceLocation: sourceLocation)
    }

    private func expect422(_ output: EmployeeAccessAggregate.Operations.revokePrivilege.Output, _ expected: EmployeeAccessAggregate.Components.Schemas.EmployeeAccessApiError, sourceLocation: SourceLocation = #_sourceLocation) throws {
        guard case .unprocessableContent(let response) = output else {
            Issue.record("expected 422 \(expected), got \(output)", sourceLocation: sourceLocation)
            return
        }
        #expect(try response.body.json.error == expected, sourceLocation: sourceLocation)
    }

    private func expect422(_ output: EmployeeAccessAggregate.Operations.grantPrivilege.Output, _ expected: EmployeeAccessAggregate.Components.Schemas.EmployeeAccessApiError, sourceLocation: SourceLocation = #_sourceLocation) throws {
        guard case .unprocessableContent(let response) = output else {
            Issue.record("expected 422 \(expected), got \(output)", sourceLocation: sourceLocation)
            return
        }
        #expect(try response.body.json.error == expected, sourceLocation: sourceLocation)
    }

    struct Unexpected: Error, CustomStringConvertible {
        let description: String
    }

    // MARK: - 反查端點

    @Test func holders_endpoint_lists_only_holders_with_complete_scopes_and_follows_changes() async throws {
        try await withTestBundle(client: kdbClient) { bundle in
            let p = Self.scopedPermission()
            let sut = handler([p])
            var users: [String: (ea: String, user: String)] = [:]
            for name in ["a", "b", "c", "d", "e"] {
                let ea = await bundle.generateAggregateRootId(for: EmployeeAccess.self)
                let user = await bundle.generateId(for: "userId-\(name)")
                try await seedActiveProfile(employeeAccessId: ea, userId: user, operatorId: "op", repository: repository)
                users[name] = (ea, user)
            }
            guard let a = users["a"], let b = users["b"], let c = users["c"], let d = users["d"], let e = users["e"] else { return }

            expectOK(try await grant(sut, a.ea, a.user, [p], [p: [.ownDepartment]]))
            expectOK(try await grant(sut, b.ea, b.user, [p], [p: [.firms(["47575385"]), .ownFirm]]))
            expectOK(try await grant(handler(), c.ea, c.user, [p]))   // 權限標成範圍化之前授予：沒有範圍
            // d：一項不完整（沒有類型，像改格式前的 {kind, firms}）、一項不認得的類型（日後新增的）＋company；
            // e：只有不完整的項目。直接寫事件（授權指令會擋這些）。
            let incomplete = GrantScope(type: "", kind: "firms", values: ["47575385"])
            let unknownType = GrantScope(type: "tag", kind: "label", values: ["x"])
            for (target, scopes) in [(d, [incomplete, unknownType, .company]), (e, [incomplete])] {
                let aggregate = try #require(try await repository.find(byId: target.ea))
                try aggregate.apply(event: PrivilegeGranted(employeeAccessId: target.ea, userId: target.user, permissions: [p],
                                                            grantScopes: [p: scopes], occurred: .now))
                try await repository.save(aggregateRoot: aggregate, userId: "op")
            }

            let expected: [String: [GrantScope]] = [
                a.user: [.ownDepartment],
                b.user: [.firms(["47575385"]), .ownFirm],
                d.user: [unknownType, .company],
            ]
            #expect(try await eventually({ try await holders(p) }, until: { $0 == expected }) == expected)

            // 依 userId 排序；每一項都帶類型（HTTP 的 type 欄位）
            let output = try await sut.getPermissionGrantScopeHolders(.init(query: .init(permission: p)))
            guard case .ok(let ok) = output else { Issue.record("expected 200, got \(output)"); return }
            let order = try ok.body.json.map(\.userId)
            #expect(order == order.sorted())
            #expect(try ok.body.json.allSatisfy { $0.grantScopes.allSatisfy { !$0._type.isEmpty && !$0.kind.isEmpty } })

            // 改範圍、補範圍（c 原本沒有範圍）、撤銷
            expectOK(try await change(sut, a.ea, a.user, p, [.departments(["47575385/審1"])]))
            expectOK(try await change(sut, c.ea, c.user, p, [.ownDepartment]))
            expectOK(try await revoke(sut, b.ea, b.user, [p]))
            let after: [String: [GrantScope]] = [
                a.user: [.departments(["47575385/審1"])],
                c.user: [.ownDepartment],
                d.user: [unknownType, .company],
            ]
            #expect(try await eventually({ try await holders(p) }, until: { $0 == after }) == after)
        }
    }

    @Test func holders_endpoint_unknown_permission_is_empty_and_blank_is_422() async throws {
        // 沒有人持有過的權限：stream 不存在，這台的投影在跑、已追上 → 200 []（別的 suite 正在寫入時 progress 可能短暫不到 100，重試）
        #expect(try await eventually({ try await holders("Nope.NoSuchPermission.\(UUID().uuidString)") }, until: { _ in true }).isEmpty)
        for blank in ["", "  "] {
            let output = try await handler().getPermissionGrantScopeHolders(.init(query: .init(permission: blank)))
            guard case .unprocessableContent(let response) = output else { Issue.record("expected 422, got \(output)"); continue }
            #expect(try response.body.json.error == .invalidPayload)
        }
    }

    // stream 不存在時：投影存在、在跑、已追上才回 []；不存在、停掉、還沒追上、查不到狀態都 503（不能當成「沒有人」）。
    @Test func holders_endpoint_missing_stream_is_503_unless_projection_caught_up() async throws {
        let unknown = "Nope.NoSuchPermission.\(UUID().uuidString)"
        let notReady: [StubProjectionStatusReader] = [.missing, .stopped, .faulted, .catchingUp, .justStarted, .unreachable]
        for reader in notReady {
            let output = try await handler(projectionStatus: reader).getPermissionGrantScopeHolders(.init(query: .init(permission: unknown)))
            guard case .serviceUnavailable(let response) = output else { Issue.record("expected 503, got \(output)"); continue }
            #expect(try response.body.json.error == .serviceUnavailable)
            #expect(await reader.queried == [GetPermissionGrantScopeHoldersApplicationService.projectionName])
        }
        let caughtUp = StubProjectionStatusReader.caughtUp
        let output = try await handler(projectionStatus: caughtUp).getPermissionGrantScopeHolders(.init(query: .init(permission: unknown)))
        guard case .ok(let ok) = output else { Issue.record("expected 200, got \(output)"); return }
        #expect(try ok.body.json.isEmpty)
    }

    // stream 存在時投影也要在跑：停用、Faulted、刪除中、不存在、查不到狀態都 503（不回投影停下那一刻的名單）；
    // 在跑就照讀模型回，不要求追上（寫入密集時 progress 短暫不到 100）。
    @Test func holders_endpoint_existing_stream_requires_running_projection() async throws {
        try await withTestBundle(client: kdbClient) { bundle in
            let p = Self.scopedPermission()
            let ea = await bundle.generateAggregateRootId(for: EmployeeAccess.self)
            let userId = await bundle.generateId(for: "userId")
            try await seedActiveProfile(employeeAccessId: ea, userId: userId, operatorId: "op", repository: repository)
            expectOK(try await grant(handler([p]), ea, userId, [p], [p: [.ownDepartment]]))
            #expect(try await eventually({ try await holders(p) }, until: { $0[userId] != nil })[userId] == [.ownDepartment])

            let name = GetPermissionGrantScopeHoldersApplicationService.projectionName
            let running: [StubProjectionStatusReader] = [.caughtUp, .catchingUp, .justStarted]
            for reader in running {
                let output = try await handler(projectionStatus: reader).getPermissionGrantScopeHolders(.init(query: .init(permission: p)))
                guard case .ok(let ok) = output else { Issue.record("expected 200, got \(output)"); continue }
                #expect(try ok.body.json.map(\.userId) == [userId])
                #expect(await reader.queried == [name])
            }
            let notRunning: [StubProjectionStatusReader] = [.stopped, .faulted, .deleting, .missing, .unreachable]
            for reader in notRunning {
                let output = try await handler(projectionStatus: reader).getPermissionGrantScopeHolders(.init(query: .init(permission: p)))
                guard case .serviceUnavailable(let response) = output else { Issue.record("expected 503, got \(output)"); continue }
                #expect(try response.body.json.error == .serviceUnavailable)
                #expect(await reader.queried == [name])
            }

            // 共用一份快取時，TTL 內的請求不再查投影狀態；到期才重查（ApiHandler 預設就是這樣接 KurrentDB）
            let upstream = StubProjectionStatusReader.caughtUp
            let clock = ManualClock()
            let sut = handler(projectionStatus: CachingProjectionStatusReader(upstream: upstream, timeToLive: .seconds(5), now: { clock.now() }))
            for _ in 0..<3 {
                let output = try await sut.getPermissionGrantScopeHolders(.init(query: .init(permission: p)))
                guard case .ok = output else { Issue.record("expected 200, got \(output)"); return }
            }
            #expect(await upstream.queried == [name])
            await upstream.respond(with: .faulted)
            clock.advance(by: .seconds(5))
            let output = try await sut.getPermissionGrantScopeHolders(.init(query: .init(permission: p)))
            guard case .serviceUnavailable = output else { Issue.record("expected 503, got \(output)"); return }
            #expect(await upstream.queried == [name, name])
        }
    }

    // 真的 KurrentDB：共用的投影查得到狀態（在跑、追上），不存在的投影回 nil。只讀狀態，不動投影。
    @Test func kurrent_projection_status_reader_reads_existing_and_missing_projection() async throws {
        let reader = KurrentProjectionStatusReader(kdbClient: kdbClient)
        let name = GetPermissionGrantScopeHoldersApplicationService.projectionName
        let status = try await eventually({ try await reader.status(ofProjection: name) },
                                          until: { $0?.isRunning == true && ($0?.progress ?? 0) >= 100 })
        #expect(status?.isRunning == true)
        #expect(status?.status == "Running")
        #expect((status?.progress ?? 0) >= 100)
        #expect(try await reader.status(ofProjection: "IAM_NoSuchProjection-\(UUID().uuidString)") == nil)
    }

    // 建檔是重設起點：後一次建檔之前的授權不再持有，反查也不列（投影把建檔連到他持有的權限的 stream）。
    @Test func holders_endpoint_drops_grant_reset_by_second_profile() async throws {
        try await withTestBundle(client: kdbClient) { bundle in
            let p = Self.scopedPermission()
            let marker = "custom:holders-reset-marker"
            let sut = handler([p])
            let userId = await bundle.generateId(for: "userId")
            let eaOld = await bundle.generateAggregateRootId(for: EmployeeAccess.self)
            let eaNew = await bundle.generateAggregateRootId(for: EmployeeAccess.self)
            try await seedActiveProfile(employeeAccessId: eaOld, userId: userId, operatorId: "op", repository: repository)
            expectOK(try await grant(sut, eaOld, userId, [p], [p: [.ownDepartment]]))
            #expect(try await eventually({ try await holders(p) }, until: { $0[userId] != nil })[userId] == [.ownDepartment])

            try await seedActiveProfile(employeeAccessId: eaNew, userId: userId, operatorId: "op", repository: repository)
            expectOK(try await grant(sut, eaNew, userId, [marker]))
            #expect(try await eventually({ try await permissions(userId) }, until: { $0.contains(marker) }) == [marker])
            #expect(try await eventually({ try await holders(p) }, until: { $0[userId] == nil })[userId] == nil)

            // 改範圍、撤銷也照合併的時間軸判斷：已經不持有
            try expect422(try await change(sut, eaNew, userId, p, [.company]), .permissionNotExist)
            try expect422(try await change(sut, eaOld, userId, p, [.company]), .permissionNotExist)
        }
    }

    // MARK: - 兩條員工 stream（D20）：改範圍、撤銷以 userId 合併判斷，事件寫在這次操作的那條

    /// 建同一個 userId 的兩條員工 stream，等投影把兩次建檔都連進 `IAM_GetPermissions-<userId>`。
    private func seedTwoProfiles(_ bundle: TestBundle, _ sut: EmployeeAccessAggregate.ApiHandler) async throws -> (userId: String, old: String, new: String) {
        let userId = await bundle.generateId(for: "userId")
        let eaOld = await bundle.generateAggregateRootId(for: EmployeeAccess.self)
        let eaNew = await bundle.generateAggregateRootId(for: EmployeeAccess.self)
        let marker = "custom:two-streams-marker"
        try await seedActiveProfile(employeeAccessId: eaOld, userId: userId, operatorId: "op", repository: repository)
        try await seedActiveProfile(employeeAccessId: eaNew, userId: userId, operatorId: "op", repository: repository)
        expectOK(try await grant(sut, eaNew, userId, [marker]))
        _ = try await eventually({ try await permissions(userId) }, until: { $0.contains(marker) })
        return (userId, eaOld, eaNew)
    }

    @Test func change_and_revoke_through_the_other_stream() async throws {
        try await withTestBundle(client: kdbClient) { bundle in
            let p = Self.scopedPermission()
            let sut = handler([p])
            let (userId, eaOld, eaNew) = try await seedTwoProfiles(bundle, sut)

            // 授權寫在舊的那條；不等投影，馬上從新的那條改範圍（已知的員工 stream 都讀原始 stream，強一致）
            expectOK(try await grant(sut, eaOld, userId, [p], [p: [.ownDepartment]]))
            expectOK(try await change(sut, eaNew, userId, p, [.firms(["47575385"])]))
            #expect(Array(try await eventTypes(eaNew).suffix(1)) == ["PrivilegeScopeChanged"])
            #expect(try await timeline.mergedAccess(userId: userId, employeeAccessId: eaOld).grantScopes[p] == [.firms(["47575385"])])

            // 「範圍沒變」也跟合併後的現值比
            try expect422(try await change(sut, eaOld, userId, p, [.firms(["47575385"])]), .grantScopeUnchanged)

            // 以 userId 讀的查詢都看得到新範圍
            #expect(try await eventually({ try await grantScopes(userId) }, until: { $0[p] == [.firms(["47575385"])] })[p] == [.firms(["47575385"])])
            #expect(try await eventually({ try await holders(p) }, until: { $0[userId] == [.firms(["47575385"])] })[userId] == [.firms(["47575385"])])

            // 從新的那條撤銷舊那條的授權
            expectOK(try await revoke(sut, eaNew, userId, [p]))
            #expect(Array(try await eventTypes(eaNew).suffix(1)) == ["PrivilegeRevoked"])
            #expect(try await eventually({ try await permissions(userId) }, until: { !$0.contains(p) }).contains(p) == false)
            #expect(try await eventually({ try await holders(p) }, until: { $0[userId] == nil })[userId] == nil)
            let permissionHolders = GetPermissionHoldersApplicationService(kdbClient: kdbClient, roleDirectory: FakeRoleDirectory())
            #expect(try await eventually({ try await permissionHolders.execute(input: .init(permission: p)) },
                                         until: { !$0.contains(userId) }).contains(userId) == false)
            #expect(try await eventually({ try await grantScopes(userId) }, until: { $0[p] == nil })[p] == nil)

            // 撤銷之後：兩條都改不了範圍
            try expect422(try await change(sut, eaNew, userId, p, [.company]), .permissionNotExist)
            try expect422(try await change(sut, eaOld, userId, p, [.company]), .permissionNotExist)
            // 授權在舊的那條、事件都寫在新的那條
            #expect(try await eventTypes(eaOld).filter { $0 != "UserAccessProfileCreated" } == ["PrivilegeGranted"])
        }
    }

    // 反過來：授權在新的那條，從舊的那條改範圍、撤銷（不帶範圍的一般權限也能從另一條撤銷）。
    @Test func change_and_revoke_through_the_old_stream() async throws {
        try await withTestBundle(client: kdbClient) { bundle in
            let p = Self.scopedPermission()
            let plain = "custom:two-streams-plain-\(UUID().uuidString)"
            let sut = handler([p])
            let (userId, eaOld, eaNew) = try await seedTwoProfiles(bundle, sut)

            expectOK(try await grant(sut, eaNew, userId, [p, plain], [p: [.company]]))
            expectOK(try await change(sut, eaOld, userId, p, [.ownFirm]))
            #expect(try await timeline.mergedAccess(userId: userId, employeeAccessId: eaNew).grantScopes[p] == [.ownFirm])
            expectOK(try await revoke(sut, eaOld, userId, [plain]))
            #expect(try await eventually({ try await permissions(userId) }, until: { !$0.contains(plain) && $0.contains(p) })
                    .isSuperset(of: [p]))
            #expect(try await eventually({ try await holders(p) }, until: { $0[userId] == [.ownFirm] })[userId] == [.ownFirm])

            // 兩條都沒有的權限：撤銷照舊 422
            try expect422(try await revoke(sut, eaOld, userId, ["custom:never-granted"]), .permissionNotExist)
        }
    }

    // 只經角色持有：合併判斷照樣不能改範圍（範圍化的權限只能直接授予）。
    @Test func change_rejects_permission_held_only_via_role_on_merged_timeline() async throws {
        try await withTestBundle(client: kdbClient) { bundle in
            let p = Self.scopedPermission()
            let roleId = await bundle.generateId(for: "roleId")
            let directory = FakeRoleDirectory(resolved: [roleId: [p]])
            let (userId, eaOld, eaNew) = try await seedTwoProfiles(bundle, handler([p]))
            _ = try await handler(policy: .none, directory: directory).assignRoles(.init(
                path: .init(employeeAccessId: eaOld), headers: .init(operatorId: "op"),
                body: .json(.init(userId: userId, roles: [roleId]))
            ))
            let access = try await PermissionTimelineService(kdbClient: kdbClient, roleDirectory: directory)
                .mergedAccess(userId: userId, employeeAccessId: eaNew)
            #expect(access.permissions.contains(p))
            #expect(!access.holdsDirectly(p))
            try expect422(try await change(handler([p], directory: directory), eaNew, userId, p, [.company]), .permissionNotExist)
        }
    }

    // MARK: - 正式權限清單：新的範圍化權限

    @Test func catalog_scoped_permissions_require_allowed_scopes_and_cannot_go_into_roles() async throws {
        try await withTestBundle(client: kdbClient) { bundle in
            let policy = GrantScopeCatalog.policy
            let sut = handler(policy: policy)
            let getAnnotations = "OpportunityContext.Annotating.GetAnnotations"
            let deleteOthers = "OpportunityContext.Annotating.DeleteOthersAnnotations"
            let belong = "OpportunityContext.Handover.EditBelongedMember"
            let assignDepartment = "OpportunityContext.Handover.AssignDepartment"
            let allocateFor = "OpportunityContext.Handover.AllocateFor"
            let ea = await bundle.generateAggregateRootId(for: EmployeeAccess.self)
            let userId = await bundle.generateId(for: "userId")
            try await seedActiveProfile(employeeAccessId: ea, userId: userId, operatorId: "op", repository: repository)

            try expect422(try await grant(sut, ea, userId, [getAnnotations]), .grantScopeRequired)
            try expect422(try await grant(sut, ea, userId, [deleteOthers], [deleteOthers: [.firms(["47575385"])]]), .grantScopeKindNotAllowed)
            // 第三階段：分配一定要帶範圍、不能選指定組；負責的所不能選全公司
            try expect422(try await grant(sut, ea, userId, [assignDepartment]), .grantScopeRequired)
            try expect422(try await grant(sut, ea, userId, [assignDepartment], [assignDepartment: [.departments(["47575385/審1"])]]),
                          .grantScopeKindNotAllowed)
            try expect422(try await grant(sut, ea, userId, [allocateFor], [allocateFor: [.company]]), .grantScopeKindNotAllowed)
            let expected: [String: [GrantScope]] = [
                getAnnotations: [.ownDepartment], deleteOthers: [.ownDepartment], belong: [.firms(["47575385"])],
                assignDepartment: [.firms(["47575385"])], allocateFor: [.firms(["47575385"])],
            ]
            expectOK(try await grant(sut, ea, userId, [getAnnotations, deleteOthers, belong, assignDepartment, allocateFor], expected))
            let access = try await timeline.mergedAccess(userId: userId, employeeAccessId: ea)
            #expect(access.grantScopes == expected)

            // 指派含範圍化權限的角色：擋
            let roleId = await bundle.generateId(for: "roleId")
            let assign = try await handler(policy: policy, directory: FakeRoleDirectory(resolved: [roleId: [belong]])).assignRoles(.init(
                path: .init(employeeAccessId: ea), headers: .init(operatorId: "op"),
                body: .json(.init(userId: userId, roles: [roleId]))
            ))
            guard case .unprocessableContent(let assignResponse) = assign else { Issue.record("expected 422, got \(assign)"); return }
            #expect(try assignResponse.body.json.error == .roleContainsScopedPermission)

            // 角色加範圍化的權限：擋；停用的組長權限、12 個 AllocateTo<所>／AllocateFor<所>（不是範圍化的）照舊可以
            let roleApi = RoleAggregate.ApiHandler(kdbClient: kdbClient, grantScopePolicy: policy)
            let created = try await roleApi.createRole(.init(
                headers: .init(operatorId: "op"),
                body: .json(.init(name: await bundle.generateId(for: "roleName"), description: "scoped catalog test"))
            ))
            guard case .ok(let ok) = created else { Issue.record("expected 200, got \(created)"); return }
            let newRoleId = try ok.body.json.roleId
            for permission in [getAnnotations, deleteOthers, belong, assignDepartment, allocateFor] {
                let output = try await roleApi.addPermissions(.init(
                    path: .init(roleId: newRoleId), headers: .init(operatorId: "op"),
                    body: .json(.init(permissions: [permission]))
                ))
                guard case .unprocessableContent(let response) = output else { Issue.record("expected 422 for \(permission), got \(output)"); continue }
                #expect(try response.body.json.error == .scopedPermissionNotAllowed)
            }
            let retired = try await roleApi.addPermissions(.init(
                path: .init(roleId: newRoleId), headers: .init(operatorId: "op"),
                body: .json(.init(permissions: ["OpportunityContext.Handover.AssignStaffMember",
                                                "OpportunityContext.Handover.AllocateToTaichung",
                                                "OpportunityContext.Handover.AllocateForTaichung"]))
            ))
            guard case .ok = retired else { Issue.record("expected 200, got \(retired)"); return }
        }
    }
}
