#!/usr/bin/env python3
"""scripts/grant-allocate-to.py 已停用：不論帶什麼參數都拒絕執行（exit 2）、不連任何伺服器，並指向新的流程。

執行：python3 scripts/test_grant_allocate_to.py
"""
import contextlib
import importlib.util
import io
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
spec = importlib.util.spec_from_file_location("grant_allocate_to", os.path.join(HERE, "grant-allocate-to.py"))
script = importlib.util.module_from_spec(spec)
spec.loader.exec_module(script)


class RetiredScriptTests(unittest.TestCase):
    def run_with(self, argv):
        err = io.StringIO()
        old_argv = sys.argv
        sys.argv = ["grant-allocate-to.py"] + argv
        try:
            with contextlib.redirect_stderr(err):
                code = script.main()
        finally:
            sys.argv = old_argv
        return code, err.getvalue()

    def test_refuses_dry_run_and_apply(self):
        for argv in ([], ["--base", "http://127.0.0.1:9", "--apply"]):
            code, err = self.run_with(argv)
            self.assertEqual(code, 2)
            self.assertIn("已停用", err)
            self.assertIn("backfill-grant-scopes.py", err)

    def test_has_no_network_client_left(self):
        # 停用後不該還留著能寫入的程式（例如加權限進角色的請求）。
        self.assertFalse(hasattr(script, "Client"))
        self.assertFalse(hasattr(script, "plan_firm"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
