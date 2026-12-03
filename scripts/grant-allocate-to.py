#!/usr/bin/env python3
"""已停用：原本「依現有 AllocateFor<所> 持有者，一對一授予 AllocateTo<所>」（規格 2026-10-28 §E.1、T2）。

為什麼停用（docs/discussions/2026-11-25-scoped-permission-grant.md 第三階段、D13）：
- 它會把 AllocateTo<所> 加進角色；角色不能放範圍化的權限（D13），而「分配」改成 AssignDepartment 帶範圍
  （範圍＝可分到的所）、「負責的所」改成 AllocateFor 帶範圍，12 個 AllocateTo<所>／AllocateFor<所> 已停用、
  穩定後撤銷並從權限清單移除。
- 現在的轉換流程：scripts/backfill-grant-scopes.py（plan → apply → verify），補範圍與新授予都在那裡。

原本的程式在 git 歷史裡（這個檔案停用前的版本）。
"""
import sys

MESSAGE = (
    "grant-allocate-to.py 已停用：它會把 AllocateTo<所> 加進角色，跟「角色不能放範圍化的權限」（D13）衝突，\n"
    "而且 AllocateTo<所>／AllocateFor<所> 已由 AssignDepartment、AllocateFor 帶範圍取代。\n"
    "請改用 scripts/backfill-grant-scopes.py（預設 plan，不寫入；說明見檔案開頭）。\n"
    "設計：docs/discussions/2026-11-25-scoped-permission-grant.md（第三階段）。"
)


def main():
    print(MESSAGE, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
