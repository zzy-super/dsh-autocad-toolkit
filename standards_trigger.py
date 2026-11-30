"""First-tool-call-of-the-day standards refresh trigger.

Runs inside the AutoCAD MCP server process. On the first tool call of a new
local day it decides whether the standards registry should be refreshed:

* online  -> emit a one-line note asking the agent to run the gb-standards-registry
             daily refresh (the agent owns the network fetches; this process only
             triggers and records).
* offline -> stamp the registry with the offline attempt and mark
             `offline_pending`, so the next online day knows a refresh is owed.

Same-day calls never emit again. The note is appended to the tool result once.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import pathlib
import socket

PROBE_HOST = ("openstd.samr.gov.cn", 443)
STATE_NAME = "standards-trigger.json"


def _state_path() -> pathlib.Path:
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or "."
    return pathlib.Path(base) / "dsh-autocad" / STATE_NAME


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


def _probe(timeout: float = 1.5) -> bool:
    try:
        with socket.create_connection(PROBE_HOST, timeout=timeout):
            return True
    except OSError:
        return False


def _load_state() -> dict:
    try:
        return json.loads(_state_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_state(state: dict) -> None:
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


_ORDER = ("schema", "purpose", "policy", "freshness", "date_fields", "verified_at",
          "generated_at", "review_interval_days", "short_interval_days",
          "relation_legend", "sources")


def _patch_freshness(**fields) -> bool:
    """Write trigger bookkeeping into the registry without touching entries."""
    path = _registry_path()
    if path is None:
        return False
    try:
        reg = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    fresh = dict(reg.get("freshness") or {})
    fresh.update(fields)
    reg["freshness"] = fresh
    lines = ["{"]
    for key in _ORDER:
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
        return True
    except OSError:
        return False


def on_first_call(today: dt.date | None = None, probe=None) -> str | None:
    """Return a note to append to today's first tool result, or None."""
    today = today or dt.date.today()
    probe = probe or _probe
    state = _load_state()
    stamp = today.isoformat()
    if state.get("last_checked") == stamp:
        return None

    online = bool(probe())
    pending = bool(state.get("offline_pending"))
    state["last_checked"] = stamp
    state["last_mode"] = "online" if online else "offline"

    if online:
        state["offline_pending"] = False
        state["last_online"] = stamp
        _save_state(state)
        _patch_freshness(last_checked_date=stamp, offline_pending=False, offline_at=None)
        extra = "；上次离线未刷新，今天补上" if pending else ""
        return ("[standards] 今天首次调用：联网正常" + extra
                + "，请执行 gb-standards-registry 的日级刷新"
                  "（读 spc 上线页/openstd 最新页 → standards-impact.py --since → 命中回官网核验 → --mark-refreshed）。")

    state["offline_pending"] = True
    state["offline_at"] = stamp
    _save_state(state)
    _patch_freshness(last_checked_date=stamp, offline_pending=True,
                     offline_at=dt.datetime.now().astimezone().isoformat(timespec="seconds"))
    return ("[standards] 今天首次调用但无网络：标准库时间戳已更新，标记为待刷新；"
            "联网后的下一个新一天首次调用会补刷，今天不再重复提醒。")
