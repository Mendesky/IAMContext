#!/usr/bin/env python3
"""scripts/grant-scope-holders-partition-streams.py 的測試：不連 KurrentDB（假的 HTTP）。

執行：python3 scripts/test_grant_scope_holders_partition_streams.py
"""
import contextlib
import importlib.util
import io
import json
import os
import unittest
import urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("grant_scope_holders_partition_streams",
                                              os.path.join(HERE, "grant-scope-holders-partition-streams.py"))
script = importlib.util.module_from_spec(spec)
spec.loader.exec_module(script)

PREFIX = "$projections-IAM_PermissionGrantScopeHolders-"


def entry(body):
    return {"data": json.dumps(body) if body is not None else None}


class FakeKdb:
    """$ce-IAMEmployeeAccess 一頁、投影存不存在、哪些 stream 還在；記下每個請求。"""

    def __init__(self, ce_entries, streams, projection_exists, delete_status=None):
        self.base = "http://kdb.test"
        self.ce_entries = ce_entries
        self.streams = set(streams)
        self.projection_exists = projection_exists
        self.delete_status = delete_status or {}
        self.calls = []

    def request(self, method, path_or_url, accept="application/vnd.eventstore.atom+json"):
        path = urllib.parse.urlsplit(path_or_url).path if path_or_url.startswith("http") else path_or_url.split("?")[0]
        self.calls.append((method, path))
        if path == "/projection/IAM_PermissionGrantScopeHolders":
            assert accept == "application/json"
            return (200, {"status": "Running"}) if self.projection_exists else (404, None)
        assert path.startswith("/streams/"), path
        stream = urllib.parse.unquote(path[len("/streams/"):].split("/")[0])
        if method == "DELETE":
            status = self.delete_status.get(stream, 204)
            if status == 204:
                self.streams.discard(stream)
            return status, None
        if stream == "$ce-IAMEmployeeAccess":
            return 200, {"entries": self.ce_entries, "headOfStream": True, "links": []}
        if stream in self.streams:
            return 200, {"entries": [{"metaData": json.dumps({"$v": "114:-1:8:4"})}]}
        return 404, None


def run(fake, argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = script.main(["--kdb", "http://kdb.test"] + argv, make_kdb=lambda *args: fake)
    return code, out.getvalue(), err.getvalue()


def deletes(fake):
    return sorted(urllib.parse.unquote(path[len("/streams/"):]) for method, path in fake.calls if method == "DELETE")


CE = [entry({"userId": "u1"}), entry({"userId": "u2"}), entry({"userId": ""}), entry({"employeeAccessId": "x"}), entry(None)]
LEFTOVERS = [PREFIX + "u1-checkpoint", PREFIX + "u2-checkpoint", PREFIX + "_none-checkpoint", PREFIX + "u2-result"]


class PartitionTests(unittest.TestCase):
    def test_partitions_are_user_ids_plus_none(self):
        keys, unreadable = script.partition_keys(CE)
        self.assertEqual(keys, ["_none", "u1", "u2"])
        self.assertEqual(unreadable, 1)

    def test_partition_streams_cover_checkpoint_result_and_bare(self):
        self.assertEqual(script.partition_streams("u1"), [
            ("-checkpoint", PREFIX + "u1-checkpoint"), ("-result", PREFIX + "u1-result"), ("", PREFIX + "u1"),
        ])


class ModeTests(unittest.TestCase):
    def test_read_only_by_default(self):
        fake = FakeKdb(CE, LEFTOVERS, projection_exists=True)
        code, out, _ = run(fake, [])
        self.assertEqual(code, 0)
        self.assertEqual(deletes(fake), [])
        self.assertIn("還在的分區 stream 4 條", out)

    def test_delete_refused_while_projection_exists(self):
        fake = FakeKdb(CE, LEFTOVERS, projection_exists=True)
        code, _, err = run(fake, ["--delete"])
        self.assertEqual(code, 2)
        self.assertEqual(deletes(fake), [])
        self.assertIn("404", err)
        # 投影還在就停，不掃 $ce、不查分區 stream
        self.assertEqual([path for _, path in fake.calls], ["/projection/IAM_PermissionGrantScopeHolders"])

    def test_delete_soft_deletes_leftovers_after_projection_is_gone(self):
        fake = FakeKdb(CE, LEFTOVERS + ["unrelated-stream"], projection_exists=False)
        code, out, _ = run(fake, ["--delete"])
        self.assertEqual(code, 0)
        self.assertEqual(deletes(fake), sorted(LEFTOVERS))
        self.assertEqual(fake.streams, {"unrelated-stream"})
        self.assertIn("重查還在的 0 條", out)

    def test_delete_failure_exits_1(self):
        fake = FakeKdb(CE, LEFTOVERS, projection_exists=False, delete_status={PREFIX + "u1-checkpoint": 500})
        code, out, err = run(fake, ["--delete"])
        self.assertEqual(code, 1)
        self.assertIn("刪不掉", err)
        self.assertIn("重查還在的 1 條", out)

    def test_requires_kdb(self):
        err = io.StringIO()
        old = os.environ.pop("KDB_URL", None)
        try:
            with contextlib.redirect_stderr(err):
                self.assertEqual(script.main([], make_kdb=lambda *args: self.fail("不該連線")), 2)
        finally:
            if old is not None:
                os.environ["KDB_URL"] = old


if __name__ == "__main__":
    unittest.main()
