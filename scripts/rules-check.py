#!/usr/bin/env python3
"""Check the implemented drawing code against docs/rules.json and render the rulebook.

    python scripts/rules-check.py            # PASS/FAIL table, exit 1 on any FAIL
    python scripts/rules-check.py --render   # rewrite docs/DRAWING-RULES.md
    python scripts/rules-check.py --json     # machine output

Rules whose status is 待核/无工具/部分 are reported as SKIP: they need either a
clause read or a new tool, so this script must not pretend they pass.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
RULES = ROOT / "docs" / "rules.json"
STD = ROOT / "acad_standards.py"
SERVER = ROOT / "autocad-workflow-server.py"
DOMAIN = ROOT / "acad_domain.py"
PARTS = ROOT / "acad_parts.py"
DOC = ROOT / "docs" / "DRAWING-RULES.md"
TEXT_SERIES = {1.8, 2.5, 3.5, 5.0, 7.0, 10.0, 14.0, 20.0}
DOMAIN_ORDER = ["制图基础", "机械", "工艺", "电气", "治理"]


def num(src: str, pattern: str, default=None):
    m = re.search(pattern, src)
    return float(m.group(1)) if m else default


def check_code(checks: dict, src: str, server: str, audit_ok: bool,
               domain: str = "", parts: str = "") -> dict:
    """Return check-id -> (ok, detail)."""
    out = {}

    def add(key, ok, detail):
        out[key] = (bool(ok), detail)

    dimtxt = num(src, r'"DIMTXT":\s*([\d.]+)')
    dimasz = num(src, r'"DIMASZ":\s*([\d.]+)')
    dimexe = num(src, r'"DIMEXE":\s*([\d.]+)')
    dimexo = num(src, r'"DIMEXO":\s*([\d.]+)')
    dimgap = num(src, r'"DIMGAP":\s*([\d.]+)')
    dimdec = num(src, r'"DIMDEC":\s*([\d.]+)')
    title_w = num(src, r"TITLE_W,\s*TITLE_H\s*=\s*([\d.]+)")
    title_h = num(src, r"TITLE_W,\s*TITLE_H\s*=\s*[\d.]+,\s*([\d.]+)")
    # 标题栏字段行形如 ("unit", "单位名称", 0, 42, 106, 14, 6.0),
    field_heights = []
    for line in src.splitlines():
        if re.match(r'^\s*\("[a-z_]+"\s*,\s*"', line):
            nums = re.findall(r",\s*([\d.]+)\)\s*,?\s*$", line)
            if nums:
                field_heights.append(float(nums[-1]))
    sym_count = len(re.findall(r'"zh"\s*:\s*"', src))

    add("dimtxt", dimtxt in (3.5, 5.0), f"DIMTXT={dimtxt}（规则 3.5 或 5）")
    add("dimasz", dimasz == 3.0, f"DIMASZ={dimasz}")
    add("dimexe", dimexe == 1.5, f"DIMEXE={dimexe}")
    add("dimexo", dimexo == 1.0, f"DIMEXO={dimexo}")
    add("dimgap", dimgap == 1.0, f"DIMGAP={dimgap}")
    add("dimdec", dimdec == 1.0, f"DIMDEC={dimdec}")
    add("title_size", (title_w, title_h) == (180.0, 56.0), f"标题栏 {title_w}×{title_h}")
    bad_fields = [h for h in field_heights if h not in TEXT_SERIES]
    add("title_text_height", not bad_fields,
        f"标题栏字段字高 {sorted(set(field_heights))}，不在字高系列 {sorted(TEXT_SERIES)}" if bad_fields
        else f"字高 {sorted(set(field_heights))} 在系列内")
    add("text_series", dimtxt in TEXT_SERIES and title_h == 56.0,
        f"DIMTXT={dimtxt}, 标题栏高={title_h}")
    add("sizes", all(s in src for s in ("1189.0", "841.0", "594.0", "420.0", "297.0", "210.0")),
        "A0–A4 尺寸常量")
    add("font", "gbenor.shx" in src and "gbcbig" in src, "DSH_GB = gbenor.shx + gbcbig")
    add("symbol_count", sym_count == 52, f"符号 {sym_count} 个（期望 52）")
    layer_block = src.split("LAYERS = {", 1)[-1].split("\n}", 1)[0]
    layers = len(re.findall(r'^\s*\("', layer_block, re.M))
    add("layer_count", layers >= 18, f"图层 {layers} 个")
    add("projection_symbol", ("投影" in domain) or ("projection" in (domain + src).lower()),
        "图框内投影法符号（acad_domain.sheet_lisp）")
    has_hatch = bool(re.search(r'"enum":\s*\[[^\]]*"section"', server))
    add("hatch_tool", has_hatch, "剖面线（autocad_draw action=section）")
    add("part_block", bool(parts) and "tblsearch" in parts and "INSERT" in parts and "dsh:blk" in parts,
        "标准件块：一次定义 + N 次 INSERT")
    add("audit_clean", audit_ok, "standards --audit 0 fail")
    return out


def render(rules: dict, results: dict) -> str:
    lines = ["# 图面规则集（从 217 条现行标准提炼）", "",
             f"> 生成时间：{rules.get('generated_at')}　版本 {rules.get('version')}　"
             f"共 {len(rules['rules'])} 条；`python scripts/rules-check.py` 可复核代码是否照做。", "",
             "| 状态 | 含义 |", "|---|---|"]
    for key, val in rules.get("status_legend", {}).items():
        lines.append(f"| {key} | {val} |")
    lines.append("")
    for domain in DOMAIN_ORDER + [d for d in dict.fromkeys(r["domain"] for r in rules["rules"]) if d not in DOMAIN_ORDER]:
        items = [r for r in rules["rules"] if r["domain"] == domain]
        if not items:
            continue
        lines += [f"## {domain}（{len(items)}）", "",
                  "| ID | 规则 | 值 | 依据 | 现状 | 校验 |", "|---|---|---|---|---|---|"]
        for r in items:
            basis = "、".join(r.get("basis") or [])
            res = results.get(r.get("check") or "")
            mark = ""
            if res is not None:
                mark = "✅" if res[0] else "❌"
            lines.append(f"| {r['id']} | {r['title']} | {r['value']} | {basis} | {r['status']} {mark} | {res[1] if res else '—'} |")
        lines.append("")
    fails = [k for k, (ok, _) in results.items() if not ok]
    lines += ["## 结论", "",
              f"- 可自动校验的规则里，**{len(results) - len(fails)} 项通过、{len(fails)} 项不合规**。",
              f"- 不合规：{'、'.join(fails) if fails else '无'}。",
              "- `待核` 的规则不代表合规，只代表方向明确、数值未从条文读取。", ""]
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Check code against the drawing rulebook")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--render", action="store_true", help="rewrite docs/DRAWING-RULES.md")
    args = ap.parse_args(argv)

    rules = json.loads(RULES.read_text(encoding="utf-8"))
    src = STD.read_text(encoding="utf-8", errors="replace")
    server = SERVER.read_text(encoding="utf-8", errors="replace")
    # encoding="utf-8" is load-bearing: the audit prints Chinese on a cp936
    # console, and text=True alone makes the reader thread die with
    # "Exception in thread Thread-1 (_readerthread)" and drop the output.
    audit = subprocess.run([sys.executable, str(ROOT / "scripts" / "standards-check.py"), "--audit"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace")
    domain = DOMAIN.read_text(encoding="utf-8", errors="replace") if DOMAIN.exists() else ""
    parts = PARTS.read_text(encoding="utf-8", errors="replace") if PARTS.exists() else ""
    results = check_code({}, src, server, audit.returncode == 0, domain, parts)
    wanted = {r["check"] for r in rules["rules"] if r.get("check")}
    results = {k: v for k, v in results.items() if k in wanted}

    if args.render:
        DOC.write_text(render(rules, results), encoding="utf-8", newline="\n")
        print(f"rendered {DOC.name}")

    if args.json:
        print(json.dumps({k: {"ok": ok, "detail": d} for k, (ok, d) in results.items()},
                         ensure_ascii=False, indent=1))
    else:
        for key, (ok, detail) in results.items():
            print(f"  {'PASS' if ok else 'FAIL'}  {key:<20} {detail}")
        skipped = [r["id"] for r in rules["rules"] if r["status"] in ("待核", "无工具", "部分")]
        print(f"\n可校验 {len(results)} 项，未校验（待核/无工具/部分）{len(skipped)} 项")
    return 0 if all(ok for ok, _ in results.values()) else 1


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    raise SystemExit(main())
