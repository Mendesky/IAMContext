#!/usr/bin/env python3
"""反查投影 IAM_PermissionGrantScopeHolders 重建前的分區 stream 清理（部署說明：docs/integration/2026-11-26-grant-scope-api.md「部署」）。

這支投影以 userId 分區（partitionBy），每個分區有自己的 checkpoint stream：
  $projections-IAM_PermissionGrantScopeHolders-<userId>-checkpoint
DELETE /projection/...?deleteStateStream=true&deleteCheckpointStream=true&deleteEmittedStreams=true 不會刪這些 stream；
刪掉重建後，新的投影寫第一個 checkpoint 時會 Faulted：
  Multiple projections emitting to the same stream detected. Stream: '$projections-IAM_PermissionGrantScopeHolders-<userId>-checkpoint'
重建前要先把舊的分區 stream 刪掉。分區的 userId 從 $ce-IAMEmployeeAccess 掃出來（事件 body 的 userId；沒有 userId 的事件
進 _none 分區）；每個分區檢查三條：<userId>-checkpoint、<userId>-result、<userId>（本機 2117 只看過 -checkpoint，另外兩條保險起見一起查）。

兩個模式：
  預設（唯讀）：列出現在還在的分區 stream 數量。投影在跑時，這些是它自己的 checkpoint，有是正常的。
  --delete：軟刪除列出的 stream（DELETE /streams/<stream>，不是 hard delete）。投影本身要已經刪除
            （GET /projection/IAM_PermissionGrantScopeHolders 回 404）才會做，否則直接停（結束碼 2）；
            刪完重查一次，還有剩就結束碼 1。

只用 Python 3 標準函式庫，讀 KurrentDB 的 HTTP API（AtomPub）。帳密只從環境變數讀，不印出。
  --kdb 或 KDB_URL        KurrentDB HTTP 位址（例如本機 http://localhost:2113）
  KDB_USER、KDB_PASSWORD  KurrentDB 帳密（選填；讀寫 $projections- 開頭的 stream 通常要管理員）
  --out FILE              另外把清單寫成 JSON（每筆 stream、所屬的 userId）

用法：
  python3 scripts/grant-scope-holders-partition-streams.py --kdb URL
  python3 scripts/grant-scope-holders-partition-streams.py --kdb URL --delete

結束碼：0 完成；1 --delete 有刪不掉或刪完還在的；2 參數、連線、讀取錯誤，或 --delete 時投影還在。
"""
import argparse
import base64
import collections
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

PROJECTION = "IAM_PermissionGrantScopeHolders"
SOURCE = "$ce-IAMEmployeeAccess"
# 投影 partitionBy：沒有 userId（或不是非空字串）的事件進這個分區。
NONE_PARTITION = "_none"
SUFFIXES = ("-checkpoint", "-result", "")


class Fatal(Exception):
    pass


class Kdb:
    def __init__(self, base, user, password, timeout):
        self.base = base.rstrip("/")
        self.timeout = timeout
        self.auth = {}
        if user:
            self.auth["Authorization"] = "Basic " + base64.b64encode(("%s:%s" % (user, password or "")).encode()).decode()

    def request(self, method, path_or_url, accept="application/vnd.eventstore.atom+json"):
        """stream 用 AtomPub（預設）；/projection/ 端點要 application/json（AtomPub 會回 406）。"""
        url = path_or_url if path_or_url.startswith("http") else self.base + path_or_url
        req = urllib.request.Request(url, method=method, headers=dict(self.auth, Accept=accept))
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                body = resp.read()
                return resp.status, json.loads(body) if body else None
        except urllib.error.HTTPError as e:
            return e.code, None
        except (urllib.error.URLError, OSError, ValueError) as e:
            raise Fatal("KurrentDB %s %s 失敗：%s" % (method, urllib.parse.urlsplit(url).path, e))


def stream_path(stream, tail=""):
    return "/streams/%s%s" % (urllib.parse.quote(stream, safe=""), tail)


def with_embed(url):
    """AtomPub 的 previous 連結不會保留 embed 參數，每一頁都要重新加上 embed=tryharder（才拿得到 link 指向的事件內容）。"""
    parts = urllib.parse.urlsplit(url)
    query = [(k, v) for k, v in urllib.parse.parse_qsl(parts.query, keep_blank_values=True) if k != "embed"]
    query.append(("embed", "tryharder"))
    return urllib.parse.urlunsplit(parts._replace(query=urllib.parse.urlencode(query)))


def scan_entries(kdb, stream, page_size=500, max_pages=1000000):
    """依序讀完整條 stream（forward），回傳 AtomPub entries；stream 不存在回空清單。"""
    url = with_embed(kdb.base + stream_path(stream, "/0/forward/%d" % page_size))
    entries, seen = [], set()
    for _ in range(max_pages):
        if url in seen:
            raise Fatal("AtomPub 分頁繞回同一頁：%s" % url)
        seen.add(url)
        status, page = kdb.request("GET", url)
        if status == 404:
            return entries
        if status != 200 or not isinstance(page, dict):
            raise Fatal("讀 %s 回 HTTP %s" % (stream, status))
        batch = page.get("entries") or []
        entries.extend(batch)
        previous = next((link.get("uri") for link in page.get("links") or [] if link.get("relation") == "previous"), None)
        if not batch or page.get("headOfStream") or not previous:
            return entries
        url = with_embed(previous)
    raise Fatal("AtomPub 分頁超過上限")


def partition_keys(entries):
    """投影的分區：事件 body 的 userId（非空字串）；其他（含讀不出原始事件的 link）歸 _none。回傳 (排序後的分區, 讀不出內容的筆數)。"""
    keys, unreadable = {NONE_PARTITION}, 0
    for entry in entries:
        data = entry.get("data")
        try:
            body = json.loads(data) if isinstance(data, str) else data
        except ValueError:
            body = None
        if not isinstance(body, dict):
            unreadable += 1
            continue
        user_id = body.get("userId")
        if isinstance(user_id, str) and user_id:
            keys.add(user_id)
    return sorted(keys), unreadable


def partition_streams(key):
    """這個分區可能留下的 stream：[(後綴, stream)]。"""
    return [(suffix, "$projections-%s-%s%s" % (PROJECTION, key, suffix)) for suffix in SUFFIXES]


def last_event_version(kdb, stream):
    """stream 最後一筆事件的 $v（寫入的投影的版本標記），沒有事件回 None。stream 不存在、已刪除回 False。"""
    status, page = kdb.request("GET", stream_path(stream, "/head/backward/1?embed=tryharder"))
    if status in (404, 410):
        return False
    if status != 200 or not isinstance(page, dict):
        raise Fatal("讀 %s 回 HTTP %s" % (stream, status))
    entries = page.get("entries") or []
    if not entries:
        return False
    try:
        meta = json.loads(entries[0].get("metaData") or "{}")
    except ValueError:
        meta = {}
    return meta.get("$v") if isinstance(meta, dict) else None


def inventory(kdb, keys, workers=8):
    """回傳還在的分區 stream：[{"userId", "suffix", "stream", "v"}]。"""
    targets = [(key, suffix, stream) for key in keys for suffix, stream in partition_streams(key)]
    with ThreadPoolExecutor(workers) as pool:
        versions = list(pool.map(lambda target: last_event_version(kdb, target[2]), targets))
    return [{"userId": key, "suffix": suffix, "stream": stream, "v": v}
            for (key, suffix, stream), v in zip(targets, versions) if v is not False]


def summarize(found):
    """（依後綴的條數, 依寫入的投影（$v 第一段）的條數）。"""
    by_suffix = collections.Counter(row["suffix"] or "(無後綴)" for row in found)
    by_projection = collections.Counter((row["v"] or "?").split(":")[0] for row in found)
    return by_suffix, by_projection


def projection_exists(kdb):
    status, _ = kdb.request("GET", "/projection/%s" % PROJECTION, accept="application/json")
    if status == 404:
        return False
    if status == 200:
        return True
    raise Fatal("查投影 %s 回 HTTP %s" % (PROJECTION, status))


def soft_delete(kdb, rows, workers=8):
    """軟刪除每條 stream，回傳刪不掉的 [(stream, HTTP 狀態)]。已經不存在（404、410）算完成。"""
    def delete(row):
        status, _ = kdb.request("DELETE", stream_path(row["stream"]))
        return row["stream"], status
    with ThreadPoolExecutor(workers) as pool:
        results = list(pool.map(delete, rows))
    return [(stream, status) for stream, status in results if not (200 <= status < 300 or status in (404, 410))]


def main(argv=None, make_kdb=Kdb):
    parser = argparse.ArgumentParser(description="IAM_PermissionGrantScopeHolders 分區 stream 盤點／清理（預設唯讀）")
    parser.add_argument("--kdb", default=os.environ.get("KDB_URL"), help="KurrentDB HTTP 位址（或環境變數 KDB_URL）")
    parser.add_argument("--delete", action="store_true", help="軟刪除列出的 stream（投影要已刪除）")
    parser.add_argument("--out", help="把清單寫成 JSON")
    parser.add_argument("--timeout", type=float, default=30)
    args = parser.parse_args(argv)
    if not args.kdb:
        print("要指定 --kdb 或 KDB_URL", file=sys.stderr)
        return 2
    kdb = make_kdb(args.kdb, os.environ.get("KDB_USER"), os.environ.get("KDB_PASSWORD"), args.timeout)
    try:
        exists = projection_exists(kdb)
        if args.delete and exists:
            print("投影 %s 還在（含刪除中）：先停用、刪除，等 GET /projection/%s 回 404 再清分區 stream" % (PROJECTION, PROJECTION),
                  file=sys.stderr)
            return 2
        keys, unreadable = partition_keys(scan_entries(kdb, SOURCE))
        found = inventory(kdb, keys)
        by_suffix, by_projection = summarize(found)
        print("投影 %s：%s" % (PROJECTION, "存在" if exists else "不存在"))
        print("%s 分區（userId＋_none）%d 個；讀不出內容的 link %d 筆（不算分區）" % (SOURCE, len(keys), unreadable))
        print("還在的分區 stream %d 條：%s；寫入的投影（$v 第一段）：%s" % (len(found), dict(by_suffix), dict(by_projection)))
        if args.out:
            with open(args.out, "w", encoding="utf-8") as f:
                json.dump(found, f, ensure_ascii=False, indent=1)
            print("清單寫到 %s" % args.out)
        if not args.delete:
            return 0
        failed = soft_delete(kdb, found)
        for stream, status in failed[:10]:
            print("刪不掉 %s：HTTP %s" % (stream, status), file=sys.stderr)
        remaining = inventory(kdb, keys)
        print("軟刪除 %d 條，失敗 %d 條；重查還在的 %d 條" % (len(found), len(failed), len(remaining)))
        return 1 if failed or remaining else 0
    except Fatal as e:
        print(str(e), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
