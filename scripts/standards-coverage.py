#!/usr/bin/env python3
"""Cross-check the standards registry against the drawing rulebook.

Answers three questions without needing clause text:
  1. which registered standards are actually referenced by a rule (and which are orphans);
  2. which rules rest on no standard (should be none) and which standards back no rule;
  3. which rule gaps (无工具/待核) would be closed by standards already in the registry.

    python scripts/standards-coverage.py            # console summary
    python scripts/standards-coverage.py --render   # rewrite docs/STANDARDS-COVERAGE.md
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys
from collections import Counter, defaultdict

ROOT = pathlib.Path(__file__).resolve().parent.parent
REG = ROOT / "docs" / "standards.json"
RULES = ROOT / "docs" / "rules.json"
DOC = ROOT / "docs" / "STANDARDS-COVERAGE.md"

NUM = re.compile(r"(GB(?:/T)?|GB/Z|HG/T|NB/T|SH/T|TSG)\s*([\d.]+)-(\d{4})")


def base(number: str) -> str:
    return number.strip().rsplit("-", 1)[0].strip()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Standards vs rules coverage")
    ap.add_argument("--render", action="store_true", help="write docs/STANDARDS-COVERAGE.md")
    args = ap.parse_args(argv)

    reg = json.loads(REG.read_text(encoding="utf-8"))
    rules = json.loads(RULES.read_text(encoding="utf-8"))["rules"]

    stds = {s["number"]: s for s in reg["standards"]}
    std_by_base = {base(n): n for n in stds}

    # rule -> referenced registry standards (exact base match)
    rule_refs = {}
    for r in rules:
        refs = []
        for item in r.get("basis") or []:
            m = NUM.search(item)
            if not m:
                continue
            b = f"{m.group(1)} {m.group(2)}"
            hit = std_by_base.get(b)
            if hit:
                refs.append(hit)
        rule_refs[r["id"]] = refs

    # standard -> rules referencing it
    std_rules = defaultdict(list)
    for rid, refs in rule_refs.items():
        for ref in refs:
            std_rules[ref].append(rid)

    by_cat = Counter(s["category"] for s in stds.values())
    covered = [n for n in stds if std_rules.get(n)]
    orphans = [n for n in stds if not std_rules.get(n)]
    rules_without_std = [r["id"] for r in rules if not rule_refs[r["id"]]]

    gaps = [r for r in rules if r["status"] in ("无工具", "待核")]
    gap_std = Counter()
    for r in gaps:
        for ref in rule_refs[r["id"]]:
            gap_std[stds[ref]["category"]] += 1

    lines = []
    lines.append("# 标准 ↔ 规则 覆盖分析")
    lines.append("")
    lines.append(f"> 生成：registry {len(stds)} 条、rules {len(rules)} 条。"
                 f"被规则引用的标准 **{len(covered)}** 条，未被引用 **{len(orphans)}** 条。")
    lines.append("")
    lines.append("## 按分类")
    lines.append("")
    lines.append("| 分类 | 标准数 | 被规则引用 | 未被引用 |")
    lines.append("|---|---|---|---|")
    for cat, count in sorted(by_cat.items(), key=lambda x: -x[1]):
        cat_stds = [n for n, s in stds.items() if s["category"] == cat]
        cat_cov = [n for n in cat_stds if std_rules.get(n)]
        lines.append(f"| {cat} | {count} | {len(cat_cov)} | {count - len(cat_cov)} |")
    lines.append("")
    lines.append("## 未被任何规则引用的标准（按分类抽样）")
    lines.append("")
    orphan_by_cat = defaultdict(list)
    for n in orphans:
        orphan_by_cat[stds[n]["category"]].append(n)
    for cat in sorted(orphan_by_cat, key=lambda c: -len(orphan_by_cat[c])):
        sample = "、".join(orphan_by_cat[cat][:12])
        more = "" if len(orphan_by_cat[cat]) <= 12 else f" …共 {len(orphan_by_cat[cat])} 条"
        lines.append(f"- **{cat}**（{len(orphan_by_cat[cat])}）：{sample}{more}")
    lines.append("")
    lines.append("## 规则缺口与可支撑它的标准")
    lines.append("")
    lines.append("| 规则 | 状态 | 引用标准 |")
    lines.append("|---|---|---|")
    for r in gaps:
        refs = "、".join(rule_refs[r["id"]]) or "—"
        lines.append(f"| {r['id']} {r['title']} | {r['status']} | {refs} |")
    lines.append("")
    lines.append("## 读了条文才能定的事（待核）")
    lines.append("")
    for r in rules:
        if r["status"] == "待核":
            lines.append(f"- {r['id']} {r['title']}：{r['value']}（依据 {'、'.join(r.get('basis') or [])}）")
    lines.append("")
    text = "\n".join(lines)

    if args.render:
        DOC.write_text(text, encoding="utf-8", newline="\n")
        print(f"rendered {DOC.name}")

    print(f"standards={len(stds)} rules={len(rules)} covered={len(covered)} orphans={len(orphans)}")
    print("rules_without_standard:", rules_without_std or "none")
    print("gap rules:", {r["id"]: r["status"] for r in gaps})
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    raise SystemExit(main())
