#!/usr/bin/env python3
"""Report which standards in docs/standards.json are due for re-verification.

    python scripts/standards-check.py             # table grouped by category
    python scripts/standards-check.py --audit     # structural audit (fabrication guard)
    python scripts/standards-check.py --json      # machine output
    python scripts/standards-check.py --live      # also probe the official pages
    python scripts/standards-check.py --relation 实现

Exit codes: 0 clean, 1 something is overdue, no longer 现行, or the audit found a
hard problem, 2 the registry itself is unreadable. `--live` never changes the exit
code: network trouble is not evidence that a standard changed.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REGISTRY = ROOT / "docs" / "standards.json"
SOON_DAYS = 30
UA = "dsh-autocad-toolkit standards-check/1.0 (+https://github.com/zzy-super/dsh-autocad-toolkit)"

# Only official / standards-bookstore hosts count as provenance. A row sourced from
# a blog or a doc-sharing site is reported as a warning, not silently trusted.
OFFICIAL_HOSTS = (
    "openstd.samr.gov.cn", "std.samr.gov.cn", "www.samr.gov.cn",
    "www.spc.org.cn", "webstore.spc.net.cn", "std.sacinfo.org.cn",
    "ndls.cnis.ac.cn", "ndls.org.cn", "csres.com", "www.mohurd.gov.cn",
    "zjfw.zwfwb.zjtz.gov.cn",
)


def load(path: Path = REGISTRY) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"registry unreadable: {path}: {exc}", file=sys.stderr)
        raise SystemExit(2)


def parse_date(value):
    if not value:
        return None
    try:
        return dt.date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def parse_stamp(value):
    if not value:
        return None
    try:
        stamp = dt.datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return stamp if stamp.tzinfo else stamp.astimezone()


SERIAL_ORDER = ("schema", "purpose", "policy", "freshness", "verified_at", "generated_at",
                "review_interval_days", "short_interval_days", "relation_legend", "sources")


def save(reg: dict, path: Path = REGISTRY) -> None:
    """Write the registry back in its stable one-entry-per-line shape."""
    lines = ["{"]
    for key in SERIAL_ORDER:
        if key in reg:
            lines.append(f'  "{key}": ' + json.dumps(reg[key], ensure_ascii=False) + ",")
    lines.append('  "standards": [')
    lines.append(",\n".join("    " + json.dumps(s, ensure_ascii=False) for s in reg["standards"]))
    lines.append("  ],")
    lines.append('  "history": [')
    lines.append(",\n".join("    " + json.dumps(h, ensure_ascii=False) for h in reg.get("history", [])))
    lines.append("  ]")
    lines.append("}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def refresh_due(reg: dict):
    """Calendar-day throttle: once per local date, reset at 00:00 — not a rolling 24h."""
    fresh = reg.get("freshness") or {}
    last = parse_stamp(fresh.get("last_refresh_at"))
    today = dt.date.today()
    if last is None:
        return True, None, today
    last_date = last.astimezone().date()
    return last_date < today, last_date, today



def audit(reg: dict, today: dt.date):
    """Structural audit: catches fabricated or obsolete rows before they ship."""
    findings = []
    rows = reg.get("standards", [])
    seen_id, seen_base = {}, {}
    for entry in rows:
        number = entry.get("number", "")
        eid = entry.get("id", "")
        base = number.split("-")[0].strip()
        if not number or not eid:
            findings.append(("FAIL", "缺少编号或 id: " + (number or eid or "<empty>")))
            continue
        seen_id[eid] = seen_id.get(eid, 0) + 1
        seen_base[base] = seen_base.get(base, 0) + 1
        if entry.get("status") != "现行":
            findings.append(("FAIL", f"{number}: status={entry.get('status')} 不是现行版"))
        source = entry.get("source") or ""
        if not source:
            findings.append(("FAIL", f"{number}: 没有 source"))
        elif not any(h in source for h in OFFICIAL_HOSTS):
            findings.append(("WARN", f"{number}: 来源不在官方白名单 ({source[:60]})"))
        if not entry.get("verified_at"):
            findings.append(("FAIL", f"{number}: 没有 verified_at"))
        if not entry.get("published") and not entry.get("effective"):
            findings.append(("FAIL", f"{number}: 没有发布/实施日期，无法证明是现行版"))
        pub = parse_date(entry.get("published"))
        eff = parse_date(entry.get("effective"))
        if pub and eff and pub > eff:
            findings.append(("FAIL", f"{number}: 发布 {pub} 晚于实施 {eff}"))
        if eff and eff > today:
            findings.append(("WARN", f"{number}: 实施日期 {eff} 在未来，尚未生效"))
        note = entry.get("note") or ""
        if ("废止" in note or "作废" in note) and "代替" not in note and "替代" not in note:
            findings.append(("WARN", f"{number}: 备注提到废止但没写替代关系"))
    for eid, count in seen_id.items():
        if count > 1:
            findings.append(("FAIL", f"重复 id: {eid} x{count}"))
    for base, count in seen_base.items():
        if count > 1:
            findings.append(("FAIL", f"同一标准的多个版本同时在册: {base} x{count}"))
    return findings


def rows(reg: dict, today: dt.date):
    for entry in reg.get("standards", []):
        due = parse_date(entry.get("next_check"))
        days = (due - today).days if due else None
        current = str(entry.get("status") or "") == "现行"
        if not current:
            state = "action"
        elif days is None:
            state = "no-date"
        elif days < 0:
            state = "overdue"
        elif days <= SOON_DAYS:
            state = "due-soon"
        else:
            state = "ok"
        yield entry, due, days, state


def probe(url: str, number: str) -> str:
    # std.samr detail pages always render a "发布于 / 实施于 / 废止" timeline, so a
    # bare text search for 废止 produces false alarms. The reliable markers are
    # "当前标准 <号> 现行" and the "全部代替标准" list.
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = resp.read().decode("utf-8", "replace")
    except Exception as exc:  # noqa: BLE001 - any network/HTTP failure is "unknown"
        return f"unreachable ({type(exc).__name__})"
    flat = " ".join(body.split())
    current = "现行" in flat and "当前标准" in flat
    withdrawn = "已废止" in flat or "标准状态 废止" in flat
    hit = number.replace(" ", "") in flat.replace(" ", "")
    if not hit:
        return "标准号未出现在页面"
    if current:
        return "当前标准 … 现行"
    if withdrawn:
        return "页面提示已废止/被代替，需人工确认"
    return "未识别到状态标记，需人工确认"



def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Standards registry freshness check")
    ap.add_argument("--json", action="store_true", help="emit JSON instead of a table")
    ap.add_argument("--live", action="store_true", help="probe each source URL (best effort)")
    ap.add_argument("--relation", help="only show 实现 / 字段 / 参考")
    ap.add_argument("--lenient", action="store_true",
                    help="only fail on dates, ignore rows that are no longer 现行")
    ap.add_argument("--audit", action="store_true",
                    help="structural audit: obsolete/duplicate rows, missing provenance")
    ap.add_argument("--today", help="override today's date (YYYY-MM-DD), for testing")
    ap.add_argument("--refresh-due", action="store_true",
                    help="throttle gate: exit 0 when a refresh is due, 1 when today's run already happened")
    ap.add_argument("--mark-refreshed", action="store_true",
                    help="stamp freshness.last_refresh_at = now (call only after a real re-check)")
    ap.add_argument("--scope", default="due-items", help="label stored with --mark-refreshed")
    args = ap.parse_args(argv)

    reg = load()
    if args.refresh_due:
        due, last_date, today = refresh_due(reg)
        if due:
            when = f"上次 {last_date}" if last_date else "从未刷新"
            print(f"refreshed due（{when}，今天 {today} 还没刷过）")
            return 0
        print(f"refreshed not due：今天 {today} 已经刷过（{last_date}），过了 0 点再刷")
        return 1
    if args.mark_refreshed:
        fresh = dict(reg.get("freshness") or {})
        stamp = dt.datetime.now().astimezone().isoformat(timespec="seconds")
        fresh["last_refresh_at"] = stamp
        fresh["last_refresh_date"] = stamp[:10]
        fresh["last_scope"] = args.scope
        fresh["last_checked_date"] = stamp[:10]
        fresh["offline_pending"] = False
        fresh["offline_at"] = None
        reg["freshness"] = fresh
        reg.setdefault("history", []).append({
            "date": stamp[:10],
            "action": "刷新标准库",
            "note": f"scope={args.scope}：本轮复核完成，时间戳已更新（按日历日节流）",
        })
        save(reg)
        print(f"marked refreshed：{stamp}  scope={args.scope}")
        return 0
    today = parse_date(args.today) or dt.date.today()
    hard_fail = False
    if args.audit:
        findings = audit(reg, today)
        hard_fail = any(level == "FAIL" for level, _msg in findings)
        fails = sum(1 for level, _ in findings if level == "FAIL")
        warns = sum(1 for level, _ in findings if level == "WARN")
        print(f"audit: {len(reg.get('standards', []))} entries, {fails} fail, {warns} warn")
        for level, msg in findings:
            print(f"  {level}  {msg}")
        if not findings:
            print("  无异常：全部现行、来源可核、日期完整、无重复版本")
        print()

    data = list(rows(reg, today))
    if args.relation:
        data = [(e, d, n, s) for e, d, n, s in data if e.get("relation") == args.relation]

    overdue = [(e, d) for e, d, _, s in data if s == "overdue"]
    action = [(e, d) for e, d, _, s in data if s == "action"]
    soon = [(e, d) for e, d, _, s in data if s == "due-soon"]

    if args.json:
        print(json.dumps({
            "verified_at": reg.get("verified_at"),
            "checked_on": today.isoformat(),
            "total": len(data),
            "overdue": [e["number"] for e, _ in overdue],
            "needs_action": [e["number"] for e, _ in action],
            "due_soon": [e["number"] for e, _ in soon],
            "entries": [
                {
                    "number": e["number"],
                    "category": e.get("category"),
                    "relation": e.get("relation"),
                    "status": e.get("status"),
                    "next_check": e.get("next_check"),
                    "days_left": days,
                    "state": state,
                }
                for e, due, days, state in data
            ],
        }, ensure_ascii=False, indent=2))
    else:
        print(f"registry : {REGISTRY}")
        print(f"verified : {reg.get('verified_at')}   checked on {today.isoformat()}")
        rel = {}
        for e, _d, _n, _s in data:
            rel[e.get("relation")] = rel.get(e.get("relation"), 0) + 1
        summary = f"entries  : {len(data)}   " + "  ".join(f"{k}={v}" for k, v in sorted(rel.items()))
        if args.audit:
            # audit is a gate, not a report: printing 200+ rows would cost ~6k tokens
            # on every run. One line is enough; drop --audit to get the full table.
            fresh = reg.get("freshness") or {}
            print(summary + f"   上次刷新 {fresh.get('last_refresh_at')}  scope={fresh.get('last_scope')}")
            if overdue or action or soon:
                print(f"需要复核: {len(action)} 条状态非现行, {len(overdue)} 条到期, "
                      f"{len(soon)} 条 {SOON_DAYS} 天内到期")
            else:
                print("全部现行且在复核周期内。")
            return 1 if (overdue or (action and not args.lenient) or hard_fail) else 0
        print(summary)
        by_cat: dict[str, list] = {}
        for item in data:
            by_cat.setdefault(item[0].get("category") or "未分类", []).append(item)
        mark_of = {"overdue": "到期", "due-soon": "即将到期", "action": "需处理",
                   "ok": "", "no-date": "缺日期"}
        for cat in by_cat:
            print(f"\n[{cat}]")
            for entry, due, days, state in by_cat[cat]:
                left = "" if days is None else f"{days}d"
                print(f"  {entry['number']:<20} {entry.get('status',''):<12} "
                      f"{entry.get('next_check') or '-':<12} {left:>6}  "
                      f"{entry.get('relation',''):<4} {mark_of[state]}")
        print()
        if overdue or action or soon:
            print(f"需要复核: {len(action)} 条状态非现行, {len(overdue)} 条到期, "
                  f"{len(soon)} 条 {SOON_DAYS} 天内到期")
            for entry, due in action + overdue:
                why = "状态非现行" if entry.get("status") != "现行" else f"due {due}"
                print(f"  - {entry['number']}  {entry.get('title','')}  ({why})")
        else:
            print("全部现行且在复核周期内。")

    if args.live:
        print("\nlive probe (best effort; a failure here is not a version change):")
        seen: dict[str, str] = {}
        for entry, _due, _days, _state in data:
            url = entry.get("source")
            if not url:
                continue
            if url not in seen:
                seen[url] = probe(url, entry["number"])
            print(f"  {entry['number']:<20} {seen[url]}")

    return 1 if (overdue or (action and not args.lenient) or hard_fail) else 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:  # noqa: BLE001 - older terminals
        pass
    raise SystemExit(main())
