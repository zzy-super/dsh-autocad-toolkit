#!/usr/bin/env python3
"""Turn saved standards pages into a rows file for `standards-impact.py`.

The daily refresh reads two feeds and then needs one normalised row list:

    python scripts/standards-fetch-plan.py --since 2026-07-02 \
        --out tmp/today.json spc.txt openstd.txt
    python scripts/standards-impact.py tmp/today.json --since 2026-07-02 --record

Fuel file = the text saved by the web-read tool (token-guard full output). Both
shapes are understood:

* spc「N 项国家标准上线」页：标准号 / 中文名称 / **代替标准** / 发布日期 / 实施日期
* openstd 列表页：序号 / 标准号 / … / 标准名称 / 类别 / 状态 / 发布日期 / 实施日期

`--cache` with no file arguments auto-picks the newest two web_fetch dumps from
the token-guard cache directory. Parsing only: this script never touches the net.
"""
from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import sys

NUM = re.compile(r"(GB(?:/T)?|GB/Z|HG/T|NB/T|SH/T|TSG)\s*([\d.]+)-(\d{4})")
DATE = re.compile(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})$")
LINK = re.compile(r"\[([^\]]*)\]\((?:[^()]|\([^)]*\))*\)")
CJK = re.compile(r"[\u4e00-\u9fff]")
SOURCES = {"spc": "中国标准在线服务网", "openstd": "国家标准全文阅读"}


def cache_dir() -> pathlib.Path:
    return pathlib.Path(os.environ.get("USERPROFILE", ".")) / ".dsh" / "cache" / "token-guard"


def discover(n: int = 2) -> list[pathlib.Path]:
    files = sorted(cache_dir().glob("*web_fetch*.txt"), key=lambda p: p.stat().st_mtime, reverse=True)
    return files[:n]


def cells(line: str) -> list[str]:
    body = line.strip().strip("|")
    return [LINK.sub(r"\1", c).strip() for c in body.split("|")]


def normalise_date(value: str | None) -> str | None:
    if not value:
        return None
    m = DATE.match(value.strip())
    if not m:
        return None
    return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"


def number_of(cell: str) -> str | None:
    """GB/T 18475-2026 out of a table cell, tolerating leftover link debris."""
    clean = re.sub(r"\([^)]*\)", "", cell).replace(" ", "").strip()
    m = NUM.search(clean)
    if not m:
        return None
    return f"{m.group(1)} {m.group(2)}-{m.group(3)}"


def parse_file(path: pathlib.Path) -> tuple[str, list[dict]]:
    text = path.read_text(encoding="utf-8", errors="replace")
    label = next((key for key, marker in SOURCES.items() if marker in text), "unknown")
    rows = []
    for line in text.splitlines():
        if not line.strip().startswith("|"):
            continue
        cs = cells(line)
        if len(cs) < 3:
            continue
        number = next((n for n in (number_of(c) for c in cs[:3]) if n), None)
        if not number:
            continue
        name = next((c for c in cs if CJK.search(c) and not number_of(c)), "")
        replaces = []
        for cell in cs:
            for part in re.split(r"[,，、;；\s]+", cell):
                candidate = number_of(part)
                if candidate and candidate != number:
                    replaces.append(candidate)
        dates = [normalise_date(c) for c in cs if normalise_date(c)]
        rows.append({
            "number": number,
            "name": name,
            "replaces": replaces,
            "published": dates[0] if dates else None,
            "effective": dates[1] if len(dates) > 1 else None,
            "feed": label,
        })
    return label, rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Parse saved standards pages into rows JSON")
    ap.add_argument("files", nargs="*", help="saved page text files")
    ap.add_argument("--cache", action="store_true", help="pick the newest two web_fetch dumps")
    ap.add_argument("--since", help="keep rows published on/after this date (YYYY-MM-DD)")
    ap.add_argument("--out", default="tmp/today_rows.json", help="rows JSON to write")
    args = ap.parse_args(argv)

    paths = [pathlib.Path(p) for p in args.files]
    if args.cache or not paths:
        paths = discover()
        if not paths:
            print("no cached web_fetch dumps found", file=sys.stderr)
            return 2

    rows, feeds = [], {}
    for path in paths:
        if not path.exists():
            print(f"missing: {path}", file=sys.stderr)
            continue
        label, parsed = parse_file(path)
        feeds[label] = feeds.get(label, 0) + len(parsed)
        rows.extend(parsed)

    seen, unique = set(), []
    for row in rows:
        if row["number"] in seen:
            continue
        seen.add(row["number"])
        unique.append(row)

    if args.since:
        before = len(unique)
        unique = [r for r in unique if not r.get("published") or r["published"] >= args.since]
        print(f"增量过滤：{before} → {len(unique)} 行（published >= {args.since}）")

    out = pathlib.Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({
        "announcement": "日更双源：" + " + ".join(sorted(feeds)),
        "rows": unique,
    }, ensure_ascii=False, indent=1), encoding="utf-8")

    newest = max((r["published"] for r in unique if r.get("published")), default=None)
    print(f"解析 {len(rows)} 行 → 去重 {len(unique)} 行   newest published={newest}")
    print(f"来源: {feeds}   写入: {out}")
    return 0 if unique else 1


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    raise SystemExit(main())
