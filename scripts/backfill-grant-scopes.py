#!/usr/bin/env python3
"""授權範圍：第二、三階段的補範圍與新授予（設計 docs/discussions/2026-11-25-scoped-permission-grant.md「轉換順序」）。

權限清單把歸屬、看註記（第二階段）、分配（第三階段）標成範圍化的權限之後，已經持有的人還沒有範圍；各服務改看範圍之前
要先幫他們補上，另外新授予「刪別人的註記」（第二階段）、「負責的所」（第三階段）。兩個階段同一版上線，五個權限一起補。
手寫腳本，只用 Python 3 標準函式庫。

範圍的格式（設計文件 D22）：每一項是 {"type": "organization", "kind": <種類>, "values": [<值>…]}；
不帶值的種類（ownDepartment 等）沒有 values。指定所的值是所統編，指定組的值是「所統編/組名」。

三個模式：
  plan（預設，唯讀）：讀 KurrentDB 的 $ce-IAMEmployeeAccess（AtomPub）、IAM、StaffContext 名冊，列出每個人每個權限要做什麼，
        寫 plan.json、plan.csv（不含任何 token）。
  apply：照 plan.json 寫入。每筆寫入前重讀這個人現在的權限與範圍：已經是目標就略過；改範圍回 grantScopeUnchanged、
        授予回 permissionAlreadyExists 而範圍相同都當成完成；其他錯誤立即停止。可以重跑（已完成的都會略過）。
  verify（唯讀）：檢查轉換後的狀態（見下方「驗收」）。有任何一項不過，結束碼 1。

規則（使用者 2026-11-26 定；範圍都是 organization 類型）：
  看註記 GetAnnotations           現在的持有人 → 改範圍為 [ownDepartment]
  歸屬 EditBelongedMember         也持有 AssignStaffMember（組長）→ [ownDepartment]；
                                  持有 AllocateTo<所>（分配人員，吳岱芸）→ [firms：那些所的統編]；都不是 → 異常（不寫）；
                                  持有 AllocateTo<所> 卻沒有歸屬 → 異常（要不要授予由人決定，要授予就用 --overrides）
  刪別人的註記 DeleteOthersAnnotations（新）  同時持有 AssignStaffMember 與 MarkHighlightByTextQuote 的人 → 授予 [ownDepartment]
  分配 AssignDepartment           持有 AllocateTo<所> → 改範圍為 [firms：那些所的統編]；
                                  沒有任何 AllocateTo<所> → 異常（現在分不到任何所，要給什麼範圍或撤銷由人決定）；
                                  持有 AllocateTo<所> 卻沒有分配 → 異常（要不要授予由人決定，要授予就用 --overrides）
  負責的所 AllocateFor（新）       持有 AllocateFor<所> → 授予 [firms：那些所的統編]；
                                  已持有負責的所卻沒有任何 AllocateFor<所> → 異常（要給什麼範圍或撤銷由人決定）
  管理者看板不在這裡（另外依明確名單授權）。所別一律統編：總所 01020314、台北 88183980、桃園 41171816、
  台中 47575385、彰化 82576039、嘉義 47779732。康達、捷達優沒有 AllocateTo<所>／AllocateFor<所>，規則不會給任何人
  這兩個統編（報價單位是這兩家的案件，指定分配人員一律不合格）。
  「持有」以 IAM getPermissions（以 userId 合併所有員工檔案的時間軸）為準；要改範圍的權限還要是直接授予的
  （只經角色持有 → 異常）。不在名冊、名冊上已停用的人一律列為異常、不寫（要寫就用 --overrides 指定）。

異常（plan 的 action＝anomaly，不寫入，留給人決定）：只經角色持有、不在名冊／已停用、userId 大小寫對不上
（名冊 accountId 只有不分大小寫才對得上、或 IAM 有兩個只差大小寫的 userId）、持有 AssignStaffMember 卻沒有
EditBelongedMember 或沒有 MarkHighlightByTextQuote、持有 AllocateTo<所> 卻沒有 EditBelongedMember 或沒有
AssignDepartment、持有 AssignDepartment 卻沒有任何 AllocateTo<所>、持有 AllocateFor 卻沒有任何 AllocateFor<所>、
同時是組長又是分配人員、持有新權限但不符合規則、--overrides 的範圍不合法。

--overrides（選填）JSON：{ "<userId>": { "<權限 rawValue>": [範圍, …] 或 null } }。給範圍＝這個人這個權限改用指定的目標
（也可以用來處理異常；每一項都要寫 type、kind，例如 {"type": "organization", "kind": "ownDepartment"}）；
null＝略過（action＝skip-override）。只能寫這次掃到的人、上面五個權限：寫了沒掃到的 userId（拼錯、大小寫不同、
不在 --only-userid-prefix 範圍內）或別的權限，plan、verify 都直接停（結束碼 2），不默默略過。
verify 也接受 --overrides，請帶 plan 用的同一份：plan 照它寫，verify 就照它驗（見下）。

驗收（verify）：
  1. 名冊上在職、有 IAM 帳號的人，持有的範圍化權限（權限清單上標了 grantScope 的）都要有範圍。
  2. P6 等價：今天有組長（名冊同組、持有 AssignStaffMember）的每個（所, 組），都要有分配人員（AssignDepartment 持有人）
     以外的人，歸屬範圍涵蓋這一組。
  3. 看註記的持有人，範圍解析出來剛好是自己在名冊上的組。
  4. 刪別人的註記的持有人 ＝ 同時持有 AssignStaffMember 與 MarkHighlightByTextQuote 的人。
  5. 持有 AllocateTo<所> 的人：歸屬的範圍＝那些所（吳岱芸＝台中 47575385）。
  6. 新的反查端點（permission-grant-scope-holders）跟逐人的範圍查詢一致。
  7. --overrides 指定的範圍都已寫入：每個（人, 權限）都持有、範圍＝指定的（正規化後比）；不合法的覆寫（plan 列成異常、
     沒有寫）算不過。沒帶 --overrides 時這項沒有東西可查。
  8. 分配 AssignDepartment 的範圍＝他持有的 AllocateTo<所> 的那些所（吳岱芸＝台中 47575385）。
  9. 負責的所 AllocateFor 的持有人＝持有 AllocateFor<所> 的人，範圍＝那些所（吳岱芸＝台中 47575385）。
  跟 plan 一致的規則：
  - 有覆寫的（人, 權限）預期值以覆寫為準（第 7 項比），第 1、3、4、5、8、9 項不再拿規則去比；null＝略過，不檢查。
    第 2、6 項不看覆寫（P6 等價、反查一致是整體性質，覆寫縮了範圍造成某組沒人能歸屬照樣不過）。
  - 只檢查名冊上在職的人（第 1、3、4、5、8、9 項）：不在名冊、已停用的人 plan 列異常不寫，verify 也不查。
  - 第 5 項：規則推不出目標、plan 列成異常交給人決定的（有 AllocateTo<所> 但沒有歸屬、組長又是分配人員）只列註記，
    不算不過——verify 查的是轉換前後一致，沒有歸屬的人轉換前後都不能歸屬；組長又是分配人員的仍要過第 1 項（有範圍）
    與第 2 項。要他們照某個範圍就用 --overrides 指定，第 7 項會驗。
  - 第 8、9 項同第 5 項：規則推不出目標、plan 列成異常的（有 AllocateTo<所> 但沒有分配、有分配但沒有任何
    AllocateTo<所>、有負責的所但沒有任何 AllocateFor<所>）只列註記，不算不過；後兩種持有範圍化的權限，仍要過第 1 項
    （有範圍）。要他們照某個範圍就用 --overrides 指定，第 7 項會驗。

連線與認證（不寫死主機；token、密碼只從環境變數讀，不印出、不寫進輸出檔）：
  --iam-base 或 IAM_BASE                 IAM HTTP 位址（例如本機 http://localhost:24202）
  IAM_ADMIN_API_TOKEN（或 IAM_TOKEN）      管理員 token，apply 必填
  --kdb 或 KDB_READ_URL                  KurrentDB HTTP 位址（AtomPub 唯讀掃描，plan／verify 用）
  KDB_USER、KDB_PASSWORD                  KurrentDB 帳密（選填）
  --operator 或 IAM_OPERATOR_ID           operatorId header，預設 backfill-grant-scopes
  名冊：StaffContext GET /staffs/sync-snapshot 的回應（陣列，含停用者）；也接受 {"staffs": [...]}。
        用到的欄位：accountId（＝IAM userId）、name、firm（統編或所名）、department、isActivated。

用法：
  python3 scripts/backfill-grant-scopes.py plan   --iam-base URL --kdb URL --roster roster.json [--overrides o.json]
  python3 scripts/backfill-grant-scopes.py apply  --iam-base URL --plan OUT/plan.json --confirm URL
  python3 scripts/backfill-grant-scopes.py verify --iam-base URL --kdb URL --roster roster.json [--overrides o.json]
  --only-userid-prefix 只處理 userId 以它開頭的人（演練用：測試庫裡還有別的測試資料）。
  --out-dir 輸出目錄（預設 ./backfill-grant-scopes-<mode>-<時間>）。

結束碼：0 完成；1 apply 中途停止、verify 不過；2 參數、連線或讀取錯誤。
"""
import argparse
import base64
import csv
import datetime
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

OC = "OpportunityContext."
GET_ANNOTATIONS = OC + "Annotating.GetAnnotations"
DELETE_OTHERS = OC + "Annotating.DeleteOthersAnnotations"
MARK_HIGHLIGHT = OC + "Annotating.MarkHighlightByTextQuote"
EDIT_BELONGED = OC + "Handover.EditBelongedMember"
ASSIGN_STAFF = OC + "Handover.AssignStaffMember"
# 分配（第三階段帶範圍，範圍＝可分到的所）。持有人＝分配人員，P6 等價也要排除他們。
ASSIGN_DEPARTMENT = OC + "Handover.AssignDepartment"
# 負責的所（第三階段新增，6 個 AllocateFor<所> 收成一個；範圍＝能被指定為哪些所的案件的分配人員）。
ALLOCATE_FOR = OC + "Handover.AllocateFor"
MANAGER_DASHBOARD = OC + "ManagerDashboard.ViewQuotingCases"

# (代號, 所名, 統編)
FIRMS = [
    ("Main", "總所", "01020314"),
    ("Taipei", "台北", "88183980"),
    ("Taoyuan", "桃園", "41171816"),
    ("Taichung", "台中", "47575385"),
    ("Changhua", "彰化", "82576039"),
    ("Chiayi", "嘉義", "47779732"),
]
# 已停用的 12 個舊權限（穩定後撤銷並從權限清單移除），規則從它們推範圍：
# AllocateTo<所>（可分到的所）的持有人＝分配人員，歸屬、分配的範圍取這些所；AllocateFor<所>（某所的分配人員）→ 負責的所。
ALLOCATE_TO_FIRM = {OC + "Handover.AllocateTo" + code: biz for code, _, biz in FIRMS}
ALLOCATE_FOR_FIRM = {OC + "Handover.AllocateFor" + code: biz for code, _, biz in FIRMS}
FIRM_NAME_TO_ID = {}
for _code, _name, _biz in FIRMS:
    FIRM_NAME_TO_ID[_name] = _biz
    FIRM_NAME_TO_ID[_name + "所"] = _biz
FIRM_ID_TO_NAME = {biz: name for _, name, biz in FIRMS}

# 寫入順序（也是報表順序）
TARGETS = [GET_ANNOTATIONS, EDIT_BELONGED, DELETE_OTHERS, ASSIGN_DEPARTMENT, ALLOCATE_FOR]
# 範圍類型（grant-scope-types.yaml）。這份腳本只寫組織類型。
ORGANIZATION = "organization"
# 規則會用到的範圍種類：權限清單一定要是組織類型而且允許這些種類，否則這份腳本跟 IAM 的權限清單對不上，直接停
# （例如拿第二階段的權限清單跑：分配不是範圍化的權限、負責的所不存在）。
REQUIRED_KINDS = {
    GET_ANNOTATIONS: {"ownDepartment"},
    EDIT_BELONGED: {"ownDepartment", "firms"},
    DELETE_OTHERS: {"ownDepartment"},
    ASSIGN_DEPARTMENT: {"firms"},
    ALLOCATE_FOR: {"firms"},
}
EMPLOYEE_STREAM_PREFIX = "IAMEmployeeAccess-"
ACTIONS = ["changeScope", "grant", "skip-already", "skip-override", "anomaly"]
ACTIONABLE = ("changeScope", "grant")
CSV_FIELDS = ["userId", "name", "rosterFirm", "rosterDepartment", "rosterActive", "streams", "employeeAccessId",
              "permission", "action", "currentScopes", "targetScopes", "reason"]


class Fatal(Exception):
    pass


# ───────────────────────── 範圍（跟 IAM GrantScopeRules 的正規化一致） ─────────────────────────

def own_department():
    return {"type": ORGANIZATION, "kind": "ownDepartment"}


def firms_scope(firms):
    return {"type": ORGANIZATION, "kind": "firms", "values": sorted(set(firms))}


def _scope_key(scope):
    return "%s|%s|%s" % (scope["type"], scope["kind"], ",".join(scope.get("values") or []))


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def normalize_scopes(scopes):
    """每一項 {type, kind, values}：只留完整的項目（有 type、kind；跟 IAM 範圍查詢一樣略過不完整的，例如改格式前的
    {kind, firms}）；values 去空白（含全形）、去掉空白值、去重、排序，沒有值就不帶 values；整份去重、排序
    （跟 IAM 寫入時的正規化一致），用來比對「範圍一不一樣」。不認得的類型、種類照樣保留（IAM 也照樣回）。"""
    result = {}
    for scope in scopes or []:
        if not isinstance(scope, dict):
            continue
        scope_type, kind = _text(scope.get("type")), _text(scope.get("kind"))
        if not scope_type or not kind:
            continue
        raw_values = scope.get("values")
        values = sorted({_text(v) for v in raw_values if _text(v)}) if isinstance(raw_values, list) else []
        normalized = {"type": scope_type, "kind": kind}
        if values:
            normalized["values"] = values
        result[_scope_key(normalized)] = normalized
    return [result[k] for k in sorted(result)]


def scopes_text(scopes):
    return json.dumps(scopes, ensure_ascii=False, sort_keys=True) if scopes is not None else ""


def resolve_groups(scopes, staff, all_groups):
    """組織類型的範圍解析成（所統編, 組名）集合。ownFirm／ownDepartment 用名冊上這個人的所、組（D11）。
    別的類型、不認得的種類略過那一項（D9）。指定組的值是「所統編/組名」，從第一個 / 切開。"""
    groups = set()
    for scope in normalize_scopes(scopes):
        if scope["type"] != ORGANIZATION:
            continue
        kind, values = scope["kind"], scope.get("values") or []
        if kind == "company":
            groups |= set(all_groups)
        elif kind == "firms":
            groups |= {g for g in all_groups if g[0] in values}
        elif kind == "departments":
            groups |= {tuple(v.split("/", 1)) for v in values if "/" in v}
        elif kind == "ownFirm" and staff:
            groups |= {g for g in all_groups if g[0] == staff["firm"]}
        elif kind == "ownDepartment" and staff:
            groups.add((staff["firm"], staff["department"]))
    return groups


# ───────────────────────── 權限清單（IAM 的快照 yaml） ─────────────────────────

def _flow_list(text):
    return [v.strip().strip("\"'") for v in text.split(",") if v.strip()]


def parse_catalog_text(text):
    """從 *.permissions.yaml 取出「範圍化的權限 → {type, kinds}」（權限清單的 `grantScope: { type, kinds }`，D22）。
    只認這個 repo 的固定寫法（逐行、grantScope 寫在同一行的 flow mapping），不是通用 YAML 解析；
    看到認不出的 grantScope 寫法、或改格式前的 grantScopeKinds，直接停（不要默默少算範圍化的權限）。"""
    context, slot, operation = None, None, None
    kinds = {}
    for raw in text.splitlines():
        line = raw.rstrip()
        if line.lstrip().startswith("#"):
            continue
        m = re.match(r"^context:\s*(\S+)", line)
        if m:
            context = m.group(1).strip("\"'")
            continue
        m = re.match(r"^\s*-\s*slot:\s*(\S+)", line)
        if m:
            slot, operation = m.group(1).strip("\"'"), None
            continue
        m = re.match(r"^\s+operationId:\s*(\S+)", line)
        if m:
            operation = m.group(1).strip("\"'")
            continue
        if re.match(r"^\s+grantScopeKinds:", line):
            raise Fatal("權限清單還是舊格式 grantScopeKinds（%s.%s），要改成 grantScope: { type, kinds }" % (slot, operation))
        if not re.match(r"^\s+grantScope:", line):
            continue
        m = re.match(r"^\s+grantScope:\s*\{\s*type:\s*([^,\s}]+)\s*,\s*kinds:\s*\[([^\]]*)\]\s*\}\s*(#.*)?$", line)
        if not m or not (context and slot and operation):
            raise Fatal("認不出這一行 grantScope 的寫法（只認 grantScope: { type: X, kinds: [...] }）：%s" % line.strip())
        raw_value = "%s.%s.%s" % (context, slot, operation[0].upper() + operation[1:])
        kinds[raw_value] = {"type": m.group(1).strip("\"'"), "kinds": set(_flow_list(m.group(2)))}
    return kinds


def load_catalog(directory):
    kinds = {}
    try:
        names = sorted(n for n in os.listdir(directory) if n.endswith(".permissions.yaml"))
    except OSError as e:
        raise Fatal("讀不到權限清單目錄 %s：%s" % (directory, e))
    for name in names:
        with open(os.path.join(directory, name), encoding="utf-8") as f:
            kinds.update(parse_catalog_text(f.read()))
    for permission, needed in REQUIRED_KINDS.items():
        spec = kinds.get(permission)
        if spec is None:
            raise Fatal("權限清單上 %s 不是範圍化的權限（這份腳本要搭配標了 grantScope 的權限清單）" % permission)
        if spec["type"] != ORGANIZATION:
            raise Fatal("權限清單上 %s 的範圍類型是 %s，不是 %s" % (permission, spec["type"], ORGANIZATION))
        if not needed <= spec["kinds"]:
            raise Fatal("權限清單上 %s 不允許 %s" % (permission, ",".join(sorted(needed - spec["kinds"]))))
    return kinds


# ───────────────────────── KurrentDB AtomPub 掃描 ─────────────────────────

def with_embed(url):
    """AtomPub 的 previous 連結不會保留 embed 參數，每一頁都要重新加上 embed=tryharder（才拿得到 link 指向的事件內容）。"""
    parts = urllib.parse.urlsplit(url)
    query = [(k, v) for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True) if k != "embed"]
    query.append(("embed", "tryharder"))
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(query)))


def scan_stream(fetch_json, base, stream, page_size=500, max_pages=1000000):
    """依序讀完整條 stream（forward），回傳 AtomPub entries。fetch_json(url) 回 dict，stream 不存在回 None。"""
    url = with_embed("%s/streams/%s/0/forward/%d" % (base.rstrip("/"), urllib.parse.quote(stream, safe=""), page_size))
    entries, seen = [], set()
    for _ in range(max_pages):
        if url in seen:
            raise Fatal("AtomPub 分頁繞回同一頁：%s" % url)
        seen.add(url)
        page = fetch_json(url)
        if page is None:
            return entries
        batch = page.get("entries") or []
        entries.extend(batch)
        previous = next((link.get("uri") for link in page.get("links") or [] if link.get("relation") == "previous"), None)
        if not batch or page.get("headOfStream") or not previous:
            return entries
        url = with_embed(previous)
    raise Fatal("AtomPub 分頁超過上限")


def parse_entries(entries):
    """AtomPub entries → 依 $ce 位置排序的事件。解不開的 link（原始事件不存在、不是 JSON）回在 unresolved。"""
    events, unresolved = [], []
    for entry in entries:
        position = entry.get("positionEventNumber")
        stream = entry.get("streamId") or ""
        event_type = entry.get("eventType")
        data = entry.get("data")
        if event_type == "$>" or data is None or not stream.startswith(EMPLOYEE_STREAM_PREFIX) or position is None:
            unresolved.append({"position": position, "stream": stream, "eventType": event_type})
            continue
        try:
            body = json.loads(data) if isinstance(data, str) else data
        except ValueError:
            unresolved.append({"position": position, "stream": stream, "eventType": event_type})
            continue
        events.append({"position": int(position), "type": event_type, "stream": stream, "body": body or {}})
    events.sort(key=lambda e: e["position"])
    return events, unresolved


def _permission_list(value):
    return [p for p in value or [] if isinstance(p, str) and p]


def replay_users(events):
    """每個 userId 合併所有員工 stream 重播（跟 IAM PermissionTimeline 的直接授予規則一樣；角色只記持有哪些）：
    建檔重設（初始權限、範圍清空）、授予加入、撤銷拿掉、改範圍只在仍直接持有時換。
    權限是否有效、現在的範圍以 IAM API 為準；這裡用來判斷「直接授予」、有哪些員工 stream、寫到哪一條。"""
    users = {}
    for event in events:
        body = event["body"]
        user_id = body.get("userId")
        if not isinstance(user_id, str) or not user_id:
            continue
        user = users.setdefault(user_id, {"userId": user_id, "streams": [], "direct": set(), "scopes": {},
                                          "roles": set(), "latestProfile": None, "profiles": 0})
        employee_access_id = event["stream"][len(EMPLOYEE_STREAM_PREFIX):]
        if employee_access_id not in user["streams"]:
            user["streams"].append(employee_access_id)
        kind = event["type"]
        if kind == "UserAccessProfileCreated":
            user["direct"] = set(_permission_list(body.get("permissions")))
            user["scopes"] = {}
            user["roles"] = set(_permission_list(body.get("roles")))
            user["latestProfile"] = employee_access_id
            user["profiles"] += 1
        elif kind == "PrivilegeGranted":
            granted = _permission_list(body.get("permissions"))
            scopes = body.get("grantScopes") or {}
            user["direct"] |= set(granted)
            for permission in granted:
                if permission in scopes:
                    user["scopes"][permission] = scopes[permission]
                else:
                    user["scopes"].pop(permission, None)
        elif kind == "PrivilegeRevoked":
            for permission in _permission_list(body.get("permissions")):
                user["direct"].discard(permission)
                user["scopes"].pop(permission, None)
        elif kind == "PrivilegeScopeChanged":
            permission = body.get("permission")
            if permission in user["direct"]:
                user["scopes"][permission] = body.get("grantScopes") or []
        elif kind == "RolesAssigned":
            user["roles"] |= set(_permission_list(body.get("roles")))
        elif kind == "RolesRevoked":
            user["roles"] -= set(_permission_list(body.get("roles")))
    for user in users.values():
        # 寫入目標：最後一次建檔的那條（沒有建檔事件就取第一條）。改範圍、撤銷用哪條都可以（IAM 以 userId 合併判斷），
        # 授予的「已存在」只看那一條，所以固定寫在目前的檔案上。
        user["writeTo"] = user["latestProfile"] or (user["streams"][0] if user["streams"] else None)
    return users


# ───────────────────────── 名冊 ─────────────────────────

def normalize_firm(value):
    value = str(value or "").strip()
    if re.fullmatch(r"\d{8}", value):
        return value
    return FIRM_NAME_TO_ID.get(value, value)


def load_roster_data(data):
    items = data.get("staffs") if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise Fatal("名冊格式不對：要是陣列（sync-snapshot）或 {\"staffs\": [...]}")
    staffs = []
    for item in items:
        if not isinstance(item, dict):
            continue
        account = item.get("accountId")
        staffs.append({
            "accountId": account if isinstance(account, str) and account else None,
            "name": str(item.get("name") or ""),
            "firm": normalize_firm(item.get("firm")),
            "department": str(item.get("department") or "").strip(),
            "active": item.get("isActivated") is True,
            "title": str(item.get("title") or ""),
        })
    return staffs


def load_roster(path):
    try:
        with open(path, encoding="utf-8") as f:
            return load_roster_data(json.load(f))
    except (OSError, ValueError) as e:
        raise Fatal("讀不到名冊 %s：%s" % (path, e))


class Roster:
    def __init__(self, staffs):
        self.staffs = staffs
        self.exact, self.lower = {}, {}
        for staff in staffs:
            if staff["accountId"]:
                self.exact.setdefault(staff["accountId"], []).append(staff)
                self.lower.setdefault(staff["accountId"].lower(), []).append(staff)
        self.groups = {(s["firm"], s["department"]) for s in staffs if s["active"] and s["department"]}

    @staticmethod
    def _pick(candidates):
        active = [s for s in candidates if s["active"]]
        return (active or candidates)[0], len(active) > 1

    def lookup(self, user_id):
        """回 (staff, 注意事項清單, 帳號是否完全相同)。帳號只有不分大小寫才對得上也回那個人，但列成注意事項。"""
        notes = []
        if user_id in self.exact:
            staff, duplicated = self._pick(self.exact[user_id])
            exact = True
        elif user_id.lower() in self.lower:
            staff, duplicated = self._pick(self.lower[user_id.lower()])
            notes.append("userId 大小寫跟名冊 accountId 對不上（名冊：%s）" % staff["accountId"])
            exact = False
        else:
            return None, notes, False
        if duplicated:
            notes.append("名冊上有多筆在職紀錄綁同一個帳號")
        return staff, notes, exact


# ───────────────────────── IAM HTTP ─────────────────────────

class Http:
    def __init__(self, timeout, headers=None):
        self.timeout = timeout
        self.headers = headers or {}

    def request(self, method, url, body=None, headers=None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(url, data=data, method=method)
        for key, value in list(self.headers.items()) + list((headers or {}).items()):
            req.add_header(key, value)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                status, raw = resp.status, resp.read()
        except urllib.error.HTTPError as e:
            status, raw = e.code, e.read()
        except (urllib.error.URLError, OSError) as e:
            # 只印主機與路徑，不印 header（token、帳密）
            raise Fatal("連不上 %s（%s）" % (urllib.parse.urlsplit(url)._replace(query="").geturl(), getattr(e, "reason", e)))
        try:
            return status, json.loads(raw.decode("utf-8")) if raw else None
        except ValueError:
            return status, None


class Iam:
    def __init__(self, base, token, operator, timeout):
        headers = {"operatorId": operator}
        if token:
            headers["Authorization"] = "Bearer " + token
        self.base = base.rstrip("/")
        self.http = Http(timeout, headers)

    def _url(self, path):
        return self.base + path

    @staticmethod
    def _q(value):
        return urllib.parse.quote(value, safe="")

    def permissions(self, user_id):
        status, js = self.http.request("GET", self._url("/employee-access/permissions/%s" % self._q(user_id)))
        if status == 404:
            return None
        if status != 200 or not isinstance(js, list):
            raise Fatal("GET permissions/%s 回 HTTP %s" % (user_id, status))
        return set(js)

    def grant_scopes(self, user_id):
        status, js = self.http.request("GET", self._url("/employee-access/permissions/%s/grant-scopes" % self._q(user_id)))
        if status == 404:
            if isinstance(js, dict) and js.get("error") == "aggregateNotFound":
                return None
            raise Fatal("IAM 沒有 grant-scopes 端點（HTTP 404）：要先上新版 IAM")
        if status != 200 or not isinstance(js, list):
            raise Fatal("GET permissions/%s/grant-scopes 回 HTTP %s" % (user_id, status))
        return {item.get("permission"): item.get("grantScopes") or [] for item in js if isinstance(item, dict)}

    def holders(self, permission):
        query = urllib.parse.urlencode({"permission": permission})
        status, js = self.http.request("GET", self._url("/employee-access/permission-grant-scope-holders?" + query))
        if status != 200 or not isinstance(js, list):
            raise Fatal("GET permission-grant-scope-holders（%s）回 HTTP %s（要先上新版 IAM、建好投影）" % (permission, status))
        return {item.get("userId"): normalize_scopes(item.get("grantScopes")) for item in js if isinstance(item, dict)}

    def change_scope(self, employee_access_id, user_id, permission, scopes):
        return self.http.request("POST", self._url("/employee-access/%s/change-grant-scope" % self._q(employee_access_id)),
                                 {"userId": user_id, "permission": permission, "grantScopes": scopes})

    def grant(self, employee_access_id, user_id, permission, scopes):
        return self.http.request("POST", self._url("/employee-access/%s/grant-privilege" % self._q(employee_access_id)),
                                 {"userId": user_id, "permissions": [permission], "grantScopes": {permission: scopes}})


def kdb_fetcher(base, user, password, timeout):
    headers = {"Accept": "application/vnd.eventstore.atom+json"}
    if user:
        headers["Authorization"] = "Basic " + base64.b64encode(("%s:%s" % (user, password or "")).encode()).decode()
    http = Http(timeout, headers)

    def fetch(url):
        status, js = http.request("GET", url)
        if status == 404:
            return None
        if status != 200 or not isinstance(js, dict):
            raise Fatal("KurrentDB AtomPub 回 HTTP %s（%s）" % (status, urllib.parse.urlsplit(url).path))
        return js
    return fetch


# ───────────────────────── 現況收集 ─────────────────────────

def collect(args, catalog):
    fetch = kdb_fetcher(args.kdb, os.environ.get("KDB_USER"), os.environ.get("KDB_PASSWORD"), args.timeout)
    entries = scan_stream(fetch, args.kdb, "$ce-IAMEmployeeAccess")
    events, unresolved = parse_entries(entries)
    if unresolved:
        raise Fatal("$ce-IAMEmployeeAccess 有 %d 筆讀不出原始事件（例如 %s）；IAM 查這些人也會失敗，先查清楚再跑"
                    % (len(unresolved), unresolved[0]))
    users = replay_users(events)
    if args.only_userid_prefix:
        users = {u: v for u, v in users.items() if u.startswith(args.only_userid_prefix)}
    iam = Iam(args.iam_base, None, args.operator, args.timeout)   # 讀取不帶 token

    def facts(user_id):
        permissions = iam.permissions(user_id)
        scopes = iam.grant_scopes(user_id) if permissions is not None else None
        return user_id, permissions, scopes

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        for user_id, permissions, scopes in pool.map(facts, sorted(users)):
            users[user_id]["effective"] = permissions
            users[user_id]["apiScopes"] = scopes or {}
    return users, len(events)


def holders_of(users, permission):
    return {u for u, v in users.items() if v.get("effective") and permission in v["effective"]}


# ───────────────────────── plan ─────────────────────────

def _row(user, staff, permission, action, current, target, reason):
    return {
        "userId": user["userId"],
        "name": staff["name"] if staff else "",
        "rosterFirm": staff["firm"] if staff else "",
        "rosterDepartment": staff["department"] if staff else "",
        "rosterActive": bool(staff and staff["active"]),
        "streams": len(user.get("streams") or []),
        "employeeAccessId": user.get("writeTo") or "",
        "permission": permission,
        "action": action,
        "currentScopes": current,
        "targetScopes": target,
        "reason": reason,
    }


def rule_target(permission, effective):
    """規則（不看名冊）：回 (目標範圍或 None, 原因)。None＝不適用；('anomaly', 原因)＝持有但規則對不上。"""
    leader = ASSIGN_STAFF in effective
    to_firms = sorted({ALLOCATE_TO_FIRM[p] for p in effective if p in ALLOCATE_TO_FIRM})
    for_firms = sorted({ALLOCATE_FOR_FIRM[p] for p in effective if p in ALLOCATE_FOR_FIRM})
    if permission == GET_ANNOTATIONS:
        return ([own_department()], "看註記持有人 → 本人的組") if GET_ANNOTATIONS in effective else (None, "")
    if permission == EDIT_BELONGED:
        if EDIT_BELONGED not in effective:
            if to_firms:
                return "anomaly", ("持有 AllocateTo<所>（分配人員）但沒有歸屬 EditBelongedMember：要不要授予由人決定"
                                   "（要授予就用 --overrides 指定，照規則是 firms %s）" % to_firms)
            return None, ""
        if leader and to_firms:
            return "anomaly", "同時持有 AssignStaffMember 與 AllocateTo<所>（組長又是分配人員），要人決定"
        if leader:
            return [own_department()], "組長（AssignStaffMember）→ 本人的組"
        if to_firms:
            return [firms_scope(to_firms)], "分配人員（AllocateTo<所>）→ 那些所"
        return "anomaly", "持有歸屬，但既不是組長（AssignStaffMember）也不是分配人員（AllocateTo<所>）"
    if permission == DELETE_OTHERS:
        if leader and MARK_HIGHLIGHT in effective:
            return [own_department()], "組長∧劃記 → 本人的組"
        if DELETE_OTHERS in effective:
            return "anomaly", "持有刪別人的註記，但不是同時持有 AssignStaffMember 與 MarkHighlightByTextQuote"
        return None, ""
    if permission == ASSIGN_DEPARTMENT:
        if ASSIGN_DEPARTMENT not in effective:
            if to_firms:
                return "anomaly", ("持有 AllocateTo<所> 但沒有分配 AssignDepartment：要不要授予由人決定"
                                   "（要授予就用 --overrides 指定，照規則是 firms %s）" % to_firms)
            return None, ""
        if to_firms:
            return [firms_scope(to_firms)], "分配（AllocateTo<所>）→ 可分到的所"
        return "anomaly", "持有分配，但沒有任何 AllocateTo<所>（現在分不到任何所）：要給什麼範圍或撤銷由人決定"
    if permission == ALLOCATE_FOR:
        if for_firms:
            return [firms_scope(for_firms)], "AllocateFor<所>（某所的分配人員）→ 負責的所"
        if ALLOCATE_FOR in effective:
            return "anomaly", "持有負責的所，但沒有任何 AllocateFor<所>：要給什麼範圍或撤銷由人決定"
        return None, ""
    raise ValueError(permission)


def check_override(permission, value, catalog):
    """覆寫的範圍（不是 null）→ (正規化的範圍, 不合法的原因或 None)。plan、verify 共用同一份判斷。"""
    target = normalize_scopes(value if isinstance(value, list) else [])
    spec = catalog.get(permission) or {"type": None, "kinds": set()}
    bad = {"%s.%s" % (s["type"], s["kind"]) for s in target if s["type"] != spec["type"] or s["kind"] not in spec["kinds"]}
    if not target or bad:
        return target, "--overrides 的範圍不合法（空的、缺 type／kind，或類型、種類不允許：%s）" % ",".join(sorted(bad))
    return target, None


def plan_user(user, staff, roster_notes, overrides, catalog, exact=True):
    """一個人的計畫列（含異常）。user 要有 effective（IAM 有效權限）、apiScopes（IAM 範圍）、direct（掃描的直接授予）。
    exact＝名冊 accountId 跟 userId 完全相同；只有不分大小寫才對得上時，照規則的寫入一律列為異常（消費端用 userId
    查名冊解析「本人的組／所」，大小寫不同會查不到）。"""
    rows = []
    effective = user.get("effective")
    if effective is None:
        return [_row(user, staff, "-", "anomaly", None, None, "IAM 查不到這個人（getPermissions 404）")]
    active = bool(staff and staff["active"])
    for note in roster_notes:
        rows.append(_row(user, staff, "-", "anomaly", None, None, note))
    if ASSIGN_STAFF in effective:
        if EDIT_BELONGED not in effective:
            rows.append(_row(user, staff, ASSIGN_STAFF, "anomaly", None, None, "持有 AssignStaffMember 但沒有 EditBelongedMember"))
        if MARK_HIGHLIGHT not in effective:
            rows.append(_row(user, staff, ASSIGN_STAFF, "anomaly", None, None, "持有 AssignStaffMember 但沒有 MarkHighlightByTextQuote"))
    user_overrides = overrides.get(user["userId"], {})
    for permission in TARGETS:
        held = permission in effective
        direct = permission in user.get("direct", set())
        current = normalize_scopes(user.get("apiScopes", {}).get(permission)) if held else None
        target, reason = rule_target(permission, effective)
        if permission in user_overrides:
            override = user_overrides[permission]
            if override is None:
                rows.append(_row(user, staff, permission, "skip-override", current, None, "--overrides 指定略過"))
                continue
            target, invalid = check_override(permission, override, catalog)
            if invalid:
                rows.append(_row(user, staff, permission, "anomaly", current, target, invalid))
                continue
            reason = "--overrides 指定"
        elif target is None:
            continue
        elif target == "anomaly":
            rows.append(_row(user, staff, permission, "anomaly", current, None, reason))
            continue
        else:
            if not staff:
                rows.append(_row(user, staff, permission, "anomaly", current, target, "不在名冊（%s）" % reason))
                continue
            if not exact:
                rows.append(_row(user, staff, permission, "anomaly", current, target, "userId 大小寫跟名冊對不上（%s）" % reason))
                continue
            if not active:
                rows.append(_row(user, staff, permission, "anomaly", current, target, "名冊上已停用（%s）" % reason))
                continue
        target = normalize_scopes(target)
        if held and not direct:
            rows.append(_row(user, staff, permission, "anomaly", current, target, "只經角色持有，不能改範圍（%s）" % reason))
        elif held and current == target:
            rows.append(_row(user, staff, permission, "skip-already", current, target, reason))
        elif held:
            rows.append(_row(user, staff, permission, "changeScope", current, target, reason))
        else:
            rows.append(_row(user, staff, permission, "grant", None, target, reason))
    return rows


def case_collisions(user_ids):
    groups = {}
    for user_id in user_ids:
        groups.setdefault(user_id.lower(), []).append(user_id)
    return {u: sorted(v) for k, v in groups.items() if len(v) > 1 for u in v}


def validate_override_keys(overrides, users):
    """--overrides 只能寫這次掃到的人、補範圍的五個權限（TARGETS）。寫錯就停：默默略過的話，寫的人會以為那個人已經照覆寫處理了。"""
    problems = []
    for user_id in sorted(overrides):
        if user_id not in users:
            problems.append("%s：這次沒掃到這個人（userId 拼錯、大小寫不同，或不在 --only-userid-prefix 範圍內）" % user_id)
            continue
        for permission in sorted(overrides[user_id]):
            if permission not in TARGETS:
                problems.append("%s %s：不是這次補範圍的權限（只接受 %s）" % (user_id, permission, "、".join(TARGETS)))
    if problems:
        raise Fatal("--overrides 有寫錯的項目，停止：\n  " + "\n  ".join(problems))


def build_plan(users, roster, overrides, catalog):
    validate_override_keys(overrides, users)
    rows = []
    collisions = case_collisions(users)
    for user_id in sorted(users):
        user = users[user_id]
        staff, notes, exact = roster.lookup(user_id)
        if user_id in collisions:
            notes = notes + ["IAM 有只差大小寫的 userId：%s" % ", ".join(collisions[user_id])]
        rows.extend(plan_user(user, staff, notes, overrides, catalog, exact))
    order = {p: i for i, p in enumerate(TARGETS)}
    rows.sort(key=lambda r: (order.get(r["permission"], -1), r["userId"], r["reason"]))
    return rows


def summarize(rows):
    counts = {a: 0 for a in ACTIONS}
    by_permission = {}
    for row in rows:
        counts[row["action"]] = counts.get(row["action"], 0) + 1
        by_permission.setdefault(row["permission"], {}).setdefault(row["action"], 0)
        by_permission[row["permission"]][row["action"]] += 1
    return counts, by_permission


# ───────────────────────── 輸出 ─────────────────────────

def out_dir(args):
    path = args.out_dir or "backfill-grant-scopes-%s-%s" % (args.mode, datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
    os.makedirs(path, exist_ok=True)
    return path


def write_rows(path, rows, fields):
    with open(path, "w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: (scopes_text(v) if k in ("currentScopes", "targetScopes") else v) for k, v in row.items()})


def write_json(path, payload):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")


def common_meta(args):
    return {
        "generatedAt": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "mode": args.mode,
        "iamBase": args.iam_base.rstrip("/"),
        "kdb": args.kdb.rstrip("/") if args.kdb else None,
        "roster": args.roster,
        "overrides": args.overrides,
        "onlyUserIdPrefix": args.only_userid_prefix,
    }


def load_overrides(path):
    if not path:
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        raise Fatal("讀不到 --overrides：%s" % e)
    if not isinstance(data, dict) or not all(isinstance(v, dict) for v in data.values()):
        raise Fatal("--overrides 格式：{ \"<userId>\": { \"<權限>\": [範圍…] 或 null } }")
    return data


def run_plan(args):
    catalog = load_catalog(args.catalog_dir)
    roster = Roster(load_roster(args.roster))
    overrides = load_overrides(args.overrides)
    users, event_count = collect(args, catalog)
    rows = build_plan(users, roster, overrides, catalog)
    counts, by_permission = summarize(rows)
    directory = out_dir(args)
    payload = dict(common_meta(args), scannedEvents=event_count, users=len(users), counts=counts,
                   countsByPermission=by_permission, rows=rows, anomalies=[r for r in rows if r["action"] == "anomaly"])
    write_json(os.path.join(directory, "plan.json"), payload)
    write_rows(os.path.join(directory, "plan.csv"), rows, CSV_FIELDS)
    print("掃描事件 %d 筆、人 %d 位；輸出：%s" % (event_count, len(users), directory))
    print_counts(counts, by_permission)
    return 0


def print_counts(counts, by_permission):
    print("合計：" + "、".join("%s %d" % (a, counts.get(a, 0)) for a in ACTIONS))
    for permission in TARGETS + sorted(set(by_permission) - set(TARGETS)):
        if permission in by_permission:
            print("  %s：%s" % (permission, "、".join("%s %d" % (a, n) for a, n in sorted(by_permission[permission].items()))))


# ───────────────────────── apply ─────────────────────────

def apply_rows(iam, rows, log=print):
    """逐筆寫入。回 (結果列, 是否中途停止)。每筆寫入前重讀；已經是目標就略過；其他錯誤停止。"""
    results = []
    for row in rows:
        if row["action"] not in ACTIONABLE:
            continue
        user_id, permission, target = row["userId"], row["permission"], normalize_scopes(row["targetScopes"])
        effective = iam.permissions(user_id)
        scopes = iam.grant_scopes(user_id) if effective is not None else None
        held = effective is not None and permission in effective
        current = normalize_scopes((scopes or {}).get(permission)) if held else None
        result = dict(row, before=current)

        def done(status, message):
            result["result"] = status
            result["message"] = message
            results.append(result)
            log("[%s] %s %s：%s" % (status, user_id, permission, message))

        if held and current == target:
            done("skipped-already", "已經是目標範圍")
            continue
        if row["action"] == "changeScope":
            if not held:
                done("stopped", "計畫時持有、現在不持有；重新 plan")
                return results, True
            status, js = iam.change_scope(row["employeeAccessId"], user_id, permission, target)
            error = js.get("error") if isinstance(js, dict) else None
            if status == 200:
                done("changed", "改範圍完成")
            elif status == 422 and error == "grantScopeUnchanged":
                done("skipped-already", "IAM 回 grantScopeUnchanged")
            else:
                done("stopped", "改範圍失敗：HTTP %s %s" % (status, error))
                return results, True
        else:
            if held:
                done("stopped", "計畫時沒有、現在已持有但範圍不同；重新 plan")
                return results, True
            status, js = iam.grant(row["employeeAccessId"], user_id, permission, target)
            error = js.get("error") if isinstance(js, dict) else None
            if status == 200:
                done("granted", "授予完成")
            elif status == 422 and error == "permissionAlreadyExists":
                again = iam.grant_scopes(user_id) or {}
                if normalize_scopes(again.get(permission)) == target:
                    done("skipped-already", "IAM 回 permissionAlreadyExists，範圍相同")
                else:
                    done("stopped", "IAM 回 permissionAlreadyExists，範圍不同；重新 plan")
                    return results, True
            else:
                done("stopped", "授予失敗：HTTP %s %s" % (status, error))
                return results, True
    return results, False


def run_apply(args):
    token = os.environ.get("IAM_ADMIN_API_TOKEN") or os.environ.get("IAM_TOKEN")
    if not token:
        raise Fatal("apply 需要環境變數 IAM_ADMIN_API_TOKEN（或 IAM_TOKEN）")
    if not args.plan:
        raise Fatal("apply 需要 --plan（先跑 plan、看過再寫入）")
    base = args.iam_base.rstrip("/")
    if (args.confirm or "").rstrip("/") != base:
        raise Fatal("apply 要用 --confirm 再寫一次目標 IAM 位址（%s），避免寫錯環境" % base)
    try:
        with open(args.plan, encoding="utf-8") as f:
            plan = json.load(f)
    except (OSError, ValueError) as e:
        raise Fatal("讀不到 --plan：%s" % e)
    if plan.get("iamBase") != base:
        raise Fatal("plan 是對 %s 做的，不是 %s" % (plan.get("iamBase"), base))
    order = {p: i for i, p in enumerate(TARGETS)}
    rows = sorted((r for r in plan.get("rows", []) if r.get("action") in ACTIONABLE),
                  key=lambda r: (order.get(r["permission"], 99), r["userId"]))
    print("APPLY（會寫入）目標：%s，計畫中要寫的 %d 筆" % (base, len(rows)))
    iam = Iam(base, token, args.operator, args.timeout)
    results, stopped = apply_rows(iam, rows)
    directory = out_dir(args)
    tally = {}
    for r in results:
        tally[r["result"]] = tally.get(r["result"], 0) + 1
    write_json(os.path.join(directory, "apply.json"), dict(common_meta(args), plan=args.plan, stopped=stopped,
                                                         results=results, tally=tally))
    write_rows(os.path.join(directory, "apply.csv"), results, CSV_FIELDS + ["result", "message"])
    print("結果：%s；輸出：%s" % ("、".join("%s %d" % kv for kv in sorted(tally.items())) or "沒有要寫的", directory))
    if stopped:
        print("中途停止：照訊息處理後重新 plan，再 apply（已完成的會略過）", file=sys.stderr)
        return 1
    return 0


# ───────────────────────── verify ─────────────────────────

def override_expectations(overrides, catalog, users):
    """--overrides → (預期, 不合法, 註記)。跟 plan 一樣：寫了沒掃到的人或補範圍以外的權限就停（validate_override_keys）。
    預期：{(userId, 權限): 正規化的範圍，或 None（null＝略過，不檢查）}；不合法：{(userId, 權限): 原因}（plan 列成異常、沒有寫）。"""
    validate_override_keys(overrides, users)
    expected, invalid, notes = {}, {}, []
    for user_id in sorted(overrides):
        for permission in sorted(overrides[user_id]):
            value = overrides[user_id][permission]
            if value is None:
                expected[(user_id, permission)] = None
            else:
                target, reason = check_override(permission, value, catalog)
                if reason:
                    invalid[(user_id, permission)] = reason
                else:
                    expected[(user_id, permission)] = target
    return expected, invalid, notes


def verify_state(users, roster, catalog, endpoint_holders, overrides=None):
    """回 checks 清單：{name, ok, failures, notes}。users 要有 effective、apiScopes。endpoint_holders：權限 → {userId: 範圍}。
    overrides：plan 用的同一份 --overrides。有覆寫的（人, 權限）以覆寫為準（第 7 項比對），第 1、3、4、5、8、9 項不拿規則去比；
    null＝略過。第 1、3、4、5、8、9 項只查名冊上在職的人（plan 對不在職的人列異常、不寫）。規則見檔案開頭「驗收」。"""
    expected_overrides, invalid_overrides, override_notes = override_expectations(overrides or {}, catalog, users)

    def staff_of(user_id):
        return roster.lookup(user_id)[0]

    def in_service(user_id):
        staff = staff_of(user_id)
        return bool(staff and staff["active"])

    def overridden(user_id, permission):
        return (user_id, permission) in expected_overrides or (user_id, permission) in invalid_overrides

    def scopes(user_id, permission):
        return normalize_scopes(users[user_id].get("apiScopes", {}).get(permission))

    def has(user_id, permission):
        effective = users[user_id].get("effective")
        return bool(effective) and permission in effective

    checks = []
    scoped_permissions = set(catalog)

    failures = []
    for user_id in sorted(users):
        staff = staff_of(user_id)
        if not in_service(user_id) or users[user_id].get("effective") is None:
            continue
        for permission in sorted(users[user_id]["effective"] & scoped_permissions):
            if not overridden(user_id, permission) and not scopes(user_id, permission):
                failures.append("%s（%s）持有 %s 但沒有範圍" % (user_id, staff["name"], permission))
    checks.append({"name": "1. 在職的人持有的範圍化權限都有範圍", "ok": not failures, "failures": failures})

    failures = []
    allocators = {u for u in users if has(u, ASSIGN_DEPARTMENT)}
    led_groups = {}
    for user_id in users:
        staff = staff_of(user_id)
        if staff and staff["active"] and has(user_id, ASSIGN_STAFF):
            led_groups.setdefault((staff["firm"], staff["department"]), []).append(user_id)
    for group in sorted(led_groups):
        covering = [u for u in users if u not in allocators and has(u, EDIT_BELONGED)
                    and group in resolve_groups(scopes(u, EDIT_BELONGED), staff_of(u), roster.groups)]
        if not covering:
            failures.append("（%s, %s）今天有組長，但除了分配人員以外沒有人的歸屬範圍涵蓋這組" % group)
    checks.append({"name": "2. P6 等價：有組長的組都有分配人員以外的人能歸屬", "ok": not failures, "failures": failures,
                   "groups": len(led_groups)})

    failures = []
    for user_id in sorted(u for u in users if has(u, GET_ANNOTATIONS)):
        if not in_service(user_id) or overridden(user_id, GET_ANNOTATIONS):
            continue
        staff = staff_of(user_id)
        resolved = resolve_groups(scopes(user_id, GET_ANNOTATIONS), staff, roster.groups)
        if resolved != {(staff["firm"], staff["department"])}:
            failures.append("%s（%s）看註記的範圍解析成 %s，不是自己的組（%s, %s）"
                            % (user_id, staff["name"], sorted(resolved), staff["firm"], staff["department"]))
    checks.append({"name": "3. 看註記的範圍＝自己在名冊上的組", "ok": not failures, "failures": failures})

    counted = {u for u in users if in_service(u) and not overridden(u, DELETE_OTHERS)}
    deleters = {u for u in counted if has(u, DELETE_OTHERS)}
    expected = {u for u in counted if has(u, ASSIGN_STAFF) and has(u, MARK_HIGHLIGHT)}
    failures = ["%s 持有刪別人的註記但不是組長∧劃記" % u for u in sorted(deleters - expected)]
    failures += ["%s 是組長∧劃記但沒有刪別人的註記" % u for u in sorted(expected - deleters)]
    checks.append({"name": "4. 刪別人的註記持有人＝AssignStaffMember∧MarkHighlightByTextQuote", "ok": not failures,
                   "failures": failures, "holders": len({u for u in users if has(u, DELETE_OTHERS)})})

    # 這裡只查歸屬；分配、負責的所在第 8、9 項。
    failures, notes, allocator_lines = [], [], []
    for user_id in sorted(users):
        effective = users[user_id].get("effective") or set()
        to_firms = sorted({ALLOCATE_TO_FIRM[p] for p in effective if p in ALLOCATE_TO_FIRM})
        if not to_firms:
            continue
        staff = staff_of(user_id)
        name = staff["name"] if staff else ""
        actual = scopes(user_id, EDIT_BELONGED) if has(user_id, EDIT_BELONGED) else None
        allocator_lines.append({"userId": user_id, "name": name, EDIT_BELONGED: actual})
        if overridden(user_id, EDIT_BELONGED):
            notes.append("%s（%s）歸屬照 --overrides（第 7 項比對）" % (user_id, name))
        elif not in_service(user_id):
            notes.append("%s（%s）不在名冊或已停用：不查（plan 列異常、不寫）" % (user_id, name))
        elif actual is None:
            notes.append("%s（%s）持有 AllocateTo<所> 但沒有歸屬：plan 列異常交給人決定，這裡不算不過（要授予就用 --overrides）"
                         % (user_id, name))
        elif ASSIGN_STAFF in effective:
            notes.append("%s（%s）組長又是分配人員：plan 列異常交給人決定，這裡不比範圍（第 1、2 項照查）" % (user_id, name))
        elif actual != [firms_scope(to_firms)]:
            failures.append("%s（%s）%s 的範圍是 %s，應該是 firms %s" % (user_id, name, EDIT_BELONGED, scopes_text(actual), to_firms))
    checks.append({"name": "5. 分配人員（AllocateTo<所>）的歸屬＝那些所", "ok": not failures,
                   "failures": failures, "notes": notes, "allocators": allocator_lines})

    failures = []
    for permission in sorted(endpoint_holders):
        expected_map = {}
        for user_id in users:
            if has(user_id, permission) and scopes(user_id, permission):
                expected_map[user_id] = scopes(user_id, permission)
        actual_map = {u: s for u, s in endpoint_holders[permission].items() if u in users}
        if actual_map != expected_map:
            one_side = sorted(set(actual_map) ^ set(expected_map))
            changed = sorted(u for u in set(actual_map) & set(expected_map) if actual_map[u] != expected_map[u])
            failures.append("%s：反查與逐人查詢不一致（只在其中一邊：%s；範圍不同：%s）" % (permission, one_side, changed))
    checks.append({"name": "6. 反查端點與逐人範圍查詢一致", "ok": not failures, "failures": failures})

    failures = []
    for user_id, permission in sorted(expected_overrides):
        target = expected_overrides[(user_id, permission)]
        if target is None:
            continue
        if users[user_id].get("effective") is None:
            failures.append("%s：IAM 查不到這個人，--overrides 指定的 %s 沒有寫入" % (user_id, permission))
        elif not has(user_id, permission):
            failures.append("%s 沒有持有 %s（--overrides 指定 %s）" % (user_id, permission, scopes_text(target)))
        elif scopes(user_id, permission) != target:
            failures.append("%s %s 的範圍是 %s，--overrides 指定 %s"
                            % (user_id, permission, scopes_text(scopes(user_id, permission)), scopes_text(target)))
    for user_id, permission in sorted(invalid_overrides):
        failures.append("%s %s：%s（plan 列異常、沒有寫入）" % (user_id, permission, invalid_overrides[(user_id, permission)]))
    checks.append({"name": "7. --overrides 指定的範圍都已寫入（null＝略過）", "ok": not failures, "failures": failures,
                   "notes": override_notes, "overrides": len(expected_overrides) + len(invalid_overrides)})

    # 第 8、9 項：規則推不出目標、plan 列異常交給人決定的只列註記（同第 5 項）。
    failures, notes, lines = [], [], []
    for user_id in sorted(users):
        effective = users[user_id].get("effective") or set()
        to_firms = sorted({ALLOCATE_TO_FIRM[p] for p in effective if p in ALLOCATE_TO_FIRM})
        held = ASSIGN_DEPARTMENT in effective
        if not to_firms and not held:
            continue
        staff = staff_of(user_id)
        name = staff["name"] if staff else ""
        actual = scopes(user_id, ASSIGN_DEPARTMENT) if held else None
        lines.append({"userId": user_id, "name": name, "allocateTo": to_firms, ASSIGN_DEPARTMENT: actual})
        if overridden(user_id, ASSIGN_DEPARTMENT):
            notes.append("%s（%s）分配照 --overrides（第 7 項比對）" % (user_id, name))
        elif not in_service(user_id):
            notes.append("%s（%s）不在名冊或已停用：不查（plan 列異常、不寫）" % (user_id, name))
        elif not held:
            notes.append("%s（%s）持有 AllocateTo<所> 但沒有分配：plan 列異常交給人決定，這裡不算不過（要授予就用 --overrides）"
                         % (user_id, name))
        elif not to_firms:
            notes.append("%s（%s）持有分配但沒有任何 AllocateTo<所>：plan 列異常交給人決定，這裡不比範圍（第 1 項照查）"
                         % (user_id, name))
        elif actual != [firms_scope(to_firms)]:
            failures.append("%s（%s）%s 的範圍是 %s，應該是 firms %s"
                            % (user_id, name, ASSIGN_DEPARTMENT, scopes_text(actual), to_firms))
    checks.append({"name": "8. 分配（AssignDepartment）的範圍＝AllocateTo<所> 的所", "ok": not failures,
                   "failures": failures, "notes": notes, "allocators": lines})

    failures, notes, lines = [], [], []
    for user_id in sorted(users):
        effective = users[user_id].get("effective") or set()
        for_firms = sorted({ALLOCATE_FOR_FIRM[p] for p in effective if p in ALLOCATE_FOR_FIRM})
        held = ALLOCATE_FOR in effective
        if not for_firms and not held:
            continue
        staff = staff_of(user_id)
        name = staff["name"] if staff else ""
        actual = scopes(user_id, ALLOCATE_FOR) if held else None
        lines.append({"userId": user_id, "name": name, "allocateFor": for_firms, ALLOCATE_FOR: actual})
        if overridden(user_id, ALLOCATE_FOR):
            notes.append("%s（%s）負責的所照 --overrides（第 7 項比對）" % (user_id, name))
        elif not in_service(user_id):
            notes.append("%s（%s）不在名冊或已停用：不查（plan 列異常、不寫）" % (user_id, name))
        elif not for_firms:
            notes.append("%s（%s）持有負責的所但沒有任何 AllocateFor<所>：plan 列異常交給人決定，這裡不比範圍（第 1 項照查）"
                         % (user_id, name))
        elif not held:
            failures.append("%s（%s）持有 AllocateFor<所>（firms %s）但沒有負責的所 %s" % (user_id, name, for_firms, ALLOCATE_FOR))
        elif actual != [firms_scope(for_firms)]:
            failures.append("%s（%s）%s 的範圍是 %s，應該是 firms %s"
                            % (user_id, name, ALLOCATE_FOR, scopes_text(actual), for_firms))
    checks.append({"name": "9. 負責的所（AllocateFor）持有人＝AllocateFor<所> 的持有人，範圍＝那些所", "ok": not failures,
                   "failures": failures, "notes": notes, "holders": lines})
    return checks


def run_verify(args):
    catalog = load_catalog(args.catalog_dir)
    roster = Roster(load_roster(args.roster))
    overrides = load_overrides(args.overrides)
    if args.settle > 0:
        time.sleep(args.settle)
    users, _ = collect(args, catalog)
    iam = Iam(args.iam_base, None, args.operator, args.timeout)
    endpoint = {p: iam.holders(p) for p in TARGETS + [MANAGER_DASHBOARD]}
    checks = verify_state(users, roster, catalog, endpoint, overrides)
    ok = all(c["ok"] for c in checks)
    directory = out_dir(args)
    write_json(os.path.join(directory, "verify.json"), dict(common_meta(args), ok=ok, users=len(users), checks=checks))
    for check in checks:
        print("%s %s" % ("PASS" if check["ok"] else "FAIL", check["name"]))
        for failure in check["failures"][:20]:
            print("     - " + failure)
        if len(check["failures"]) > 20:
            print("     …共 %d 筆，見 verify.json" % len(check["failures"]))
        for note in check.get("notes", [])[:20]:
            print("     · 註：" + note)
        if len(check.get("notes", [])) > 20:
            print("     …註記共 %d 筆，見 verify.json" % len(check["notes"]))
    print("輸出：%s" % directory)
    return 0 if ok else 1


# ───────────────────────── main ─────────────────────────

def parse_args(argv):
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser(description="授權範圍：第二、三階段的補範圍與新授予（預設 plan，不寫入）",
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog="說明見檔案開頭註解")
    ap.add_argument("mode", nargs="?", default="plan", choices=["plan", "apply", "verify"])
    ap.add_argument("--iam-base", default=os.environ.get("IAM_BASE"))
    ap.add_argument("--kdb", default=os.environ.get("KDB_READ_URL"))
    ap.add_argument("--roster")
    ap.add_argument("--overrides")
    ap.add_argument("--plan")
    ap.add_argument("--confirm")
    ap.add_argument("--operator", default=os.environ.get("IAM_OPERATOR_ID", "backfill-grant-scopes"))
    ap.add_argument("--catalog-dir", default=os.path.join(here, "..", "Sources", "IAMPermissionCatalog"))
    ap.add_argument("--only-userid-prefix")
    ap.add_argument("--out-dir")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--timeout", type=float, default=15.0)
    ap.add_argument("--settle", type=float, default=2.0, help="verify 前等投影的秒數（預設 2）")
    return ap.parse_args(argv)


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        if not args.iam_base:
            raise Fatal("缺 --iam-base（或 IAM_BASE）")
        if args.mode in ("plan", "verify"):
            if not args.kdb:
                raise Fatal("%s 需要 --kdb（或 KDB_READ_URL）" % args.mode)
            if not args.roster:
                raise Fatal("%s 需要 --roster" % args.mode)
        if args.mode == "plan":
            print("模式：PLAN（唯讀）  IAM：%s  KurrentDB：%s" % (args.iam_base, args.kdb))
            return run_plan(args)
        if args.mode == "apply":
            return run_apply(args)
        print("模式：VERIFY（唯讀）  IAM：%s  KurrentDB：%s" % (args.iam_base, args.kdb))
        return run_verify(args)
    except Fatal as e:
        print("錯誤：%s" % e, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
