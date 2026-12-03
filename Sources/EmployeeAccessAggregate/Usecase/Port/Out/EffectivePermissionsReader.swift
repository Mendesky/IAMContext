package protocol EffectivePermissionsReader: Sendable {
    /// 以員工原始 stream（`IAMEmployeeAccess-<employeeAccessId>`，強一致、不經 projection）重播出的有效權限。
    /// stream 不存在回空集合。只看這一條 stream（授予的「已存在」檢查用，見 GrantPrivilegeUsecase）。
    func effectivePermissions(employeeAccessId: String) async throws -> Set<String>

    /// 這個人（`userId`）所有員工 stream 合併重播的結果（有效權限、範圍、直接授予的權限）。
    /// 一個人可能有兩條員工 stream（兩次匯入建檔），授權可能寫在任一條；有效權限本來就以 userId 合併
    /// （`getPermissions` 讀 `IAM_GetPermissions-<userId>`），改範圍、撤銷的「持有、有效」也用同一份判斷
    /// （2026-11-25 設計文件 D20）。`employeeAccessId` 是這次要寫入的那條，一定會讀到（強一致）。
    func mergedAccess(userId: String, employeeAccessId: String) async throws -> EffectiveAccess
}
