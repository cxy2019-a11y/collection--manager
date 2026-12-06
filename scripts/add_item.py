#!/usr/bin/env python3
"""Collection manager: add, search, update and remove saved items.

Library lives in a directory holding library.json and INDEX.md.
Default library dir: ~/collections (override with COLLECTION_DIR env or --library-dir).
Add mode reads one JSON object from stdin.
"""
import argparse
import json
import os
import shutil
import sys
import unicodedata
from datetime import datetime
from urllib.parse import urlparse, parse_qsl, urlencode, urlunparse

TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "spm", "spm_id_from", "vd_source", "share_source", "share_medium",
    "share_plat", "share_session_id", "share_tag", "sharer_shareinfo",
    "fbclid", "gclid", "igshid", "igsh", "xsec_source", "xsec_token",
    "refer_flag", "from", "is_story_h5", "deep_link", "effect_id",
    "share_uid", "sec_uid", "share_id", "tt_from", "u_code", "anchor_id",
    "from_user_id", "share_user_id", "click_id", "msToken",
}


def normalize_url(url):
    url = (url or "").strip()
    if not url:
        return ""
    parts = urlparse(url)
    host = (parts.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    query = [(k, v) for k, v in parse_qsl(parts.query)
             if k.lower() not in TRACKING_PARAMS]
    path = parts.path.rstrip("/") or "/"
    rebuilt = urlunparse((parts.scheme.lower() or "https", host, path,
                          "", urlencode(query), ""))
    return unicodedata.normalize("NFC", rebuilt)


class LibraryError(Exception):
    """User-facing library problem (corrupt file, bad input, ...)."""


def read_stdin_json():
    """Parse one JSON object from stdin; friendly error instead of a crash."""
    raw = sys.stdin.read()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise LibraryError(
            "输入不是合法 JSON（第 %d 行第 %d 列：%s）。请检查输入后重试。"
            % (e.lineno, e.colno, e.msg))
    if not isinstance(data, dict):
        raise LibraryError("输入必须是单个 JSON 对象。")
    return data


def library_paths(library_dir):
    return (os.path.join(library_dir, "library.json"),
            os.path.join(library_dir, "INDEX.md"))


def _parse_library_text(text):
    data = json.loads(text)
    if not isinstance(data, list):
        raise ValueError("library.json 顶层不是数组")
    return data


def load_items(library_dir):
    path, _ = library_paths(library_dir)
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        text = f.read()
    try:
        items = _parse_library_text(text)
    except (json.JSONDecodeError, ValueError) as e:
        # Never crash on a corrupt library: preserve the bad file, then
        # fall back to the last good backup if one exists.
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        corrupt_copy = "%s.corrupt-%s" % (path, stamp)
        try:
            shutil.copyfile(path, corrupt_copy)
        except OSError:
            corrupt_copy = "(保存坏文件副本失败)"
        bak = path + ".bak"
        if os.path.exists(bak):
            try:
                with open(bak, encoding="utf-8") as f:
                    items = _parse_library_text(f.read())
                shutil.copyfile(bak, path)
                print("警告：library.json 已损坏（%s），坏文件存为 %s，"
                      "已从备份 library.json.bak 恢复 %d 条。"
                      % (e, corrupt_copy, len(items)), file=sys.stderr)
                return _validate_items(items)
            except (json.JSONDecodeError, ValueError, OSError):
                pass
        raise LibraryError(
            "library.json 已损坏且没有可用备份（坏文件已存为 %s）。"
            "可从收藏库页面的导出或快照人工恢复；恢复前不要入库新内容。"
            % corrupt_copy)
    return _validate_items(items)


def _validate_items(items):
    """Skip entries that are not objects or lack an id; never crash on them."""
    good, skipped = [], 0
    for item in items:
        if isinstance(item, dict) and isinstance(item.get("id"), int):
            good.append(item)
        else:
            skipped += 1
    if skipped:
        print("警告：跳过 %d 条格式不完整的收藏（缺 id 或不是对象）。"
              % skipped, file=sys.stderr)
    return good


def save_items(library_dir, items):
    os.makedirs(library_dir, exist_ok=True)
    path, index_path = library_paths(library_dir)
    # Keep one backup of the last good library before overwriting it.
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                _parse_library_text(f.read())
            shutil.copyfile(path, path + ".bak")
        except (json.JSONDecodeError, ValueError, OSError):
            pass
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    write_index(index_path, items)


def write_index(index_path, items):
    lines = ["# 我的收藏库", "",
             "共 %d 条。由收藏管家自动维护，按主题分组，最新在前。" % len(items),
             ""]
    topics = {}
    for item in items:
        topics.setdefault(item.get("topic") or "其他", []).append(item)
    for topic in sorted(topics):
        group = sorted(topics[topic], key=lambda i: i.get("saved_at", ""),
                       reverse=True)
        lines.append("## %s（%d）" % (topic, len(group)))
        lines.append("")
        for item in group:
            title = item.get("title") or item.get("url")
            meta = " · ".join(x for x in [
                item.get("nature", ""), item.get("media_type", ""),
                item.get("purpose", ""), item.get("status", "")] if x)
            if item.get("quality") and item["quality"] != "通过":
                meta += " · 质量：%s" % item["quality"]
            if item.get("expires_at") and \
                    item["expires_at"] < datetime.now().strftime("%Y-%m-%d"):
                meta += " · 已过期"
            if item.get("expires_at"):
                meta += " · 到期：%s" % item["expires_at"]
            if item.get("fetch_level") and item["fetch_level"] != "完整":
                meta += " · 内容：%s" % item["fetch_level"]
            if item.get("snapshot"):
                meta += " · 有快照"
            if item.get("asset"):
                meta += " · 含原图"
            lines.append("- [%s](%s)" % (title, item.get("url", "")))
            if meta:
                lines.append("  - %s" % meta)
            if item.get("summary"):
                lines.append("  - %s" % item["summary"])
            if item.get("intent"):
                intent_line = "  - 为什么存：%s" % item["intent"]
                if item.get("project"):
                    intent_line += "（关联项目：%s）" % item["project"]
                lines.append(intent_line)
            parts = item.get("parts") or []
            if parts:
                lines.append("  - 合集共 %d 集：%s" % (
                    len(parts),
                    "；".join("%s（%s）" % (p.get("title", ""),
                                            p.get("duration", ""))
                              for p in parts[:50])))
            if item.get("progress"):
                lines.append("  - 学习进度：%s" % item["progress"])
            sources = item.get("sources") or []
            if len(sources) > 1:
                lines.append("  - 来源 %d 处：%s" % (
                    len(sources),
                    "、".join(s.get("platform", "") for s in sources)))
            if item.get("tags"):
                lines.append("  - 关键词：%s" % "、".join(item["tags"]))
        lines.append("")
    tmp = index_path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    os.replace(tmp, index_path)


def add_item(library_dir, data):
    items = load_items(library_dir)
    url = normalize_url(data.get("url", ""))
    if not url:
        return {"ok": False, "error": "missing url"}
    for item in items:
        if item.get("url_normalized") == url:
            return {"ok": False, "duplicate": True, "id": item["id"],
                    "title": item.get("title", "")}
    fingerprint = content_fingerprint(data.get("title", ""),
                                      data.get("author", ""))
    if fingerprint:
        for item in items:
            if content_fingerprint(item.get("title", ""),
                                   item.get("author", "")) == fingerprint:
                return {"ok": False, "duplicate_content": True,
                        "id": item["id"], "title": item.get("title", "")}
    new_id = max([i["id"] for i in items], default=0) + 1
    item = {
        "id": new_id,
        "title": data.get("title", "").strip(),
        "author": data.get("author", "").strip(),
        "platform": data.get("platform", "").strip(),
        "url": data.get("url", "").strip(),
        "url_normalized": url,
        "media_type": data.get("media_type", "其他"),
        "nature": data.get("nature", ""),
        "topic": data.get("topic", "其他"),
        "purpose": data.get("purpose", ""),
        "intent": data.get("intent", "").strip(),
        "project": data.get("project", "").strip(),
        "parts": data.get("parts", []),
        "progress": data.get("progress", "").strip(),
        "sources": [{"platform": data.get("platform", "").strip(),
                     "url": data.get("url", "").strip()}],
        "status": data.get("status", "未看"),
        "quality": data.get("quality", "通过"),
        "fetch_level": data.get("fetch_level", "完整"),
        "expires_at": data.get("expires_at", ""),
        "summary": data.get("summary", "").strip(),
        "tags": [t.strip() for t in data.get("tags", []) if t.strip()],
        "cover": data.get("cover", "").strip(),
        "asset": data.get("asset", "").strip(),
        "saved_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }
    if item.get("asset"):
        os.makedirs(os.path.join(library_dir, "assets"), exist_ok=True)
    snapshot_text = data.get("snapshot_text", "").strip()
    if snapshot_text:
        item["snapshot"] = write_snapshot(library_dir, new_id, item,
                                          snapshot_text)
    items.append(item)
    save_items(library_dir, items)
    return {"ok": True, "id": new_id, "title": item["title"],
            "topic": item["topic"]}


def content_fingerprint(title, author):
    def clean(text):
        text = (text or "").lower()
        return "".join(ch for ch in text
                       if ch.isalnum() or "一" <= ch <= "鿿")
    t = clean(title)
    if len(t) < 6:
        return ""
    return t + "|" + clean(author)


def write_snapshot(library_dir, item_id, item, body):
    snap_dir = os.path.join(library_dir, "snapshots")
    os.makedirs(snap_dir, exist_ok=True)
    rel = "snapshots/%d.md" % item_id
    header = "\n".join([
        "# %s" % (item.get("title") or "无标题"),
        "",
        "- 作者：%s" % item.get("author", ""),
        "- 平台：%s" % item.get("platform", ""),
        "- 原链接：%s" % item.get("url", ""),
        "- 收藏时间：%s" % item.get("saved_at", ""),
        "- 内容完整度：%s" % item.get("fetch_level", "完整"),
        "",
        "---",
        "",
    ])
    with open(os.path.join(library_dir, rel), "w", encoding="utf-8") as f:
        f.write(header + body.strip() + "\n")
    return rel


def update_item(library_dir, target_id, **fields):
    items = load_items(library_dir)
    for item in items:
        if item.get("id") == target_id:
            item.update(fields)
            save_items(library_dir, items)
            return {"ok": True, "id": target_id, **fields}
    return {"ok": False, "error": "id not found"}


def merge_topic(library_dir, old, new):
    items = load_items(library_dir)
    changed = 0
    for item in items:
        if (item.get("topic") or "其他") == old:
            item["topic"] = new
            changed += 1
    if changed:
        save_items(library_dir, items)
    return {"ok": True, "from": old, "to": new, "changed": changed}


def search_items(library_dir, keyword):
    items = load_items(library_dir)
    kw = keyword.lower()
    hits = []
    for item in items:
        haystack = " ".join([
            item.get("title", ""), item.get("summary", ""),
            item.get("topic", ""), item.get("platform", ""),
            item.get("nature", ""), item.get("media_type", ""),
            item.get("purpose", ""), item.get("intent", ""),
            item.get("project", ""),
            " ".join(item.get("tags", []))]).lower()
        if kw in haystack:
            hits.append(item)
    return hits


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--library-dir",
                        default=os.environ.get("COLLECTION_DIR", os.path.expanduser("~/collections")))
    parser.add_argument("--search")
    parser.add_argument("--set-status", nargs=2, metavar=("ID", "STATUS"))
    parser.add_argument("--set-topic", nargs=2, metavar=("ID", "TOPIC"))
    parser.add_argument("--set-intent", nargs=2, metavar=("ID", "TEXT"))
    parser.add_argument("--set-notes", nargs=2, metavar=("ID", "TEXT"))
    parser.add_argument("--merge-topic", nargs=2, metavar=("OLD", "NEW"))
    parser.add_argument("--archive", type=int, metavar="ID")
    parser.add_argument("--snapshot", type=int, metavar="ID")
    parser.add_argument("--add-source", type=int, metavar="ID")
    parser.add_argument("--reject", action="store_true")
    parser.add_argument("--stats", action="store_true")
    parser.add_argument("--remove", type=int)
    parser.add_argument("--list", action="store_true")
    args = parser.parse_args()

    if args.search is not None:
        hits = search_items(args.library_dir, args.search)
        print(json.dumps({"count": len(hits), "items": hits},
                         ensure_ascii=False, indent=2))
        return
    if args.list:
        items = load_items(args.library_dir)
        print(json.dumps({"count": len(items), "items": items},
                         ensure_ascii=False, indent=2))
        return
    if args.set_status:
        items = load_items(args.library_dir)
        target = int(args.set_status[0])
        for item in items:
            if item["id"] == target:
                item["status"] = args.set_status[1]
                save_items(args.library_dir, items)
                print(json.dumps({"ok": True, "id": target,
                                  "status": item["status"]},
                                 ensure_ascii=False))
                return
        print(json.dumps({"ok": False, "error": "id not found"},
                         ensure_ascii=False))
        return
    if args.snapshot:
        items = load_items(args.library_dir)
        for item in items:
            if item["id"] == args.snapshot:
                body = sys.stdin.read()
                item["snapshot"] = write_snapshot(args.library_dir,
                                                  args.snapshot, item, body)
                save_items(args.library_dir, items)
                print(json.dumps({"ok": True, "id": args.snapshot,
                                  "snapshot": item["snapshot"]},
                                 ensure_ascii=False))
                return
        print(json.dumps({"ok": False, "error": "id not found"},
                         ensure_ascii=False))
        return
    if args.add_source:
        items = load_items(args.library_dir)
        for item in items:
            if item["id"] == args.add_source:
                data = read_stdin_json()
                new_url = normalize_url(data.get("url", ""))
                sources = item.setdefault("sources", [])
                if any(normalize_url(s.get("url", "")) == new_url
                       for s in sources):
                    print(json.dumps({"ok": True, "id": args.add_source,
                                      "note": "source already present"},
                                     ensure_ascii=False))
                    return
                sources.append({"platform": data.get("platform", ""),
                                "url": data.get("url", "")})
                save_items(args.library_dir, items)
                print(json.dumps({"ok": True, "id": args.add_source,
                                  "sources": len(sources)},
                                 ensure_ascii=False))
                return
        print(json.dumps({"ok": False, "error": "id not found"},
                         ensure_ascii=False))
        return
    if args.reject:
        data = read_stdin_json()
        path = os.path.join(args.library_dir, "rejected.json")
        rejected = []
        if os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, list):
                    rejected = loaded
            except (json.JSONDecodeError, OSError):
                print("警告：rejected.json 已损坏，已从空清单重新开始。",
                      file=sys.stderr)
                rejected = []
        entry = {
            "title": data.get("title", ""),
            "author": data.get("author", ""),
            "platform": data.get("platform", ""),
            "url": data.get("url", ""),
            "reason": data.get("reason", ""),
            "rejected_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        }
        rejected.append(entry)
        os.makedirs(args.library_dir, exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(rejected, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        md_path = os.path.join(args.library_dir, "REJECTED.md")
        lines = ["# 过滤清单（被质量审核拦下的收藏）", "",
                 "共 %d 条。想恢复哪条，跟管家说一声即可入库。" % len(rejected),
                 ""]
        for e in reversed(rejected):
            lines.append("- [%s](%s)" % (e["title"] or e["url"], e["url"]))
            lines.append("  - %s · %s · 拦下时间 %s" % (
                e["platform"], e["reason"], e["rejected_at"]))
        with open(md_path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        print(json.dumps({"ok": True, "rejected_total": len(rejected)},
                         ensure_ascii=False))
        return
    if args.set_topic:
        print(json.dumps(update_item(args.library_dir,
                                     int(args.set_topic[0]),
                                     topic=args.set_topic[1]),
                         ensure_ascii=False))
        return
    if args.set_intent:
        print(json.dumps(update_item(args.library_dir,
                                     int(args.set_intent[0]),
                                     intent=args.set_intent[1]),
                         ensure_ascii=False))
        return
    if args.set_notes:
        print(json.dumps(update_item(args.library_dir,
                                     int(args.set_notes[0]),
                                     notes=args.set_notes[1]),
                         ensure_ascii=False))
        return
    if args.merge_topic:
        print(json.dumps(merge_topic(args.library_dir, args.merge_topic[0],
                                     args.merge_topic[1]),
                         ensure_ascii=False))
        return
    if args.archive:
        print(json.dumps(update_item(args.library_dir, args.archive,
                                     status="已归档"),
                         ensure_ascii=False))
        return
    if args.stats:
        items = load_items(args.library_dir)
        total = len(items)
        by_status = {}
        by_topic = {}
        stale = 0
        now = datetime.now()
        for item in items:
            by_status[item.get("status", "未看")] = \
                by_status.get(item.get("status", "未看"), 0) + 1
            by_topic[item.get("topic", "其他")] = \
                by_topic.get(item.get("topic", "其他"), 0) + 1
            if item.get("status", "未看") == "未看" and item.get("saved_at"):
                try:
                    saved = datetime.strptime(item["saved_at"], "%Y-%m-%d %H:%M")
                    if (now - saved).days >= 30:
                        stale += 1
                except ValueError:
                    pass
        digested = by_status.get("已看", 0) + by_status.get("已用", 0)
        today = now.strftime("%Y-%m-%d")
        expired = sum(1 for i in items
                      if i.get("expires_at") and i["expires_at"] < today)
        print(json.dumps({
            "total": total, "by_status": by_status, "by_topic": by_topic,
            "digested": digested,
            "digest_rate": round(digested / total, 2) if total else 0,
            "stale_unseen_30d": stale, "expired": expired},
            ensure_ascii=False, indent=2))
        return
    if args.remove:
        items = load_items(args.library_dir)
        kept = [i for i in items if i.get("id") != args.remove]
        if len(kept) == len(items):
            print(json.dumps({"ok": False, "error": "id not found"},
                             ensure_ascii=False))
            return
        save_items(args.library_dir, kept)
        print(json.dumps({"ok": True, "removed": args.remove},
                         ensure_ascii=False))
        return

    data = read_stdin_json()
    result = add_item(args.library_dir, data)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except LibraryError as e:
        print(json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False))
        sys.exit(2)
