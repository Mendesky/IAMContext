import DDDKit
import Foundation
import IAMContextShared
extension EmployeeAccess {
    /// 改一個範圍化權限的授權範圍（整組換掉；2026-11-25 設計文件 D12，2026-11-26 改成自己的事件型別）。
    ///
    /// 發 `PrivilegeScopeChanged`：如實記下「誰、什麼時候、把範圍改成什麼」，不用「撤銷＋授予」
    /// （那會記一筆實際沒發生的撤銷，投影逐筆連結時中間也可能查不到權限）。
    /// 轉換時幫「權限標成範圍化之前就持有、還沒有範圍」的人補範圍，也用這個指令。
    ///
    /// 「持有、有效」與「現在的範圍」都以這個人（userId）所有員工 stream 合併的時間軸為準（2026-11-25 設計文件 D20）：
    /// 一個人可能有兩條員工 stream，授權寫在舊的那條時，從新的那條改範圍也要能改。事件寫在這次操作的 aggregate 上，
    /// 以 userId 合併的查詢（getPermissions、範圍查詢、反查）都看得到。
    ///
    /// - Parameters:
    ///   - rule: 這個權限的範圍規則（類型、允許的種類）；nil＝不是範圍化的權限（由 usecase 從 `GrantScopePolicy` 查好傳進來）。
    ///   - currentScopes: 這個人直接持有、而且目前有效時，現在的範圍（還沒有範圍是空陣列）；nil＝沒有直接持有或已經失效。
    ///     由 usecase 用合併的時間軸查好傳進來。直接授予後可能因為撤銷含它的角色而失效（撤銷不論來源），
    ///     那時改範圍等於重新授權，所以拒絕，要用授權。只經角色持有也拒絕（範圍化的權限只能直接授予）。
    package func changeGrantScope(
        employeeAccessId: String,
        userId: String,
        permission: String,
        grantScopes: [GrantScope],
        rule: GrantScopeRule?,
        currentScopes: [GrantScope]?
    ) throws {
        // IDENTITY GUARD：同 grantPrivilege，event 的 userId 必須等於本 profile 的 self.userId。
        guard userId == self.userId else {
            throw ContextError<EmployeeAccessError>.userIdMismatch(function: #function, message: "request userId does not match this profile's userId")
        }
        guard let currentScopes else {
            throw ContextError<EmployeeAccessError>.permissionNotExist(function: #function, message: "permission \(permission) is not directly granted to user or no longer effective")
        }
        guard let rule else {
            throw ContextError<EmployeeAccessError>.grantScopeNotApplicable(function: #function, message: "permission \(permission) does not take a grant scope")
        }
        let validated = try GrantScopeRules.validated(grantScopes, rule: rule, permission: permission)
        guard validated != currentScopes else {
            throw ContextError<EmployeeAccessError>.grantScopeUnchanged(function: #function, message: "grant scope of \(permission) is unchanged")
        }
        try self.apply(event: PrivilegeScopeChanged(
            employeeAccessId: self.id,
            userId: userId,
            permission: permission,
            grantScopes: validated,
            occurred: .now
        ))
    }

    // Called by the plugin-generated when(happened:) dispatch when event matches PrivilegeScopeChanged.
    // ⚠️ this is the file where state actually changes during replay; do NOT mutate in changeGrantScope().
    package func when(event: PrivilegeScopeChanged) throws {
        // no-op：aggregate 不存範圍。改範圍的判斷（持有、有效、現在的範圍）以 userId 合併的時間軸為準，
        // 這個權限可能是另一條員工 stream 授予的，只存在這個 aggregate 上的範圍會跟實際不一致。
        _ = event
    }
}
