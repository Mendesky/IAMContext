import DDDKit
import IAMContextShared

package protocol RevokePrivilegeUsecase: Usecase where Input == RevokePrivilegeInput, Output == RevokePrivilegeOutput {
    var repository: EmployeeAccessRepository { get }
    var effectivePermissionsReader: EffectivePermissionsReader { get }
}

extension RevokePrivilegeUsecase {
    package func execute(input: RevokePrivilegeInput) async throws -> RevokePrivilegeOutput {
        guard let employeeAccess = try await repository.find(byId: input.employeeAccessId) else {
            throw DDDError.aggregateNotFound(usecase: self, aggregateRootType: EmployeeAccess.self, aggregateRootId: input.employeeAccessId)
        }
        do {
            // 不在這個 aggregate 直接授予裡的權限，用 userId 合併所有員工 stream 的時間軸判斷是否仍持有
            // （角色帶來的、或授予寫在這個人另一條員工 stream 上的；2026-11-25 設計文件 D20）。
            // 另一條 stream 上直接授予、但已失效的也算（跟這個 aggregate 自己的直接授予一樣可以撤銷，撤掉才會從反查清掉）。
            let notDirect = Set(input.permissions).subtracting(employeeAccess.permissions ?? [])
            var heldViaOtherSources: Set<String> = []
            if !notDirect.isEmpty {
                let access = try await effectivePermissionsReader.mergedAccess(
                    userId: employeeAccess.userId ?? input.userId,
                    employeeAccessId: input.employeeAccessId
                )
                heldViaOtherSources = notDirect.intersection(access.permissions.union(access.directPermissions))
            }
            try employeeAccess.revokePrivilege(employeeAccessId: input.employeeAccessId, userId: input.userId, permissions: input.permissions, heldViaOtherSources: heldViaOtherSources)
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
