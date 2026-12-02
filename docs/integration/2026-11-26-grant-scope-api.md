# 授權範圍 API 對接說明（console、OC）

設計：`docs/discussions/2026-11-25-scoped-permission-grant.md`（分支 `docs/scoped-permission-grant`）。

## 什麼是範圍化的權限

權限清單（各 context 的 `*.permissions.yaml`）上標了 `grantScope` 的權限，授權時一定要帶範圍。`grantScope` 寫這個權限用哪個**範圍類型**、允許那個類型底下哪些**種類**：

```yaml
permissions:
  - slot: ManagerDashboard
    operationId: viewQuotingCases
    description: "..."
    grantScope: { type: organization, kinds: [company, firms, departments, ownFirm, ownDepartment] }
```

沒標的權限照舊，授權時不能帶範圍。

範圍類型定義在 IAM 的 `Sources/IAMPermissionCatalog/grant-scope-types.yaml`（類型、種類、要不要帶值、值的格式、console 顯示名稱）。目前只有 `organization`（組織）一個類型。以後加類型：在這份檔加一段、權限標上 `grantScope`，IAM 不用改程式，範圍的格式（事件、HTTP、gRPC）都不變；用到這個權限的服務（範圍怎麼對到資料）與 console（選值的畫面）另外要改。

目前的範圍化權限（OC 權限清單；IAM 快照 `Sources/IAMPermissionCatalog/OpportunityContext.permissions.yaml`），類型都是 `organization`：

| 權限 | 範圍的意思 | 可選的範圍種類 | 階段 |
|---|---|---|---|
| `OpportunityContext.ManagerDashboard.ViewQuotingCases` | 看板看得到哪些所、組 | 五種都可以 | 一 |
| `OpportunityContext.Handover.EditBelongedMember` | 能歸屬哪些組的項目 | `ownDepartment`、`departments`、`ownFirm`、`firms` | 二 |
| `OpportunityContext.Annotating.GetAnnotations` | 能看、能寫哪些組的註記 | `ownDepartment`（這一版） | 二 |
| `OpportunityContext.Annotating.DeleteOthersAnnotations`（新） | 能刪哪些組裡別人的劃記、留言 | `ownDepartment`（這一版） | 二 |
| `OpportunityContext.Handover.AssignDepartment` | 分配：能把項目分到哪些所（範圍＝可分到的所，涵蓋那個所所有的組；取代 6 個 `AllocateTo<所>`） | `company`、`ownFirm`、`firms` | 三 |
| `OpportunityContext.Handover.AllocateFor`（新） | 負責的所：能被指定為哪些所的案件的分配人員（範圍要涵蓋案件的報價單位；取代 6 個 `AllocateFor<所>`） | `ownFirm`、`firms` | 三 |

`AssignStaffMember`（第二階段）與 12 個 `AllocateTo<所>`／`AllocateFor<所>`（第三階段）已停用（說明都以「已停用（穩定後撤銷並從權限清單移除）」開頭），還留在權限清單給退版用、不帶範圍。console 不要再拿它們做一般授權；退版保護期間新給的分配人員例外，見「部署」第 4 步。

負責的所只在**指定分配人員時**由 OC 驗（被指定的人的範圍要涵蓋案件的報價單位）；指定之後報價單位改了、或撤了他的負責的所，不影響已經指定的案件。康達（34873876）、捷達優（54842985）沒有舊的 `AllocateFor<所>`，補範圍不會給任何人這兩個統編，所以這兩種報價單位的案件指定一律不合格（mendesky-web 照舊不選人、直接建檔）。

console 要重產權限清單：上面這些權限授權時一定要選範圍，角色編輯不能勾它們（含它們的角色也不能再指派）。

## 範圍的格式

每一項範圍是「類型＋種類＋值清單」，值的意思由類型與種類決定：

```json
{ "type": "organization", "kind": "company" }
{ "type": "organization", "kind": "firms", "values": ["47575385", "82576039"] }
{ "type": "organization", "kind": "departments", "values": ["47575385/審1"] }
{ "type": "organization", "kind": "ownFirm" }
{ "type": "organization", "kind": "ownDepartment" }
```

- 一個權限可以有多項範圍，取聯集；同一個權限的每一項都是同一個類型。
- 組織類型：所別一律統編（8 碼半形數字，IAM 會檢查格式；不比對 StaffContext 的所別清單）；組在同一所內才唯一，所以值寫成「所統編/組名」（StaffContext 的組沒有編號；解析時從第一個 `/` 切開，統編不會有 `/`）。
- `ownFirm`／`ownDepartment` 只是標記，由呼叫端在查詢當下用 StaffContext 名冊解析（不要用 IAM 員工身上的 firm／department，那份沒有跟名冊同步）。
- 讀取時遇到不認得的類型或種類（日後新增的）請略過那一項，不要整筆失敗。IAM 的範圍查詢不解讀類型，會照樣回。
- 2026-11-27 以前的格式是 `{ "kind": "firms", "firms": [...] }`、`{ "kind": "departments", "departments": [{ "firm", "department" }] }`（只在 .55 的 1.11.0-beta.0 寫過，正式沒有）。新版讀到這種沒有類型的項目會略過；.55 已授權的要用 change-grant-scope 重寫一次。

## 寫入（要管理員 token）

| 端點 | 說明 |
|---|---|
| `POST /employee-access/{employeeAccessId}/grant-privilege` | body 多一個選填的 `grantScopes`：`{ "<權限>": [範圍, …] }`。範圍化的權限一定要帶、至少一項；不是範圍化的權限不能帶；key 一定要在 `permissions` 裡 |
| `POST /employee-access/{employeeAccessId}/change-grant-scope` | body：`{ "userId", "permission", "grantScopes": [範圍, …] }`。整組換掉。權限要是直接持有、目前有效、而且是範圍化的權限。也用來幫「權限標成範圍化之前就持有、還沒有範圍」的人補範圍。**新版 IAM 上線後先不要用，等確定不退版再開始用（見下方「事件與相容性」）** |
| `POST /employee-access/{employeeAccessId}/revoke-privilege` | body 不變。撤銷不論來源，範圍一起拿掉；兩條員工檔案的人見下 |

**一個人有兩條員工檔案時**（兩次匯入建檔；`employeeAccessId` 不同、`userId` 相同）：改範圍與撤銷的「持有、有效、現在的範圍」以這個 userId 所有員工檔案合併判斷（跟 getPermissions 同一份），授權寫在另一條上也能從這條改、撤銷，事件寫在路徑上的那條；「範圍沒變」（`grantScopeUnchanged`）也跟合併後的現值比。授予的 `permissionAlreadyExists` 照舊只看路徑上的那條：已經在另一條持有時，再從這條授予會成功並蓋掉範圍（請先查 getPermissions，已持有就改走 change-grant-scope）。

已持有的權限再 `grant-privilege` 一次會回 `permissionAlreadyExists`。console 的批次授權現在把它記成「略過」：遇到「已持有、但這次選了不同範圍」時，要改走 `change-grant-scope`，不能默默略過。

新的錯誤碼（都是 422）：

| 錯誤碼 | 意思 |
|---|---|
| `grantScopeRequired` | 範圍化的權限沒帶範圍，或範圍是空的 |
| `grantScopeKindNotAllowed` | 範圍的類型不是這個權限的類型，或種類不在這個權限允許的清單裡 |
| `grantScopeNotApplicable` | 不是範圍化的權限卻帶了範圍；`grantScopes` 裡有這次沒授予的權限；改範圍的權限不是範圍化的權限 |
| `grantScopeInvalid` | 範圍內容不合法（類型底下沒有這個種類、要帶值的沒帶、值空白或不合格式（例如所別不是 8 碼統編、指定組缺組名）、不帶值的種類帶了值） |
| `grantScopeUnchanged` | 改範圍時新範圍跟現在一樣（比對前會去掉空白、去重、排序） |
| `roleContainsScopedPermission` | 指派的角色裡有範圍化的權限（角色不能帶範圍） |
| `scopedPermissionNotAllowed`（角色 API） | 不能把範圍化的權限加進角色 |

## 讀取

| 端點 | 說明 |
|---|---|
| `GET /employee-access/permissions/{userId}/grant-scopes` | 回 `[{ "permission", "grantScopes": [範圍, …] }]`，只列有範圍的權限、依權限名稱排序。尚未建檔回 404 |
| gRPC `IAMContext.PermissionsService/GetPermissionGrantScopes` | 同上；尚未建檔回空清單（同 `GetPermissions`）。proto 見 `proto/PermissionsService.proto`；只有要讀範圍的服務需要更新 proto 副本 |
| `GET /employee-access/permissions/{userId}`、gRPC `GetPermissions` | **不變**，仍只回權限名稱。範圍不會編進權限名稱 |
| `GET /employee-access/permission-grant-scope-holders?permission=<rawValue>`（新，反查） | 回 `[{ "userId", "grantScopes": [範圍, …] }]`，每一項範圍是 `{ type, kind, values }`（同上）：目前直接持有這個權限、而且至少有一項完整範圍（有類型、種類）的人，依 userId 排序；不完整的項目略過、還沒有範圍的人不列；不認得的類型、種類照樣回，由呼叫端略過；沒有人回 `[]`。`permission` 空白回 422 `invalidPayload`，讀取失敗回 503；投影 `IAM_PermissionGrantScopeHolders` 不存在或沒在跑（停用、Faulted、刪除中）一律回 503，這個權限還沒有 stream 時投影還沒追上也回 503（見下）。不用管理員 token。不受 `IAM_DEBUG_FULL_PERMISSIONS` 影響。HTTP 而已，沒有 gRPC |

反查怎麼用（OC、OpportunityPLForwarder）：

- 先看 `type`：只處理 `organization`，其他類型略過那一項。
- `ownFirm`／`ownDepartment` 是標記，IAM 不解析。呼叫端在查詢當下用 StaffContext 名冊把它換成那個人今天的所、組；名冊上找不到（離職、帳號沒綁）就當成什麼都不涵蓋。不要用 IAM 員工身上的 firm／department。
- 判斷「範圍涵蓋（所 F, 組 D）」：`company` 全部；`firms` 的 `values` 含 F（所統編）；`departments` 的 `values` 含「F/D」（從第一個 `/` 切開）；`ownFirm` 名冊上的所＝F；`ownDepartment` 名冊上的（所, 組）＝（F, D）。不認得的種類略過那一項。多項取聯集。
- 資料來自讀模型（投影 `IAM_PermissionGrantScopeHolders`），**最終一致**：剛授權、改範圍、撤銷通常不到一秒就看得到，但不是同步的。要確認單一個人的現況用 `permissions/{userId}/grant-scopes`。
- **503 不是「沒有人」**：IAM 每次都先確認投影存在、在跑：投影還沒建、被停用或刪掉（含刪除中）、Faulted，或查不到投影狀態，都回 503 `serviceUnavailable`，不回投影停下那一刻的舊名單。讀模型裡這個權限的 stream 不存在時，還要投影已追上（progress 100）才回 `[]`。呼叫端遇到 503 要丟錯（OC 回 503 `permissionLookupUnavailable`、通知不要當成沒有收件人），不能當成空名單。寫入密集時（例如大批補範圍）投影可能短暫沒追上，沒有人持有過的權限會短暫 503，重試即可。
- IAM 把投影狀態快取 5 秒（每個 IAM process 一份，查詢失敗不快取）：投影停掉、Faulted 之後最多 5 秒內還可能回舊名單；建好、啟用之後最多 5 秒內還會回 503。
- stream 存在時不要求追上（寫入密集時 progress 會短暫不到 100，要求追上會讓正常請求 503）：投影刪掉重建、還沒追上時，已經有 stream 的權限會回部分名單。所以重建前要先停用到反查的服務、追上再起（見「部署」）。
- 一個人有兩條員工檔案時以 userId 合併；後一次建檔是重設起點（跟 getPermissions 一樣）。

`IAM_DEBUG_FULL_PERMISSIONS=1`（本機、測試環境用，正式不開）時，範圍查詢對權限清單上每個範圍化的權限都回它類型的「不限範圍」種類（`grant-scope-types.yaml` 的 `unrestrictedKind`，組織是 `company`；gRPC 帶 `x-iam-debug: 1`），**不管這個權限允許哪些種類**。消費端對每個範圍化權限都要能處理這個種類（當成全部涵蓋），不要假設拿到的種類一定在允許清單裡。

## 事件與相容性

- 授權時的範圍存在 `PrivilegeGranted` 的選填欄位 `grantScopes`。舊版 IAM（1.8.0）讀到會略過這個欄位（權限照常有效、只是看不到範圍），只用授權帶範圍時可以退版。
- 改範圍是新的事件型別 `PrivilegeScopeChanged { userId, permission, grantScopes }`，如實記下「改範圍」。舊版 IAM 讀到不認得的事件型別會 fail-closed（那個人的查權限整個失敗），所以：
  - 新版上線後先不要呼叫 change-grant-scope；等新版穩定、確定不會退回 1.8.0 再開始用。第一階段看板只需要授權帶範圍。
  - `IAM_GetPermissions` 投影要加上 `PrivilegeScopeChanged`：停用 → 換查詢 → 啟用（`PUT /projection/IAM_GetPermissions/query?type=js&emit=true`），不要刪除重建（重建期間全員 403）。這個型別上線前沒有任何歷史事件，換查詢不用 reset。
  - IAM 的 `GetPermissions` 讀取模型也要認得它（no-op），否則讀取模型重播會中止在這一筆。

## 部署（第二、三階段同一版）

1. IAM 新版上線時：
   - **新建**投影 `IAM_PermissionGrantScopeHolders`（`projections/IAM_PermissionGrantScopeHoldersProjection.js`）：**先建成停用、把執行逾時調成 5 秒再啟用**，指令見下方「反查投影的新建與重建」。新建不影響既有投影；第一次會把歷史事件全部連一次（建檔帶的初始權限、每次授予、撤銷，各連到相關權限的 stream），**追上 `$ce-IAMEmployeeAccess`、寫過第一個 checkpoint 之後才起用到反查的 OC、OpportunityPLForwarder**。投影還沒建、沒在跑時反查一律 503；在跑、還沒追上時，沒有 stream 的權限回 503，已經有 stream 的權限照讀，可能少人（重建也一樣：先停用到反查的服務、刪掉重建、追上再起）。投影以 userId 分區（`partitionBy`），每個人一份分區狀態。
   - `IAM_GetPermissions` 照第一階段原地換查詢（停用 → 換查詢 → 啟用，不重建）。
   - 都不要用 `scripts/projection.sh`（先刪再建，重建期間全員 403；反查投影用它建也不會調逾時、不會清分區 stream）。
2. console 重產權限清單後部署。在這之前不要用 console 授予分配：新版 IAM 要求分配帶範圍，舊的 console 不會帶，會回 422 `grantScopeRequired`。
3. 確定 IAM 不會退回 1.8.0 之後（補範圍會寫 `PrivilegeScopeChanged`），用 `scripts/backfill-grant-scopes.py` 補範圍、新授予刪別人的註記與負責的所（五個權限一起）：`plan`（唯讀）→ 人看過 plan.csv 與異常 → `apply` → `verify`（第 1～9 項）。寫入的範圍是 `{ type: organization, kind, values }`。每次寫入共用環境都要使用者明說。
   - 先確認 `IAM_DEBUG_FULL_PERMISSIONS=0`，以及沒有角色含分配（`GET /roles`；含範圍化權限的角色不能再指派）。
   - 一定要在新版 IAM 之後、新版 OC 之前做：OC 先上的話，分配人員的分配全部 403、指定分配人員全部 422。
   - `scripts/grant-allocate-to.py` 已停用（執行就結束碼 2）：它會把 `AllocateTo<所>` 加進角色，跟「角色不能放範圍化的權限」衝突。
4. OC、OpportunityPLForwarder、mendesky-web 改看範圍，同一版上線（版本配對）。退版保護期間新給的分配人員，要同時授予新權限（帶範圍）和對應的舊 `AllocateTo<所>`／`AllocateFor<所>`，否則一退版他就失去能力。
5. 穩定、確定不退版之後，撤 `AssignStaffMember` 與 12 個 `AllocateTo<所>`／`AllocateFor<所>`，再從權限清單移除，並刪掉 `scripts/grant-allocate-to.py`。

### 反查投影的新建與重建（`IAM_PermissionGrantScopeHolders`）

2026-12-02 本機演練（KurrentDB 2113，資料接近正式）碰到兩個問題，下面的做法都在演練時跑過（分區 stream 當時用臨時腳本清；`scripts/grant-scope-holders-partition-streams.py` 是整理後的版本，`--delete` 還沒對真的 KurrentDB 跑過）：

- **執行逾時**：KurrentDB 預設每筆事件的 handler 要在 250ms 內跑完。這支投影的授予、撤銷會對事件上的每個權限各 `linkTo` 一次，一筆帶 388 個權限的 `PrivilegeGranted` 花了 0.262 秒，投影 Faulted（`Projection script took too long to execute (took 0.262s, allowed 0.25s)`）。正式有人一次授予約 270 個權限，一樣可能碰到。逾時是這支投影自己的設定（`projectionExecutionTimeout`，毫秒），調成 5000 之後幾秒就追上；刪掉重建要重設。
- **重建留下的分區 stream**：投影以 userId 分區，每個分區有自己的 checkpoint stream `$projections-IAM_PermissionGrantScopeHolders-<userId>-checkpoint`。DELETE 帶 `deleteStateStream`、`deleteCheckpointStream`、`deleteEmittedStreams` 也不會刪它們；新建的投影寫第一個 checkpoint 時會 Faulted（`Multiple projections emitting to the same stream detected. Stream: '$projections-IAM_PermissionGrantScopeHolders-<userId>-checkpoint'`）。所以「追上」（progress 100）還不夠，要確認寫過 checkpoint 之後還在跑。

共用的變數（帳密不要寫進檔案）：

```bash
KDB=http://<KurrentDB HTTP 位址>        # 本機 http://localhost:2113
AUTH="<KurrentDB 帳號>:<密碼>"           # 本機 admin:changeit
NAME=IAM_PermissionGrantScopeHolders
```

**新建**（在 repo 根目錄跑）：

```bash
# 1. 建成停用（enabled=false）
curl -u "$AUTH" -X POST "$KDB/projections/continuous?name=$NAME&type=js&enabled=false&emit=true&trackemittedstreams=true" \
  -H 'Content-Type: application/javascript' --data-binary @projections/IAM_PermissionGrantScopeHoldersProjection.js

# 2. 看現在的設定；PUT 時原本的欄位照抄（label 不用帶），加上 projectionExecutionTimeout（下面是本機的預設值，跟 GET 回來的不同時以 GET 為準）
curl -u "$AUTH" "$KDB/projection/$NAME/config"
curl -u "$AUTH" -X PUT "$KDB/projection/$NAME/config" -H 'Content-Type: application/json' \
  -d '{"emitEnabled":true,"trackEmittedStreams":true,"checkpointHandledThreshold":4000,"checkpointUnhandledBytesThreshold":10000000,"pendingEventsThreshold":5000,"maxWriteBatchLength":500,"projectionExecutionTimeout":5000}'

# 3. 確認：要看到 "projectionExecutionTimeout": 5000，emitEnabled、trackEmittedStreams 仍是 true
curl -u "$AUTH" "$KDB/projection/$NAME/config"

# 4. 啟用
curl -u "$AUTH" -X POST "$KDB/projection/$NAME/command/enable"

# 5. 看狀態：status 是 Running、stateReason 是空的、progress 100
curl -s -u "$AUTH" "$KDB/projection/$NAME" | jq '{status, stateReason, progress, lastCheckpoint}'
```

6. 確認寫過 checkpoint：progress 100 之後，等 `lastCheckpoint` 比剛啟用時前進，或停用再啟用一次（停用時會寫 checkpoint；`POST .../command/disable` → `POST .../command/enable`），再看一次第 5 步：仍是 Running、`stateReason` 是空的才算建好。Faulted 的話看 `stateReason`：逾時就停用後回到第 2 步（設定要在停用時改）；`Multiple projections emitting` 就照下面「重建」清分區 stream。

**重建**（刪掉再建；投影 Faulted、改了查詢要從頭重算時）：

1. 先停用到反查的服務（OC、OpportunityPLForwarder）。投影刪除中、不存在時反查一律 503；重建、還沒追上時，已經重新連進 stream 的權限會回部分名單。
2. 停用、刪除（三個旗標都帶）：

   ```bash
   curl -u "$AUTH" -X POST "$KDB/projection/$NAME/command/disable" -d '{}'
   curl -u "$AUTH" -X DELETE "$KDB/projection/$NAME?deleteStateStream=true&deleteCheckpointStream=true&deleteEmittedStreams=true" -H 'Content-Length: 0'
   ```

3. 等到真的刪掉（GET 回 404）。刪除 Faulted 的投影會先停在 `Deleting/Faulted` 幾秒；還沒 404 就新建會撞名稱重複（409）。

   ```bash
   until [ "$(curl -s -o /dev/null -w '%{http_code}' -u "$AUTH" "$KDB/projection/$NAME")" = 404 ]; do sleep 1; done
   ```

4. 清分區 stream：`scripts/grant-scope-holders-partition-streams.py` 從 `$ce-IAMEmployeeAccess` 掃出每個分區（userId，加上沒有 userId 的事件進的 `_none`），列出還在的 `$projections-IAM_PermissionGrantScopeHolders-<userId>-checkpoint`（`-result`、不帶後綴的那條也一起查，本機只看過 `-checkpoint`）。預設唯讀；`--delete` 才軟刪除，而且投影還在（含刪除中）就拒絕。刪完會重查，還有剩結束碼 1。

   ```bash
   KDB_USER=<帳號> KDB_PASSWORD=<密碼> python3 scripts/grant-scope-holders-partition-streams.py --kdb "$KDB"            # 先看
   KDB_USER=<帳號> KDB_PASSWORD=<密碼> python3 scripts/grant-scope-holders-partition-streams.py --kdb "$KDB" --delete   # 再刪
   ```

5. 照上面「新建」第 1～6 步。
6. 起 OC、OpportunityPLForwarder。

## proto 重產

`GrantScope` 訊息 2026-11-27 改成 `kind = 1`、`type = 4`、`values = 5`，原本的 `firms = 2`、`departments = 3` 保留不用（`reserved`），`GrantScopeDepartment` 訊息拿掉。讀範圍的服務要更新 proto 副本重產。

`Sources/Generated` 用 protoc-gen-swift 1.37.0、protoc-gen-grpc-swift-2（grpc-swift-protobuf 2.4.0，grpc-swift-2 2.4.1）產生；用這組版本重產既有的 proto 會跟 main 逐字相同。
