#!/usr/bin/env python3
"""L5 acceptance probe: drive the AutoCAD toolkit through its own MCP server.

L4 (`verify.ps1 -Live`) proves the server starts and advertises its tools. This
proves the other half: a real COM round trip, a real drawing mutation, the
structural sentry verdict on that mutation, and a plotted PDF artifact.

Needs AutoCAD running with a drawing open (the probe creates its own document
and closes it again with save_changes=false, so nothing of yours is touched).

    python scripts/l5-acceptance.py [--keep]

Exit code 0 only when every step answered ok and the verdict reported a
structure change plus a PDF on disk.
"""
import argparse
import json
import os
import subprocess
import sys

for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER = os.path.join(ROOT, "autocad-workflow-server.py")


def build_requests(pdf_path, keep):
    calls = [
        ("autocad_app", {"action": "status"}),
        ("autocad_app", {"action": "new"}),
        ("autocad_draw", {"action": "setup", "discipline": "mech", "sheet": "A3"}),
        ("autocad_sentry", {"action": "snapshot", "label": "l5"}),
        ("autocad_draw", {"action": "sheet", "size": "A3", "fields": {
            "drawing_no": "L5-PROBE-001",
            "title": "L5 acceptance probe",
            "material": "Q235B",
        }}),
        ("autocad_sentry", {"action": "verdict", "label": "l5", "save_after": True}),
        ("autocad_plot", {"path": pdf_path}),
    ]
    if not keep:
        calls.append(("autocad_app", {"action": "close", "save_changes": False}))
    lines = [json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "acad-l5", "version": "1.0"}}})]
    lines.append(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}))
    for i, (tool, args) in enumerate(calls, start=2):
        lines.append(json.dumps({"jsonrpc": "2.0", "id": i, "method": "tools/call",
                                 "params": {"name": tool, "arguments": args}}))
    return "\n".join(lines) + "\n", calls


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--keep", action="store_true", help="leave the probe drawing open")
    ap.add_argument("--pdf", default=os.path.join(ROOT, "out", "l5-acceptance.pdf"))
    ap.add_argument("--timeout", type=float, default=420.0)
    args = ap.parse_args()

    os.makedirs(os.path.dirname(args.pdf), exist_ok=True)
    payload, calls = build_requests(args.pdf, args.keep)
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    proc = subprocess.Popen([sys.executable, SERVER], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            encoding="utf-8", errors="replace", env=env, cwd=ROOT)
    out, err = proc.communicate(payload, timeout=args.timeout)

    by_id, failed = {}, 0
    for line in out.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except Exception:
            continue
        if "id" in obj:
            by_id[obj["id"]] = obj

    for i, (tool, tool_args) in enumerate(calls, start=2):
        obj = by_id.get(i)
        label = f"{i - 1}. {tool} {json.dumps(tool_args, ensure_ascii=False)[:70]}"
        if obj is None:
            print(f"{label}\n    NO RESPONSE")
            failed += 1
            continue
        if "error" in obj:
            print(f"{label}\n    RPC ERROR {json.dumps(obj['error'], ensure_ascii=False)[:300]}")
            failed += 1
            continue
        result = obj.get("result") or {}
        text = "".join(p.get("text", "") for p in (result.get("content") or []) if isinstance(p, dict))
        if result.get("isError"):
            failed += 1
        print(f"{label}\n    {'ERR' if result.get('isError') else 'OK'}: {text[:800]}")

    pdf_ok = os.path.exists(args.pdf) and os.path.getsize(args.pdf) > 1000
    print(f"\nPDF: {args.pdf} exists={os.path.exists(args.pdf)} "
          f"bytes={os.path.getsize(args.pdf) if os.path.exists(args.pdf) else 0}")
    if err.strip():
        print("--- server stderr (tail) ---")
        print("\n".join(err.strip().splitlines()[-10:]))
    if failed or not pdf_ok:
        print(f"L5 FAILED ({failed} failed step(s), pdf_ok={pdf_ok})")
        return 1
    print("L5 PASSED: COM round trip, GB sheet setup, title block, structural verdict, PDF")
    return 0


if __name__ == "__main__":
    sys.exit(main())
