import EventSourcing
import IAMContextShared

/// 反查讀模型（授權範圍，2026-11-25 設計文件 D14）：目前直接持有某個權限的人，和各自的授權範圍。
/// id 對應 `IAM_GetPermissionGrantScopeHolders-<permission rawValue>` stream
/// （`projections/IAM_PermissionGrantScopeHoldersProjection.js` 以 userId 合併所有員工 stream 後連結進來）。
///
/// 折疊規則＝`PermissionTimeline.replayAccess` 只看這一個權限、不看角色（單元測試逐案比對兩者結果）：
/// - 建檔（`UserAccessProfileCreated`）是重設起點：初始權限有它＝持有、沒有範圍；沒有＝不持有。
/// - 授予：持有；範圍＝這次授予帶的（沒帶就是沒有範圍，覆蓋先前的）。
/// - 撤銷（不論來源）：不持有，範圍一起拿掉。
/// - 改範圍：仍持有時換成新範圍；已經不持有時不理。
///
/// 跟 `PermissionTimeline` 的差別（都只跟角色有關）：
/// - 不看角色。範圍化的權限不能放進角色（D13），所以從角色來的持有不會有範圍，查詢本來就不列。
/// - 「撤銷含它的角色」會讓時間軸把直接授予的權限也拿掉（撤銷不論來源），這裡不會。只有權限標成範圍化之前
///   就放進角色、又直接授予帶範圍、之後再撤銷角色才會不同（正式環境沒有角色）；撤銷那個直接授予就會一致。
package class PermissionGrantScopeHoldersReadModel: ReadModel {
    package var id: String { permission }
    package var permission: String = ""
    /// userId → 範圍。key 在＝直接持有而且沒被撤銷；還沒有範圍是空陣列。範圍原樣保留（含不完整的項目，查詢時才略過）。
    package var holders: [String: [GrantScope]] = [:]

    package init(permission: String) {
        self.permission = permission
    }

    package func profileCreated(userId: String, permissions: some Sequence<String>) {
        if permissions.contains(permission) {
            holders[userId] = []
        } else {
            holders[userId] = nil
        }
    }

    package func privilegeGranted(userId: String, permissions: some Sequence<String>, grantScopes: [String: [GrantScope]]?) {
        guard permissions.contains(permission) else { return }
        holders[userId] = grantScopes?[permission] ?? []
    }

    package func privilegeRevoked(userId: String, permissions: some Sequence<String>) {
        guard permissions.contains(permission) else { return }
        holders[userId] = nil
    }

    package func privilegeScopeChanged(userId: String, permission changed: String, grantScopes: [GrantScope]) {
        guard changed == permission, holders[userId] != nil else { return }
        holders[userId] = grantScopes
    }
}
