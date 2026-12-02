import DDDCore
import Foundation
import KurrentDB
import IAMContextShared

package struct GetPermissionGrantScopeHoldersApplicationServiceInput {
    /// 要反查的 permission rawValue。空白檢查在 HTTP 層（422），這裡不重複驗證。
    package let permission: String

    package init(permission: String) {
        self.permission = permission
    }
}

/// 一位持有人與他的授權範圍（反查回傳用）。
package struct PermissionGrantScopeHolder: Sendable, Equatable {
    package let userId: String
    package let grantScopes: [GrantScope]

    package init(userId: String, grantScopes: [GrantScope]) {
        self.userId = userId
        self.grantScopes = grantScopes
    }
}

/// 反查（授權範圍，第二階段；2026-11-25 設計文件 D14）：某個範圍化權限「目前誰持有、範圍是什麼」。
///
/// - 讀 IAM 的讀模型（`IAM_GetPermissionGrantScopeHolders-<permission>`，投影 `IAM_PermissionGrantScopeHolders`），
///   不逐人重播：最終一致，剛授權、改範圍、撤銷要等投影跟上才看得到。
/// - 只列「直接持有、而且至少有一項完整的範圍（有類型、種類）」的人；不完整的項目（例如 2026-11-27 改格式前 .55 寫的
///   `{kind, firms}`）略過那一項，一項都不剩、或還沒有範圍的人不列（D10）。依 userId 排序。
///   不認得的類型、種類照樣回，由呼叫端略過（D9、D22，跟範圍查詢一樣）：IAM 不解讀範圍的意思。
/// - `ownFirm`／`ownDepartment` 原樣回標記，由呼叫端用 StaffContext 名冊解析（D11）。IAM 不知道誰在哪個所、組。
/// - 不受 `IAM_DEBUG_FULL_PERMISSIONS` 影響（同 getPermissionHolders、permission-holder-check）。
/// - 讀取失敗一律丟錯（HTTP 層回 503）：link 指向的事件解不開、事件型別不在對照表、或不是讀模型列名的四種，
///   都不略過（權限查詢寧可失敗也不回少算或多算的名單）。
/// - stream 不存在時先查投影 `IAM_PermissionGrantScopeHolders` 本身：存在、在跑、已追上（progress 100）才回空陣列
///   （＝沒有人持有）；投影不存在、沒在跑、還沒追上，或查不到投影狀態，都丟錯（HTTP 503）。消費端把空名單當成
///   「沒有人涵蓋」（OC 分配回 422、通知沒有收件人），投影沒建好時不能回空名單。
/// - stream 存在時不查投影狀態：每次請求多一趟 KurrentDB（這個 client 每次都開新連線），寫入密集時 progress
///   短暫不到 100 會讓正常請求 503；IAM 其他讀模型（`IAM_GetPermissions`、`IAM_PermissionHolders`）也不查。
///   代價：投影停掉時回停掉當下的名單（過時但不是空的），刪掉重建、還沒追上時已經有 stream 的權限回部分名單——
///   重建要先停用到反查的服務、追上再起（見 docs/integration/2026-11-26-grant-scope-api.md「部署」）。
package struct GetPermissionGrantScopeHoldersApplicationService: ApplicationService {
    package typealias Input = GetPermissionGrantScopeHoldersApplicationServiceInput
    package typealias Output = [PermissionGrantScopeHolder]

    /// 建立這份讀模型的投影（`projections/IAM_PermissionGrantScopeHoldersProjection.js`）。
    package static let projectionName = "IAM_PermissionGrantScopeHolders"

    private let kdbClient: KurrentDBClient
    private let projectionStatus: any ProjectionStatusReader

    /// - Parameter projectionStatus: 查投影狀態用；nil＝用 KurrentDB（`KurrentProjectionStatusReader`）。測試可注入假的狀態。
    package init(kdbClient: KurrentDBClient, projectionStatus: (any ProjectionStatusReader)? = nil) {
        self.kdbClient = kdbClient
        self.projectionStatus = projectionStatus ?? KurrentProjectionStatusReader(kdbClient: kdbClient)
    }

    package func execute(input: Input) async throws -> Output {
        let presenter = GetPermissionGrantScopeHoldersPresenter(
            coordinator: .init(client: kdbClient, eventMapper: EmployeeAccessAggregateEventMapper())
        )
        let projectorInput = GetPermissionGrantScopeHoldersInput(permission: input.permission)
        guard var readModel = try presenter.buildReadModel(input: projectorInput) else { return [] }
        guard let events = try await readEvents(streamName: GetPermissionGrantScopeHoldersPresenter.getStreamName(id: input.permission)) else {
            // stream 不存在：投影確定已追上才代表「沒有人持有」，否則 requireCaughtUp 丟錯（503）。
            try await projectionStatus.requireCaughtUp(projection: Self.projectionName)
            return []
        }
        try presenter.apply(readModel: &readModel, events: events)
        return Self.listing(readModel)
    }

    /// 略過不完整的項目、去掉沒有範圍（或一項都不剩）的人，依 userId 排序（同 `GetPermissionGrantScopesApplicationService.listing`）。
    package static func listing(_ readModel: PermissionGrantScopeHoldersReadModel) -> [PermissionGrantScopeHolder] {
        readModel.holders.compactMap { userId, grantScopes in
            let complete = grantScopes.filter(\.isComplete)
            return complete.isEmpty ? nil : PermissionGrantScopeHolder(userId: userId, grantScopes: complete)
        }
        .sorted { $0.userId < $1.userId }
    }

    /// 依 stream 順序（＝投影處理 `$ce-IAMEmployeeAccess` 的順序，即寫入順序）讀出事件。fail-closed，錯誤型別與時間軸讀取共用。
    /// stream 不存在回 nil（要不要當成「沒有人」由呼叫端看投影狀態決定）。
    private func readEvents(streamName: String) async throws -> [any DomainEvent]? {
        let mapper = EmployeeAccessAggregateEventMapper()
        var events: [any DomainEvent] = []
        do {
            let responses = try await kdbClient.streams(specified: streamName).read {
                $0.direction = .forward
                $0.revision = .start
                $0.resolveLinks = true
            }
            for try await response in responses {
                guard case let .event(readEvent) = response else {
                    throw PermissionTimelineError.unresolvableEvent(stream: streamName)
                }
                let record = readEvent.record
                guard let event = try mapper.mapping(eventData: record) else {
                    throw PermissionTimelineError.unmappedEvent(stream: streamName, eventType: record.eventType)
                }
                switch event {
                case is UserAccessProfileCreated, is PrivilegeGranted, is PrivilegeRevoked, is PrivilegeScopeChanged:
                    events.append(event)
                default:
                    // 讀模型只列了這四種；多出來的型別（投影改了沒同步）不能默默略過或中止折疊。
                    throw PermissionTimelineError.unhandledEvent(stream: streamName, eventType: record.eventType)
                }
            }
        } catch KurrentError.resourceNotFound(_) {
            return nil
        }
        return events
    }
}
