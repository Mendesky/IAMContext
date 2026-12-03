import DDDCore
import EventSourcing
import KurrentSupport
import IAMContextShared

package struct GetPermissionGrantScopeHoldersInput: CQRSProjectorInput {
    /// id 對應 KDB stream `IAM_GetPermissionGrantScopeHolders-<permission rawValue>`。
    package let id: String

    package init(permission: String) {
        self.id = permission
    }
}

/// 反查（授權範圍）：折疊 `IAM_GetPermissionGrantScopeHolders-<permission>` 出「誰持有、範圍是什麼」。
/// 規則見 `PermissionGrantScopeHoldersReadModel`。
///
/// 讀取走 `GetPermissionGrantScopeHoldersApplicationService` 自己的 fail-closed 讀取再呼叫 `apply`，
/// 不用 `execute(input:)`：DDDKit 的讀取遇到解不開的事件會略過、依 occurred 排序，權限查詢要照 stream 順序、讀不懂就失敗。
package struct GetPermissionGrantScopeHoldersPresenter: GetPermissionGrantScopeHoldersProjectorProtocol {
    package typealias Input = GetPermissionGrantScopeHoldersInput
    package typealias StorageCoordinator = KurrentStorageCoordinator<Self>
    package typealias ReadModelType = PermissionGrantScopeHoldersReadModel

    /// 讀取 `IAM_GetPermissionGrantScopeHolders-<permission rawValue>` stream，前綴 `IAM_` 與其他讀模型一致。
    package static var categoryRule: StreamCategoryRule { .fromClass(withPrefix: "IAM_") }

    package var coordinator: KurrentStorageCoordinator<GetPermissionGrantScopeHoldersPresenter>

    package init(coordinator: KurrentStorageCoordinator<GetPermissionGrantScopeHoldersPresenter>) {
        self.coordinator = coordinator
    }

    package func buildReadModel(input: Input) throws -> PermissionGrantScopeHoldersReadModel? {
        .init(permission: input.id)
    }

    package func when(readModel: inout ReadModelType, event: UserAccessProfileCreated) throws {
        readModel.profileCreated(userId: event.userId, permissions: event.permissions)
    }

    package func when(readModel: inout ReadModelType, event: PrivilegeGranted) throws {
        readModel.privilegeGranted(userId: event.userId, permissions: event.permissions, grantScopes: event.grantScopes)
    }

    package func when(readModel: inout ReadModelType, event: PrivilegeRevoked) throws {
        readModel.privilegeRevoked(userId: event.userId, permissions: event.permissions)
    }

    package func when(readModel: inout ReadModelType, event: PrivilegeScopeChanged) throws {
        readModel.privilegeScopeChanged(userId: event.userId, permission: event.permission, grantScopes: event.grantScopes)
    }
}
