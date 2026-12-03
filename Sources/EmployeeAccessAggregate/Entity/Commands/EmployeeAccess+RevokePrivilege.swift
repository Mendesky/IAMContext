import DDDKit
import Foundation
import IAMContextShared
extension EmployeeAccess {
    /// - Parameter heldViaOtherSources: 不在這個 aggregate 的直接授予裡、但這個人仍持有的權限（由 usecase 用
    ///   userId 合併的時間軸查好傳進來：角色帶來的、或授予寫在這個人另一條員工 stream 上的；2026-11-25 設計文件 D20）。
    package func revokePrivilege(employeeAccessId: String, userId: String, permissions: [String], heldViaOtherSources: Set<String> = []) throws {
        // PRECONDITION: permissions must exist in direct grants or in effective permissions from other sources.
        let direct = self.permissions ?? []
        if let missing = permissions.first(where: { !direct.contains($0) && !heldViaOtherSources.contains($0) }) {
            throw ContextError<EmployeeAccessError>.permissionNotExist(function: #function, message: "permission \(missing) does not exist for user")
        }
        // IDENTITY GUARD (code review 2026-06-12): event 的 userId 必須等於本 profile 的 self.userId，不可信任請求值。
        // 詳見 EmployeeAccess+GrantPrivilege.swift 同名守門的完整說明。
        guard userId == self.userId else {
            throw ContextError<EmployeeAccessError>.userIdMismatch(function: #function, message: "request userId does not match this profile's userId")
        }
        let event = PrivilegeRevoked(employeeAccessId: self.id, userId: userId, permissions: permissions, occurred: .now)
        try self.apply(event: event)
    }

    // Called by the plugin-generated when(happened:) dispatch when event matches PrivilegeRevoked.
    // ⚠️ this is the file where state actually changes during replay; do NOT mutate in revokePrivilege().
    package func when(event: PrivilegeRevoked) throws {
        // PrivilegeRevoked state transition is not strict-safe (empty payload / collection / type-mismatch / new-old rename / nested).
        // domain-fill: 差集移除 event.permissions（nil 視為空集合）
        self.permissions = (self.permissions ?? []).subtracting(event.permissions)
        // 撤銷不論來源，範圍一起拿掉：範圍以時間軸重播為準（PermissionTimeline），aggregate 不存範圍。
    }
}
