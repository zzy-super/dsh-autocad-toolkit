#!/usr/bin/env python3
"""Regenerate the tables in docs/STANDARDS.md from docs/standards.json.

    python scripts/standards-render.py            # rewrite the table + log regions
    python scripts/standards-render.py --check    # fail if the doc is out of date

The tables and the change log live between HTML-comment markers, so the prose in
STANDARDS.md stays hand-written while the rows always match the registry.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REGISTRY = ROOT / "docs" / "standards.json"
DOC = ROOT / "docs" / "STANDARDS.md"

CATEGORY_ORDER = [
    "制图基础", "紧固件", "传动密封", "压力容器", "材料焊接",
    "管道", "施工图规定", "仪表自控", "工艺系统", "阀门", "符号与制图", "装置安装",
]
TBL_BEGIN, TBL_END = "<!-- TABLES:BEGIN -->", "<!-- TABLES:END -->"
LOG_BEGIN, LOG_END = "<!-- LOG:BEGIN -->", "<!-- LOG:END -->"


def rows(reg: dict) -> dict[str, list[dict]]:
    by_cat: dict[str, list[dict]] = {}
    for entry in reg["standards"]:
        by_cat.setdefault(entry.get("category") or "未分类", []).append(entry)
    return by_cat


def note_of(entry: dict) -> str:
    bits = []
    note = entry.get("note") or ""
    conclusion = entry.get("conclusion")
    if conclusion and "复审" not in note:
        bits.append(f"复审{conclusion}")
    if note:
        bits.append(note)
    return "；".join(bits) if bits else "—"


def tables(reg: dict) -> str:
    by_cat = rows(reg)
    order = [c for c in CATEGORY_ORDER if c in by_cat] + [c for c in by_cat if c not in CATEGORY_ORDER]
    out = []
    for cat in order:
        items = by_cat[cat]
        out.append(f"### {cat}（{len(items)}）")
        out.append("")
        out.append("| 标准号 | 名称 | 状态 | 复审 / 备注 | 下次复核 | 关系 |")
        out.append("|---|---|---|---|---|---|")
        for e in items:
            status = e.get("status") or ""
            if status != "现行":
                status = f"**{status}**"
            out.append(
                f"| {e['number']} | {e.get('title','')} | {status} | {note_of(e)} "
                f"| {e.get('next_check') or '—'} | {e.get('relation','')} |"
            )
        out.append("")
    return "\n".join(out)


def log(reg: dict) -> str:
    out = ["| 日期 | 动作 | 说明 |", "|---|---|---|"]
    for h in reg.get("history", []):
        out.append(f"| {h.get('date','')} | {h.get('action','')} | {h.get('note','')} |")
    return "\n".join(out)


def splice(text: str, begin: str, end: str, body: str) -> str:
    pattern = re.compile(re.escape(begin) + r".*?" + re.escape(end), re.S)
    replacement = f"{begin}\n{body}\n{end}"
    if not pattern.search(text):
        raise SystemExit(f"marker missing in {DOC.name}: {begin} / {end}")
    return pattern.sub(lambda _m: replacement, text, count=1)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Render STANDARDS.md tables from standards.json")
    ap.add_argument("--check", action="store_true", help="do not write; exit 1 if the doc drifted")
    args = ap.parse_args(argv)

    reg = json.loads(REGISTRY.read_text(encoding="utf-8"))
    doc = DOC.read_text(encoding="utf-8")

    out = splice(doc, TBL_BEGIN, TBL_END, tables(reg))
    out = splice(out, LOG_BEGIN, LOG_END, log(reg))
    entry_no = len(reg["standards"])
    out = re.sub(r"共 \*\*\d+ 条\*\*", f"共 **{entry_no} 条**", out, count=1)

    if args.check:
        if out != doc:
            print("STANDARDS.md is out of date; run: python scripts/standards-render.py")
            return 1
        print(f"STANDARDS.md in sync ({entry_no} entries)")
        return 0

    DOC.write_text(out, encoding="utf-8", newline="\n")
    print(f"rendered {entry_no} entries into {DOC.name}")
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    raise SystemExit(main())
