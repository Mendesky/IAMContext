#!/usr/bin/env python3
"""scripts/backfill-grant-scopes.py 的純函式測試：不連任何 IAM、KurrentDB（假的 fetch／IAM 物件）。

執行：python3 scripts/test_backfill_grant_scopes.py
"""
import contextlib
import importlib.util
import io
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("backfill_grant_scopes", os.path.join(HERE, "backfill-grant-scopes.py"))
bf = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bf)

GA, DOA, MH = bf.GET_ANNOTATIONS, bf.DELETE_OTHERS, bf.MARK_HIGHLIGHT
EBM, ASM, AD, AF = bf.EDIT_BELONGED, bf.ASSIGN_STAFF, bf.ASSIGN_DEPARTMENT, bf.ALLOCATE_FOR
TO_TAICHUNG = bf.OC + "Handover.AllocateToTaichung"
FOR_TAICHUNG = bf.OC + "Handover.AllocateForTaichung"
TO_TAIPEI = bf.OC + "Handover.AllocateToTaipei"
FOR_TAIPEI = bf.OC + "Handover.AllocateForTaipei"
ORG = "organization"
OWN = [{"type": ORG, "kind": "ownDepartment"}]
TAICHUNG = [{"type": ORG, "kind": "firms", "values": ["47575385"]}]
TAICHUNG_TAIPEI = [{"type": ORG, "kind": "firms", "values": ["47575385", "88183980"]}]
COMPANY = [{"type": ORG, "kind": "company"}]
SHEN3 = [{"type": ORG, "kind": "departments", "values": ["47575385/審3"]}]


def org(kinds):
    return {"type": ORG, "kinds": set(kinds)}


CATALOG = {GA: org({"ownDepartment"}), DOA: org({"ownDepartment"}), EBM: org({"ownDepartment", "departments", "ownFirm", "firms"}),
           AD: org({"company", "ownFirm", "firms"}), AF: org({"ownFirm", "firms"})}


def staff(account, firm="47575385", department="審1", active=True, name=None):
    return {"accountId": account, "name": name or account, "firm": firm, "department": department, "active": active, "title": ""}


def user(user_id, effective, direct=None, scopes=None, streams=1):
    return {"userId": user_id, "effective": set(effective), "direct": set(direct if direct is not None else effective),
            "apiScopes": scopes or {}, "streams": ["ea-%s-%d" % (user_id, i) for i in range(streams)], "writeTo": "ea-%s-0" % user_id}


def actions(rows, permission):
    return [(r["action"], r["targetScopes"]) for r in rows if r["permission"] == permission]


class CatalogTests(unittest.TestCase):
    def test_parses_grant_scope_and_skips_comments(self):
        text = """context: OpportunityContext
permissions:
  # - slot: Commented
  #   grantScopeKinds: [company]
  - slot: Handover
    operationId: editBelongedMember
    description: "歸屬——能歸屬哪些組的項目 # 不是註解"
    grantScope: { type: organization, kinds: [ownDepartment, departments, ownFirm, firms] }  # 尾巴註解
  - slot: Handover
    operationId: assignStaffMember
    description: "已停用"
  - slot: Annotating
    operationId: getAnnotations
    grantScope: {type: "organization", kinds: ["ownDepartment"]}
"""
        self.assertEqual(bf.parse_catalog_text(text), {
            EBM: org({"ownDepartment", "departments", "ownFirm", "firms"}),
            GA: org({"ownDepartment"}),
        })

    def test_old_format_or_unrecognized_grant_scope_stops(self):
        old = "context: OpportunityContext\npermissions:\n  - slot: Annotating\n    operationId: getAnnotations\n    grantScopeKinds: [ownDepartment]\n"
        with self.assertRaises(bf.Fatal):
            bf.parse_catalog_text(old)
        block = "context: OpportunityContext\npermissions:\n  - slot: Annotating\n    operationId: getAnnotations\n    grantScope:\n      type: organization\n"
        with self.assertRaises(bf.Fatal):
            bf.parse_catalog_text(block)

    def test_repository_catalog_has_the_rules_kinds(self):
        kinds = bf.load_catalog(os.path.join(HERE, "..", "Sources", "IAMPermissionCatalog"))
        self.assertEqual(kinds[GA], org({"ownDepartment"}))
        self.assertEqual(kinds[DOA], org({"ownDepartment"}))
        self.assertEqual(kinds[EBM], org({"ownDepartment", "departments", "ownFirm", "firms"}))
        self.assertEqual(kinds[bf.MANAGER_DASHBOARD], org({"company", "firms", "departments", "ownFirm", "ownDepartment"}))
        # 第三階段：分配可選全公司、本人的所、指定所；負責的所只能選本人的所、指定所
        self.assertEqual(kinds[AD], org({"company", "ownFirm", "firms"}))
        self.assertEqual(kinds[AF], org({"ownFirm", "firms"}))
        # 停用的組長權限、12 個 AllocateTo<所>／AllocateFor<所> 不帶範圍
        self.assertNotIn(ASM, kinds)
        for permission in list(bf.ALLOCATE_TO_FIRM) + list(bf.ALLOCATE_FOR_FIRM):
            self.assertNotIn(permission, kinds)

    def load_with(self, change):
        """用這個 repo 的權限清單，改掉 parse 的結果再 load_catalog（模擬對不上的權限清單）。"""
        directory = os.path.join(HERE, "..", "Sources", "IAMPermissionCatalog")
        original = bf.parse_catalog_text

        def patched(text):
            result = original(text)
            change(result)
            return result
        bf.parse_catalog_text = patched
        try:
            return bf.load_catalog(directory)
        finally:
            bf.parse_catalog_text = original

    def test_catalog_with_wrong_type_stops(self):
        def wrong_type(result):
            if GA in result:
                result[GA] = {"type": "tag", "kinds": {"ownDepartment"}}
        with self.assertRaises(bf.Fatal):
            self.load_with(wrong_type)

    def test_catalog_without_phase_three_kinds_stops(self):
        # 第二階段的權限清單：分配不是範圍化的權限、負責的所不存在 → 停
        for permission in (AD, AF):
            with self.assertRaises(bf.Fatal) as raised:
                self.load_with(lambda result, p=permission: result.pop(p, None))
            self.assertIn(permission, str(raised.exception))
        # 範圍化了但不允許指定所 → 停
        for permission in (AD, AF):
            with self.assertRaises(bf.Fatal) as raised:
                self.load_with(lambda result, p=permission: result.__setitem__(p, org({"ownFirm"})))
            self.assertIn("firms", str(raised.exception))


class ScopeTests(unittest.TestCase):
    def test_builders_write_type_kind_values(self):
        self.assertEqual(bf.own_department(), {"type": ORG, "kind": "ownDepartment"})
        self.assertEqual(bf.firms_scope(["82576039", "47575385", "82576039"]),
                         {"type": ORG, "kind": "firms", "values": ["47575385", "82576039"]})

    def test_normalize_dedups_sorts_trims_and_drops_incomplete(self):
        scopes = [{"type": ORG, "kind": "firms", "values": [" 82576039", "47575385", "82576039", "\u3000"]},
                  {"kind": "firms", "firms": ["47575385"]},          # 改格式前的寫法（沒有 type）：略過
                  {"type": ORG}, "not-a-dict",
                  {"type": ORG, "kind": "ownDepartment"}, {"type": ORG, "kind": "ownDepartment", "values": []},
                  {"type": ORG, "kind": "departments", "values": ["47575385/審3 ", "47575385/審1"]},
                  {"type": "tag", "kind": "x", "values": ["b", "a"]}]   # 不認得的類型照樣保留（IAM 也照樣回）
        self.assertEqual(bf.normalize_scopes(scopes), [
            {"type": ORG, "kind": "departments", "values": ["47575385/審1", "47575385/審3"]},
            {"type": ORG, "kind": "firms", "values": ["47575385", "82576039"]},
            {"type": ORG, "kind": "ownDepartment"},
            {"type": "tag", "kind": "x", "values": ["a", "b"]},
        ])
        self.assertEqual(bf.normalize_scopes(None), [])

    def test_resolve_groups(self):
        groups = {("47575385", "審1"), ("47575385", "審2"), ("88183980", "審1")}
        me = staff("u", "47575385", "審2")
        self.assertEqual(bf.resolve_groups(OWN, me, groups), {("47575385", "審2")})
        self.assertEqual(bf.resolve_groups([{"type": ORG, "kind": "ownFirm"}], me, groups), {("47575385", "審1"), ("47575385", "審2")})
        self.assertEqual(bf.resolve_groups(TAICHUNG, None, groups), {("47575385", "審1"), ("47575385", "審2")})
        self.assertEqual(bf.resolve_groups([{"type": ORG, "kind": "company"}], None, groups), groups)
        self.assertEqual(bf.resolve_groups([{"type": ORG, "kind": "departments", "values": ["88183980/審1"]}], None, groups),
                         {("88183980", "審1")})
        self.assertEqual(bf.resolve_groups(OWN, None, groups), set())   # 不在名冊：本人的組解析不出來
        # 別的類型、沒有類型的舊格式都不算
        self.assertEqual(bf.resolve_groups([{"type": "tag", "kind": "company"}, {"kind": "company"}], me, groups), set())


class ScanTests(unittest.TestCase):
    def test_with_embed_is_added_on_every_page(self):
        self.assertEqual(bf.with_embed("http://h/streams/x/0/forward/2"), "http://h/streams/x/0/forward/2?embed=tryharder")
        self.assertEqual(bf.with_embed("http://h/s?embed=body&a=1"), "http://h/s?a=1&embed=tryharder")

    def test_scan_follows_previous_links_re_adding_embed(self):
        requested = []
        pages = {
            "http://h/streams/%24ce-X/0/forward/2?embed=tryharder": {
                "entries": [{"positionEventNumber": 1}, {"positionEventNumber": 0}],
                "links": [{"relation": "previous", "uri": "http://h/streams/%24ce-X/2/forward/2"}]},
            "http://h/streams/%24ce-X/2/forward/2?embed=tryharder": {
                "entries": [{"positionEventNumber": 2}], "headOfStream": True,
                "links": [{"relation": "previous", "uri": "http://h/streams/%24ce-X/3/forward/2"}]},
        }

        def fetch(url):
            requested.append(url)
            return pages[url]
        entries = bf.scan_stream(fetch, "http://h", "$ce-X", page_size=2)
        self.assertEqual([e["positionEventNumber"] for e in entries], [1, 0, 2])
        self.assertTrue(all(u.endswith("embed=tryharder") for u in requested))
        self.assertEqual(len(requested), 2)

    def test_scan_missing_stream_is_empty(self):
        self.assertEqual(bf.scan_stream(lambda url: None, "http://h", "$ce-X"), [])

    def test_parse_entries_sorts_and_reports_unresolved(self):
        entries = [
            {"positionEventNumber": 2, "eventType": "PrivilegeGranted", "streamId": "IAMEmployeeAccess-a", "data": json.dumps({"userId": "u"})},
            {"positionEventNumber": 1, "eventType": "UserAccessProfileCreated", "streamId": "IAMEmployeeAccess-a", "data": json.dumps({"userId": "u"})},
            {"positionEventNumber": 3, "eventType": "$>", "streamId": "$ce-IAMEmployeeAccess", "data": "5@IAMEmployeeAccess-gone"},
        ]
        events, unresolved = bf.parse_entries(entries)
        self.assertEqual([e["position"] for e in events], [1, 2])
        self.assertEqual(len(unresolved), 1)

    def test_replay_merges_streams_by_user_and_second_profile_resets(self):
        def ev(pos, kind, stream, **body):
            return {"position": pos, "type": kind, "stream": "IAMEmployeeAccess-" + stream, "body": dict(userId="u", **body)}
        events = [
            ev(1, "UserAccessProfileCreated", "old", permissions=["p"], roles=[]),
            ev(2, "PrivilegeGranted", "old", permissions=["q"], grantScopes={"q": OWN}),
            ev(3, "UserAccessProfileCreated", "new", permissions=[], roles=["r"]),   # 重設
            ev(4, "PrivilegeGranted", "old", permissions=[GA], grantScopes={GA: OWN}),   # 寫在舊的那條
            ev(5, "PrivilegeScopeChanged", "new", permission=GA, grantScopes=TAICHUNG),
            ev(6, "PrivilegeScopeChanged", "new", permission="q", grantScopes=TAICHUNG),   # 已不持有：不理
            ev(7, "PrivilegeGranted", "new", permissions=["x"]),
            ev(8, "PrivilegeRevoked", "old", permissions=["x"]),
            ev(9, "RolesRevoked", "new", roles=["r"]),
        ]
        users = bf.replay_users(events)
        u = users["u"]
        self.assertEqual(u["direct"], {GA})
        self.assertEqual(u["scopes"], {GA: TAICHUNG})
        self.assertEqual(u["streams"], ["old", "new"])
        self.assertEqual(u["writeTo"], "new")
        self.assertEqual(u["profiles"], 2)
        self.assertEqual(u["roles"], set())


class PlanTests(unittest.TestCase):
    def plan(self, u, st=None, notes=None, overrides=None):
        return bf.plan_user(u, st, notes or [], overrides or {}, CATALOG)

    def test_get_annotations_holder_gets_own_department(self):
        self.assertEqual(actions(self.plan(user("a", [GA]), staff("a")), GA), [("changeScope", OWN)])
        self.assertEqual(actions(self.plan(user("a", [GA], scopes={GA: OWN}), staff("a")), GA), [("skip-already", OWN)])

    def test_role_only_inactive_and_missing_roster_are_anomalies(self):
        self.assertEqual(actions(self.plan(user("a", [GA], direct=[]), staff("a")), GA)[0][0], "anomaly")
        self.assertEqual(actions(self.plan(user("a", [GA]), staff("a", active=False)), GA)[0][0], "anomaly")
        self.assertEqual(actions(self.plan(user("a", [GA]), None), GA)[0][0], "anomaly")

    def test_edit_belonged_member_rules(self):
        self.assertEqual(actions(self.plan(user("l", [EBM, ASM, MH]), staff("l")), EBM), [("changeScope", OWN)])
        self.assertEqual(actions(self.plan(user("w", [EBM, TO_TAICHUNG, FOR_TAICHUNG]), staff("w")), EBM), [("changeScope", TAICHUNG)])
        self.assertEqual(actions(self.plan(user("b", [EBM, ASM, TO_TAICHUNG]), staff("b")), EBM)[0][0], "anomaly")
        self.assertEqual(actions(self.plan(user("n", [EBM]), staff("n")), EBM)[0][0], "anomaly")

    def test_delete_others_annotations_granted_to_leaders_who_can_highlight(self):
        self.assertEqual(actions(self.plan(user("l", [EBM, ASM, MH]), staff("l")), DOA), [("grant", OWN)])
        self.assertEqual(actions(self.plan(user("l", [EBM, ASM, MH, DOA], scopes={DOA: OWN}), staff("l")), DOA), [("skip-already", OWN)])
        self.assertEqual(actions(self.plan(user("l", [EBM, ASM]), staff("l")), DOA), [])
        self.assertEqual(actions(self.plan(user("x", [DOA]), staff("x")), DOA)[0][0], "anomaly")

    def test_leader_missing_belonging_or_highlight_is_reported(self):
        rows = self.plan(user("l", [ASM]), staff("l"))
        reasons = [r["reason"] for r in rows if r["permission"] == ASM]
        self.assertEqual(len(reasons), 2)
        self.assertTrue(all(r["action"] == "anomaly" for r in rows if r["permission"] == ASM))

    def test_allocator_without_belonging_is_anomaly_and_overrides_decide(self):
        # 有 AllocateTo<所>、沒有歸屬：照規則不寫（以前連一列都沒有），列異常交給人決定
        rows = self.plan(user("w", [AD, TO_TAICHUNG, FOR_TAICHUNG]), staff("w"))
        self.assertEqual(actions(rows, EBM), [("anomaly", None)])
        reason = next(r["reason"] for r in rows if r["permission"] == EBM)
        self.assertIn("AllocateTo", reason)
        self.assertIn("47575385", reason)
        # 人決定要授予：--overrides 指定範圍 → grant；決定不給：null → skip-override
        self.assertEqual(actions(self.plan(user("w", [AD, TO_TAICHUNG]), staff("w"), overrides={"w": {EBM: TAICHUNG}}), EBM),
                         [("grant", TAICHUNG)])
        self.assertEqual(actions(self.plan(user("w", [AD, TO_TAICHUNG]), staff("w"), overrides={"w": {EBM: None}}), EBM),
                         [("skip-override", None)])
        # 沒有 AllocateTo、也沒有歸屬：跟以前一樣不列
        self.assertEqual(actions(self.plan(user("m", [GA]), staff("m")), EBM), [])

    def test_allocator_belonging_uses_allocate_to_firms(self):
        rows = self.plan(user("w", [AD, EBM, TO_TAICHUNG, TO_TAIPEI, FOR_TAICHUNG]), staff("w"))
        self.assertEqual(actions(rows, EBM), [("changeScope", [{"type": ORG, "kind": "firms", "values": ["47575385", "88183980"]}])])

    def test_targets_include_phase_three(self):
        self.assertEqual(bf.TARGETS, [GA, EBM, DOA, AD, AF])

    def test_allocator_wu_gets_allocation_scope_and_responsible_firm(self):
        # 吳岱芸：分配＋AllocateToTaichung＋AllocateForTaichung＋歸屬 → 分配改範圍台中、負責的所授予台中、歸屬改範圍台中
        rows = self.plan(user("w", [AD, TO_TAICHUNG, FOR_TAICHUNG, EBM]), staff("w", name="吳岱芸"))
        self.assertEqual(actions(rows, AD), [("changeScope", TAICHUNG)])
        self.assertEqual(actions(rows, AF), [("grant", TAICHUNG)])
        self.assertEqual(actions(rows, EBM), [("changeScope", TAICHUNG)])
        self.assertEqual([r["action"] for r in rows if r["action"] == "anomaly"], [])
        # 已經補過（再跑一次）：全部略過
        done = user("w", [AD, AF, TO_TAICHUNG, FOR_TAICHUNG, EBM], scopes={AD: TAICHUNG, AF: TAICHUNG, EBM: TAICHUNG})
        rows = self.plan(done, staff("w"))
        self.assertEqual({r["action"] for r in rows}, {"skip-already"})
        # 負責的所已經有、範圍不同 → 改範圍
        other = user("w", [AF, FOR_TAICHUNG], scopes={AF: [{"type": ORG, "kind": "ownFirm"}]})
        self.assertEqual(actions(self.plan(other, staff("w")), AF), [("changeScope", TAICHUNG)])

    def test_allocation_scope_is_union_of_allocate_to_firms(self):
        rows = self.plan(user("w", [AD, TO_TAICHUNG, TO_TAIPEI, FOR_TAICHUNG, FOR_TAIPEI]), staff("w"))
        self.assertEqual(actions(rows, AD), [("changeScope", TAICHUNG_TAIPEI)])
        self.assertEqual(actions(rows, AF), [("grant", TAICHUNG_TAIPEI)])
        # 兩邊各自算：可分到的所跟負責的所不同時不互相影響
        rows = self.plan(user("w", [AD, TO_TAICHUNG, TO_TAIPEI, FOR_TAICHUNG]), staff("w"))
        self.assertEqual(actions(rows, AD), [("changeScope", TAICHUNG_TAIPEI)])
        self.assertEqual(actions(rows, AF), [("grant", TAICHUNG)])

    def test_allocation_anomalies(self):
        # 有分配、沒有任何 AllocateTo<所>：現在分不到任何所 → 異常
        rows = self.plan(user("a", [AD]), staff("a"))
        self.assertEqual(actions(rows, AD), [("anomaly", None)])
        self.assertIn("AllocateTo", next(r["reason"] for r in rows if r["permission"] == AD))
        # 有 AllocateTo<所>、沒有分配 → 異常（原因寫出照規則的所）
        rows = self.plan(user("b", [TO_TAICHUNG]), staff("b"))
        self.assertEqual(actions(rows, AD), [("anomaly", None)])
        self.assertIn("47575385", next(r["reason"] for r in rows if r["permission"] == AD))
        # 只經角色持有分配 → 異常
        self.assertEqual(actions(self.plan(user("c", [AD, TO_TAICHUNG], direct=[]), staff("c")), AD)[0][0], "anomaly")
        # 都沒有 → 不列
        self.assertEqual(actions(self.plan(user("d", [GA]), staff("d")), AD), [])

    def test_responsible_firm_anomalies(self):
        # 已持有負責的所、沒有任何 AllocateFor<所> → 異常
        rows = self.plan(user("a", [AF], scopes={AF: TAICHUNG}), staff("a"))
        self.assertEqual(actions(rows, AF), [("anomaly", None)])
        self.assertIn("AllocateFor<所>", next(r["reason"] for r in rows if r["permission"] == AF))
        # 只經角色持有負責的所 → 異常（不能改範圍）
        self.assertEqual(actions(self.plan(user("b", [AF, FOR_TAICHUNG], direct=[FOR_TAICHUNG]), staff("b")), AF)[0][0], "anomaly")
        # 不在名冊、已停用 → 異常（不授予）
        self.assertEqual(actions(self.plan(user("c", [FOR_TAICHUNG]), None), AF)[0][0], "anomaly")
        self.assertEqual(actions(self.plan(user("c", [FOR_TAICHUNG]), staff("c", active=False)), AF)[0][0], "anomaly")
        # 都沒有 → 不列
        self.assertEqual(actions(self.plan(user("d", [GA]), staff("d")), AF), [])

    def test_allocation_overrides(self):
        # 有 AllocateTo<所> 沒有分配：人決定授予 → grant；指定全公司 → changeScope；null → 略過
        self.assertEqual(actions(self.plan(user("b", [TO_TAICHUNG]), staff("b"), overrides={"b": {AD: TAICHUNG}}), AD),
                         [("grant", TAICHUNG)])
        self.assertEqual(actions(self.plan(user("a", [AD]), staff("a"), overrides={"a": {AD: COMPANY}}), AD), [("changeScope", COMPANY)])
        self.assertEqual(actions(self.plan(user("a", [AD, TO_TAICHUNG]), staff("a"), overrides={"a": {AD: None}}), AD),
                         [("skip-override", None)])
        # 負責的所不能選全公司、指定組 → 覆寫不合法，列異常
        for bad in (COMPANY, [{"type": ORG, "kind": "departments", "values": ["47575385/審1"]}]):
            self.assertEqual(actions(self.plan(user("w", [FOR_TAICHUNG]), staff("w"), overrides={"w": {AF: bad}}), AF)[0][0], "anomaly")
        # 縮成本人的所 → 照覆寫授予
        own_firm = [{"type": ORG, "kind": "ownFirm"}]
        self.assertEqual(actions(self.plan(user("w", [FOR_TAICHUNG]), staff("w"), overrides={"w": {AF: own_firm}}), AF),
                         [("grant", own_firm)])
        # 分配、負責的所的覆寫鍵在 build_plan 接受（以前不是補範圍的權限會停）
        users = {"w": user("w", [AD, TO_TAICHUNG, FOR_TAICHUNG])}
        rows = bf.build_plan(users, bf.Roster([staff("w")]), {"w": {AD: COMPANY, AF: None}}, CATALOG)
        self.assertEqual(actions(rows, AD), [("changeScope", COMPANY)])
        self.assertEqual(actions(rows, AF), [("skip-override", None)])

    def test_overrides(self):
        u = user("a", [GA])
        self.assertEqual(actions(self.plan(u, None, overrides={"a": {GA: [{"type": ORG, "kind": "ownDepartment"}]}}), GA), [("changeScope", OWN)])
        self.assertEqual(actions(self.plan(u, staff("a"), overrides={"a": {GA: None}}), GA)[0][0], "skip-override")
        self.assertEqual(actions(self.plan(u, staff("a"), overrides={"a": {GA: [{"type": ORG, "kind": "company"}]}}), GA)[0][0], "anomaly")
        # 沒寫 type（舊格式）＝不完整，略過後是空的 → 異常；類型不對 → 異常
        self.assertEqual(actions(self.plan(u, staff("a"), overrides={"a": {GA: [{"kind": "ownDepartment"}]}}), GA)[0][0], "anomaly")
        self.assertEqual(actions(self.plan(u, staff("a"), overrides={"a": {GA: [{"type": "tag", "kind": "ownDepartment"}]}}), GA)[0][0], "anomaly")

    def test_old_format_current_scope_is_rewritten(self):
        # .55 改格式前寫的 {kind, firms}：IAM 範圍查詢會略過，這裡也當成沒有範圍 → 照規則改範圍（寫成新格式）
        u = user("a", [GA], scopes={GA: [{"kind": "ownDepartment"}]})
        self.assertEqual(actions(self.plan(u, staff("a")), GA), [("changeScope", OWN)])

    def test_user_unknown_to_iam(self):
        u = user("a", [])
        u["effective"] = None
        self.assertEqual([r["action"] for r in self.plan(u, staff("a"))], ["anomaly"])

    def test_roster_case_mismatch_and_iam_collisions(self):
        roster = bf.Roster([staff("ABC"), staff("dup", active=True), staff("dup", active=True)])
        found, notes, exact = roster.lookup("abc")
        self.assertEqual((found["accountId"], len(notes), exact), ("ABC", 1, False))
        self.assertEqual(roster.lookup("ABC")[1:], ([], True))
        self.assertEqual(roster.lookup("nobody"), (None, [], False))
        # 大小寫對不上：照規則的寫入列為異常（覆寫可以處理）
        self.assertEqual(actions(bf.plan_user(user("abc", [GA]), found, notes, {}, CATALOG, exact), GA)[0][0], "anomaly")
        self.assertEqual(actions(bf.plan_user(user("abc", [GA]), found, notes, {"abc": {GA: OWN}}, CATALOG, exact), GA),
                         [("changeScope", OWN)])
        self.assertEqual(len(roster.lookup("dup")[1]), 1)   # 多筆在職綁同一帳號
        self.assertEqual(bf.case_collisions(["Ab", "ab", "c"]), {"Ab": ["Ab", "ab"], "ab": ["Ab", "ab"]})
        users = {"Ab": user("Ab", [GA]), "ab": user("ab", [GA])}
        rows = bf.build_plan(users, bf.Roster([staff("ab")]), {}, CATALOG)
        self.assertTrue(any("只差大小寫" in r["reason"] for r in rows if r["userId"] == "Ab"))

    def test_roster_data_formats_and_firm_names(self):
        staffs = bf.load_roster_data([{"accountId": "a", "name": "甲", "firm": "台中所", "department": " 審1 ", "isActivated": True}])
        self.assertEqual((staffs[0]["firm"], staffs[0]["department"], staffs[0]["active"]), ("47575385", "審1", True))
        self.assertEqual(len(bf.load_roster_data({"staffs": [{"accountId": "a", "firm": "01020314"}]})), 1)
        with self.assertRaises(bf.Fatal):
            bf.load_roster_data({"nope": 1})


class FakeIam:
    def __init__(self, state, change_reply=(200, {}), grant_reply=(200, {})):
        self.state = state   # userId -> (permissions, scopes)
        self.change_reply, self.grant_reply = change_reply, grant_reply
        self.posts = []

    def permissions(self, user_id):
        return set(self.state[user_id][0]) if user_id in self.state else None

    def grant_scopes(self, user_id):
        return dict(self.state[user_id][1]) if user_id in self.state else None

    def change_scope(self, ea, user_id, permission, scopes):
        self.posts.append(("change", ea, user_id, permission, scopes))
        if self.change_reply[0] == 200:
            self.state[user_id][1][permission] = scopes
        return self.change_reply

    def grant(self, ea, user_id, permission, scopes):
        self.posts.append(("grant", ea, user_id, permission, scopes))
        if self.grant_reply[0] == 200:
            self.state[user_id][0].add(permission)
            self.state[user_id][1][permission] = scopes
        return self.grant_reply


def row(user_id, permission, action, target):
    return {"userId": user_id, "permission": permission, "action": action, "targetScopes": target, "employeeAccessId": "ea-" + user_id}


class ApplyTests(unittest.TestCase):
    def run_apply(self, iam, rows):
        with contextlib.redirect_stdout(io.StringIO()):
            return bf.apply_rows(iam, rows)

    def test_writes_then_rerun_skips(self):
        iam = FakeIam({"a": ({GA}, {}), "b": (set(), {})})
        rows = [row("a", GA, "changeScope", OWN), row("b", DOA, "grant", OWN), row("a", EBM, "anomaly", None)]
        results, stopped = self.run_apply(iam, rows)
        self.assertFalse(stopped)
        self.assertEqual([r["result"] for r in results], ["changed", "granted"])
        again, stopped = self.run_apply(iam, rows)
        self.assertFalse(stopped)
        self.assertEqual([r["result"] for r in again], ["skipped-already", "skipped-already"])
        self.assertEqual(len(iam.posts), 2)

    def test_unchanged_and_already_exists_with_same_scope_are_done(self):
        iam = FakeIam({"a": ({GA}, {})}, change_reply=(422, {"error": "grantScopeUnchanged"}))
        results, stopped = self.run_apply(iam, [row("a", GA, "changeScope", OWN)])
        self.assertEqual((results[0]["result"], stopped), ("skipped-already", False))

        class Racing(FakeIam):
            def grant(self, ea, user_id, permission, scopes):   # 別人先授予了同樣的範圍
                self.state[user_id][0].add(permission)
                self.state[user_id][1][permission] = scopes
                return 422, {"error": "permissionAlreadyExists"}
        results, stopped = self.run_apply(Racing({"b": (set(), {})}), [row("b", DOA, "grant", OWN)])
        self.assertEqual((results[0]["result"], stopped), ("skipped-already", False))

    def test_stops_on_other_errors_and_changed_preconditions(self):
        iam = FakeIam({"a": ({GA}, {}), "b": ({GA}, {})}, change_reply=(422, {"error": "permissionNotExist"}))
        results, stopped = self.run_apply(iam, [row("a", GA, "changeScope", OWN), row("b", GA, "changeScope", OWN)])
        self.assertTrue(stopped)
        self.assertEqual(len(results), 1)   # 第一筆失敗就停，不再往下寫
        results, stopped = self.run_apply(FakeIam({"a": (set(), {})}), [row("a", GA, "changeScope", OWN)])
        self.assertTrue(stopped)
        results, stopped = self.run_apply(FakeIam({"a": ({DOA}, {DOA: TAICHUNG})}), [row("a", DOA, "grant", OWN)])
        self.assertTrue(stopped)


class VerifyTests(unittest.TestCase):
    def setUp(self):
        self.roster = bf.Roster([staff("leader", "47575385", "審1"), staff("member", "47575385", "審1"),
                                 staff("wu", "47575385", "分配", name="吳岱芸")])
        self.users = {
            "leader": user("leader", [ASM, MH, EBM, GA, DOA], scopes={EBM: OWN, GA: OWN, DOA: OWN}),
            "member": user("member", [MH, GA], scopes={GA: OWN}),
            "wu": user("wu", [AD, AF, EBM, TO_TAICHUNG, FOR_TAICHUNG], scopes={EBM: TAICHUNG, AD: TAICHUNG, AF: TAICHUNG}),
        }

    def endpoint(self):
        result = {}
        for permission in bf.TARGETS:
            result[permission] = {u: bf.normalize_scopes(v["apiScopes"][permission]) for u, v in self.users.items()
                                  if permission in v["effective"] and v["apiScopes"].get(permission)}
        return result

    def test_consistent_state_passes(self):
        checks = bf.verify_state(self.users, self.roster, CATALOG, self.endpoint())
        self.assertEqual([c["name"] for c in checks if not c["ok"]], [])

    def check(self, overrides=None, endpoint=None):
        checks = bf.verify_state(self.users, self.roster, CATALOG, endpoint if endpoint is not None else self.endpoint(), overrides)
        return {c["name"][:1]: c for c in checks}

    def failed(self, overrides=None, endpoint=None):
        return {k for k, c in self.check(overrides, endpoint).items() if not c["ok"]}

    def test_override_narrowing_allocator_belonging_passes(self):
        # 演練的情況：分配人員的歸屬用 --overrides 縮成一組。以前第 5 項一定不過（假警報）
        self.users["wu"]["apiScopes"][EBM] = SHEN3
        self.assertEqual(self.failed(), {"5"})
        checks = self.check({"wu": {EBM: SHEN3}})
        self.assertEqual({k for k, c in checks.items() if not c["ok"]}, set())
        self.assertTrue(any("--overrides" in n for n in checks["5"]["notes"]))
        self.assertEqual(checks["7"]["overrides"], 1)
        # 覆寫是預期值：寫進去的跟覆寫不同 → 第 7 項不過（第 5 項不再拿規則比）
        self.assertEqual(self.failed({"wu": {EBM: [{"type": ORG, "kind": "departments", "values": ["47575385/審1"]}]}}), {"7"})
        # 覆寫的範圍不合法（plan 列異常、沒寫）→ 第 7 項不過
        self.assertEqual(self.failed({"wu": {EBM: [{"type": ORG, "kind": "company"}]}}), {"7"})

    def test_null_override_skips_that_user_and_permission(self):
        self.users["wu"]["apiScopes"][EBM] = SHEN3                 # 5
        self.users["member"]["apiScopes"] = {}                      # 1、3（看註記沒有範圍）
        self.users["leader"]["effective"].discard(DOA)              # 4（組長∧劃記卻沒有刪別人的註記）
        endpoint = self.endpoint()
        self.assertEqual(self.failed(endpoint=endpoint), {"1", "3", "4", "5"})
        skips = {"wu": {EBM: None}, "member": {GA: None}, "leader": {DOA: None}}
        self.assertEqual(self.failed(skips, endpoint), set())
        # 只略過那一個權限：同一個人別的權限照查
        self.assertEqual(self.failed({"wu": {EBM: None}, "member": {GA: None}}, endpoint), {"4"})

    def test_override_granting_delete_others_to_non_leader(self):
        # 人決定給非組長刪別人的註記（plan 照覆寫授予）：第 4 項不再說「不是組長∧劃記」，改由第 7 項驗範圍
        self.users["member"]["effective"].add(DOA)
        self.users["member"]["apiScopes"][DOA] = OWN
        self.assertEqual(self.failed(), {"4"})
        self.assertEqual(self.failed({"member": {DOA: OWN}}), set())

    def test_allocator_without_belonging_is_noted_not_failed(self):
        # plan 列異常交給人決定的情況：verify 只列註記、不算不過
        self.users["wu"] = user("wu", [AD, AF, TO_TAICHUNG, FOR_TAICHUNG], scopes={AD: TAICHUNG, AF: TAICHUNG})
        checks = self.check()
        self.assertEqual({k for k, c in checks.items() if not c["ok"]}, set())
        self.assertTrue(any("沒有歸屬" in n for n in checks["5"]["notes"]))
        self.assertEqual(checks["5"]["allocators"], [{"userId": "wu", "name": "吳岱芸", EBM: None}])
        # 除非 --overrides 說要給：沒有寫入 → 第 7 項不過
        self.assertEqual(self.failed({"wu": {EBM: TAICHUNG}}), {"7"})

    def test_leader_who_is_also_allocator_is_noted_on_check_5(self):
        self.users["leader"]["effective"].add(TO_TAICHUNG)          # 組長又是分配人員：plan 列異常
        checks = self.check()
        self.assertTrue(checks["5"]["ok"])
        self.assertTrue(any("組長又是分配人員" in n for n in checks["5"]["notes"]))

    def test_out_of_service_users_are_not_checked(self):
        # 名冊上停用的人：plan 列異常不寫，verify 第 1、3、4、5 項也不查（以前第 4、5 項會不過）
        self.roster = bf.Roster([staff("leader", "47575385", "審1"), staff("member", "47575385", "審1"),
                                 staff("wu", "47575385", "分配", name="吳岱芸", active=False),
                                 staff("old", "47575385", "審1", active=False)])
        self.users["wu"]["apiScopes"] = {}
        self.users["old"] = user("old", [ASM, MH, EBM, GA], scopes={EBM: OWN, GA: OWN})   # 組長∧劃記，但已停用、沒授予
        endpoint = self.endpoint()
        checks = self.check(endpoint=endpoint)
        self.assertEqual({k for k, c in checks.items() if not c["ok"]}, set())
        self.assertTrue(any("不在名冊或已停用" in n for n in checks["5"]["notes"]))

    def test_overrides_for_other_permissions_or_unknown_users_stop_like_plan(self):
        # 寫錯的覆寫（沒掃到的人、補範圍以外的權限）不默默略過：verify 跟 plan 一樣直接停
        for overrides, expected in [({"ghost": {GA: OWN}}, "ghost"),
                                    ({"leader": {bf.MANAGER_DASHBOARD: [{"type": ORG, "kind": "company"}]}}, bf.MANAGER_DASHBOARD)]:
            with self.assertRaises(bf.Fatal) as raised:
                self.check(overrides)
            self.assertIn(expected, str(raised.exception))
            with self.assertRaises(bf.Fatal):
                bf.build_plan(self.users, self.roster, overrides, CATALOG)
        # 寫對的照常（分配、負責的所也是補範圍的權限）
        self.assertEqual(self.failed({"leader": {GA: None}}), set())
        self.assertEqual(self.failed({"wu": {AD: TAICHUNG, AF: TAICHUNG}}), set())

    def test_each_check_catches_its_problem(self):
        endpoint = self.endpoint()
        self.users["member"]["apiScopes"] = {}                                           # 1 範圍化權限沒範圍、3 看註記不是自己的組
        self.users["leader"]["apiScopes"][EBM] = [{"type": ORG, "kind": "departments", "values": ["47575385/審9"]}]  # 2
        self.users["leader"]["effective"].discard(DOA)                                    # 4
        self.users["wu"]["apiScopes"][EBM] = [{"type": ORG, "kind": "ownFirm"}]           # 5
        self.users["wu"]["apiScopes"][AD] = COMPANY                                       # 8
        self.users["wu"]["effective"].discard(AF)                                         # 9
        failed = {c["name"][:1] for c in bf.verify_state(self.users, self.roster, CATALOG, endpoint) if not c["ok"]}
        self.assertEqual(failed, {"1", "2", "3", "4", "5", "6", "8", "9"})

    def test_check_8_allocation_scope_equals_allocate_to_firms(self):
        # 範圍不對 → 不過
        self.users["wu"]["apiScopes"][AD] = TAICHUNG_TAIPEI
        self.assertEqual(self.failed(), {"8"})
        # 多所：範圍＝聯集就過
        self.users["wu"]["effective"].add(TO_TAIPEI)
        self.assertEqual(self.failed(), {"5"})   # 歸屬也要是聯集（第 5 項）
        self.users["wu"]["apiScopes"][EBM] = TAICHUNG_TAIPEI
        self.assertEqual(self.failed(), set())
        # 覆寫為準：第 8 項只列註記，改由第 7 項比
        checks = self.check({"wu": {AD: TAICHUNG_TAIPEI}})
        self.assertTrue(checks["8"]["ok"])
        self.assertTrue(any("--overrides" in n for n in checks["8"]["notes"]))
        self.assertEqual(self.failed({"wu": {AD: COMPANY}}), {"7"})

    def test_check_8_rules_without_target_are_notes(self):
        # 有 AllocateTo<所>、沒有分配：plan 列異常，這裡只列註記
        self.users["member"]["effective"].add(TO_TAIPEI)
        checks = self.check()
        self.assertTrue(checks["8"]["ok"])
        self.assertTrue(any("member" in n and "沒有分配" in n for n in checks["8"]["notes"]))
        # 有分配、沒有任何 AllocateTo<所>：只列註記；有範圍就過，沒有範圍第 1 項不過
        self.users["member"]["effective"] = {MH, GA, AD}
        self.users["member"]["apiScopes"][AD] = COMPANY
        checks = self.check()
        self.assertEqual({k for k, c in checks.items() if not c["ok"]}, set())
        self.assertTrue(any("member" in n and "沒有任何 AllocateTo" in n for n in checks["8"]["notes"]))
        del self.users["member"]["apiScopes"][AD]
        self.assertEqual(self.failed(), {"1"})

    def test_check_9_responsible_firm_holders_and_scope(self):
        # 有 AllocateFor<所> 卻沒有負責的所 → 不過
        self.users["wu"]["effective"].discard(AF)
        del self.users["wu"]["apiScopes"][AF]
        self.assertEqual(self.failed(), {"9"})
        # 範圍不對 → 不過
        self.users["wu"]["effective"].add(AF)
        self.users["wu"]["apiScopes"][AF] = [{"type": ORG, "kind": "ownFirm"}]
        self.assertEqual(self.failed(), {"9"})
        # 多所：範圍＝聯集就過
        self.users["wu"]["effective"].add(FOR_TAIPEI)
        self.users["wu"]["apiScopes"][AF] = TAICHUNG_TAIPEI
        self.assertEqual(self.failed(), set())
        # 覆寫為準
        self.users["wu"]["apiScopes"][AF] = [{"type": ORG, "kind": "ownFirm"}]
        self.assertEqual(self.failed({"wu": {AF: [{"type": ORG, "kind": "ownFirm"}]}}), set())
        self.assertEqual(self.failed({"wu": {AF: TAICHUNG}}), {"7"})

    def test_check_9_holder_without_allocate_for_firm_is_noted(self):
        self.users["member"]["effective"].add(AF)
        self.users["member"]["apiScopes"][AF] = TAICHUNG
        checks = self.check()
        self.assertEqual({k for k, c in checks.items() if not c["ok"]}, set())
        self.assertTrue(any("member" in n and "沒有任何 AllocateFor" in n for n in checks["9"]["notes"]))
        self.assertEqual([line["userId"] for line in checks["9"]["holders"]], ["member", "wu"])


class MainTests(unittest.TestCase):
    def run_main(self, argv, env):
        out, err = io.StringIO(), io.StringIO()
        saved = {k: os.environ.get(k) for k in env}
        os.environ.update({k: v for k, v in env.items() if v is not None})
        for k, v in env.items():
            if v is None:
                os.environ.pop(k, None)
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = bf.main(argv)
        finally:
            for k, v in saved.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v
        return code, out.getvalue() + err.getvalue()

    def test_apply_needs_token_plan_and_confirm_and_never_prints_token(self):
        secret = "local-test-token-should-not-appear"
        code, text = self.run_main(["apply", "--iam-base", "http://127.0.0.1:9"], {"IAM_ADMIN_API_TOKEN": None, "IAM_TOKEN": None})
        self.assertEqual(code, 2)
        self.assertIn("IAM_ADMIN_API_TOKEN", text)
        code, text = self.run_main(["apply", "--iam-base", "http://127.0.0.1:9", "--plan", "x.json"], {"IAM_ADMIN_API_TOKEN": secret})
        self.assertEqual(code, 2)
        self.assertIn("--confirm", text)
        self.assertNotIn(secret, text)

    def test_plan_needs_kdb_and_roster(self):
        code, text = self.run_main(["plan", "--iam-base", "http://127.0.0.1:9"], {"KDB_READ_URL": None})
        self.assertEqual(code, 2)
        self.assertIn("--kdb", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
