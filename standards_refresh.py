"""Built-in daily standards refresh for the AutoCAD MCP server.

On the first tool call of a new local day this module:

1. probes the network;
2. if online, fetches the two diff feeds (spc「上线」页 + openstd 最新页),
   parses them, filters by `freshness.last_feed_date`, and matches the rows
   against the registry;
3. advances the watermarks and appends a history line ("今日刷新：扫 N 行，命中 M");
4. returns one short note for the agent — a hit list when something changed,
   otherwise a "0 命中" confirmation.

Only *discovery* happens here. When a row hits, the agent must confirm the
status/dates on openstd/std.samr before writing entries; the registry policy
(`--audit` source allowlist) enforces that.

No network -> offline bookkeeping only; the same-day note never repeats.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import pathlib
import re
import socket
import ssl
import urllib.request
from html.parser import HTMLParser

FEEDS = {
    "openstd": ("https://openstd.samr.gov.cn/bzgk/std/std_list"
                "?p.p1=0&p.p90=circulation_date&p.p91=desc&pageSize=100&page=1"),
}
SPC_LIST = "https://www.spc.org.cn/news/xwdt"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
NUM = re.compile(r"(GB(?:/T)?|GB/Z|HG/T|NB/T|SH/T|TSG)\s*([\d.]+)-(\d{4})")
DATE = re.compile(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})$")
LINK = re.compile(r"\[([^\]]*)\]\((?:[^()]|\([^)]*\))*\)")
CJK = re.compile(r"[\u4e00-\u9fff]")
ORDER = ("schema", "purpose", "policy", "freshness", "date_fields", "verified_at",
         "generated_at", "review_interval_days", "short_interval_days",
         "relation_legend", "sources")


# ---------------------------------------------------------------- paths/state
def _state_path() -> pathlib.Path:
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or "."
    return pathlib.Path(base) / "dsh-autocad" / "standards-daily.json"


def _spc_article(fetch) -> str:
    """Fresh ✕article each day: the「N 项国家标准上线」page is a new URL every batch."""
    listing = fetch(SPC_LIST)
    ids = re.findall(r"/news/content\?id=(\d+)", listing)
    seen = []
    for cid in ids:
        if cid in seen:
            continue
        seen.append(cid)
        if len(seen) > 4:
            break
        try:
            page = fetch(f"https://www.spc.org.cn/news/content?id={cid}")
        except Exception:  # noqa: BLE001
            continue
        if "国家标准上线" in page:
            return page
    if not seen:
        raise RuntimeError("spc listing yielded no article ids")
    return fetch(f"https://www.spc.org.cn/news/content?id={seen[0]}")


def _registry_path() -> pathlib.Path | None:
    env = os.environ.get("DSH_STANDARDS_JSON")
    if env and pathlib.Path(env).exists():
        return pathlib.Path(env)
    here = pathlib.Path(__file__).resolve().parent
    for cand in (
        here.parent.parent / "open-source" / "dsh-autocad-toolkit" / "docs" / "standards.json",
        here.parent / "docs" / "standards.json",
        here / "docs" / "standards.json",
    ):
        if cand.exists():
            return cand
    return None


def _load_state() -> dict:
    try:
        return json.loads(_state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_state(state: dict) -> None:
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


def _probe(timeout: float = 1.5) -> bool:
    try:
        with socket.create_connection(("openstd.samr.gov.cn", 443), timeout=timeout):
            return True
    except OSError:
        return False


# ------------------------------------------------------------------- fetching
def _fetch(url: str, timeout: float = 20.0) -> str:
    ctx = ssl._create_unverified_context()  # corporate TLS interception is common here
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9"})
    with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
        return resp.read().decode("utf-8", "replace")


# -------------------------------------------------------------------- parsing
def _cells(line: str) -> list[str]:
    return [LINK.sub(r"\1", c).strip() for c in line.strip().strip("|").split("|")]


def _number(cell: str) -> str | None:
    clean = re.sub(r"\([^)]*\)", "", cell).replace(" ", "").strip()
    m = NUM.search(clean)
    return f"{m.group(1)} {m.group(2)}-{m.group(3)}" if m else None


def _date(cell: str) -> str | None:
    m = DATE.match(cell.strip())
    return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}" if m else None


def parse(text: str, feed: str) -> list[dict]:
    """Accept both shapes: markdown tables (web-read tool) and raw HTML (urllib)."""
    md_lines = [line for line in text.splitlines() if line.strip().startswith("|")]
    if len(md_lines) >= 3:
        table_rows = [_cells(line) for line in md_lines]
    else:
        table_rows = _html_rows(text)
        if not table_rows and md_lines:      # tiny hand-written markdown (tests, samples)
            table_rows = [_cells(line) for line in md_lines]

    rows = []
    for cs in table_rows:
        if len(cs) < 3:
            continue
        number = next((n for n in (_number(c) for c in cs[:3]) if n), None)
        if not number:
            continue
        name = next((c for c in cs if CJK.search(c) and not _number(c)), "")
        replaces = []
        for cell in cs:
            # 只在分隔符处切分：编号里本身带空格（GB/T 14691-1993），不能按空白切
            for part in re.split(r"[,，、;；]+", cell):
                cand = _number(part)
                if cand and cand != number:
                    replaces.append(cand)
        dates = [d for d in (_date(c) for c in cs) if d]
        rows.append({"number": number, "name": name, "replaces": replaces,
                     "published": dates[0] if dates else None,
                     "effective": dates[1] if len(dates) > 1 else None, "feed": feed})
    return rows


class _TableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[list[str]] = []
        self._cells: list[str] = []
        self._buf: list[str] = []
        self._in_cell = False
        self._in_tr = False

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self._in_tr, self._cells = True, []
        elif tag in ("td", "th"):
            self._in_cell, self._buf = True, []

    def handle_endtag(self, tag):
        if tag in ("td", "th") and self._in_cell:
            self._cells.append(" ".join("".join(self._buf).split()))
            self._in_cell = False
        elif tag == "tr" and self._in_tr:
            self.rows.append(self._cells)
            self._in_tr = False

    def handle_data(self, data):
        if self._in_cell:
            self._buf.append(data)


def _html_rows(text: str) -> list[list[str]]:
    """Regex first: real pages ship malformed tags (`<td ...width="1"x:str=""...>`)."""
    from html import unescape

    rows = []
    for tr in re.findall(r"<tr\b.*?</tr>", text, re.S | re.I):
        cells = [unescape(re.sub(r"<[^>]+>", "", c)) for c in
                 re.findall(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", tr, re.S | re.I)]
        cells = [" ".join(c.split()) for c in cells]
        if len(cells) >= 3:
            rows.append(cells)
    if rows:
        return rows
    parser = _TableParser()
    try:
        parser.feed(text)
    except Exception:  # noqa: BLE001 - malformed HTML should not kill the day
        return []
    return [r for r in parser.rows if len(r) >= 3]


def _base(number: str) -> str:
    return number.strip().rsplit("-", 1)[0].strip()


def match(rows: list[dict], registry: dict) -> list[dict]:
    """One record per affected row, with every relation it has to the registry."""
    by_base = {_base(e["number"]): e for e in registry["standards"]}
    out = []
    for row in rows:
        rb = _base(row["number"])
        rec = {"row": row, "direct": None, "replaced": [], "family": []}
        if rb in by_base:
            rec["direct"] = by_base[rb]
        for old in row["replaces"]:
            ob = _base(old)
            if ob in by_base:
                rec["replaced"].append((old, by_base[ob]))
        for eb, entry in by_base.items():
            if eb != rb and (rb.startswith(eb + ".") or eb.startswith(rb + ".")):
                rec["family"].append(entry)
        if rec["direct"] or rec["replaced"] or rec["family"]:
            out.append(rec)
    return out


def describe(hit: dict) -> str:
    bits = []
    if hit["direct"]:
        bits.append("同号")
    for old, entry in hit["replaced"]:
        bits.append(f"替代 {entry['number']}")
    for entry in hit["family"]:
        bits.append(f"同族 {entry['number']}")
    return f"{hit['row']['number']}（{'；'.join(bits)}）"


# ------------------------------------------------------------------- registry
def _write_registry(reg: dict, fields: dict, history_note: str | None) -> None:
    path = _registry_path()
    if path is None:
        return
    fresh = dict(reg.get("freshness") or {})
    fresh.update(fields)
    reg = dict(reg)
    reg["freshness"] = fresh
    if history_note:
        reg.setdefault("history", []).append({
            "date": dt.date.today().isoformat(),
            "action": "内置日更",
            "note": history_note,
        })
    lines = ["{"]
    for key in ORDER:
        if key in reg:
            lines.append(f'  "{key}": ' + json.dumps(reg[key], ensure_ascii=False) + ",")
    lines.append('  "standards": [')
    lines.append(",\n".join("    " + json.dumps(s, ensure_ascii=False) for s in reg["standards"]))
    lines.append("  ],")
    lines.append('  "history": [')
    lines.append(",\n".join("    " + json.dumps(h, ensure_ascii=False) for h in reg.get("history", [])))
    lines.append("  ]")
    lines.append("}")
    try:
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    except OSError:
        pass


def on_first_call(today: dt.date | None = None, probe=None, fetch=None) -> str | None:
    """Return the note for today's first tool call, or None when already handled."""
    today = today or dt.date.today()
    probe = probe or _probe
    fetch = fetch or _fetch
    state = _load_state()
    stamp = today.isoformat()
    if state.get("last_checked") == stamp:
        return None

    registry_path = _registry_path()
    try:
        registry = json.loads(registry_path.read_text(encoding="utf-8")) if registry_path else {"standards": []}
    except (OSError, ValueError):
        registry = {"standards": []}

    if not probe():
        state.update({"last_checked": stamp, "last_mode": "offline",
                      "offline_pending": True, "offline_at": stamp})
        _save_state(state)
        _write_registry(registry, {
            "last_checked_date": stamp, "offline_pending": True,
            "offline_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        }, "离线：时间戳已更新，标记待刷新（联网后的下一个新一天补刷）")
        return ("[standards] 今日首次调用但无网络：标准库时间戳已更新、标记为待刷新；"
                "联网后的下一个新一天首次调用会自动补刷，今天不再提醒。")

    since = (registry.get("freshness") or {}).get("last_feed_date")
    rows, feeds, errors = [], {}, []
    for label in ("spc", "openstd"):
        try:
            page = _spc_article(fetch) if label == "spc" else fetch(FEEDS["openstd"])
            parsed = parse(page, label)
            feeds[label] = len(parsed)
            rows.extend(parsed)
        except Exception as exc:  # noqa: BLE001 - one bad feed must not kill the day
            errors.append(f"{label}:{type(exc).__name__}")

    seen, unique = set(), []
    for row in rows:
        if row["number"] in seen:
            continue
        seen.add(row["number"])
        unique.append(row)
    if since:
        unique = [r for r in unique if not r.get("published") or r["published"] >= since]

    hits = match(unique, registry) if unique else []
    total_hits = len(hits)
    newest = max((r["published"] for r in unique if r.get("published")), default=None)
    watermark = newest or since

    state.update({"last_checked": stamp, "last_mode": "online",
                  "offline_pending": False, "last_rows": len(unique),
                  "last_hits": total_hits, "last_newest": newest})
    _save_state(state)
    _write_registry(registry, {
        "last_checked_date": stamp, "offline_pending": False, "offline_at": None,
        "last_announcement": f"日更双源 {stamp}", "last_announcement_rows": len(unique),
        **({"last_feed_date": watermark} if watermark else {}),
    }, f"日更：扫 {len(unique)} 行（{'/'.join(f'{k}{v}' for k, v in feeds.items()) or '无数据'}），"
       f"命中 {total_hits} 条" + (f"；新水位 {watermark}" if watermark else "")
       + (f"；抓取失败 {','.join(errors)}" if errors else ""))

    lead = f"[standards] 今日刷新完成：扫 {len(unique)} 行"
    if feeds:
        lead += "（" + "，".join(f"{k} {v} 行" for k, v in feeds.items()) + "）"
    if errors:
        lead += f"，抓取失败 {','.join(errors)}"
    if not total_hits:
        return lead + f"，0 命中；水位推进到 {watermark or '（无新日期）'}，台账未改。"
    names = [describe(hit) for hit in hits]
    return (lead + f"，命中 {total_hits} 条：" + "；".join(names)
            + "。请回 openstd/std.samr 核验后更新台账，再跑 --mark-refreshed --scope targeted。")
