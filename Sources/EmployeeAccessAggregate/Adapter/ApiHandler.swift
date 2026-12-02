import DDDCore
import Foundation
import KurrentDB
import IAMContextShared


package struct ApiHandler: APIProtocol {

    private let kdbClient: KurrentDBClient
    /// 角色定義出埠（階段二）。由 IAMContextServer 注入 RoleAggregateDirectory；與 gRPC PermissionsService 共用同一實例。
    private let roleDirectory: RoleDirectory
    private var repository: EmployeeAccessRepository {
        return .init(coordinator: .init(client: kdbClient, eventMapper: EmployeeAccessAggregateEventMapper()))
    }

    /// When non-nil, getPermissions bypasses per-user lookup and returns this fixed set.
    /// Set by IAMContextServer when IAM_DEBUG_FULL_PERMISSIONS=1 is active.
    package let debugOverridePermissions: [String]?
    /// IAM_DEBUG_FULL_PERMISSIONS 開啟時，getPermissionGrantScopes 回這份（每個範圍化權限都是 company）。
    package let debugOverrideGrantScopes: [PermissionGrantScopes]?
    /// 哪些權限是範圍化的、允許哪些範圍種類。IAMContextServer 從權限清單建好注入（2026-11-25 設計文件 D7）。
    private let grantScopePolicy: GrantScopePolicy
    /// 反查每次請求確認投影狀態用（見 GetPermissionGrantScopeHoldersApplicationService）。跨請求共用，快取才有用。
    private let projectionStatusReader: any ProjectionStatusReader

    /// - Parameter projectionStatusReader: nil＝問 KurrentDB（`KurrentProjectionStatusReader`），外面包
    ///   `CachingProjectionStatusReader`（預設 5 秒）；測試可注入假的狀態（照原樣用，不另外包快取）。
    package init(
        kdbClient: KurrentDBClient,
        roleDirectory: RoleDirectory,
        grantScopePolicy: GrantScopePolicy,
        debugOverridePermissions: [String]? = nil,
        debugOverrideGrantScopes: [PermissionGrantScopes]? = nil,
        projectionStatusReader: (any ProjectionStatusReader)? = nil
    ) {
        self.kdbClient = kdbClient
        self.roleDirectory = roleDirectory
        self.grantScopePolicy = grantScopePolicy
        self.debugOverridePermissions = debugOverridePermissions
        self.debugOverrideGrantScopes = debugOverrideGrantScopes
        self.projectionStatusReader = projectionStatusReader
            ?? CachingProjectionStatusReader(upstream: KurrentProjectionStatusReader(kdbClient: kdbClient))
    }

    private func mapToApiError(_ error: Error) -> Components.Schemas.EmployeeAccessApiError? {
        if let contextError = error as? ContextError<EmployeeAccessError> {
            return .init(from: contextError)
        }
        return nil
    }

    package func grantPrivilege(_ input: Operations.grantPrivilege.Input) async throws -> Operations.grantPrivilege.Output {
        guard case let .json(payload) = input.body else {
            return .unprocessableContent(.init(body: .json(.init(error: .invalidPayload))))
        }
        let employeeAccessId = input.path.employeeAccessId
        let operatorId = input.headers.operatorId
        let asInput = GrantPrivilegeApplicationServiceInput(
            employeeAccessId: employeeAccessId,
            userId: payload.userId,
            permissions: payload.permissions,
            grantScopes: (payload.grantScopes?.additionalProperties ?? [:]).mapValues { $0.map(GrantScope.init(dto:)) },
            operatorId: operatorId
        )

        let service = GrantPrivilegeApplicationService(repository: repository, kdbClient: kdbClient, roleDirectory: roleDirectory, grantScopePolicy: grantScopePolicy)
        do {
            let output = try await service.execute(input: asInput)
            return .ok(.init(body: .json(.init(employeeAccessId: output.employeeAccessId))))
        } catch let error as DDDError where error.code == .aggregateNotFound {
            return .notFound(.init(body: .json(.init(error: .aggregateNotFound))))
        } catch {
            if let apiError = mapToApiError(error) {
                return .unprocessableContent(.init(body: .json(.init(error: apiError))))
            }
            return .serviceUnavailable(.init(body: .json(.init(error: .serviceUnavailable))))
        }
    }

    package func changeGrantScope(_ input: Operations.changeGrantScope.Input) async throws -> Operations.changeGrantScope.Output {
        guard case let .json(payload) = input.body else {
            return .unprocessableContent(.init(body: .json(.init(error: .invalidPayload))))
        }
        let employeeAccessId = input.path.employeeAccessId
        let operatorId = input.headers.operatorId
        let asInput = ChangeGrantScopeApplicationServiceInput(
            employeeAccessId: employeeAccessId,
            userId: payload.userId,
            permission: payload.permission,
            grantScopes: payload.grantScopes.map(GrantScope.init(dto:)),
            operatorId: operatorId
        )

        let service = ChangeGrantScopeApplicationService(repository: repository, kdbClient: kdbClient, roleDirectory: roleDirectory, grantScopePolicy: grantScopePolicy)
        do {
            let output = try await service.execute(input: asInput)
            return .ok(.init(body: .json(.init(employeeAccessId: output.employeeAccessId))))
        } catch let error as DDDError where error.code == .aggregateNotFound {
            return .notFound(.init(body: .json(.init(error: .aggregateNotFound))))
        } catch {
            if let apiError = mapToApiError(error) {
                return .unprocessableContent(.init(body: .json(.init(error: apiError))))
            }
            return .serviceUnavailable(.init(body: .json(.init(error: .serviceUnavailable))))
        }
    }

    package func revokePrivilege(_ input: Operations.revokePrivilege.Input) async throws -> Operations.revokePrivilege.Output {
        guard case let .json(payload) = input.body else {
            return .unprocessableContent(.init(body: .json(.init(error: .invalidPayload))))
        }
        let employeeAccessId = input.path.employeeAccessId
        let operatorId = input.headers.operatorId
        let asInput = RevokePrivilegeApplicationServiceInput(
            employeeAccessId: employeeAccessId,
            userId: payload.userId,
            permissions: payload.permissions,
            operatorId: operatorId
        )

        let service = RevokePrivilegeApplicationService(repository: repository, kdbClient: kdbClient, roleDirectory: roleDirectory)
        do {
            let output = try await service.execute(input: asInput)
            return .ok(.init(body: .json(.init(employeeAccessId: output.employeeAccessId))))
        } catch let error as DDDError where error.code == .aggregateNotFound {
            return .notFound(.init(body: .json(.init(error: .aggregateNotFound))))
        } catch {
            if let apiError = mapToApiError(error) {
                return .unprocessableContent(.init(body: .json(.init(error: apiError))))
            }
            return .serviceUnavailable(.init(body: .json(.init(error: .serviceUnavailable))))
        }
    }

    package func assignRoles(_ input: Operations.assignRoles.Input) async throws -> Operations.assignRoles.Output {
        guard case let .json(payload) = input.body else {
            return .unprocessableContent(.init(body: .json(.init(error: .invalidPayload))))
        }
        let employeeAccessId = input.path.employeeAccessId
        let operatorId = input.headers.operatorId
        let asInput = AssignRolesApplicationServiceInput(
            employeeAccessId: employeeAccessId,
            userId: payload.userId,
            roles: payload.roles,
            operatorId: operatorId
        )

        let service = AssignRolesApplicationService(repository: repository, roleDirectory: roleDirectory, grantScopePolicy: grantScopePolicy)
        do {
            let output = try await service.execute(input: asInput)
            return .ok(.init(body: .json(.init(employeeAccessId: output.employeeAccessId))))
        } catch let error as DDDError where error.code == .aggregateNotFound {
            return .notFound(.init(body: .json(.init(error: .aggregateNotFound))))
        } catch {
            if let apiError = mapToApiError(error) {
                return .unprocessableContent(.init(body: .json(.init(error: apiError))))
            }
            return .serviceUnavailable(.init(body: .json(.init(error: .serviceUnavailable))))
        }
    }

    package func revokeRoles(_ input: Operations.revokeRoles.Input) async throws -> Operations.revokeRoles.Output {
        guard case let .json(payload) = input.body else {
            return .unprocessableContent(.init(body: .json(.init(error: .invalidPayload))))
        }
        let employeeAccessId = input.path.employeeAccessId
        let operatorId = input.headers.operatorId
        let asInput = RevokeRolesApplicationServiceInput(
            employeeAccessId: employeeAccessId,
            userId: payload.userId,
            roles: payload.roles,
            operatorId: operatorId
        )

        let service = RevokeRolesApplicationService(repository: repository)
        do {
            let output = try await service.execute(input: asInput)
            return .ok(.init(body: .json(.init(employeeAccessId: output.employeeAccessId))))
        } catch let error as DDDError where error.code == .aggregateNotFound {
            return .notFound(.init(body: .json(.init(error: .aggregateNotFound))))
        } catch {
            if let apiError = mapToApiError(error) {
                return .unprocessableContent(.init(body: .json(.init(error: apiError))))
            }
            return .serviceUnavailable(.init(body: .json(.init(error: .serviceUnavailable))))
        }
    }

    package func promoteUser(_ input: Operations.promoteUser.Input) async throws -> Operations.promoteUser.Output {
        guard case let .json(payload) = input.body else {
            return .unprocessableContent(.init(body: .json(.init(error: .invalidPayload))))
        }
        let employeeAccessId = input.path.employeeAccessId
        let operatorId = input.headers.operatorId
        let asInput = PromoteUserApplicationServiceInput(
            employeeAccessId: employeeAccessId,
            userId: payload.userId,
            newJobTitle: payload.newJobTitle,
            oldJobTitle: payload.oldJobTitle,
            operatorId: operatorId
        )

        let service = PromoteUserApplicationService(repository: repository)
        do {
            let output = try await service.execute(input: asInput)
            return .ok(.init(body: .json(.init(employeeAccessId: output.employeeAccessId))))
        } catch let error as DDDError where error.code == .aggregateNotFound {
            return .notFound(.init(body: .json(.init(error: .aggregateNotFound))))
        } catch {
            if let apiError = mapToApiError(error) {
                return .unprocessableContent(.init(body: .json(.init(error: apiError))))
            }
            return .serviceUnavailable(.init(body: .json(.init(error: .serviceUnavailable))))
        }
    }

    package func transferDepartment(_ input: Operations.transferDepartment.Input) async throws -> Operations.transferDepartment.Output {
        guard case let .json(payload) = input.body else {
            return .unprocessableContent(.init(body: .json(.init(error: .invalidPayload))))
        }
        let employeeAccessId = input.path.employeeAccessId
        let operatorId = input.headers.operatorId
        let asInput = TransferDepartmentApplicationServiceInput(
            employeeAccessId: employeeAccessId,
            userId: payload.userId,
            newDepartment: payload.newDepartment,
            newJobTitle: payload.newJobTitle,
            operatorId: operatorId,
            newFirm: payload.newFirm
        )

        let service = TransferDepartmentApplicationService(repository: repository)
        do {
            let output = try await service.execute(input: asInput)
            return .ok(.init(body: .json(.init(employeeAccessId: output.employeeAccessId))))
        } catch let error as DDDError where error.code == .aggregateNotFound {
            return .notFound(.init(body: .json(.init(error: .aggregateNotFound))))
        } catch {
            if let apiError = mapToApiError(error) {
                return .unprocessableContent(.init(body: .json(.init(error: apiError))))
            }
            return .serviceUnavailable(.init(body: .json(.init(error: .serviceUnavailable))))
        }
    }

    package func createUserAccessProfile(_ input: Operations.createUserAccessProfile.Input) async throws -> Operations.createUserAccessProfile.Output {
        guard case let .json(payload) = input.body else {
            return .unprocessableContent(.init(body: .json(.init(error: .invalidPayload))))
        }
        let employeeAccessId = input.path.employeeAccessId
        let operatorId = input.headers.operatorId
        let asInput = CreateUserAccessProfileApplicationServiceInput(
            employeeAccessId: employeeAccessId,
            userId: payload.userId,
            department: payload.department,
            jobTitle: payload.jobTitle,
            operatorId: operatorId,
            firm: payload.firm
        )

        let service = CreateUserAccessProfileApplicationService(repository: repository)
        do {
            let output = try await service.execute(input: asInput)
            return .ok(.init(body: .json(.init(employeeAccessId: output.employeeAccessId))))
        } catch let error as DDDError where error.code == .aggregateNotFound {
            return .notFound(.init(body: .json(.init(error: .aggregateNotFound))))
        } catch {
            if let apiError = mapToApiError(error) {
                return .unprocessableContent(.init(body: .json(.init(error: apiError))))
            }
            return .serviceUnavailable(.init(body: .json(.init(error: .serviceUnavailable))))
        }
    }

    package func getPermissions(_ input: Operations.getPermissions.Input) async throws -> Operations.getPermissions.Output {
        let userId = input.path.userId

        let service = GetPermissionsApplicationService(kdbClient: kdbClient, roleDirectory: roleDirectory, debugOverridePermissions: debugOverridePermissions)
        let asInput = GetPermissionsApplicationServiceInput(
            userId: userId
        )
        do {
            let output = try await service.execute(input: asInput)
            return .ok(.init(body: .json(output)))
        } catch let error as ContextError<EmployeeAccessQueryError> where error.error == .notFound {
            return .notFound(.init(body: .json(.init(error: .aggregateNotFound))))
        } catch {
            if let apiError = mapToApiError(error) {
                return .unprocessableContent(.init(body: .json(.init(error: apiError))))
            }
            return .serviceUnavailable(.init(body: .json(.init(error: .serviceUnavailable))))
        }
    }

    package func getPermissionGrantScopes(_ input: Operations.getPermissionGrantScopes.Input) async throws -> Operations.getPermissionGrantScopes.Output {
        let service = GetPermissionGrantScopesApplicationService(kdbClient: kdbClient, roleDirectory: roleDirectory, debugOverride: debugOverrideGrantScopes)
        do {
            let output = try await service.execute(input: .init(userId: input.path.userId))
            return .ok(.init(body: .json(output.map {
                .init(permission: $0.permission, grantScopes: $0.grantScopes.map(Components.Schemas.GrantScope.init(domain:)))
            })))
        } catch let error as ContextError<EmployeeAccessQueryError> where error.error == .notFound {
            return .notFound(.init(body: .json(.init(error: .aggregateNotFound))))
        } catch {
            return .serviceUnavailable(.init(body: .json(.init(error: .serviceUnavailable))))
        }
    }

    package func getPermissionHolders(_ input: Operations.getPermissionHolders.Input) async throws -> Operations.getPermissionHolders.Output {
        let permission = input.query.permission
        let department = input.query.department
        let firm = input.query.firm

        let service = GetPermissionHoldersApplicationService(kdbClient: kdbClient, roleDirectory: roleDirectory)
        do {
            let output = try await service.execute(input: .init(permission: permission, department: department, firm: firm))
            return .ok(.init(body: .json(output)))
        } catch {
            return .serviceUnavailable(.init(body: .json(.init(error: .serviceUnavailable))))
        }
    }

    package func getPermissionGrantScopeHolders(_ input: Operations.getPermissionGrantScopeHolders.Input) async throws -> Operations.getPermissionGrantScopeHolders.Output {
        // permission 為空字串或空白 → 422（同 permission-holder-check）：沒有「持有空白權限」可查，視為呼叫端送錯。
        guard !input.query.permission.isBlank else {
            return .unprocessableContent(.init(body: .json(.init(error: .invalidPayload))))
        }
        // 刻意不接 IAM_DEBUG_FULL_PERMISSIONS（同 getPermissionHolders、permission-holder-check）：反查不受除錯模式影響。
        // 投影不存在、沒在跑（stream 不存在時還要已追上）丟 ProjectionNotReadyError，跟其他讀取失敗一樣落到下面的 503，
        // 不回空陣列、也不回投影停下那一刻的名單。
        let service = GetPermissionGrantScopeHoldersApplicationService(kdbClient: kdbClient, projectionStatus: projectionStatusReader)
        do {
            let output = try await service.execute(input: .init(permission: input.query.permission))
            return .ok(.init(body: .json(output.map {
                .init(userId: $0.userId, grantScopes: $0.grantScopes.map(Components.Schemas.GrantScope.init(domain:)))
            })))
        } catch {
            return .serviceUnavailable(.init(body: .json(.init(error: .serviceUnavailable))))
        }
    }

    package func getRoleHolders(_ input: Operations.getRoleHolders.Input) async throws -> Operations.getRoleHolders.Output {
        let role = input.query.role

        let service = GetRoleHoldersApplicationService(kdbClient: kdbClient)
        do {
            let output = try await service.execute(input: .init(role: role))
            return .ok(.init(body: .json(output)))
        } catch {
            return .serviceUnavailable(.init(body: .json(.init(error: .serviceUnavailable))))
        }
    }

    package func checkScope(_ input: Operations.checkScope.Input) async throws -> Operations.checkScope.Output {
        guard case let .json(payload) = input.body else {
            return .unprocessableContent(.init(body: .json(.init(error: .invalidPayload))))
        }

        let service = CheckScopeApplicationService(kdbClient: kdbClient)
        do {
            let output = try await service.execute(input: .init(userIds: payload.userIds, firm: payload.firm, department: payload.department))
            return .ok(.init(body: .json(.init(inScope: output.inScope))))
        } catch {
            return .serviceUnavailable(.init(body: .json(.init(error: .serviceUnavailable))))
        }
    }

    package func checkPermissionHolders(_ input: Operations.checkPermissionHolders.Input) async throws -> Operations.checkPermissionHolders.Output {
        guard case let .json(payload) = input.body else {
            return .unprocessableContent(.init(body: .json(.init(error: .invalidPayload))))
        }
        // permission 為空字串或空白 → 422：沒有「持有空白權限」可判斷，視為呼叫端送錯。
        guard !payload.permission.isBlank else {
            return .unprocessableContent(.init(body: .json(.init(error: .invalidPayload))))
        }

        // 刻意不傳 debugOverridePermissions：與 getPermissionHolders 相同，IAM_DEBUG_FULL_PERMISSIONS 不影響持有者判斷
        // （OpportunityContext 依賴這點，見 IAMContextServer/DebugConfig.swift）。
        let service = CheckPermissionHoldersApplicationService(kdbClient: kdbClient, roleDirectory: roleDirectory)
        do {
            let output = try await service.execute(input: .init(permission: payload.permission, userIds: payload.userIds))
            return .ok(.init(body: .json(.init(holders: output.holders))))
        } catch {
            return .serviceUnavailable(.init(body: .json(.init(error: .serviceUnavailable))))
        }
    }

}
