import DDDKit
import IAMContextShared

/// 改一個範圍化權限的授權範圍（2026-11-25 設計文件 D12）。檢查在指令（`EmployeeAccess.changeGrantScope`），
/// usecase 只負責查好兩件事傳進去：這個權限的範圍規則（類型與允許的種類，`GrantScopePolicy`）、這個人目前是否直接持有而且有效、
/// 現在的範圍是什麼（以 userId 合併所有員工 stream 的時間軸重播，2026-11-25 設計文件 D20）。
package protocol ChangeGrantScopeUsecase: Usecase where Input == ChangeGrantScopeInput, Output == ChangeGrantScopeOutput {
    var repository: EmployeeAccessRepository { get }
    var grantScopePolicy: GrantScopePolicy { get }
    /// 確認權限目前直接持有而且有效（直接授予後可能因撤銷含它的角色而失效），並取得現在的範圍。
    var effectivePermissionsReader: EffectivePermissionsReader { get }
}

extension ChangeGrantScopeUsecase {
    package func execute(input: ChangeGrantScopeInput) async throws -> ChangeGrantScopeOutput {
        guard let employeeAccess = try await repository.find(byId: input.employeeAccessId) else {
            throw DDDError.aggregateNotFound(usecase: self, aggregateRootType: EmployeeAccess.self, aggregateRootId: input.employeeAccessId)
        }
        do {
            // 合併時間軸以這個 profile 自己的 userId 查（不信任請求帶來的 userId；不一致時指令會擋 userIdMismatch）。
            let access = try await effectivePermissionsReader.mergedAccess(
                userId: employeeAccess.userId ?? input.userId,
                employeeAccessId: input.employeeAccessId
            )
            try employeeAccess.changeGrantScope(
                employeeAccessId: input.employeeAccessId,
                userId: input.userId,
                permission: input.permission,
                grantScopes: input.grantScopes,
                rule: grantScopePolicy.rules(for: [input.permission])[input.permission],
                currentScopes: access.holdsDirectly(input.permission) ? (access.grantScopes[input.permission] ?? []) : nil
            )
            try await repository.save(aggregateRoot: employeeAccess, userId: input.operatorId)
            return .init(id: employeeAccess.id, message: nil)
        } catch let error as ContextError<EmployeeAccessError> {
            throw error
        } catch let error as DDDError {
            throw error
        } catch {
            throw DDDError.executeUsecaseFailed(usecase: self, input: input, userInfos: ["error": error])
        }
    }
}
