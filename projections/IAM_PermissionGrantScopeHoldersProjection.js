// 反查 projection（授權範圍，第二階段；設計：docs/discussions/2026-11-25-scoped-permission-grant.md D14）：
// 範圍化權限「目前誰持有、範圍是什麼」。把影響某個權限的員工事件 link 到
// IAM_GetPermissionGrantScopeHolders-<permission rawValue>（一個權限一條 stream）。
//
// 串流名稱必須與 read side 一致：GetPermissionGrantScopeHoldersPresenter 的
// categoryRule = .fromClass(withPrefix: "IAM_") 依 projector 類名產生 `IAM_GetPermissionGrantScopeHolders-`。
// 折疊規則在 PermissionGrantScopeHoldersReadModel（＝PermissionTimeline 只看一個權限、不看角色）。
//
// 以 userId 分區：一個人可能有兩條員工 stream（兩次匯入建檔），事件一律以 userId 合併（跟 IAM_GetPermissions 一樣）。
// 分區狀態只記「這個人目前直接持有的權限」，為了一件事：建檔（UserAccessProfileCreated）是重設起點
// （後一次建檔取代先前的權限，見 PermissionTimeline），重設要連到他目前持有的每個權限的 stream，那些 stream 才知道
// 他已經不持有了；初始權限也各連一份（持有、沒有範圍）。授予、撤銷連到事件上的每個權限，改範圍連到那一個權限。
//
// 部署（完整指令見 docs/integration/2026-11-26-grant-scope-api.md「部署」）：
// - 新建時先建成停用（POST /projections/continuous?name=IAM_PermissionGrantScopeHolders&type=js&enabled=false&emit=true&trackemittedstreams=true），
//   把執行逾時調成 5 秒（PUT /projection/IAM_PermissionGrantScopeHolders/config：原本的設定欄位＋"projectionExecutionTimeout": 5000，
//   GET .../config 確認），再啟用（POST .../command/enable）。KurrentDB 預設每筆事件 250ms 不夠：一筆授予帶幾百個權限時
//   handler 逐個權限 linkTo 會超過，投影 Faulted（2026-12-02 本機演練：388 個權限的 PrivilegeGranted 花 0.262 秒；
//   正式有人一次授予約 270 個）。逾時是這支投影自己的設定，刪掉重建要重設。
// - 建好後要等它追上 $ce-IAMEmployeeAccess（progress 100）、寫過第一個 checkpoint，再起 OC、OpportunityPLForwarder。
// - 重建（刪掉再建）：DELETE 帶 deleteStateStream、deleteCheckpointStream、deleteEmittedStreams 也不會刪各分區的
//   checkpoint stream（$projections-IAM_PermissionGrantScopeHolders-<userId>-checkpoint），新建的投影寫第一個 checkpoint 時
//   會 Faulted（Multiple projections emitting to the same stream detected）。刪除後等 GET /projection/IAM_PermissionGrantScopeHolders
//   回 404（刪除 Faulted 的投影會先停在 Deleting/Faulted 幾秒），用 scripts/grant-scope-holders-partition-streams.py --delete 清掉再新建。
// - 不要用 scripts/projection.sh（先刪再建所有投影，重建期間全員 403；而且用預設逾時建立、不清分區 stream）。
// 投影名稱寫死在 GetPermissionGrantScopeHoldersApplicationService.projectionName：反查每次請求都問這支投影的狀態，
// 不存在、沒在跑（停用、Faulted、刪除中）都回 503；某個權限的 stream 不存在時還沒追上也回 503（不回空陣列）。改名要兩邊一起改。
fromStreams(["$ce-IAMEmployeeAccess"])
.partitionBy(function (event) {
    // 沒有 userId 的事件（例如刪除事件）不進任何人的分區；下面的 handler 不會處理它們。
    if (!event.isJson || !event.body || typeof event.body.userId !== "string" || event.body.userId === "") {
        return "_none";
    }
    return event.body.userId;
})
.when({
    $init: function () {
        return { held: {} };
    },
    UserAccessProfileCreated: function (state, event) {
        if (!event.isJson) { return state; }
        var initial = permissionsOf(event.body.permissions);
        var targets = {};
        for (var held in state.held) { targets[held] = true; }
        for (var i = 0; i < initial.length; i++) { targets[initial[i]] = true; }
        for (var target in targets) { linkTo(streamOf(target), event); }
        state.held = {};
        for (var j = 0; j < initial.length; j++) { state.held[initial[j]] = true; }
        return state;
    },
    PrivilegeGranted: function (state, event) {
        if (!event.isJson) { return state; }
        var granted = permissionsOf(event.body.permissions);
        for (var i = 0; i < granted.length; i++) {
            linkTo(streamOf(granted[i]), event);
            state.held[granted[i]] = true;
        }
        return state;
    },
    PrivilegeRevoked: function (state, event) {
        if (!event.isJson) { return state; }
        var revoked = permissionsOf(event.body.permissions);
        for (var i = 0; i < revoked.length; i++) {
            linkTo(streamOf(revoked[i]), event);
            delete state.held[revoked[i]];
        }
        return state;
    },
    PrivilegeScopeChanged: function (state, event) {
        if (!event.isJson) { return state; }
        var permission = event.body.permission;
        if (typeof permission === "string" && permission !== "") {
            linkTo(streamOf(permission), event);
        }
        return state;
    },
});

function streamOf(permission) {
    return "IAM_GetPermissionGrantScopeHolders-" + permission;
}

// 權限清單：只取非空字串（Set<String> 編成 JSON 陣列）；其他形狀當成空的。
function permissionsOf(value) {
    var result = [];
    if (!value || !Array.isArray(value)) { return result; }
    for (var i = 0; i < value.length; i++) {
        if (typeof value[i] === "string" && value[i] !== "") { result.push(value[i]); }
    }
    return result;
}
