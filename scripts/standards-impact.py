#!/usr/bin/env python3
"""Match a standards announcement (公告) against the registry, so a refresh only
touches the entries the announcement actually affects.

    python scripts/standards-impact.py rows.json          # human summary
    python scripts/standards-impact.py rows.json --json   # machine output

rows.json: either a bare list, or {"announcement": "...", "rows": [...]}
each row: {"number": "GB/T 5782-2025", "name": "...", "replaces": ["GB/T 5782-2016"],
           "effective": "2026-02-01", "published": "2025-10-31"}
Fields other than `number` are optional; `replaces` may be a string or a list.

Exit codes: 0 = no impact, 1 = at least one registry entry is affected.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REGISTRY = ROOT / "docs" / "standards.json"


def base(number: str) -> str:
    """GB/T 150.1-2024 -> GB/T 150.1 ; HG/T 20570.12-1995 -> HG/T 20570.12"""
    return number.strip().rsplit("-", 1)[0].strip()


def load_rows(path: Path):
    blob = json.loads(path.read_text(encoding="utf-8-sig"))
    rows = blob["rows"] if isinstance(blob, dict) else blob
    for row in rows:
        rep = row.get("replaces") or []
        if isinstance(rep, str):
            rep = [rep]
        yield {
            "number": row.get("number", "").strip(),
            "name": row.get("name") or row.get("title") or "",
            "replaces": [r.strip() for r in rep if r and r.strip()],
            "effective": row.get("effective"),
            "published": row.get("published"),
        }


def record(announcement: str, rows: int, hits: int) -> None:
    """Remember that an announcement was scanned, so the next run starts after it."""
    reg = json.loads(REGISTRY.read_text(encoding="utf-8"))
    fresh = dict(reg.get("freshness") or {})
    fresh["last_announcement"] = announcement
    fresh["last_announcement_rows"] = rows
    reg["freshness"] = fresh
    reg.setdefault("history", []).append({
        "date": __import__("datetime").date.today().isoformat(),
        "action": "公告针对性刷新",
        "note": f"{announcement}：扫 {rows} 行，命中 {hits} 条"
                + ("（无交集，台账未改）" if hits == 0 else "（按命中项处理）"),
    })
    order = ("schema", "purpose", "policy", "freshness", "date_fields", "verified_at", "generated_at",
             "review_interval_days", "short_interval_days", "relation_legend", "sources")
    lines = ["{"]
    for k in order:
        if k in reg:
            lines.append(f'  "{k}": ' + json.dumps(reg[k], ensure_ascii=False) + ",")
    lines.append('  "standards": [')
    lines.append(",\n".join("    " + json.dumps(s, ensure_ascii=False) for s in reg["standards"]))
    lines.append("  ],")
    lines.append('  "history": [')
    lines.append(",\n".join("    " + json.dumps(h, ensure_ascii=False) for h in reg["history"]))
    lines.append("  ]")
    lines.append("}")
    REGISTRY.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    as_json = "--json" in argv
    do_record = "--record" in argv
    since = None
    rest, i = [], 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--since" and i + 1 < len(argv):
            since, i = argv[i + 1], i + 2
            continue
        if arg.startswith("--since="):
            since, i = arg.split("=", 1)[1], i + 1
            continue
        if arg not in ("--json", "--record"):
            rest.append(arg)
        i += 1
    argv = rest
    if not argv:
        print(__doc__)
        return 2
    rows = list(load_rows(Path(argv[0])))
    announcement = "未命名公告"
    try:
        blob = json.loads(Path(argv[0]).read_text(encoding="utf-8-sig"))
        if isinstance(blob, dict):
            announcement = blob.get("announcement") or announcement
    except Exception:  # noqa: BLE001
        pass
    if since:
        before = len(rows)
        rows = [r for r in rows if not r.get("published") or str(r["published"])[:10] >= since]
        print(f"增量过滤：{before} 行 → {len(rows)} 行（published >= {since}）")
    reg = json.loads(REGISTRY.read_text(encoding="utf-8"))
    entries = reg["standards"]
    by_base = {base(e["number"]): e for e in entries}

    direct, replaced, family = [], [], []
    for row in rows:
        rb = base(row["number"])
        if rb in by_base:
            direct.append((row, by_base[rb]))
        for old in row["replaces"]:
            ob = base(old)
            if ob in by_base:
                replaced.append((row, by_base[ob], old))
        for eb, entry in by_base.items():
            if eb != rb and (rb.startswith(eb + ".") or eb.startswith(rb + ".")):
                family.append((row, entry))

    payload = {
        "announcement_rows": len(rows),
        "direct": [{"row": r["number"], "entry": e["number"]} for r, e in direct],
        "replaces_registry_entry": [
            {"row": r["number"], "entry": e["number"], "old": o,
             "action": "收新版，旧版移入 backlog 已确认不收"}
            for r, e, o in replaced
        ],
        "same_family": [{"row": r["number"], "entry": e["number"]} for r, e in family],
    }
    if as_json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(f"公告行数 {len(rows)}；命中 {len(direct) + len(replaced) + len(family)} 条")
        for r, e in direct:
            print(f"  [同号] {r['number']}  ↔ 台账 {e['number']}")
        for r, e, o in replaced:
            print(f"  [替代] {r['number']} 代替 {o}（台账现有 {e['number']}）→ 收新版、旧版转 backlog")
        for r, e in family:
            print(f"  [同族] {r['number']}  ~  台账 {e['number']}（同系列，需人工判断是否受影响）")
        if not (direct or replaced or family):
            print("  与本台账无交集，本次无需刷新任何条目")
    hits = len(direct) + len(replaced) + len(family)
    if do_record:
        record(announcement, len(rows), hits)
        print(f"已记录到 history：{announcement}，{len(rows)} 行，命中 {hits} 条")
    return 0 if hits == 0 else 1


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001
        pass
    raise SystemExit(main())
