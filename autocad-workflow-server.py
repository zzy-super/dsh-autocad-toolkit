#!/usr/bin/env python3
"""autocad-workflow-server.py - DSH MCP server for AutoCAD 2025 (R25).

Speaks MCP over stdio (newline-delimited JSON-RPC). Drives a live AutoCAD
session through its ActiveX (COM) automation interface. Every write is routed
through AutoLISP, so it executes on AutoCAD's own UI thread (no rejected COM
calls, no half-finished commands) and stays undoable with a single Ctrl+Z.

Tools:
  autocad_status    version, active drawing, entity count, units, layers
  autocad_start     launch acad.exe (optionally a .dwg) and attach over COM
  autocad_lisp      evaluate an AutoLISP expression and return its value
  autocad_command   push a raw command string through SendCommand
  autocad_query     list model-space entities as handle|type|layer
  autocad_capture   render the current view to PNG so the agent can see it
  autocad_docs      list / open / new / save / saveas drawings
"""
import base64
import ctypes
import json
import math
import os
import re
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from ctypes import wintypes

# Match the physical-pixel coordinates GetWindowRect reports to what ImageGrab
# returns; without this a scaled display crops the screenshot.
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PER_MONITOR_AWARE
except Exception:  # noqa: BLE001
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:  # noqa: BLE001
        pass

for _s in (sys.stdin, sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

try:
    import pythoncom
    import pywintypes
    import win32com.client
    HAVE_COM = True
except Exception as _exc:  # pywin32 missing -> server still starts, tools explain
    HAVE_COM = False
    COM_IMPORT_ERROR = str(_exc)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
try:
    import acad_domain as DOM
    HAVE_DOMAIN = True
except Exception as _exc2:  # noqa: N816
    HAVE_DOMAIN = False
    DOM_IMPORT_ERROR = str(_exc2)

try:
    import acad_ops as OPS
    HAVE_OPS = True
except Exception as _exc3:  # noqa: N816
    HAVE_OPS = False
    OPS_IMPORT_ERROR = str(_exc3)

try:
    import acad_attrib as ATT
    HAVE_ATTRIB = True
except Exception as _exc4:  # noqa: N816
    HAVE_ATTRIB = False
    ATT_IMPORT_ERROR = str(_exc4)

try:
    import acad_sentry as SENT
    HAVE_SENTRY = True
except Exception as _exc5:  # noqa: N816
    HAVE_SENTRY = False
    SENT_IMPORT_ERROR = str(_exc5)

try:
    import acad_lint as LINT
    HAVE_LINT = True
except Exception as _exc6:  # noqa: N816
    HAVE_LINT = False
    LINT_IMPORT_ERROR = str(_exc6)

try:
    import acad_reactor as REACT
    HAVE_REACTOR = True
except Exception as _exc7:  # noqa: N816
    HAVE_REACTOR = False
    REACTOR_IMPORT_ERROR = str(_exc7)

try:
    import acad_rules as RULES
    HAVE_RULES = True
except Exception as _exc8:  # noqa: N816
    HAVE_RULES = False
    RULES_IMPORT_ERROR = str(_exc8)

try:
    import acad_layer as LAY
    HAVE_LAYER = True
except Exception as _exc9:  # noqa: N816
    HAVE_LAYER = False
    LAYER_IMPORT_ERROR = str(_exc9)

try:
    import acad_digest as DG
    HAVE_DIGEST = True
except Exception as _exc10:  # noqa: N816
    HAVE_DIGEST = False
    DIGEST_IMPORT_ERROR = str(_exc10)

try:
    import acad_vision as ACV
    HAVE_VISION = True
except Exception as _exc11:  # noqa: N816
    HAVE_VISION = False
    VISION_IMPORT_ERROR = str(_exc11)

try:
    import acad_batch as BATCH
    HAVE_BATCH = True
except Exception as _exc12:  # noqa: N816
    HAVE_BATCH = False
    BATCH_IMPORT_ERROR = str(_exc12)

HERE = os.path.dirname(os.path.abspath(__file__))
WORKSPACE = os.environ.get("DSH_ACAD_WORKSPACE") or HERE


def _find_acad():
    """env > the usual Autodesk roots; empty when AutoCAD is not installed."""
    env = os.environ.get("DSH_ACAD_EXE")
    if env:
        return env
    # Never hardcode a drive: this machine kept Autodesk on D:, the next one
    # will not. Probe the env roots, then every fixed drive's Program Files.
    roots = [os.environ.get("ProgramFiles", ""), os.environ.get("ProgramW6432", ""),
             os.environ.get("ProgramFiles(x86)", "")]
    roots += [letter + ":\\Program Files" for letter in "CDEFGH"]
    roots += [letter + ":\\Program Files (x86)" for letter in "CDEFGH"]
    for root in roots:
        if not root:
            continue
        base = os.path.join(root, "Autodesk")
        try:
            for name in sorted(os.listdir(base), reverse=True):
                if name.lower().startswith("autocad"):
                    exe = os.path.join(base, name, "acad.exe")
                    if os.path.exists(exe):
                        return exe
        except OSError:
            continue
    return ""


ACAD_EXE = _find_acad()
PROGID = os.environ.get("DSH_ACAD_PROGID", "AutoCAD.Application")
CAPTURE_DIR = os.path.join(WORKSPACE, "captures")
# AutoLISP is only loaded from a folder AutoCAD trusts (SECURELOAD=1 otherwise
# raises the "unsigned executable" dialog and blocks COM). Keep our scratch
# folder in one dedicated place and add exactly that folder to TRUSTEDPATHS.
BRIDGE = os.path.join(os.environ.get("LOCALAPPDATA", tempfile.gettempdir()), "dsh-autocad")
TMP = BRIDGE
PROFILE = os.environ.get("DSH_ACAD_PROFILE", "desktop")
BORN = int(time.time())

for _d in (CAPTURE_DIR, TMP):
    try:
        os.makedirs(_d, exist_ok=True)
    except OSError:
        pass

SERVER_INFO = {"name": "autocad-workflow", "version": "1.0.0"}
PROTOCOL = "2025-06-18"

# RPC_E_CALL_REJECTED / RPC_E_SERVERCALL_RETRYLATER: AutoCAD's UI thread was
# busy. Retry instead of surfacing "Call was rejected by callee" to the agent.
TRANSIENT = {-2147418111, -2147417846, -2147417845, -2147417843}


class ToolError(Exception):
    pass


def _hr(exc):
    hr = getattr(exc, "hresult", None)
    if hr is None:
        args = getattr(exc, "args", ())
        hr = args[0] if args and isinstance(args[0], int) else None
    return hr


def _retry(fn, tries=20, delay=0.35):
    """Call fn(), retrying while AutoCAD reports its thread is busy."""
    last = None
    for i in range(tries):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001
            last = exc
            if _hr(exc) in TRANSIENT and i < tries - 1:
                time.sleep(delay)
                continue
            raise
    raise last


def _com():
    if not HAVE_COM:
        raise ToolError(
            "pywin32 is not importable in this Python (" + COM_IMPORT_ERROR +
            "). Install it with: python -m pip install pywin32")
    pythoncom.CoInitialize()


_ACAD = None


def acad(launch=False, wait=240):
    """Attach to the running AutoCAD, optionally launching it first."""
    global _ACAD
    _com()
    if _ACAD is not None:
        try:
            _ = _ACAD.Version
            return _ACAD
        except Exception:  # noqa: BLE001
            _ACAD = None
    try:
        _ACAD = win32com.client.GetActiveObject(PROGID)
        return _ACAD
    except Exception:  # noqa: BLE001
        pass
    if not launch:
        raise ToolError(
            "AutoCAD is not running (nothing registered as " + PROGID + "). "
            "Call autocad_start first, or open a drawing in AutoCAD.")
    if not os.path.exists(ACAD_EXE):
        raise ToolError("acad.exe not found at " + ACAD_EXE)
    subprocess.Popen([ACAD_EXE, "/nologo"], close_fds=True)
    deadline = time.time() + wait
    while time.time() < deadline:
        try:
            _ACAD = win32com.client.GetActiveObject(PROGID)
            return _ACAD
        except Exception:  # noqa: BLE001
            time.sleep(1.0)
    raise ToolError(
        "AutoCAD was launched but never appeared in the COM running-object "
        "table within " + str(wait) + "s. If it is showing a sign-in or "
        "licence dialog, finish that first.")


def doc():
    ac = acad()
    # Right after Documents.Add() the new document is briefly not yet the active
    # one, so a single look races with activation.
    deadline = time.time() + 3.0
    last = None
    while True:
        try:
            d = _retry(lambda: ac.ActiveDocument)
            if d is not None:
                return d
            last = "ActiveDocument was null"
        except Exception as exc:  # noqa: BLE001
            last = str(exc)
        if time.time() >= deadline:
            break
        time.sleep(0.2)
    raise ToolError("No active drawing in AutoCAD (" + str(last) + "). "
                    "Open one with autocad_docs(action='open').")


def _lisp_str(s):
    """Quote as an AutoLISP string literal.

    AutoLISP strings may not contain a raw newline, so multi-line expressions
    have to travel as escaped \\n - otherwise the (load ...) file is a syntax
    error before the read happens and the call just times out.
    """
    body = (str(s).replace("\\", "\\\\")
                  .replace('"', '\\"')
                  .replace("\r\n", "\n")
                  .replace("\r", "\n")
                  .replace("\n", "\\n"))
    return '"' + body + '"'


_TRUSTED = False


def _ensure_trusted():
    """Make sure AutoCAD will (load) our scratch .lsp without a security prompt.

    Uses plain COM Get/SetVariable rather than a LISP round-trip so it works
    before anything is trusted yet. Only the dedicated bridge folder is added;
    SECURELOAD stays at its configured value.
    """
    global _TRUSTED
    if _TRUSTED:
        return
    if os.environ.get("DSH_ACAD_NO_TRUST"):
        _TRUSTED = True
        return
    d = doc()
    try:
        cur = str(_retry(lambda: d.GetVariable("TRUSTEDPATHS")) or "")
    except Exception as exc:  # noqa: BLE001
        raise ToolError("Cannot read TRUSTEDPATHS: " + str(exc))
    parts = [p for p in cur.split(";") if p.strip()]
    if BRIDGE.lower().rstrip("\\") not in [p.lower().rstrip("\\") for p in parts]:
        parts.append(BRIDGE)
        _retry(lambda: d.SetVariable("TRUSTEDPATHS", ";".join(parts)))
    _TRUSTED = True


def _decode(raw):
    for enc in ("utf-8", "mbcs", "gbk", "latin-1"):
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", "replace")


def lisp(expr, timeout=45):
    """Evaluate an AutoLISP expression inside AutoCAD; return its printed value.

    The expression travels as a *string* and is (read)/(eval)'d on the AutoCAD
    side, so both syntax errors and runtime errors come back as catchable
    vl-catch-all values instead of hanging the caller.
    """
    d = doc()
    # Fast path: the in-AutoCAD listener evaluates LISP in process through
    # acedEvaluateLisp, so there is no file to write, no command to send and no
    # response file to poll - and multi-line expressions need no escaping at all,
    # which retires the whole GBK trail-byte class of bug.
    if _hot_ready() and _hot_safe(expr):
        # Wrap exactly the way the cold path does, so the two channels return the
        # same contract: "OK value" for a result, "ERR message" for a LISP error.
        # Bare evaluation cannot tell nil from an error - both arrive as the same
        # resbuf type - and silently turning failures into nil is worse than slow.
        wrapped = ("(progn (setq dsh:r (vl-catch-all-apply '(lambda () " + expr +
                   ") nil))"
                   " (if (vl-catch-all-error-p dsh:r)"
                   "   (strcat \"ERR \" (vl-catch-all-error-message dsh:r))"
                   "   (if (= (type dsh:r) 'STR) (strcat \"OK \" dsh:r)"
                   "     (strcat \"OK \" (vl-prin1-to-string dsh:r)))))")
        hot = hot_call({"op": "eval", "lisp": wrapped}, timeout=min(float(timeout), 30.0))
        if hot is not None:
            text = str(hot.get("value") or "").rstrip("\r\n")
            if text == "OK":
                return ""
            if text.startswith("OK "):
                return text[3:]
            if text.startswith("ERR "):
                raise ToolError("AutoLISP: " + text[4:])
            if text == "ERR":
                raise ToolError("AutoLISP: error without message")
    _ensure_trusted()
    # If AutoCAD is mid-command its dispatch proxy loses its type info and every
    # call below would sit there until the timeout. Fail fast with something
    # actionable instead.
    try:
        _ = d.Name
    except Exception:  # noqa: BLE001
        raise ToolError(
            "AutoCAD is busy - a command or dialog is waiting for input. Press ESC "
            "in AutoCAD (or close the dialog), then retry.")
    tag = uuid.uuid4().hex[:12]
    req = os.path.join(TMP, "req_" + tag + ".lsp")
    resp = os.path.join(TMP, "resp_" + tag + ".txt")
    for path in (resp,):
        try:
            os.remove(path)
        except OSError:
            pass
    # The expression goes into its own .lsp and is (load)ed straight from disk.
    # Passing it as a string literal and (read)ing it back looks simpler but
    # breaks on Chinese: GBK trail bytes can be 0x5C ('\') or 0x22 ('"'), so the
    # second parse corrupts the source and the call just hangs. A direct load
    # also means multi-line expressions need no escaping at all.
    body = os.path.join(TMP, "expr_" + tag + ".lsp")
    with open(body, "w", encoding="mbcs", errors="replace") as fh:
        fh.write(expr)
    src = (
        "(progn\n"
        "  (setq dsh:r (vl-catch-all-apply '(lambda () (load " + _lisp_str(body) + ")) nil))\n"
        "  (setq dsh:s (if (vl-catch-all-error-p dsh:r)\n"
        "                  (strcat \"ERR \" (vl-catch-all-error-message dsh:r))\n"
        "                  (if (= (type dsh:r) 'STR)\n"
        "                      (strcat \"OK \" dsh:r)\n"
        "                      (strcat \"OK \" (vl-prin1-to-string dsh:r)))))\n"
        "  (setq dsh:f (open " + _lisp_str(resp) + " \"w\"))\n"
        "  (write-line dsh:s dsh:f)\n"
        "  (close dsh:f)\n"
        "  (princ))\n"
    )
    with open(req, "w", encoding="mbcs", errors="replace") as fh:
        fh.write(src)
    _retry(lambda: d.SendCommand("(load " + _lisp_str(req) + ") "))
    deadline = time.time() + timeout
    while time.time() < deadline:
        if os.path.exists(resp):
            time.sleep(0.05)
            try:
                raw = open(resp, "rb").read()
            except OSError:
                time.sleep(0.05)
                continue
            for path in (resp, req, body):
                try:
                    os.remove(path)
                except OSError:
                    pass
            text = _decode(raw).rstrip("\r\n")
            if text == "OK":
                return ""
            if text.startswith("OK "):
                return text[3:]
            if text == "ERR":
                raise ToolError("AutoLISP: (error without message)")
            if text.startswith("ERR "):
                raise ToolError("AutoLISP: " + text[4:])
            return text
        time.sleep(0.05)
    for path in (req, body):
        try:
            os.remove(path)
        except OSError:
            pass
    raise ToolError(
        "AutoLISP timed out after " + str(timeout) + "s. AutoCAD is probably "
        "waiting for input at a prompt or showing a dialog - clear it, then retry.")


def _doc_summary(d):
    parts = []
    try:
        parts.append("name=" + str(d.Name))
    except Exception:  # noqa: BLE001
        pass
    try:
        parts.append("path=" + str(d.FullName))
    except Exception:  # noqa: BLE001
        parts.append("path=<unsaved>")
    try:
        parts.append("modified=" + str(bool(d.Saved == False)))
    except Exception:  # noqa: BLE001
        pass
    return "  ".join(parts)


TOOLS = [
    {
        "name": "autocad_status",
        "description": ("Is AutoCAD running and what is open? Returns version, the "
                        "active drawing, model-space entity count, units, current "
                        "layer and layer list. Call this first."),
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "autocad_start",
        "description": ("Launch AutoCAD 2025 and attach over COM. Blocks until the "
                        "instance registers, or until `wait` seconds pass."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "dwg": {"type": "string", "description": "Optional absolute .dwg path to open"},
                "wait": {"type": "integer", "default": 240, "description": "Max seconds to wait"},
            },
        },
    },
    {
        "name": "autocad_lisp",
        "description": (
            "Evaluate one AutoLISP expression in AutoCAD and return its value; a "
            "string comes back raw, anything else printed with princ. The escape "
            "hatch for what the typed tools do not cover: entmake to draw, ssget to "
            "select, command to run, vl-load-com + vla-* for ActiveX. Load the "
            "autocad-2025-drafting skill before writing entmake by hand - it carries "
            "the subclass-marker, angle-unit and text-style rules."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "expr": {"type": "string", "description": "One AutoLISP expression"},
                "timeout": {"type": "integer", "default": 45},
            },
            "required": ["expr"],
        },
    },
    {
        "name": "autocad_command",
        "description": (
            "Send a raw AutoCAD command string (SendCommand). Use for interactive "
            "commands that AutoLISP (command ...) handles poorly, e.g. "
            "'_ZOOM _E ' or '_.LAYER ...'. Space and newline act as Enter. Never "
            "send a command that opens a dialog."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "command": {"type": "string", "description": "Command string"},
                "settle": {"type": "number", "default": 0.4,
                           "description": "Seconds to wait after sending"},
            },
            "required": ["command"],
        },
    },
    {
        "name": "autocad_query",
        "description": ("List model-space entities as 'handle|type|layer' lines, "
                        "plus a total count. Filter by layer and/or entity type."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "layer": {"type": "string", "description": "Layer name glob-free exact match"},
                "type": {"type": "string", "description": "DXF type, e.g. LINE, CIRCLE, INSERT"},
                "limit": {"type": "integer", "default": 100},
            },
        },
    },
    {
        "name": "autocad_capture",
        "description": ("Screenshot the AutoCAD drawing area and return it as an image "
                        "so you can actually look at the drawing. Renders the window off "
                        "screen (PrintWindow, works while AutoCAD is behind another app) "
                        "and crops to the drawing viewport, so the pixels are the sheet "
                        "and not the ribbon. Pass bbox to frame a region first and scale "
                        "to magnify it - that is what makes a 0.5 mm gap visible. Use "
                        "after every batch of edits to verify the result."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "zoom_extents": {"type": "boolean", "default": True,
                                 "description": "Run ZOOM _E before capturing"},
                "bbox": {"type": "array", "items": {"type": "number"},
                         "description": "[x0,y0,x1,y1] drawing coordinates to zoom to first"},
                "crop": {"type": "boolean", "default": True,
                         "description": "Crop to the drawing viewport (drops ribbon/status)"},
                "scale": {"type": "integer", "default": 1,
                          "description": "Upscale factor for the cropped image (2-3 to inspect detail)"},
                "baseline": {"type": "string",
                             "description": "Baseline name to compare against (defaults to the file stem)"},
                "approve": {"type": "boolean", "default": False,
                            "description": "Store this shot as the approved baseline for `baseline`"},
                "diff": {"type": "boolean", "default": False,
                         "description": "Compare against the baseline and report where pixels changed, in drawing units"},
                "diff_threshold": {"type": "integer", "default": 24,
                                   "description": "Per-channel difference (0-255) that counts as changed; lower is more sensitive (6 catches a one-shade change)"},
                "diff_min_px": {"type": "integer", "default": 40,
                                "description": "Noise floor in pixels; 0 reports every changed pixel"},
                "diff_min_pct": {"type": "number", "default": 0.0,
                                 "description": "Treat changes below this percentage as noise (0.1 = one part in a thousand)"},
                "ocr": {"type": "boolean", "default": False,
                        "description": "Read the text in the capture with Windows OCR and report it with drawing coordinates"},
                "ocr_limit": {"type": "integer", "default": 40,
                              "description": "Max OCR lines to list"},
                "name": {"type": "string", "description": "Optional file stem"},
            },
        },
    },
    {
        "name": "autocad_docs",
        "description": ("Drawing documents: list open ones, open/new/save/saveas/close. "
                        "close acts on the active drawing unless path names another."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string",
                           "enum": ["list", "open", "new", "save", "saveas", "close"]},
                "path": {"type": "string", "description": "Absolute .dwg path for open/saveas"},
                "save_changes": {"type": "boolean", "default": False,
                                 "description": "For close: save before closing"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "autocad_setup",
        "description": (
            "Apply a discipline standard to the active drawing: units, GB layers "
            "(粗实线/细实线/中心线/虚线/尺寸/文字...), GB text styles (gbenor+gbcbig so "
            "Chinese renders), a DSH_DIM dimension style scaled for the sheet, and "
            "loaded linetypes. Idempotent - run it first on any new drawing. Pass "
            "sheet='A3' to also draw the frame and title block."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "discipline": {"type": "string", "enum": ["mech", "elec", "process"],
                               "default": "mech"},
                "scale": {"type": "number", "default": 1.0,
                          "description": "Drawing scale, e.g. 2 for 1:2"},
                "sheet": {"type": "string", "enum": ["A0", "A1", "A2", "A3", "A4"],
                          "description": "Optional sheet to draw as well"},
            },
        },
    },
    {
        "name": "autocad_sheet",
        "description": ("Draw a GB sheet frame (25 mm binding edge) plus the 180x56 "
                        "title block, and fill it. fields keys: unit, dwg_no, title, "
                        "scale, material, designed, designed_sign, designed_date, "
                        "checked, checked_sign, checked_date, approved, approved_sign, "
                        "approved_date."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "size": {"type": "string", "enum": ["A0", "A1", "A2", "A3", "A4"],
                         "default": "A3"},
                "landscape": {"type": "boolean", "default": True},
                "fields": {"type": "object", "description": "Title block values"},
                "with_title": {"type": "boolean", "default": True},
            },
        },
    },
    {
        "name": "autocad_symbol",
        "description": (
            "Standard symbol library for 机械 / 电气 / 工艺 P&ID. action=list names "
            "every symbol with its Chinese label; action=insert places one as a block "
            "at x,y with rotation, scale, optional caption and optional attributes; "
            "action=sheet lays the library out in a captioned grid. The reply lists "
            "the inserted symbol's wiring ports - feed those tags to autocad_connect. "
            "Each insert also carries XDATA (kind/tag/label), so autocad_recognize "
            "reads its identity instead of guessing from nearby text."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "insert", "part", "sheet"],
                           "default": "list"},
                "name": {"type": "string", "description": "Symbol name for insert"},
                "family": {"type": "string", "enum": ["bolt_hex", "nut_hex", "washer_flat"],
                           "description": "action=part: standard-part family"},
                "spec": {"type": "string", "description": "action=part: size, e.g. M10"},
                "length": {"type": "number", "description": "action=part: bolt length in mm"},
                "points": {"type": "array",
                           "items": {"type": "array", "items": {"type": "number"}},
                           "description": "action=part: [[x,y] or [x,y,rot], ...]; one block "
                                          "definition is created and one INSERT is placed per point"},
                "show_attrs": {"type": "boolean", "default": False,
                               "description": "action=part: draw the attribute stack; metadata "
                                              "(STD/SPEC/LEN/MAT) is always stored either way"},
                "x": {"type": "number"},
                "y": {"type": "number"},
                "rot": {"type": "number", "default": 0.0, "description": "Rotation, degrees"},
                "scale": {"type": "number", "default": 1.0},
                "layer": {"type": "string", "description": "Override the default layer"},
                "label": {"type": "string", "description": "Caption under the symbol"},
                "tag": {"type": "string",
                        "description": "Wiring handle for autocad_connect; auto if omitted"},
                "attrs": {"type": "array", "items": {"type": "string"},
                          "description": "Attribute tags to define on the block, e.g. "
                                         "['位号','名称']; stacked under the symbol"},
                "values": {"type": "object",
                           "description": "Initial values by tag, e.g. {'位号':'P-101'}"},
                "category": {"type": "string", "enum": ["mech", "elec", "process"]},
                "cols": {"type": "integer", "default": 8, "description": "For action=sheet"},
            },
        },
    },
    {
        "name": "autocad_connect",
        "description": (
            "Route orthogonal pipes/wires between symbol ports. Endpoints are "
            "{tag, port} (tags come from autocad_symbol action=insert, ports are "
            "listed in its reply) or {point:[x,y], dir:degrees}. The router leaves "
            "and enters exactly along each port's direction, so the line meets the "
            "symbol with no gap - this is the only correct way to wire symbols; "
            "hand-drawn lines will not line up. layer defaults to 管道; pass "
            "主回路/控制回路 for electrical. Optional route:[[x,y],...] forces waypoints, "
            "stub changes the 12 mm straight leg at each port, junction=true drops a "
            "connection dot at the start."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "items": {"type": "array", "items": {"type": "object"}},
            },
            "required": ["items"],
        },
    },
    {
        "name": "autocad_annotate",
        "description": (
            "Add annotations in one batch. Each item is an object with kind: "
            "linear/aligned {p1:[x,y], p2:[x,y], pos:[x,y]} | radius "
            "{center:[x,y], r} | diameter {center:[x,y], r} | angular {vertex:[x,y], "
            "p1:[x,y], p2:[x,y]} | leader {pts:[[x,y],...], text} | balloon "
            "{at:[x,y], number:'1', to:[x,y]} | centerline {at:[x,y], dx, dy} | text "
            "{at:[x,y], text, h, centre}. Dimensions use the DSH_DIM style, so run "
            "autocad_setup first. radius/diameter/angular are real DIMENSION "
            "entities built through ActiveX, so they never stall on a prompt."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "items": {"type": "array", "items": {"type": "object"}},
            },
            "required": ["items"],
        },
    },
    {
        "name": "autocad_table",
        "description": ("A BOM / 设备表 / 材料表 growing upward from (x, y). By default "
                        "writes a real ACAD_TABLE object - double-click editable and "
                        "visible to data extraction - and falls back to ruled lines if "
                        "the table API refuses. Set native=false to force the drawn form."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "x": {"type": "number"},
                "y": {"type": "number", "description": "Bottom-left corner"},
                "headers": {"type": "array", "items": {"type": "string"}},
                "rows": {"type": "array", "items": {"type": "array"}},
                "col_w": {"type": "array", "items": {"type": "number"}},
                "row_h": {"type": "number", "default": 7.0},
                "title": {"type": "string"},
                "layer": {"type": "string", "default": "文字"},
                "text_h": {"type": "number", "default": 2.8,
                           "description": "Only used by the drawn fallback"},
                "native": {"type": "boolean", "default": True},
            },
            "required": ["x", "y", "headers", "rows"],
        },
    },
    {
        "name": "autocad_extract",
        "description": ("Read the drawing back as structured data - handle, type, "
                        "layer, text content, block name - plus per-type/per-layer "
                        "counts. mode=audit adds checks: replacement-character text "
                        "(Chinese lost), entities stranded on layer 0, layers outside "
                        "the standard set, duplicate text."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {"type": "string", "enum": ["list", "audit", "connectivity"],
                         "default": "list",
                         "description": "connectivity = geometrically verify that every "
                                        "symbol port has a wire and every wire end lands "
                                        "on something"},
                "layer": {"type": "string", "description": "Filter by layer"},
                "type": {"type": "string", "description": "Filter by DXF type"},
                "tolerance": {"type": "number", "default": 0.6,
                              "description": "mm; matching slack for connectivity"},
            },
        },
    },
    {
        "name": "autocad_inspect",
        "description": (
            "Identify what is actually in the drawing, with geometry. Returns handle, "
            "type, layer plus per-type data: LINE ends, CIRCLE centre/r, ARC centre/r/"
            "start-end angles, LWPOLYLINE closed flag and vertices, TEXT string/position/"
            "height/rotation, INSERT block name/position/rotation/scale, DIMENSION value. "
            "mode=all selects everything; mode=window{p1,p2,crossing} selects a rectangle; "
            "mode=near{point,radius} a square around a point. Filter by layer/type, or by "
            "text wildcard. Use this before editing - it is how you find handles."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {"type": "string", "enum": ["all", "window", "near"],
                         "default": "all"},
                "layer": {"type": "string"},
                "type": {"type": "string", "description": "DXF type: LINE, CIRCLE, TEXT, INSERT..."},
                "text": {"type": "string", "description": "Wildcard match on text content"},
                "point": {"type": "array", "items": {"type": "number"},
                          "description": "[x,y] for mode=near"},
                "radius": {"type": "number", "default": 5.0},
                "p1": {"type": "array", "items": {"type": "number"}},
                "p2": {"type": "array", "items": {"type": "number"}},
                "crossing": {"type": "boolean", "default": False,
                             "description": "Window selects fully-enclosed only; crossing "
                                            "also selects entities that cross the edge"},
                "limit": {"type": "integer", "default": 200},
            },
        },
    },
    {
        "name": "autocad_edit",
        "description": (
            "Modify existing objects by handle (handles come from autocad_inspect/query). "
            "op=move{delta:[dx,dy]} | copy{delta,count} | array{rows,cols,dx,dy} | "
            "rotate{base:[x,y],angle:degrees} | scale{base,factor} | "
            "mirror{p1,p2,erase_source} | erase | offset{distance} | "
            "setprop{layer,color,linetype} | settext{text,height}. Built on ActiveX, so "
            "nothing can stall waiting for a pick. Returns changed/failed counts; a bad "
            "handle does not abort the rest."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "op": {"type": "string",
                       "enum": ["move", "copy", "array", "rotate", "scale", "mirror",
                                "erase", "offset", "setprop", "settext"]},
                "handles": {"type": "array", "items": {"type": "string"}},
                "delta": {"type": "array", "items": {"type": "number"}},
                "count": {"type": "integer", "default": 1},
                "rows": {"type": "integer", "default": 2},
                "cols": {"type": "integer", "default": 2},
                "dx": {"type": "number", "default": 0},
                "dy": {"type": "number", "default": 0},
                "base": {"type": "array", "items": {"type": "number"}},
                "angle": {"type": "number", "description": "degrees, counter-clockwise"},
                "factor": {"type": "number"},
                "p1": {"type": "array", "items": {"type": "number"}},
                "p2": {"type": "array", "items": {"type": "number"}},
                "erase_source": {"type": "boolean", "default": False},
                "distance": {"type": "number"},
                "layer": {"type": "string"},
                "color": {"type": "integer"},
                "linetype": {"type": "string"},
                "text": {"type": "string"},
                "height": {"type": "number"},
            },
            "required": ["op", "handles"],
        },
    },
    {
        "name": "autocad_view",
        "description": (
            "Frame the view deterministically before autocad_capture - a whole-window "
            "screenshot is too coarse to judge a 0.5 mm gap, so zoom in first. "
            "mode=extents | window{p1,p2} | center{center,height} | entity{handles} | "
            "scale{factor}. Returns the resulting VIEWSIZE and VIEWCTR."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {"type": "string",
                         "enum": ["extents", "window", "center", "entity", "scale"],
                         "default": "extents"},
                "p1": {"type": "array", "items": {"type": "number"}},
                "p2": {"type": "array", "items": {"type": "number"}},
                "center": {"type": "array", "items": {"type": "number"}},
                "height": {"type": "number", "description": "View height in drawing units"},
                "handles": {"type": "array", "items": {"type": "string"}},
                "factor": {"type": "number", "default": 2.0,
                           "description": "For mode=scale: >1 zooms in"},
            },
        },
    },
    {
        "name": "autocad_attrib",
        "description": (
            "Read and write block attributes - the native home for 位号/管号/型号/BOM "
            "columns, so ATTEDIT and AutoCAD data extraction see them too. "
            "mode=get lists handle/block/position and TAG=value pairs; mode=table emits "
            "one row per reference in a chosen tag order (feed it straight into "
            "autocad_table); mode=set writes values. Select with handles[], or block "
            "(library symbol name or full block name), or omit for every block "
            "reference."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {"type": "string", "enum": ["get", "table", "set"],
                         "default": "get"},
                "handles": {"type": "array", "items": {"type": "string"}},
                "block": {"type": "string",
                          "description": "Block name, or a symbol name like 'vessel'"},
                "tags": {"type": "array", "items": {"type": "string"},
                         "description": "For mode=table: column order"},
                "items": {"type": "array", "items": {"type": "object"},
                          "description": "For mode=set: [{handle, tag, value}]"},
            },
        },
    },
    {
        "name": "autocad_block",
        "description": (
            "Manage block definitions. action=list shows definitions with reference "
            "counts and flags blocks older than the current symbol library; "
            "action=redefine rebuilds those under their EXISTING name so every "
            "insertion picks up the new geometry (position/scale/rotation kept - this "
            "is how drawings made with an older library get upgraded); "
            "action=purge deletes unreferenced library blocks."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["list", "redefine", "purge"],
                           "default": "list"},
                "symbols": {"type": "array", "items": {"type": "string"},
                            "description": "For redefine: limit to these library symbols"},
                "blocks": {"type": "array", "items": {"type": "string"},
                           "description": "For redefine: limit to these block names"},
                "library_only": {"type": "boolean", "default": True},
                "limit": {"type": "integer", "default": 120},
            },
        },
    },
    {
        "name": "autocad_layer",
        "description": (
            "Read and reorganise layers: action=list (colour, linetype, frozen/locked/"
            "off and per-layer entity count), create, set, rename (references follow), "
            "move (reassign every entity from one layer to another), delete. This is "
            "how a drawing gets organised rather than merely described."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string",
                           "enum": ["list", "create", "set", "rename", "move", "delete"],
                           "default": "list"},
                "name": {"type": "string", "description": "Layer name (source for move)"},
                "new_name": {"type": "string",
                             "description": "Target name for rename/move"},
                "color": {"type": "integer", "description": "ACI colour index 1-255"},
                "linetype": {"type": "string"},
                "frozen": {"type": "boolean"},
                "locked": {"type": "boolean"},
                "off": {"type": "boolean"},
                "current": {"type": "boolean",
                            "description": "For set: also make it the current layer"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "autocad_watch",
        "description": (
            "Report what happened inside AutoCAD that this agent did not do. "
            "action=start arms reactors that append one line per event to a journal "
            "(commands always; pass objects=true to also track which entities were "
            "modified or erased, up to `cap` of them); action=read returns the tallies "
            "and the recent events; action=stop disarms; action=reset clears. Reading "
            "is pure file I/O and safe while a command runs. This is the only channel "
            "that sees hand edits - a grip drag is not a command, which is why "
            "objects=true matters."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string",
                           "enum": ["start", "read", "stop", "status", "reset",
                                    "rule", "rules", "clearrule",
                                    "library", "install", "load"],
                           "default": "read"},
                "objects": {"type": "boolean", "default": False,
                            "description": "For start: also track entity modifications"},
                "cap": {"type": "integer", "default": 300,
                        "description": "For start: max entities to attach the object reactor to"},
                "limit": {"type": "integer", "default": 40,
                          "description": "How many recent events to list"},
                "name": {"type": "string",
                         "description": "Rule name (rule/clearrule)"},
                "trigger": {"type": "string", "default": "always",
                            "description": "Rule trigger: 'always' or a command name"},
                "lisp": {"type": "string",
                         "description": "For action=rule: the form AutoCAD evaluates after each matching command"},
            },
        },
    },
    {
        "name": "autocad_lint",
        "description": (
            "Check a .dwg file on disk WITHOUT opening it in AutoCAD, through the "
            "headless core (accoreconsole). About a second per drawing, no window and "
            "no COM, so it never disturbs the session that is open. Reports census, "
            "layer-0 strays, text that lost Chinese, tables/inserts/blocks, extents and "
            "an empty-model-space check. Path may be a folder to sweep several drawings."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Absolute .dwg path, or a folder"},
                "limit": {"type": "integer", "default": 20,
                          "description": "Max drawings when path is a folder"},
                "timeout": {"type": "integer", "default": 180},
                "digest": {"type": "string", "enum": ["off", "auto", "model"],
                           "default": "off",
                           "description": "Compress a multi-drawing sweep; full text is saved to disk"},
            },
            "required": ["path"],
        },
    },
    {
        "name": "autocad_batch",
        "description": (
            "Apply ONE AutoLISP form to many drawings through the headless core - no "
            "window, no COM, about a second a file. The original is never edited: each "
            "file is copied to scratch, the form runs there, the copy is saved, verified "
            "and published to out_dir (default <dir>\\batch-out). inplace=true swaps it in "
            "after keeping a .bak. The form is inlined into a .scr, so it must be one "
            "self-contained (progn ...) - (load ...) is cancelled by SECURELOAD here."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Absolute .dwg path, or a folder"},
                "lisp": {"type": "string",
                         "description": "One form to evaluate in every drawing, e.g. (progn ...)"},
                "out_dir": {"type": "string",
                            "description": "Where results go; default <dir>\\batch-out"},
                "inplace": {"type": "boolean", "default": False,
                            "description": "Overwrite the originals (a .bak-<stamp> is kept)"},
                "limit": {"type": "integer", "default": 10},
                "timeout": {"type": "integer", "default": 180,
                            "description": "Per file"},
                "verify": {"type": "boolean", "default": True,
                           "description": "Re-lint each output and report its census"},
            },
            "required": ["path", "lisp"],
        },
    },
    {
        "name": "autocad_recognize",
        "description": (
            "Read the drawing as structure in one call: type/layer census, symbols "
            "grouped by library kind and paired with the label nearest to them, "
            "unlabelled symbols, labels attached to nothing, and the anomalies worth "
            "knowing (lost Chinese, duplicated text, stray layer-0 entities, anything "
            "drawn outside the sheet frame). Use this before editing to understand what "
            "is there; use autocad_inspect when you need exact geometry for handles."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "label_radius": {"type": "number", "default": 25.0,
                                 "description": "mm; how close a text must be to count as a symbol's label"},
                "label": {"type": "string", "description": "Optional title for the report"},
                "digest": {"type": "string", "enum": ["off", "auto", "model"],
                           "default": "off",
                           "description": "auto: use the resident small model if the CAD switch loaded it, else rule-based; model: force it; full text is saved to disk either way"},
            },
        },
    },
    {
        "name": "autocad_plot",
        "description": (
            "Plot the active layout to a PDF via the DWG To PDF driver and verify the "
            "file. Call it with no path to list the available paper names for the "
            "device. Forces BACKGROUNDPLOT off - with background plotting on, the plot "
            "APIs report success and write nothing."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "Absolute .pdf path"},
                "paper": {"type": "string",
                          "default": "ISO_A3_(420.00_x_297.00_MM)",
                          "description": "Canonical media name; call without path to list"},
                "device": {"type": "string", "default": "DWG To PDF.pc3"},
                "plottype": {"type": "integer", "default": 1,
                             "description": "0 display, 1 extents, 2 limits, 3 view, 4 window"},
                "rotation": {"type": "integer", "default": 0,
                             "description": "0/1/2/3 = 0/90/180/270 degrees"},
            },
        },
    },
    {
        "name": "autocad_sentry",
        "description": (
            "Snapshot the drawing's structure and judge what changed - the drawing "
            "equivalent of a regression sentinel. action=snapshot{label} records every "
            "entity's type/layer/shape/position plus block attributes and the "
            "connectivity/audit checks; action=verdict{label} takes a fresh snapshot, "
            "diffs it against the saved one and returns a verdict with an exit code: "
            "NO_CHANGE 0, ANNOTATION_ONLY 0, GEOMETRY_MOVED / GEOMETRY_CHANGED / "
            "STRUCTURE_ADDED / LAYER_CHANGED 2 (needs review), STRUCTURE_REMOVED / "
            "CONNECTIVITY_BROKEN / TEXT_LOST 3 (fail). Decided from geometry, not "
            "pixels, so 'moved +100.000 mm' is exact. Use it after any edit instead of "
            "eyeballing a screenshot; action=list shows saved snapshots."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["snapshot", "verdict", "list"],
                           "default": "verdict"},
                "label": {"type": "string", "default": "latest",
                          "description": "Snapshot name; the base for verdict"},
                "save_after": {"type": "boolean", "default": False,
                               "description": "Also store the post-change snapshot"},
            },
        },
    },
]


# ---------------------------------------------------------- hot bridge client
# cad-hot-bridge runs *inside* AutoCAD and answers on a loopback socket. While
# the composer switch is on CAD that listener is up, so the most frequent calls
# skip the file write + SendCommand + poll round trip entirely.

HOT_PORT = int(os.environ.get("DSH_CAD_HOT_PORT", "9421"))
_HOT_OK = False          # last probe result; the warmer keeps it current


def hot_call(req, timeout=2.0):
    """One request/response over the hot socket. None means "use the cold path"."""
    try:
        sock = socket.create_connection(("127.0.0.1", HOT_PORT), timeout=timeout)
    except OSError:
        return None
    try:
        sock.sendall((json.dumps(req) + "\n").encode("utf-8"))
        buf = b""
        while not buf.endswith(b"\n") and len(buf) < (1 << 20):
            chunk = sock.recv(65536)
            if not chunk:
                break
            buf += chunk
        if not buf.strip():
            return None
        data = json.loads(buf.decode("utf-8", errors="replace").strip())
        if not isinstance(data, dict) or not data.get("ok"):
            return None
        return data
    except Exception:  # noqa: BLE001 - any failure just falls back
        return None
    finally:
        try:
            sock.close()
        except Exception:  # noqa: BLE001
            pass


# The listener evaluates LISP on its own socket thread, which is fine for reads
# and fatal for everything else. Measured here, in this order:
#   * (vla-load ...) off-context wedged the interpreter permanently - after it,
#     even (+ 1 1) returned nil and the cold (load ...) path never ran again;
#   * entmod (a database write) off-context took AutoCAD down.
# So the fast path is read-only: ssget / entget / getvar / arithmetic. Anything
# that mutates the database, touches ActiveX or runs a command stays on the file
# path, which is fed through the command line like any user input.
HOT_UNSAFE = ("vla-", "vlax-", "vlr-", "vl-cmdf", "command", "sendcommand",
              "entmake", "entmod", "entdel", "entupd", "regapp", "setvar",
              "vl-file-", "dictadd", "dictsearch")


def _hot_safe(expr):
    low = expr.lower()
    return not any(tok in low for tok in HOT_UNSAFE)


def _hot_ready():
    """Is the in-AutoCAD listener there right now?

    The warmer keeps _HOT_OK current, but the flag must not gate the first call
    after startup: a refused loopback connect returns immediately, so probing on
    demand is cheaper than silently using the slow path for ten seconds.
    """
    global _HOT_OK
    if _HOT_OK:
        return True
    _HOT_OK = hot_call({"op": "ping"}, 0.4) is not None
    return _HOT_OK


def _warm():
    """Pre-attach while the bundle is loaded instead of on the first call.

    The switch owns this process: turning CAD on starts it, turning CAD off
    kills it. Everything expensive — the COM attach, the TRUSTEDPATHS edit, the
    hot-channel probe — happens here, so the first real tool call is already
    warm and lands on the fast path.
    """
    global _HOT_OK
    while True:
        _HOT_OK = hot_call({"op": "ping"}, 0.8) is not None
        try:
            acad()
            try:
                _ensure_trusted()
            except Exception:  # noqa: BLE001
                pass
        except Exception:  # noqa: BLE001 - AutoCAD not running yet
            pass
        time.sleep(30 if _HOT_OK else 10)


def _status():
    hot = hot_call({"op": "status"}, 1.5)
    if hot:
        return "\n".join([
            "AutoCAD: connected   channel=hot (127.0.0.1:" + str(HOT_PORT) + ")",
            "version=" + str(hot.get("version")),
            "drawing=" + str(hot.get("drawing")),
            "entities=" + str(hot.get("entities")) +
            "  layers=" + str(hot.get("layers")) +
            "  current-layer=" + str(hot.get("clayer")),
            "(cold path still serves inspect / extract / annotate / symbols)",
        ])
    try:
        ac = acad()
    except ToolError as exc:
        return "AutoCAD: not connected\n" + str(exc)
    out = ["AutoCAD: connected"]
    for label, getter in (
        ("version", lambda: ac.Version),
        ("product", lambda: ac.Caption),
        ("visible", lambda: ac.Visible),
        ("documents", lambda: ac.Documents.Count),
    ):
        try:
            out.append(label + "=" + str(getter()))
        except Exception as exc:  # noqa: BLE001
            out.append(label + "=? (" + str(exc) + ")")
    try:
        d = doc()
        out.append(_doc_summary(d))
    except ToolError as exc:
        out.append("active-drawing: none (" + str(exc) + ")")
        return "\n".join(out)
    info = lisp(
        '(progn (setq n 0) (if (setq s (ssget "_X" \'((410 . "Model")))) '
        '(setq n (sslength s))) '
        '(list (itoa n) (getvar "INSUNITS") (getvar "CLAYER") '
        '(itoa (length (dictsearch (namedobjdict) "ACAD_LAYER"))) '
        '(getvar "DWGNAME") (getvar "ACADVER")))', timeout=30)
    out.append("model-entities|units|current-layer|layers|dwgname|acadver=" + info)
    try:
        layers = lisp('(progn (setq o "") (setq d (tblnext "LAYER" T)) '
                      '(while d (setq o (strcat o (cdr (assoc 2 d)) " ")) '
                      '(setq d (tblnext "LAYER"))) o)', timeout=30)
        out.append("layer-table=" + layers.strip()[:600])
    except ToolError:
        pass
    return "\n".join(out)


def _start(a):
    ac = acad(launch=True, wait=int(a.get("wait", 240)))
    try:
        ac.Visible = True
    except Exception:  # noqa: BLE001
        pass
    lines = ["AutoCAD attached: version=" + str(ac.Version)]
    dwg = (a.get("dwg") or "").strip()
    if dwg:
        if not os.path.exists(dwg):
            raise ToolError("dwg not found: " + dwg)
        _retry(lambda: ac.Documents.Open(dwg))
        lines.append("opened " + dwg)
    try:
        lines.append(_doc_summary(doc()))
    except ToolError as exc:
        lines.append("no drawing open yet: " + str(exc))
    return "\n".join(lines)


def _command(a):
    cmd = a["command"]
    # The hot listener runs a command synchronously in AutoCAD's own context and
    # takes an argument vector; anything carrying LISP or quotes stays cold.
    if _HOT_OK and "(" not in cmd and '"' not in cmd and ";" not in cmd:
        parts = [p for p in cmd.strip().split() if p]
        if parts and hot_call({"op": "send", "cmd": parts}, 5.0):
            time.sleep(float(a.get("settle", 0.3)))
            return "sent (hot): " + cmd.strip()
    d = doc()
    if not cmd.endswith((" ", "\n")):
        cmd = cmd + " "
    _retry(lambda: d.SendCommand(cmd))
    time.sleep(float(a.get("settle", 0.4)))
    return "sent: " + cmd.strip()


def _query(a):
    layer = (a.get("layer") or "").strip()
    typ = (a.get("type") or "").strip().upper()
    limit = int(a.get("limit", 100))
    flt = "'((410 . \"Model\")"
    if layer:
        flt += " (8 . " + _lisp_str(layer) + ")"
    if typ:
        flt += " (0 . " + _lisp_str(typ) + ")"
    flt += ")"
    expr = (
        "(progn (setq ss (ssget \"_X\" " + flt + ")) "
        "(if (null ss) \"0\" "
        "(progn (setq n (sslength ss) i 0 out (strcat (itoa n) \"\\n\")) "
        "(repeat (min n " + str(max(1, limit)) + ") "
        "(setq e (entget (ssname ss i))) "
        "(setq out (strcat out (cdr (assoc 5 e)) \"|\" (cdr (assoc 0 e)) \"|\" "
        "(cdr (assoc 8 e)) \"\\n\")) (setq i (1+ i))) out)))"
    )
    return lisp(expr, timeout=60)


def _printwindow_png(hwnd, path):
    """Render the whole window into a PNG, off screen. Returns (w, h) or None.

    PW_RENDERFULLCONTENT asks DWM for the composed surface, so this works while
    AutoCAD is behind another window and it captures the part of the frame that
    hangs past the bottom of the monitor - unlike a screen grab.
    """
    try:
        import win32gui
        import win32ui
        from PIL import Image
    except Exception:  # noqa: BLE001
        return None
    user32 = ctypes.windll.user32
    rect = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        return None
    w, h = rect.right - rect.left, rect.bottom - rect.top
    if w < 50 or h < 50:
        return None
    tmp = os.path.join(TMP, "printwindow.bmp")
    hdc = src = mem = bmp = None
    try:
        hdc = win32gui.GetWindowDC(hwnd)
        src = win32ui.CreateDCFromHandle(hdc)
        mem = src.CreateCompatibleDC()
        bmp = win32ui.CreateBitmap()
        bmp.CreateCompatibleBitmap(src, w, h)
        mem.SelectObject(bmp)
        if not user32.PrintWindow(hwnd, mem.GetSafeHdc(), 2):
            return None
        bmp.SaveBitmapFile(mem, tmp)
    except Exception:  # noqa: BLE001
        return None
    finally:
        try:
            if mem is not None:
                mem.DeleteDC()
            if src is not None:
                src.DeleteDC()
            if hdc is not None:
                win32gui.ReleaseDC(hwnd, hdc)
        except Exception:  # noqa: BLE001
            pass
    try:
        img = Image.open(tmp).convert("RGB")
    except Exception:  # noqa: BLE001
        return None
    lo, hi = img.convert("L").getextrema()
    if hi - lo < 10:
        return None  # uniform sheet: the GPU surface did not render here
    img.save(path)
    try:
        os.remove(tmp)  # the BMP is ~15 MB; keep only the PNG
    except OSError:
        pass
    return img.size


def _viewport_rect(hwnd):
    """The drawing viewport rectangle inside AutoCAD's window, in window pixels.

    PrintWindow returns the whole frame, so most of the pixels were ribbon, panels
    and the status bar. The drawing area is a child window: enumerating children
    and taking the largest visible one is exact, and unlike a fixed inset it
    survives ribbon state, panel docking and window resizing.
    """
    user32 = ctypes.windll.user32

    class RECT(ctypes.Structure):
        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                    ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

    main = RECT()
    if not user32.GetWindowRect(ctypes.wintypes.HWND(hwnd), ctypes.byref(main)):
        return None
    mw, mh = main.right - main.left, main.bottom - main.top
    if mw <= 0 or mh <= 0:
        return None

    best = {"area": 0, "rect": None}
    CB = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.wintypes.HWND,
                            ctypes.wintypes.LPARAM)

    def cb(child, _param):
        if not user32.IsWindowVisible(child):
            return True
        r = RECT()
        if not user32.GetWindowRect(child, ctypes.byref(r)):
            return True
        w, h = r.right - r.left, r.bottom - r.top
        if w < 200 or h < 150:
            return True
        area = w * h
        if area > best["area"]:
            best["area"] = area
            best["rect"] = (r.left - main.left, r.top - main.top, w, h)
        return True

    user32.EnumChildWindows(ctypes.wintypes.HWND(hwnd), CB(cb), 0)
    return best["rect"]


def _crop_png(path, box, scale=1, max_side=2400):
    """Crop (and optionally upscale) a PNG in place. Returns the new size.

    max_side keeps the result useful: a 3x upscale of a full viewport produced a
    7632 px image, which costs context and gets downsampled back anyway.
    """
    try:
        from PIL import Image
    except Exception:  # noqa: BLE001
        return None
    try:
        with Image.open(path) as img:
            img.load()
            x, y, w, h = box
            x = max(0, min(int(x), img.width - 1))
            y = max(0, min(int(y), img.height - 1))
            w = max(1, min(int(w), img.width - x))
            h = max(1, min(int(h), img.height - y))
            out = img.crop((x, y, x + w, y + h))
            if scale and scale > 1:
                out = out.resize((out.width * int(scale), out.height * int(scale)),
                                 Image.LANCZOS)
            long_side = max(out.width, out.height)
            if max_side and long_side > max_side:
                ratio = max_side / float(long_side)
                out = out.resize((max(1, int(out.width * ratio)),
                                  max(1, int(out.height * ratio))), Image.LANCZOS)
            out.save(path)
            return out.size
    except Exception:  # noqa: BLE001
        return None


def _capture_post(path, hwnd, size, a, stem, note):
    """Crop + baseline/diff, shared by the PrintWindow and screen-grab paths.

    This used to live only in the PrintWindow branch, so whenever that render
    failed the fallback quietly skipped cropping and the baseline/diff work - the
    caller got a whole-window grab and no verdict, with no hint anything was
    missing.
    """
    if not size:
        return note
    if a.get("crop", True):
        rect = _viewport_rect(hwnd)
        if rect:
            try:
                user32 = ctypes.windll.user32

                class R(ctypes.Structure):
                    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]
                m = R()
                user32.GetWindowRect(ctypes.wintypes.HWND(hwnd), ctypes.byref(m))
                mw = max(1, m.right - m.left)
                mh = max(1, m.bottom - m.top)
                sx = size[0] / float(mw)
                sy = size[1] / float(mh)
                vx, vy, vw, vh = rect
                # SCREENSIZE is the drawing area only; the largest child window
                # still includes the model/layout tabs along the bottom.
                try:
                    cs = str(lisp('(getvar "SCREENSIZE")', timeout=8))
                    nums = re.findall(r"[-+]?\d*\.?\d+", cs)
                    if len(nums) >= 2:
                        vw = min(vw, int(float(nums[0]) * sx) + 2)
                        vh = min(vh, int(float(nums[1]) * sy) + 2)
                except (ToolError, ValueError):
                    pass
                cropped = _crop_png(path, (vx * sx, vy * sy, vw * sx, vh * sy),
                                    int(a.get("scale", 1) or 1))
                if cropped:
                    note = note.replace(" (full window)", "")
                    note = note.replace(
                        "captured " + str(size[0]) + "x" + str(size[1]),
                        "captured " + str(cropped[0]) + "x" + str(cropped[1]))
                    note += "  (drawing viewport, cropped from " + \
                            str(size[0]) + "x" + str(size[1]) + ")"
            except Exception:  # noqa: BLE001 - a failed crop must not lose the shot
                pass

    # Baselines and diffs: the structural sentinel cannot see an overlap, so the
    # render is compared against an approved reference instead.
    base = (a.get("baseline") or stem).strip()
    if a.get("approve"):
        try:
            ACV.approve(base, path, {"stem": stem})
            note += "\nbaseline approved: " + base
        except Exception as exc:  # noqa: BLE001
            note += "\nbaseline approve failed: " + str(exc)
    elif a.get("diff"):
        view = None
        try:
            vs = str(lisp('(list (car (getvar "VIEWCTR")) (cadr (getvar "VIEWCTR")) '
                          '(getvar "VIEWSIZE"))', timeout=10))
            nums = re.findall(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", vs)
            if len(nums) >= 3:
                view = {"center": (float(nums[0]), float(nums[1])),
                        "size": float(nums[2])}
        except (ToolError, ValueError):
            view = None
        try:
            res = ACV.compare(path, base, view,
                            threshold=a.get("diff_threshold"),
                            min_px=a.get("diff_min_px"),
                            min_pct=a.get("diff_min_pct"))
            if not res.get("have_baseline"):
                note += ("\nno baseline '" + base + "' yet - approve this shot with "
                         "approve=true")
            elif res.get("error"):
                note += "\ndiff failed: " + str(res["error"])
            elif res.get("noise"):
                note += ("\ndiff vs '" + base + "': no significant change (%d px, "
                         "below the noise floor)" % res["changed_px"])
            else:
                note += ("\ndiff vs '" + base + "': %.3f%% changed (%d px)"
                         % (res["changed_pct"], res["changed_px"]))
                if res.get("bbox_units"):
                    note += ("\n  changed region: (%.1f,%.1f)-(%.1f,%.1f) drawing units"
                             % res["bbox_units"])
                elif res.get("bbox_px"):
                    note += "\n  changed region: " + str(res["bbox_px"]) + " px"
                for i, rg in enumerate(res.get("regions") or []):
                    note += ("\n  region %d: %.2f%% of frame at %s px"
                             % (i + 1, rg["pct"], rg["px"]))
        except Exception as exc:  # noqa: BLE001 - a diff failure must not lose the shot
            note += "\ndiff failed: " + str(exc)
    if a.get("ocr"):
        # Windows' own recognizer: 0.3 s, no model, and it returns boxes, so the
        # answer is "V-101 is at (118,97)" rather than a wall of text.
        view = None
        try:
            vs = str(lisp('(list (car (getvar "VIEWCTR")) (cadr (getvar "VIEWCTR")) '
                          '(getvar "VIEWSIZE"))', timeout=10))
            nums = re.findall(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", vs)
            if len(nums) >= 3:
                view = {"center": (float(nums[0]), float(nums[1])),
                        "size": float(nums[2])}
        except (ToolError, ValueError):
            view = None
        try:
            rows, err = ACV.ocr(path)
            if not rows:
                note += "\nocr: no text found" + ("  (" + err + ")" if err else "")
            else:
                try:
                    from PIL import Image
                    with Image.open(path) as im:
                        size = im.size
                except Exception:  # noqa: BLE001
                    size = (0, 0)
                mapped = ACV.px_to_units(rows, size, view)
                # OCR is the *last* channel, not the first. Anything stored in the
                # drawing is exact through entget, so cross-check every OCR line
                # against the real text: a hit is confirmed, a miss is either text
                # that is not an entity (table cell, attribute, dimension) or a
                # misread. That distinction is the difference between "reading" and
                # "guessing".
                api_texts = set()
                try:
                    raw = str(lisp(
                        '(progn (setq s (ssget "_X" (list (cons 410 "Model") '
                        '(cons 0 "TEXT,MTEXT"))) o "") '
                        '(if s (progn (setq i 0) (repeat (sslength s) '
                        '(setq t (cdr (assoc 1 (entget (ssname s i))))) '
                        '(if t (setq o (strcat o t "\\n"))) (setq i (1+ i))))) o)',
                        timeout=20))
                    for ln in raw.splitlines():
                        ln = ln.strip().replace(" ", "")
                        if ln:
                            api_texts.add(ln)
                except ToolError:
                    pass
                confirmed = 0
                lines = []
                for r in mapped[:int(a.get("ocr_limit", 40))]:
                    hit = r["text"].replace(" ", "") in api_texts if api_texts else False
                    if hit:
                        confirmed += 1
                    tag = "api" if hit else "ocr-only"
                    if r.get("at"):
                        lines.append("  %-24s at (%.1f,%.1f) h=%.1f  [%s]"
                                     % (r["text"][:24], r["at"][0], r["at"][1],
                                        r["height"], tag))
                    else:
                        lines.append("  %-24s [%s]" % (r["text"][:40], tag))
                note += ("\nocr: %d line(s), %d confirmed by the API, %d api-miss"
                         % (len(rows), confirmed, len(rows) - confirmed))
                note += "\n  [api] = the same string exists as an entity; [ocr-only] = " \
                        "not an entity text (table/attribute/dimension) or a misread"
                note += "\n" + "\n".join(lines)
        except Exception as exc:  # noqa: BLE001 - OCR must never lose the shot
            note += "\nocr failed: " + str(exc)
    return note


def _capture(a):
    """Screenshot the AutoCAD window.

    Deliberately never touches AutoCAD's command line: AutoCAD has no scriptable
    raster export (PNGOUT opens an input prompt and blocks), and a plotting path
    needs a PDF rasterizer this machine does not have. Capture is a PrintWindow
    render, falling back to a foreground screen grab.
    """
    try:
        from PIL import ImageGrab  # noqa: F401
    except Exception as exc:  # noqa: BLE001
        raise ToolError("Pillow is required for capture: " + str(exc))

    ac = acad()
    doc()
    try:
        hwnd = int(ac.HWND)
    except Exception:  # noqa: BLE001
        hwnd = 0
    if not hwnd:
        raise ToolError("Could not read the AutoCAD window handle.")

    pending = ""
    try:
        pending = lisp('(getvar "CMDNAMES")', timeout=8)
    except ToolError:
        pending = "<unreadable>"

    if a.get("zoom_extents", True):
        try:
            lisp('(command "_.ZOOM" "_E")', timeout=30)
        except ToolError:
            pass

    # A bbox first frames the view, so the crop below is spent on the region the
    # caller asked about instead of the whole sheet.
    bbox = a.get("bbox")
    if bbox and len(bbox) == 4:
        try:
            x0, y0, x1, y1 = [float(v) for v in bbox]
            lisp('(command "_.ZOOM" "_W" (list ' + "%.3f" % x0 + " " + "%.3f" % y0 +
                 ') (list ' + "%.3f" % x1 + " " + "%.3f" % y1 + '))', timeout=30)
        except (ToolError, ValueError, TypeError):
            pass

    stem = (a.get("name") or "").strip() or ("acad_view_" + time.strftime("%Y%m%d_%H%M%S"))
    path = os.path.join(CAPTURE_DIR, stem + ".png")

    size = _printwindow_png(hwnd, path)
    if size:
        note = "captured " + str(size[0]) + "x" + str(size[1]) + " (full window)"
        if pending:
            note += "  pending-command=" + pending
        return path + "\n" + _capture_post(path, hwnd, size, a, stem, note)

    # Fallback: raise the window and copy screen pixels.
    user32 = ctypes.windll.user32
    SW_RESTORE, SW_SHOW = 9, 5
    HWND_TOPMOST, HWND_NOTOPMOST = -1, -2
    SWP_NOMOVE, SWP_NOSIZE, SWP_SHOWWINDOW = 0x0002, 0x0001, 0x0040
    flags = SWP_NOMOVE | SWP_NOSIZE | SWP_SHOWWINDOW
    try:
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        if not user32.IsWindowVisible(hwnd):
            user32.ShowWindow(hwnd, SW_SHOW)
        # The foreground lock refuses a plain SetForegroundWindow from a
        # background process; borrowing the foreground thread's input queue and
        # briefly going topmost is what actually raises it.
        fg = user32.GetForegroundWindow()
        if fg and fg != hwnd:
            tid_fg = user32.GetWindowThreadProcessId(fg, None)
            tid_me = user32.GetWindowThreadProcessId(hwnd, None)
            if tid_fg and tid_me and tid_fg != tid_me:
                user32.AttachThreadInput(tid_fg, tid_me, True)
                user32.SetForegroundWindow(hwnd)
                user32.AttachThreadInput(tid_fg, tid_me, False)
        user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, flags)
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
        user32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, flags)
    except Exception:  # noqa: BLE001
        pass

    deadline = time.time() + 3.0
    while time.time() < deadline:
        if user32.GetForegroundWindow() == hwnd:
            break
        time.sleep(0.1)
    if user32.GetForegroundWindow() != hwnd:
        raise ToolError(
            "PrintWindow produced nothing and AutoCAD could not be raised to the "
            "foreground, so a screen grab would capture whatever is on top of it. "
            "Bring the AutoCAD window into view and retry.")
    if not user32.IsWindowVisible(hwnd):
        raise ToolError(
            "AutoCAD's window reports itself as hidden (another virtual desktop, "
            "or minimised to tray). Restore it on this desktop and retry.")
    time.sleep(0.35)

    rect = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        raise ToolError("GetWindowRect failed for hwnd " + str(hwnd))
    left, top, right, bottom = rect.left, rect.top, rect.right, rect.bottom
    if right - left < 50 or bottom - top < 50:
        raise ToolError("AutoCAD window has no usable size (minimised?).")
    img = ImageGrab.grab(bbox=(left, top, right, bottom), all_screens=True)
    img.save(path)
    note = "captured " + str(img.size[0]) + "x" + str(img.size[1]) + " (screen grab)"
    screen_w = user32.GetSystemMetrics(0)
    screen_h = user32.GetSystemMetrics(1)
    if (right - left) > screen_w or (bottom - top) > screen_h:
        note += ("  WARNING: the window is larger than the screen, so this grab is "
                 "clipped - maximise the AutoCAD window for a full view")
    if pending:
        note += "  pending-command=" + pending
    return path + "\n" + _capture_post(path, hwnd, img.size, a, stem, note)


def _docs(a):
    ac = acad()
    action = a.get("action")
    if action == "list":
        lines = []
        for i in range(_retry(lambda: ac.Documents.Count)):
            try:
                lines.append(_doc_summary(ac.Documents.Item(i)))
            except Exception as exc:  # noqa: BLE001
                lines.append("doc[" + str(i) + "] error=" + str(exc))
        try:
            lines.append("active: " + _doc_summary(doc()))
        except ToolError:
            pass
        return "\n".join(lines) or "(no drawings)"
    if action == "new":
        _retry(lambda: ac.Documents.Add())
        d = doc()
        _forget_placements(str(d.Name))
        return "new drawing: " + _doc_summary(d)
    if action == "close":
        want = (a.get("path") or "").strip()
        save = bool(a.get("save_changes", False))
        target = None
        if want:
            base = os.path.basename(want).lower()
            for i in range(_retry(lambda: ac.Documents.Count)):
                cand = ac.Documents.Item(i)
                try:
                    if str(cand.Name).lower() == base or \
                            str(cand.FullName).lower() == want.lower():
                        target = cand
                        break
                except Exception:  # noqa: BLE001
                    continue
            if target is None:
                raise ToolError("no open drawing matches " + want)
        else:
            target = doc()
        name = str(target.Name)
        _retry(lambda: target.Close(save))
        return "closed " + name
    path = (a.get("path") or "").strip()
    if action == "open":
        if not path:
            raise ToolError("path is required for action=open")
        if not os.path.exists(path):
            raise ToolError("not found: " + path)
        _retry(lambda: ac.Documents.Open(path))
        _forget_placements(os.path.basename(path))
        return "opened: " + _doc_summary(doc())
    if action in ("save", "saveas"):
        d = doc()
        if action == "save":
            _retry(lambda: d.Save())
            return "saved: " + _doc_summary(d)
        if not path:
            raise ToolError("path is required for action=saveas")
        _retry(lambda: d.SaveAs(path))
        return "saved as: " + _doc_summary(doc())
    raise ToolError("unknown action: " + str(action))


def _need_domain():
    if not HAVE_DOMAIN:
        raise ToolError("acad_domain.py / acad_standards.py are missing next to this "
                        "server: " + DOM_IMPORT_ERROR)


# ------------------------------------------------------- placement registry
# Ports only make sense together with the transform the symbol was inserted
# with, so every insert is recorded here and autocad_connect resolves a tag
# back to the exact world position of the port it names.

PLACEMENTS = os.path.join(TMP, "placements.json")
UPGRADED = os.path.join(TMP, "upgraded.json")
SNAPDIR = os.path.join(TMP, "snapshots")


def _safe_name(name):
    return "".join(c if (c.isalnum() or c in "._-") else "_" for c in str(name))[:60]


def _load_json(path):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:  # noqa: BLE001
        return {}


def _save_json(path, data):
    try:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)
    except Exception:  # noqa: BLE001
        pass


def _upgraded_set():
    """Blocks already redefined in place for the current library version.

    A redefinition keeps the existing block name on purpose (that is what makes
    references follow it), so the name alone can never say whether the geometry
    is current. This registry closes that loop.
    """
    data = _load_json(UPGRADED)
    ver = getattr(DOM, "GEOMETRY_VERSION", "v1")
    return set(data.get(_doc_key(), {}).get(ver, []))


def _mark_upgraded(names):
    data = _load_json(UPGRADED)
    ver = getattr(DOM, "GEOMETRY_VERSION", "v1")
    doc = data.setdefault(_doc_key(), {})
    doc[ver] = sorted(set(doc.get(ver, [])) | set(names))
    _save_json(UPGRADED, data)


def _load_placements():
    try:
        with open(PLACEMENTS, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:  # noqa: BLE001
        return {}


def _save_placements(data):
    try:
        with open(PLACEMENTS, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)
    except Exception:  # noqa: BLE001
        pass


def _doc_key():
    try:
        return str(doc().Name)
    except Exception:  # noqa: BLE001
        return "?"


def _forget_placements(key=None):
    data = _load_placements()
    if key is None:
        data.pop(_doc_key(), None)
    else:
        data.pop(key, None)
    _save_placements(data)


def _record_placement(tag, name, x, y, rot, scale):
    data = _load_placements()
    entry = data.setdefault(_doc_key(), [])
    entry.append({"tag": tag, "name": name, "x": x, "y": y, "rot": rot, "scale": scale})
    _save_placements(data)


def _find_placement(tag):
    data = _load_placements()
    order = [_doc_key()] + [k for k in data if k != _doc_key()]
    for key in order:
        for p in data.get(key, []):
            if p["tag"] == tag:
                return p
    raise ToolError("no placed symbol tagged '" + str(tag) + "' in this drawing. "
                    "Tags come from autocad_symbol action=insert (they live for the "
                    "lifetime of the document).")


def _next_tag(name):
    data = _load_placements()
    used = {p["tag"] for p in data.get(_doc_key(), [])}
    i = 1
    while (name + "#" + str(i)) in used:
        i += 1
    return name + "#" + str(i)


def _need_ops():
    if not HAVE_OPS:
        raise ToolError("acad_ops.py is missing next to this server: " + OPS_IMPORT_ERROR)


def _tables(a):
    """Read every native ACAD_TABLE cell through the ActiveX table object.

    Cell text is not an entity, so the entity API sees nothing inside a table and
    the only other way to read it was OCR off the pixels. This is the actual
    channel: exact strings, exact row/column, no recognition.
    """
    _need_ops()
    raw = lisp(OPS.TABLE_TEXT_LISP, timeout=180)
    tables = OPS.parse_table_rows(raw)
    if not tables:
        return "no native tables (nothing on layer/model space is an ACAD_TABLE)"
    lines = ["native tables: %d" % len(tables)]
    for handle, slot in tables.items():
        lines.append("")
        lines.append("handle %s  %d row(s) x %d column(s)" % (handle, slot["rows"], slot["cols"]))
        lines.append(OPS.table_grid_text(slot))
    return "\n".join(lines)


def _inspect(a):
    _need_ops()
    mode = a.get("mode", "all")
    layer = a.get("layer") or None
    etype = a.get("type") or None
    text = a.get("text") or None
    if (a.get("detail") or "geometry").strip() == "tables":
        return _tables(a)
    if mode == "window":
        ss = OPS.window_ss(a["p1"], a["p2"], crossing=bool(a.get("crossing")),
                           layer=layer, etype=etype, text=text)
    elif mode == "near":
        pt = a["point"]
        ss = OPS.near_ss(float(pt[0]), float(pt[1]), float(a.get("radius", 5.0)),
                         layer=layer, etype=etype, text=text)
    else:
        ss = OPS.all_ss(layer=layer, etype=etype, text=text)

    raw = lisp(OPS.describe_lisp(ss), timeout=240)
    rows = []
    for line in str(raw).splitlines():
        if not line.strip():
            continue
        parts = line.split("|")
        if len(parts) < 3:
            continue
        rows.append(parts)

    # A crossing window cannot select a shape that completely encloses the query
    # point, so a near search falls back to measuring every entity's geometry.
    if mode == "near" and not rows:
        raw = lisp(OPS.describe_lisp(OPS.all_ss(layer=layer, etype=etype, text=text)),
                   timeout=240)
        pt = (float(a["point"][0]), float(a["point"][1]))
        radius = float(a.get("radius", 5.0))
        for line in str(raw).splitlines():
            if not line.strip():
                continue
            parts = line.split("|")
            if len(parts) < 3:
                continue
            d = OPS.distance_to_entity(pt, parts[1], parts[3:])
            if d is not None and d <= radius:
                rows.append(parts + ["dist=" + "%.2f" % d])
    if not rows:
        return "nothing matched."

    limit = int(a.get("limit", 200))
    by_type, by_layer = {}, {}
    for p in rows:
        by_type[p[1]] = by_type.get(p[1], 0) + 1
        by_layer[p[2]] = by_layer.get(p[2], 0) + 1
    out = ["matched=" + str(len(rows)) + "  " +
           ", ".join(k + ":" + str(v) for k, v in sorted(by_type.items())),
           "layers: " + ", ".join(k + ":" + str(v) for k, v in sorted(by_layer.items()))]
    for p in rows[:limit]:
        out.append(p[0] + "  " + p[1].ljust(10) + " [" + p[2] + "]  " +
                   "  ".join(p[3:]))
    if len(rows) > limit:
        out.append("... " + str(len(rows) - limit) + " more (raise limit)")
    return "\n".join(out)


def _edit(a):
    _need_ops()
    handles = [h for h in (a.get("handles") or []) if str(h).strip()]
    if not handles:
        raise ToolError("handles is required - get them from autocad_inspect or "
                        "autocad_query first")
    return lisp(OPS.edit_lisp(handles, a.get("op"), a), timeout=240)


def _view(a):
    _need_ops()
    if a.get("mode", "extents") == "extents" and _HOT_OK:
        if hot_call({"op": "zoom"}, 5.0):
            return "zoomed to extents (hot)"
    return lisp(OPS.view_lisp(a.get("mode", "extents"), a), timeout=120)


def _need_attrib():
    if not HAVE_ATTRIB:
        raise ToolError("acad_attrib.py is missing next to this server: " +
                        ATT_IMPORT_ERROR)


def _block_ss(block):
    """Selection expression for INSERTs of a block - accepts the full block name
    or a library symbol name (which becomes a DSH_<SYMBOL>_* wildcard)."""
    name = str(block).strip()
    if not name:
        return None
    if not name.startswith("DSH_") and not any(c in name for c in "*?["):
        name = "DSH_" + name.upper() + "_*"
    return ("(ssget \"_X\" (list (cons 410 \"Model\") (cons 0 \"INSERT\") "
            "(cons 2 " + json.dumps(name) + ")))")


def _attrib(a):
    _need_attrib()
    mode = a.get("mode", "get")
    if mode == "set":
        items = [it for it in (a.get("items") or [])
                 if it.get("handle") and it.get("tag") is not None]
        if not items:
            raise ToolError("mode=set needs items [{handle, tag, value}]")
        return lisp(ATT.set_attr_lisp(items), timeout=240)

    handles = a.get("handles") or []
    if handles:
        ss = OPS.ss_from_handles(handles)
    elif a.get("block"):
        ss = _block_ss(a["block"])
    else:
        ss = "(ssget \"_X\" (list (cons 410 \"Model\") (cons 0 \"INSERT\")))"

    raw = lisp(ATT.read_attrs_lisp(ss), timeout=240)
    rows = []
    for line in str(raw).splitlines():
        if not line.strip():
            continue
        p = line.split("|")
        while len(p) < 4:
            p.append("")
        kv = {}
        for pair in p[3].split(";"):
            if "=" in pair:
                k, v = pair.split("=", 1)
                kv[k] = v
        rows.append({"handle": p[0], "block": p[1], "at": p[2], "kv": kv})
    if not rows:
        return "no block references found."

    if mode == "table":
        tags = a.get("tags") or sorted({k for r in rows for k in r["kv"]})
        out = ["tags: " + ", ".join(tags),
               str(len(rows)) + " block reference(s)",
               "|".join(["handle"] + list(tags))]
        for r in rows:
            out.append("|".join([r["handle"]] + [r["kv"].get(t, "") for t in tags]))
        return "\n".join(out)

    out = ["block references=" + str(len(rows))]
    for r in rows:
        pairs = "  ".join(k + "=" + v for k, v in r["kv"].items())
        out.append(r["handle"] + "  " + r["block"] + "  @" + r["at"] + "  " +
                   (pairs or "(no attributes)"))
    return "\n".join(out)


def _block(a):
    _need_attrib()
    action = a.get("action", "list")
    raw = lisp(ATT.block_list_lisp(), timeout=240)
    defs = []
    for line in str(raw).splitlines():
        if "|" not in line:
            continue
        parts = line.split("|")
        while len(parts) < 3:
            parts.append("")
        try:
            refs = int(parts[1])
        except ValueError:
            continue
        tags = tuple(t for t in parts[2].split(",") if t.strip())
        defs.append({"name": parts[0].strip(), "refs": refs, "tags": tags})

    def current_id(d):
        sym = DOM.symbol_from_block(d["name"]) if HAVE_DOMAIN else None
        if not sym or sym not in DOM.SYMBOLS:
            return None, sym
        return DOM.block_id(sym, d["tags"]), sym

    done = _upgraded_set()

    def is_stale(d):
        cur = current_id(d)[0]
        return cur is not None and cur != d["name"] and d["name"] not in done

    if action == "list":
        only_dsh = bool(a.get("library_only", True))
        rows = [d for d in defs if (not only_dsh or d["name"].startswith("DSH_"))]
        rows.sort(key=lambda d: (-d["refs"], d["name"]))
        out = ["block definitions=" + str(len(rows))]
        for d in rows[:int(a.get("limit", 120))]:
            sym = current_id(d)[1]
            mark = "  [older than library]" if is_stale(d) else ""
            out.append("%-38s refs=%-3d attrs=%-14s %s%s" % (
                d["name"], d["refs"],
                ",".join(d["tags"]) if d["tags"] else "-", sym or "", mark))
        stale = [d for d in rows if is_stale(d)]
        if stale:
            out.append("")
            out.append(str(len(stale)) + " block(s) are older than the current library; "
                       "run action=redefine to rebuild them in place")
        return "\n".join(out)

    if action == "redefine":
        want = a.get("symbols") or []
        names = a.get("blocks") or []
        specs = []
        for d in defs:
            if not is_stale(d):
                continue
            cur, sym = current_id(d)
            if names and d["name"] not in names:
                continue
            if want and sym not in want:
                continue
            specs.append((d["name"], sym, d["tags"]))
        if not specs:
            return "nothing to redefine - every library block already matches."
        res = lisp(ATT.block_redefine_lisp(specs), timeout=300)
        _mark_upgraded([s[0] for s in specs])
        return str(res) + "\n" + "\n".join(
            "  " + s[0] + "  <- " + s[1] + ("  attrs=" + ",".join(s[2]) if s[2] else "")
            for s in specs)

    if action == "purge":
        unused = [d["name"] for d in defs
                  if d["refs"] == 0 and d["name"].startswith("DSH_")]
        if not unused:
            return "no unreferenced library blocks."
        return str(lisp(ATT.block_purge_lisp(unused), timeout=240)) + \
            "\nremoved " + str(len(unused)) + " block(s)"

    raise ToolError("unknown action: " + str(action))


def _need_sentry():
    if not HAVE_SENTRY:
        raise ToolError("acad_sentry.py is missing next to this server: " +
                        SENT_IMPORT_ERROR)


def _layer_names():
    raw = lisp('(progn (setq o "") (setq d (tblnext "LAYER" T)) (while d '
               '(setq o (strcat o (cdr (assoc 2 d)) "\\n")) (setq d (tblnext "LAYER"))) o)',
               timeout=120)
    return [ln.strip() for ln in str(raw).splitlines() if ln.strip()]


def _attr_map():
    raw = lisp(ATT.read_attrs_lisp(OPS.all_ss(etype="INSERT")), timeout=240)
    out = {}
    for line in str(raw).splitlines():
        p = line.split("|")
        if len(p) < 4:
            continue
        kv = {}
        for pair in p[3].split(";"):
            if "=" in pair:
                k, v = pair.split("=", 1)
                kv[k] = v
        if kv:
            out[p[0]] = kv
    return out


def _collect_snapshot():
    _need_ops()
    _need_attrib()
    _need_sentry()
    rows = []
    raw = lisp(OPS.describe_lisp(OPS.all_ss()), timeout=300)
    for line in str(raw).splitlines():
        parts = line.split("|")
        if len(parts) >= 3:
            rows.append(parts)
    checks = _connectivity({"_stats": True})
    bad = 0
    for p in rows:
        if p[1] in ("TEXT", "MTEXT") and any(f.startswith("txt=") and "???" in f
                                             for f in p[3:]):
            bad += 1
    checks["bad_text"] = bad
    snap = SENT.build_snapshot(rows, _attr_map(), checks, drawing=_doc_key())
    snap["layers"] = _layer_names()
    return snap


def _sentry(a):
    _need_sentry()
    action = a.get("action", "verdict")
    label = (a.get("label") or "latest").strip() or "latest"
    try:
        os.makedirs(SNAPDIR, exist_ok=True)
    except OSError:
        pass
    path = os.path.join(SNAPDIR, _safe_name(_doc_key()) + "__" + _safe_name(label) + ".json")

    if action == "list":
        try:
            files = sorted(os.listdir(SNAPDIR))
        except OSError:
            files = []
        return ("snapshots in " + SNAPDIR + ":\n" + "\n".join(files[:80])) if files \
            else "no snapshots yet - action=snapshot first."

    if action == "snapshot":
        snap = _collect_snapshot()
        _save_json(path, snap)
        return ("snapshot '" + label + "' saved\n  " + path +
                "\n  entities=" + str(snap["count"]) +
                "  layers=" + str(len(snap.get("layers") or [])) +
                "  checks=" + json.dumps(snap["checks"], ensure_ascii=False))

    if action != "verdict":
        raise ToolError("unknown action: " + str(action))

    if not os.path.exists(path):
        raise ToolError("no snapshot '" + label + "' for this drawing (" +
                        str(_doc_key()) + "). Take one first: action=snapshot.")
    base = _load_json(path)
    variant = _collect_snapshot()
    d = SENT.diff(base, variant)
    name, code, lines = SENT.verdict(d, base, variant)
    text = SENT.report(name, code, lines, d, base, variant)
    if a.get("save_after"):
        _save_json(os.path.join(SNAPDIR, _safe_name(_doc_key()) + "__after.json"), variant)
    return text + "\n\nEXIT=" + str(code)


def _setup(a):
    _need_domain()
    return lisp(DOM.setup_lisp(a.get("discipline", "mech"),
                               float(a.get("scale", 1.0)),
                               a.get("sheet")), timeout=180)


def _section(a):
    """Fill a closed boundary with a hatch (剖面线) — GB/T 4457.5 / 4458.6.

    The caller passes the handles of entities that form the boundary; we build a
    selection array and call vla-AddHatch + vla-AppendOuterLoop. No command-line
    prompts, so it cannot hang on a re-prompt.
    """
    handles = [str(h).strip() for h in (a.get("handles") or []) if str(h).strip()]
    if not handles:
        raise ToolError("section needs handles: the boundary entity handles "
                        "(autocad_inspect detail=handles can list them)")
    pattern = str(a.get("pattern") or "ANSI31")
    scale = float(a.get("scale") or 1.0)
    angle = float(a.get("angle") if a.get("angle") is not None else 0.0)
    layer = str(a.get("layer") or "").strip()

    def fmt(v):
        return ("%.6f" % v).rstrip("0").rstrip(".")

    hl = " ".join(_lisp_str(h) for h in handles)
    ang = fmt(angle * math.pi / 180.0)
    layer_clause = ""
    if layer:
        layer_clause = ("     (if (tblsearch \"LAYER\" " + _lisp_str(layer) + ") "
                        "(vl-catch-all-apply (function (lambda () (vla-put-Layer dsh:h "
                        + _lisp_str(layer) + "))))) ")
    expr = (
        "(progn (vl-load-com) "
        " (setq dsh:hs (list " + hl + ")) "
        " (setq dsh:objs (mapcar (function (lambda (h) (if (handent h) (vlax-ename->vla-object (handent h))))) dsh:hs)) "
        " (if (vl-some (function null) dsh:objs) "
        "   (error \"boundary handle not found\") "
        "   (progn "
        "     (setq dsh:arr (vlax-make-safearray vlax-vbObject (cons 0 (1- (length dsh:objs))))) "
        "     (setq dsh:i 0) "
        "     (foreach dsh:o dsh:objs (vlax-safearray-put-element dsh:arr dsh:i dsh:o) (setq dsh:i (1+ dsh:i))) "
        "     (setq dsh:msp (vla-get-ModelSpace (vla-get-ActiveDocument (vlax-get-acad-object)))) "
        "     (setq dsh:h (vla-AddHatch dsh:msp 0 " + _lisp_str(pattern) + " :vlax-true)) "
        "     (vl-catch-all-apply (function (lambda () (vlax-put-property dsh:h 'PatternScale " + fmt(scale) + ")))) "
        "     (if (vl-catch-all-error-p (vl-catch-all-apply (function (lambda () (vlax-put-property dsh:h 'Angle " + ang + "))))) "
        "         (vl-catch-all-apply (function (lambda () (vlax-put-property dsh:h 'PatternAngle " + ang + ")))) ) "
        + layer_clause +
        "     (if (vl-catch-all-error-p (setq dsh:err (vl-catch-all-apply (function (lambda () (vla-AppendOuterLoop dsh:h dsh:arr)))))) "
        "         (progn (vla-Delete dsh:h) (error (vl-catch-all-error-message dsh:err))) "
        "         nil) "
        "     (strcat \"handle=\" (vla-get-Handle dsh:h)))))"
    )
    if os.environ.get("DSH_SECTION_DEBUG"):
        return expr
    value = lisp(expr, timeout=30)
    return ("剖面线已生成：" + value +
            "（pattern=" + pattern + " scale=" + fmt(scale) + " angle=" + fmt(angle) +
            (" layer=" + layer if layer else "") + "）")


def _sheet(a):
    _need_domain()
    return lisp(DOM.sheet_lisp(a.get("size", "A3"),
                               a.get("with_title", True),
                               a.get("fields") or {},
                               a.get("landscape", True)), timeout=120)


def _symbol(a):
    _need_domain()
    act = a.get("action", "list")
    if act == "list":
        cat = a.get("category")
        groups = {}
        for name, spec in sorted(DOM.SYMBOLS.items()):
            if cat and spec["cat"] != cat:
                continue
            groups.setdefault(spec["cat"], []).append(name + " " + spec["zh"])
        lines = []
        for c in ("mech", "elec", "process"):
            if c in groups:
                lines.append(c + " (" + str(len(groups[c])) + "):")
                lines.append("  " + ", ".join(groups[c]))
        return "\n".join(lines) or "(empty)"
    if act == "part":
        try:
            import acad_parts
        except Exception as exc:  # noqa: BLE001
            raise ToolError("acad_parts module missing: " + str(exc))
        family = (a.get("family") or "").strip()
        if family not in acad_parts.FAMILIES:
            raise ToolError("family must be one of " + ", ".join(acad_parts.FAMILIES))
        spec = (a.get("spec") or "M10").strip().upper()
        pts = a.get("points") or []
        if not pts:
            pts = [[float(a.get("x", 0.0)), float(a.get("y", 0.0))]]
        expr = acad_parts.insert_lisp(
            family, spec, pts,
            rot=float(a.get("rot", 0.0)),
            scale=float(a.get("scale", 1.0)),
            layer=(a.get("layer") or "标准件"),
            length=(float(a["length"]) if a.get("length") is not None else None),
            show_attrs=bool(a.get("show_attrs", False)),
        )
        fam = acad_parts.FAMILIES[family]
        return (fam["zh"] + " " + spec + " × " + str(len(pts)) + " 件（" + fam["std"] + "）\n"
                + lisp(expr, timeout=60))
    if act == "insert":
        name = a.get("name")
        if not name:
            raise ToolError("name is required for action=insert")
        x = float(a.get("x", 0.0))
        y = float(a.get("y", 0.0))
        rot = float(a.get("rot", 0.0))
        scale = float(a.get("scale", 1.0))
        attrs = a.get("attrs") or []
        values = a.get("values") or {}
        tag = (a.get("tag") or "").strip() or _next_tag(name)
        lisp(DOM.symbol_insert_lisp(
            name, x, y, rot, scale, a.get("layer"), a.get("label") or "",
            attrs=attrs, values=values, meta_tag=tag), timeout=90)
        _record_placement(tag, name, x, y, rot, scale)
        ports = []
        for pname in sorted(DOM.symbol_ports(name)):
            (px, py), pdir = DOM.port_world(name, pname, x, y, rot, scale)
            ports.append(pname + "=(" + "%.1f" % px + "," + "%.1f" % py + ")@" +
                         "%.0f" % pdir)
        head = "inserted " + name + " as tag '" + tag + "'"
        if attrs:
            head += "  attrs: " + ", ".join(
                str(k) + "=" + str(values.get(k, k)) for k in attrs)
        return (head + "\n  ports: " +
                ("  ".join(ports) if ports else "(this symbol has no wiring ports)"))
    if act == "sheet":
        cat = a.get("category")
        return lisp(DOM.symbol_sheet_lisp([cat] if cat else None,
                                          int(a.get("cols", 8))), timeout=180)
    raise ToolError("unknown action: " + str(act))


def _resolve_endpoint(ep):
    if "point" in ep:
        return ((float(ep["point"][0]), float(ep["point"][1])),
                float(ep.get("dir", 0.0)))
    tag = ep.get("tag")
    if not tag:
        raise ToolError("an endpoint needs either {'tag','port'} or {'point':[x,y]}")
    pl = _find_placement(tag)
    return DOM.port_world(pl["name"], ep.get("port") or "r",
                          pl["x"], pl["y"], pl["rot"], pl["scale"])


def _connect(a):
    _need_domain()
    items = a.get("items") or []
    if not items:
        raise ToolError("items is required")
    runs, lines = [], []
    for it in items:
        layer = it.get("layer") or "管道"
        start, d_start = _resolve_endpoint(it["from"])
        end, d_end = _resolve_endpoint(it["to"])
        if it.get("route"):
            pts = [start] + [(float(p[0]), float(p[1])) for p in it["route"]] + [end]
        else:
            pts = DOM.route_orthogonal(start, d_start, end, d_end,
                                       float(it.get("stub", 12.0)))
        runs.append({"pts": pts, "layer": layer, "junction": bool(it.get("junction"))})
        lines.append("  " + str(it["from"].get("tag") or it["from"].get("point")) +
                     " -> " + str(it["to"].get("tag") or it["to"].get("point")) +
                     ":  " + " ".join("%.1f,%.1f" % p for p in pts))
    lisp(DOM.connect_lisp(runs), timeout=180)
    return "routed " + str(len(runs)) + " run(s)\n" + "\n".join(lines)


def _plot(a):
    """Plot the active layout to a PDF through the DWG To PDF driver.

    BACKGROUNDPLOT has to be 0. With the default background plotting, both
    vl-PlotToFile and the .NET PlotEngine report success and write nothing - the
    job goes to a queue that never drains here, which looks exactly like a
    silent failure.
    """
    path = (a.get("path") or "").strip()
    device = (a.get("device") or "DWG To PDF.pc3").strip()
    paper = (a.get("paper") or "ISO_A3_(420.00_x_297.00_MM)").strip()

    if not path:
        expr = ('(progn (vl-load-com) (setq d (vla-get-activedocument (vlax-get-acad-object)))'
                ' (setq l (vla-get-activelayout d))'
                ' (vla-put-configname l ' + _lisp_str(device) + ')'
                ' (setq a (vlax-safearray->list (vlax-variant-value '
                '(vla-getcanonicalmedianames l))))'
                ' (setq o "") (foreach x a (setq o (strcat o x "\\n"))) o)')
        return "media for " + device + ":\n" + str(lisp(expr, timeout=60))

    if not path.lower().endswith(".pdf"):
        path = path + ".pdf"
    if os.path.exists(path):
        try:
            os.remove(path)
        except OSError:
            pass

    expr = (
        '(progn (vl-load-com)'
        ' (setq p ' + _lisp_str(path) + ')'
        ' (setq oldbg (getvar "BACKGROUNDPLOT")) (setvar "BACKGROUNDPLOT" 0)'
        ' (setq d (vla-get-activedocument (vlax-get-acad-object)))'
        ' (setq l (vla-get-activelayout d))'
        ' (vla-put-configname l ' + _lisp_str(device) + ')'
        ' (vla-put-canonicalmedianame l ' + _lisp_str(paper) + ')'
        ' (vla-put-paperunits l 1)'
        ' (vla-put-plottype l ' + str(int(a.get("plottype", 1))) + ')'
        ' (vla-put-centerplot l :vlax-true)'
        ' (vla-put-plotrotation l ' + str(int(a.get("rotation", 0))) + ')'
        ' (vla-put-usestandardscale l :vlax-true)'
        ' (vla-put-standardscale l 0)'
        ' (setq r (vl-catch-all-apply (quote (lambda () (vla-plottofile '
        '(vla-get-plot d) p ' + _lisp_str(device) + ')))))'
        ' (setvar "BACKGROUNDPLOT" oldbg)'
        ' (if (vl-catch-all-error-p r) (strcat "ERR " (vl-catch-all-error-message r))'
        '   (if (findfile p) "OK" "NOFILE")))')
    result = str(lisp(expr, timeout=180)).strip()

    if result == "OK" and os.path.exists(path):
        size = os.path.getsize(path)
        try:
            with open(path, "rb") as fh:
                head = fh.read(5)
        except OSError:
            head = b""
        if head != b"%PDF-":
            raise ToolError("plotted file is not a PDF (header " + repr(head) + "): " + path)
        return "plotted " + path + "\n  bytes=" + str(size) + "  paper=" + paper
    if result == "NOFILE":
        raise ToolError("AutoCAD reported success but wrote no file. BACKGROUNDPLOT is "
                        "already forced to 0; check that the paper name exists "
                        "(call autocad_plot with no path to list them).")
    raise ToolError("plot failed: " + result)


def _recognize(a):
    """Read the drawing as structure, not as a list of entities.

    The question a person asks of a drawing is "what is on it, is it labelled, is
    anything outside the sheet, is anything broken" - not "give me 400 handles".
    This answers that in one call: census, symbols paired with their labels,
    orphan labels, and the anomalies that actually matter.
    """
    _need_domain()
    radius = float(a.get("label_radius", 25.0))
    raw = str(lisp(DOM.RECOGNIZE_LISP, timeout=180))

    ents = []
    for line in raw.splitlines():
        parts = line.split("|")
        if len(parts) < 6:
            continue
        x = y = None
        if "," in parts[3]:
            try:
                x, y = [float(v) for v in parts[3].split(",")[:2]]
            except ValueError:
                pass
        ents.append({"h": parts[0], "t": parts[1], "l": parts[2],
                     "x": x, "y": y, "txt": parts[4].strip(), "blk": parts[5],
                     "meta": parts[6] if len(parts) > 6 else ""})
    if not ents:
        return "empty model space - nothing to recognise"

    def parse_meta(raw):
        out = {}
        for chunk in (raw or "").split(";"):
            if "=" in chunk:
                k, _, v = chunk.partition("=")
                out[k.strip()] = v.strip()
        return out

    by_type, by_layer = {}, {}
    for e in ents:
        by_type[e["t"]] = by_type.get(e["t"], 0) + 1
        by_layer[e["l"]] = by_layer.get(e["l"], 0) + 1

    symbols = [e for e in ents if e["t"] == "INSERT"]
    # Text on the frame and title block is never a symbol's label; counting it as
    # an orphan buries the real finding under 20 harmless rows.
    title_layers = [l for l in by_layer if "图框" in l or "标题栏" in l]
    labels = [e for e in ents if e["t"] in ("TEXT", "MTEXT") and e["txt"]
              and e["l"] not in title_layers]

    used, pairs, exact = set(), [], 0
    for s in symbols:
        meta = parse_meta(s.get("meta"))
        s["m"] = meta
        # XDATA is authoritative: the bridge recorded this symbol's tag when it
        # placed it. Falling back to proximity for these would let a stray text
        # next door out-vote the truth - a valve 4 mm from a loose "V-101" would
        # claim it even though it was inserted as HV-201.
        if meta.get("tag") or meta.get("label"):
            exact += 1
            pairs.append((s, {"txt": meta.get("tag") or meta.get("label"),
                              "x": None, "y": None}))
            continue
        best = None
        if s["x"] is not None:
            for i, lab in enumerate(labels):
                if i in used or lab["x"] is None:
                    continue
                d = math.hypot(lab["x"] - s["x"], lab["y"] - s["y"])
                if d <= radius and (best is None or d < best[0]):
                    best = (d, i, lab)
        if best:
            used.add(best[1])
            pairs.append((s, best[2]))
        else:
            pairs.append((s, None))

    out = ["drawing: " + (a.get("label") or "active")]
    out.append("entities=%d" % len(ents))
    out.append("types: " + ", ".join(
        "%s %d" % (k, v) for k, v in sorted(by_type.items(), key=lambda kv: -kv[1])[:9]))
    out.append("layers: " + ", ".join(
        "%s %d" % (k, v) for k, v in sorted(by_layer.items(), key=lambda kv: -kv[1])[:9]))

    if by_type.get("ACAD_TABLE"):
        # Cell text is not an entity, so the census can only count tables. Read
        # them through the table object rather than leaving the content invisible.
        try:
            tables = OPS.parse_table_rows(lisp(OPS.TABLE_TEXT_LISP, timeout=180))
            if tables:
                out.append("native tables: %d" % len(tables))
                for handle, slot in tables.items():
                    first = OPS.table_grid_text(slot).splitlines()
                    out.append("  %s %dx%d  %s" % (handle, slot["rows"], slot["cols"],
                                                   (first[0][:70] if first else "")))
        except ToolError:
            pass

    if symbols:
        grouped = {}
        for s, lab in pairs:
            name = s["m"].get("kind") or DOM.symbol_from_block(s["blk"]) or s["blk"]
            grouped.setdefault(name, []).append(lab["txt"] if lab else None)
        tagged = sum(1 for s in symbols if s["m"].get("kind"))
        out.append("symbols: %d in %d kinds  (%d carry XDATA, %d unidentified)"
                   % (len(symbols), len(grouped), tagged, len(symbols) - tagged))
        for name, caps in sorted(grouped.items()):
            shown = [c for c in caps if c]
            out.append("  %-14s x%-3d %s" % (name, len(caps),
                                             ", ".join(shown[:6]) + (" …" if len(shown) > 6 else "")))

    unlabeled = [(s, s["m"].get("kind") or DOM.symbol_from_block(s["blk"]) or s["blk"])
                 for s, lab in pairs if lab is None]
    if unlabeled:
        out.append("unlabelled symbols: %d -> %s" % (
            len(unlabeled), ", ".join("%s@%s" % (n, s["h"]) for s, n in unlabeled[:8])))

    orphans = [lab for i, lab in enumerate(labels) if i not in used]
    if orphans:
        out.append("free text not attached to a symbol: %d -> %s" % (
            len(orphans), ", ".join(o["txt"][:18] for o in orphans[:8])))

    problems = []
    bad = [lab for lab in labels if "?" in lab["txt"]]
    if bad:
        problems.append("%d text(s) contain '?' (encoding lost): %s"
                        % (len(bad), ", ".join(b["txt"][:20] for b in bad[:5])))
    seen = {}
    for lab in labels:
        seen.setdefault(lab["txt"], []).append(lab)
    dupes = {t: v for t, v in seen.items() if len(v) > 1 and len(t) > 1}
    if dupes:
        problems.append("%d duplicated text value(s): %s" % (
            len(dupes), ", ".join(list(dupes)[:5])))
    zero = by_layer.get("0", 0)
    if zero:
        problems.append("%d entities on layer 0 (should be on a discipline layer)" % zero)

    frame_layer = next((l for l in by_layer if "图框" in l), None)
    if frame_layer:
        try:
            box = str(lisp(DOM.sheet_bbox_lisp(frame_layer), timeout=60)).strip()
            if box.count(",") == 3:
                x0, y0, x1, y1 = [float(v) for v in box.split(",")]
                outside = [e for e in ents
                           if e["x"] is not None and e["l"] != frame_layer and
                           not (x0 - 1 <= e["x"] <= x1 + 1 and y0 - 1 <= e["y"] <= y1 + 1)]
                if outside:
                    problems.append("%d entities outside the %s frame: %s" % (
                        len(outside), frame_layer,
                        ", ".join("%s@%s" % (e["t"], e["h"]) for e in outside[:6])))
                else:
                    out.append("frame: %s holds everything (%.0f x %.0f mm)"
                               % (frame_layer, x1 - x0, y1 - y0))
        except ToolError:
            pass

    if problems:
        out.append("problems:")
        out.extend("  - " + p for p in problems)
    else:
        out.append("problems: none detected")
    return _maybe_digest("\n".join(out), "recognize", a)


def _lint(a):
    """Check a .dwg on disk without opening it in AutoCAD.

    Runs accoreconsole (the headless core) over the file: about a second per
    drawing, no window, no COM, and crucially no interference with whatever the
    user has open. Point it at a folder to sweep several drawings at once.
    """
    if not HAVE_LINT:
        raise ToolError("lint module unavailable: " + LINT_IMPORT_ERROR)
    target = (a.get("path") or "").strip()
    if not target:
        raise ToolError("path is required")
    timeout = int(a.get("timeout", 180))

    if os.path.isdir(target):
        files = [os.path.join(target, f) for f in sorted(os.listdir(target))
                 if f.lower().endswith(".dwg") and not f.startswith(".")]
        if not files:
            raise ToolError("no .dwg files in " + target)
        if len(files) > int(a.get("limit", 20)):
            files = files[:int(a.get("limit", 20))]
    else:
        files = [target]

    out = []
    bad = 0
    for path in files:
        try:
            report = LINT.run(path, timeout=timeout)
            text = LINT.format_report(report)
            out.append(text)
            if "problems: none detected" not in text:
                bad += 1
        except Exception as exc:  # noqa: BLE001 - one bad file must not stop the sweep
            out.append("file: " + path + "\n  failed: " + str(exc))
            bad += 1
    head = ("linted %d drawing(s), %d with findings" % (len(files), bad)
            if len(files) > 1 else "")
    report = (head + "\n\n" if head else "") + "\n\n".join(out)
    return _maybe_digest(report, "lint", a)


def _maybe_digest(text, tool, a):
    """Compress a long report; the full text always lands on disk first.

    The model channel only exists while the composer button has it resident -
    that is the association the switch owns. With the button off this falls back
    to rule-based extraction, which needs no model and never invents a line.
    """
    want = str(a.get("digest") or "off").strip().lower()
    if want in ("", "off", "false", "0") or not HAVE_DIGEST:
        return text
    try:
        body, path, channel = DG.digest(text, tool, want)
    except Exception:  # noqa: BLE001 - a digest failure must not lose the report
        return text
    out = ["digest[" + channel + "] of " + tool + ":", body]
    if path:
        out.append("full text: " + path)
    return "\n".join(out)


def _install_rule(name, trigger, body, cap=300):
    """Push one rule into AutoCAD and refresh the reactors that run it."""
    out = str(lisp(REACT.addrule_lisp(name, trigger, body), timeout=60)).strip()
    # Re-install so dsh:jr is the *current* definition. A reactor installed by an
    # older build keeps calling the old callback, and the rule then never fires -
    # which looks exactly like a broken rule.
    try:
        lisp(REACT.install_lisp(cap=int(cap)), timeout=90)
    except ToolError:
        pass
    return out


def _watch(a):
    """Arm the command reactor and read back what happened inside AutoCAD.

    This is the only channel that reports on work the agent did not do. Without
    it, hand edits are invisible until someone re-reads the whole drawing.
    """
    if not HAVE_REACTOR:
        raise ToolError("reactor module unavailable: " + REACTOR_IMPORT_ERROR)
    act = (a.get("action") or "read").strip()

    if act == "start":
        watch_objects = bool(a.get("objects", False))
        cap = int(a.get("cap", 300))
        # The installer reads dsh:WANT_OBJECTS, so set it first (separate call, so
        # a syntax error in one expression cannot take the other down).
        lisp(REACT.want_objects_lisp(watch_objects), timeout=60)
        result = str(lisp(REACT.install_lisp(cap=cap), timeout=90)).strip()
        if "installed" not in result:
            raise ToolError("reactor did not install: " + result)
        path, before = REACT.reset()
        kinds = "commands only" if not watch_objects else \
            "commands + entity changes (up to %d entities)" % cap
        # Re-arm whatever was saved: a rule that vanishes when AutoCAD restarts is
        # not a guardrail, it is a one-off.
        restored = []
        if HAVE_RULES:
            data = RULES.load_store()
            for name in data["installed"]:
                try:
                    spec = RULES.resolve(name)
                    _install_rule(name, spec["trigger"], spec["body"], cap)
                    restored.append(name)
                except Exception:  # noqa: BLE001 - one bad rule must not stop the rest
                    pass
        return ("reactor armed: " + kinds + "\n  journal: " + path +
                ("\n  (cleared " + str(before) + " bytes from the previous session)"
                 if before else "") +
                ("\n  restored rules: " + ", ".join(restored) if restored else "") +
                "\n  note: entity tracking must be re-armed after anything that "
                "recreates entities; commands tracking survives.")
    if act == "stop":
        return str(lisp(REACT.stop_lisp(), timeout=60)).strip()
    if act == "status":
        return str(lisp(REACT.status_lisp(), timeout=60)).strip()
    if act in ("reset", "clear"):
        path, before = REACT.reset()
        return "cleared " + str(before) + " bytes from " + path
    if act == "rule":
        body = (a.get("lisp") or "").strip()
        if not body:
            raise ToolError("rule needs lisp: the form to evaluate after each command")
        name = (a.get("name") or "rule").strip()
        trigger = (a.get("trigger") or "always").strip()
        out = _install_rule(name, trigger, body, a.get("cap", 300))
        return ("rule installed: '" + name + "'  trigger=" + trigger +
                "  " + out +
                "\n  it runs inside AutoCAD after every matching command, whether or "
                "not this agent is active; results land in the journal as rule lines.")
    if act == "library":
        if not HAVE_RULES:
            raise ToolError("rules module unavailable: " + RULES_IMPORT_ERROR)
        data = RULES.load_store()
        lines = ["built-in rules:"]
        for r in RULES.library():
            mark = "*" if r["name"] in data["installed"] else " "
            lines.append("  %s %-12s [%s]  %s" % (mark, r["name"], r["trigger"], r["about"]))
        if data["installed"]:
            lines.append("armed (saved): " + ", ".join(data["installed"]))
        else:
            lines.append("armed (saved): none - use action=install name=<rule>")
        return "\n".join(lines)
    if act == "install":
        if not HAVE_RULES:
            raise ToolError("rules module unavailable: " + RULES_IMPORT_ERROR)
        name = (a.get("name") or "").strip()
        if not name:
            raise ToolError("install needs name; action=library lists them")
        try:
            spec = RULES.resolve(name)
        except KeyError as exc:
            raise ToolError(str(exc))
        out = _install_rule(name, spec["trigger"], spec["body"], a.get("cap", 300))
        RULES.arm(RULES.load_store(), name)
        return ("armed '" + name + "'  [" + spec["trigger"] + "]  " + spec["about"] +
                "\n  " + out + "  saved: it will be restored by action=start next session")
    if act == "load":
        if not HAVE_RULES:
            raise ToolError("rules module unavailable: " + RULES_IMPORT_ERROR)
        data = RULES.load_store()
        if not data["installed"]:
            return "nothing saved; use action=install name=<rule>"
        done, failed = [], []
        for name in data["installed"]:
            try:
                spec = RULES.resolve(name)
                _install_rule(name, spec["trigger"], spec["body"], a.get("cap", 300))
                done.append(name)
            except Exception as exc:  # noqa: BLE001
                failed.append(name + "(" + str(exc)[:40] + ")")
        return ("restored: " + (", ".join(done) if done else "none") +
                ("\nfailed: " + ", ".join(failed) if failed else ""))
    if act == "rules":
        return "rules: " + str(lisp(REACT.rules_lisp(), timeout=60)).strip()
    if act == "clearrule":
        name = a.get("name")
        out = str(lisp(REACT.clearrule_lisp(name), timeout=60)).strip()
        if HAVE_RULES and name:
            data = RULES.load_store()
            if name in data["installed"]:
                data["installed"].remove(name)
                RULES.save_store(data)
        return "cleared; " + out

    data = REACT.read(limit=int(a.get("limit", 40)))
    if not data["exists"]:
        return ("no journal yet at " + data["path"] +
                "\n  run autocad_watch action=start once per AutoCAD session")
    if not data["total"]:
        return ("journal is empty (reactor armed, nothing done in AutoCAD since)\n  journal: " +
                data["path"])
    lines = ["events: %d  since the journal was cleared" % data["total"]]
    if data["commands"]:
        lines.append("  commands: " + "  ".join(
            "%s×%d" % (k, v) for k, v in
            sorted(data["commands"].items(), key=lambda kv: -kv[1])[:10]))
    if data["objects"]:
        lines.append("  entities changed: %d  (%s)" % (
            len(data["objects"]),
            "  ".join("%s×%d" % (k, v) for k, v in
                      sorted(data["objects"].items(), key=lambda kv: -kv[1])[:10])))
    if data["rules"]:
        lines.append("  rules fired: %d  (%s)" % (
            sum(data["rules"].values()),
            "  ".join("%s×%d" % (k, v) for k, v in
                      sorted(data["rules"].items(), key=lambda kv: -kv[1])[:10])))
    recent = data["events"][-int(a.get("limit", 40)):]
    lines.append("last " + str(len(recent)) + ":")
    for e in recent:
        if e["kind"] == "cmd":
            lines.append("  " + e["at"] + "  cmd " + (e["what"] or "?") +
                         "  dbmod=" + e["extra"])
        elif e["kind"] == "rule":
            lines.append("  " + e["at"] + "  rule " + e["what"] + " -> " + e["extra"])
        else:
            lines.append("  " + e["at"] + "  obj " + e["what"] + "  " + e["extra"])
    lines.append("note: this is a change log; call autocad_recognize or "
                 "autocad_sentry for what it changed structurally.")
    return "\n".join(lines)


def _layer(a):
    """Read and reorganise layers - the backbone of controlling a drawing."""
    if not HAVE_LAYER:
        raise ToolError("layer module unavailable: " + LAYER_IMPORT_ERROR)
    act = (a.get("action") or "list").strip()

    if act == "list":
        rows = LAY.parse_rows(lisp(LAY.list_lisp(), timeout=120))
        if not rows:
            return "no layers"
        rows.sort(key=lambda r: (-r["count"], r["name"]))
        frozen = sum(1 for r in rows if r["frozen"])
        locked = sum(1 for r in rows if r["locked"])
        off = sum(1 for r in rows if r["off"])
        used = sum(1 for r in rows if r["count"])
        lines = ["layers=%d  in use=%d  frozen=%d  locked=%d  off=%d"
                 % (len(rows), used, frozen, locked, off),
                 "  name | color | linetype | ent | state"]
        for r in rows:
            state = "".join([
                "F" if r["frozen"] else "-",
                "L" if r["locked"] else "-",
                "o" if r["off"] else "-",
            ])
            lines.append("  %-16s %3d  %-12s %4d  %s"
                         % (r["name"][:16], r["color"], r["linetype"][:12],
                            r["count"], state))
        return "\n".join(lines)

    if act == "create":
        name = (a.get("name") or "").strip()
        if not name:
            raise ToolError("create needs name")
        out = str(lisp(LAY.create_lisp(name, a.get("color"), a.get("linetype")),
                       timeout=60)).strip()
        if out.startswith("ERR"):
            raise ToolError(out)
        return "layer ready: " + out

    if act == "set":
        name = (a.get("name") or "").strip()
        if not name:
            raise ToolError("set needs name")
        out = str(lisp(LAY.set_lisp(
            name, a.get("color"), a.get("linetype"), a.get("frozen"),
            a.get("locked"), a.get("off"), a.get("current")), timeout=60)).strip()
        if out.startswith("ERR"):
            raise ToolError(out)
        return "layer updated: " + out

    if act == "rename":
        name = (a.get("name") or "").strip()
        new = (a.get("new_name") or "").strip()
        if not (name and new):
            raise ToolError("rename needs name and new_name")
        out = str(lisp(LAY.rename_lisp(name, new), timeout=60)).strip()
        if out.startswith("ERR"):
            raise ToolError(out)
        return "renamed -> " + out + " (every reference followed)"

    if act == "move":
        src = (a.get("name") or "").strip()
        dst = (a.get("new_name") or "").strip()
        if not (src and dst):
            raise ToolError("move needs name (from) and new_name (to)")
        # The destination must exist first, or entmod rejects the layer name.
        lisp(LAY.create_lisp(dst), timeout=60)
        out = str(lisp(LAY.move_lisp(src, dst), timeout=180)).strip()
        return src + " -> " + dst + ": " + out

    if act == "delete":
        name = (a.get("name") or "").strip()
        if not name:
            raise ToolError("delete needs name")
        out = str(lisp(LAY.delete_lisp(name), timeout=60)).strip()
        if out.startswith("ERR"):
            raise ToolError(out + " (move its entities first: action=move)")
        return "deleted " + name

    raise ToolError("unknown action: " + str(act))


def _batch(a):
    """Apply one LISP operation to many drawings without opening AutoCAD.

    The original is never the thing that gets edited: each file is copied to a
    scratch directory, the operation runs there, the copy is saved and verified,
    and only then is it published to the output directory (or, with inplace=true,
    swapped in after keeping a .bak next to the original).
    """
    if not HAVE_BATCH:
        raise ToolError("batch module unavailable: " + BATCH_IMPORT_ERROR)
    target = (a.get("path") or "").strip()
    body = (a.get("lisp") or "").strip()
    if not target:
        raise ToolError("path is required")
    if not body:
        raise ToolError("lisp is required: one form, e.g. "
                        "(progn (setq s (ssget \"_X\" '((8 . \"0\")))) ...)")

    if os.path.isdir(target):
        files = [os.path.join(target, f) for f in sorted(os.listdir(target))
                 if f.lower().endswith(".dwg")]
    else:
        files = [target]
    if not files:
        raise ToolError("no .dwg files at " + target)
    limit = int(a.get("limit", 10))
    if len(files) > limit:
        files = files[:limit]

    inplace = bool(a.get("inplace", False))
    out_dir = a.get("out_dir")
    timeout = int(a.get("timeout", 180))

    results, work_root = BATCH.apply(files, body, timeout=timeout)
    lines = []
    ok = 0
    try:
        for res in results:
            name = os.path.basename(res["src"])
            if not res.get("ok"):
                lines.append("  %-28s FAILED  %s" % (name, res.get("error")))
                continue
            try:
                final = BATCH.publish(res, out_dir=out_dir, inplace=inplace)
            except Exception as exc:  # noqa: BLE001
                lines.append("  %-28s publish failed: %s" % (name, exc))
                continue
            ok += 1
            lines.append("  %-28s -> %-46s %d->%d B  %.1fs"
                         % (name, final, res.get("before", 0), res.get("bytes", 0),
                            res.get("seconds", 0)))
            if a.get("verify", True) and HAVE_LINT:
                try:
                    rep = LINT.run(final, timeout=timeout)
                    problems = []
                    try:
                        if int(rep.get("model") or 0) == 0:
                            problems.append("empty model space")
                    except ValueError:
                        pass
                    for key, label in (("layer0", "layer-0 strays"),
                                       ("question", "lost Chinese")):
                        try:
                            n = int(rep.get(key) or 0)
                        except ValueError:
                            n = 0
                        if n:
                            problems.append("%d %s" % (n, label))
                    lines.append("      verified: model=%s layers=%s %s"
                                 % (rep.get("model"), rep.get("layercount"),
                                    ("- " + "; ".join(problems)) if problems
                                    else "- clean"))
                except Exception as exc:  # noqa: BLE001
                    lines.append("      verify failed: " + str(exc))
    finally:
        BATCH.cleanup(work_root)

    head = ("batched %d drawing(s): ok=%d failed=%d%s"
            % (len(files), ok, len(files) - ok,
               "  (in place, .bak kept)" if inplace else ""))
    return head + "\n" + "\n".join(lines)


def _annotate(a):
    _need_domain()
    items = a.get("items") or []
    if not items:
        raise ToolError("items is required and must not be empty")
    return lisp(DOM.annotate_lisp(items), timeout=180)


def _table(a):
    _need_domain()
    x, y = float(a["x"]), float(a["y"])
    headers = a.get("headers") or []
    rows = a.get("rows") or []
    col_w = a.get("col_w")
    row_h = float(a.get("row_h", 7.0))
    layer = a.get("layer", "文字")
    title = a.get("title")
    reason = "native disabled"
    if a.get("native", True) and headers:
        try:
            lisp(DOM.native_table_lisp(x, y, headers, rows, col_w, row_h,
                                       layer, title), timeout=180)
            nrow = len(rows) + 1 + (1 if title else 0)
            return ("native ACAD_TABLE: " + str(nrow) + " row(s) x " +
                    str(len(headers)) + " column(s), editable; top-left at (" +
                    "%.1f" % x + ", " + "%.1f" % (y + nrow * row_h) + ")")
        except ToolError as exc:
            reason = str(exc)
    lisp(DOM.table_lisp(x, y, headers, rows, col_w, row_h, layer,
                        float(a.get("text_h", 2.8)), title), timeout=180)
    return "drawn table (ruled lines + text) - native table unavailable: " + reason


def _standard_layers():
    std = {"0", "Defpoints", "DEFPOINTS"}
    try:
        for key in DOM.LAYERS:
            for row in DOM.LAYERS[key]:
                std.add(row[0])
    except Exception:  # noqa: BLE001
        pass
    return std


def _connectivity(a):
    """Geometric check: does every symbol port have a wire on it, and does every
    wire end land on something? This replaces eyeballing a screenshot."""
    _need_domain()
    raw = lisp(DOM.GEOMETRY_LISP, timeout=240)
    tol = float(a.get("tolerance", 0.6))
    inserts, wires = [], []
    for line in str(raw).splitlines():
        if not line.strip():
            continue
        parts = line.split("|")
        if len(parts) < 4:
            continue
        h, ty = parts[0].strip(), parts[1].strip()
        if ty == "INSERT" and len(parts) >= 6:
            try:
                ix, iy = [float(v) for v in parts[3].split(",")]
                inserts.append({"handle": h, "block": parts[2],
                                "x": ix, "y": iy,
                                "rot": float(parts[4]), "scale": float(parts[5])})
            except ValueError:
                continue
        else:
            pts = []
            for tok in parts[3].split(";"):
                if not tok.strip():
                    continue
                try:
                    x, y = [float(v) for v in tok.split(",")]
                except ValueError:
                    continue
                pts.append((x, y))
            if len(pts) >= 2:
                wires.append({"handle": h, "layer": parts[2], "pts": pts})

    ports = []
    for ins in inserts:
        sym = DOM.symbol_from_block(ins["block"])
        if not sym or sym not in DOM.SYMBOLS:
            continue
        for pname in DOM.symbol_ports(sym):
            (px, py), pdir = DOM.port_world(sym, pname, ins["x"], ins["y"],
                                            ins["rot"], ins["scale"])
            ports.append({"handle": ins["handle"], "symbol": sym,
                          "port": pname, "p": (px, py), "dir": pdir})

    def near(p, q):
        return abs(p[0] - q[0]) <= tol and abs(p[1] - q[1]) <= tol

    def seg_dist(p, a, b):
        """Distance from p to segment ab - a branch lands mid-segment, not on a
        vertex, so comparing vertices alone reports every T-junction as loose."""
        ax, ay = a
        bx, by = b
        dx, dy = bx - ax, by - ay
        if dx == 0.0 and dy == 0.0:
            return math.hypot(p[0] - ax, p[1] - ay)
        t = ((p[0] - ax) * dx + (p[1] - ay) * dy) / (dx * dx + dy * dy)
        t = max(0.0, min(1.0, t))
        return math.hypot(p[0] - (ax + t * dx), p[1] - (ay + t * dy))

    def lands_on_wire(p, skip=None):
        for w in wires:
            if skip and w["handle"] == skip:
                continue
            for i in range(len(w["pts"]) - 1):
                if seg_dist(p, w["pts"][i], w["pts"][i + 1]) <= tol:
                    return True
        return False

    # Frame, title-block and annotation linework is not wiring; counting it made
    # the report mostly noise.
    ignore = {"图框", "标题栏", "文字", "尺寸", "剖面线", "中心线", "Defpoints",
              "DEFPOINTS", "0"}
    wires = [w for w in wires if w["layer"] not in ignore]

    attach = []
    for w in wires:
        for i, p in enumerate(w["pts"]):
            attach.append({"wire": w["handle"], "layer": w["layer"], "i": i, "p": p})

    open_ports = []
    for pt in ports:
        if not lands_on_wire(pt["p"]):
            open_ports.append(pt)

    loose = []
    for w in wires:
        for idx in (0, len(w["pts"]) - 1):
            p = w["pts"][idx]
            if any(near(p, pt["p"]) for pt in ports):
                continue
            if lands_on_wire(p, skip=w["handle"] if len(w["pts"]) > 2 else None):
                continue
            loose.append({"wire": w["handle"], "layer": w["layer"], "p": p,
                          "which": "start" if idx == 0 else "end"})

    if a.get("_stats"):
        return {"symbols": len(inserts), "ports": len(ports), "wires": len(wires),
                "open_ports": len(open_ports), "loose": len(loose),
                "tolerance": tol}

    out = ["symbols=" + str(len(inserts)) + "  wiring-ports=" + str(len(ports)) +
           "  wires=" + str(len(wires)) + "  tolerance=" + str(tol) + "mm"]
    out.append("ports with no wire (fine if the port is unused by design): " +
               str(len(open_ports)))
    for pt in open_ports[:40]:
        out.append("  " + pt["handle"] + "  " + pt["symbol"] + "." + pt["port"] +
                   "  at (" + "%.1f" % pt["p"][0] + "," + "%.1f" % pt["p"][1] + ")")
    out.append("wire ends landing on nothing: " + str(len(loose)))
    for lw in loose[:40]:
        out.append("  " + lw["wire"] + "  [" + lw["layer"] + "]  " + lw["which"] +
                   "  at (" + "%.1f" % lw["p"][0] + "," + "%.1f" % lw["p"][1] + ")")
    if not loose:
        out.append("OK: every wire end lands on a port or on another wire.")
    else:
        out.append("BROKEN: " + str(len(loose)) + " wire end(s) connect to nothing.")
    return "\n".join(out)


def _extract(a):
    _need_domain()
    if a.get("mode") == "connectivity":
        return _connectivity(a)
    raw = lisp(DOM.EXTRACT_LISP, timeout=180)
    rows = []
    for line in str(raw).splitlines():
        if not line.strip():
            continue
        parts = line.split("|", 3)
        while len(parts) < 4:
            parts.append("")
        rows.append({"handle": parts[0].strip(), "type": parts[1].strip(),
                     "layer": parts[2].strip(), "extra": parts[3]})
    lay = (a.get("layer") or "").strip()
    typ = (a.get("type") or "").strip().upper()
    sel = [r for r in rows
           if (not lay or r["layer"] == lay) and (not typ or r["type"] == typ)]

    by_type, by_layer = {}, {}
    for r in sel:
        by_type[r["type"]] = by_type.get(r["type"], 0) + 1
        by_layer[r["layer"]] = by_layer.get(r["layer"], 0) + 1
    out = ["entities=" + str(len(sel)) +
           "  " + ", ".join(k + ":" + str(v) for k, v in sorted(by_type.items())),
           "layers: " + ", ".join(k + ":" + str(v) for k, v in sorted(by_layer.items()))]

    if a.get("mode") == "audit":
        std = _standard_layers()
        bad_text = [r for r in sel if r["type"] in ("TEXT", "MTEXT") and "?" in r["extra"]]
        stray = [r for r in sel if r["layer"] == "0" and r["type"] != "INSERT"]
        odd_layers = sorted({r["layer"] for r in sel if r["layer"] not in std})
        texts = {}
        for r in sel:
            if r["type"] in ("TEXT", "MTEXT") and r["extra"].strip():
                texts[r["extra"]] = texts.get(r["extra"], 0) + 1
        dups = [(t, n) for t, n in texts.items() if n > 1]
        out.append("")
        out.append("AUDIT")
        out.append("  text with '?' (Chinese lost): " + str(len(bad_text)) +
                   ("  e.g. " + ", ".join(r["handle"] for r in bad_text[:5]) if bad_text else ""))
        out.append("  geometry left on layer 0: " + str(len(stray)) +
                   ("  e.g. " + ", ".join(r["handle"] for r in stray[:5]) if stray else ""))
        out.append("  layers outside the standard set: " +
                   (", ".join(odd_layers) if odd_layers else "none"))
        out.append("  duplicate text: " + str(len(dups)) +
                   ("  e.g. " + ", ".join(repr(t)[:24] + "x" + str(n) for t, n in dups[:4])
                    if dups else ""))
        return "\n".join(out)

    for r in sel[:400]:
        out.append(r["handle"] + "  " + r["type"] + "  [" + r["layer"] + "]  " + r["extra"])
    if len(sel) > 400:
        out.append("... " + str(len(sel) - 400) + " more")
    return "\n".join(out)


# --- consolidated surface -----------------------------------------------------
# Twelve verbs that were really the same verb. Merging is not only cheaper (the
# parameters path/limit/timeout were declared three times); it shrinks the set of
# things to choose between, which is where a wrong-tool call actually comes from.
_ABSORBED = ("autocad_status", "autocad_start", "autocad_docs",
             "autocad_lisp", "autocad_command",
             "autocad_lint", "autocad_batch",
             "autocad_setup", "autocad_sheet",
             "autocad_query", "autocad_extract", "autocad_view")
TOOLS = [t for t in TOOLS if t["name"] not in _ABSORBED]


def _by_name(name):
    for t in TOOLS:
        if t["name"] == name:
            return t
    return None


TOOLS += [
    {
        "name": "autocad_app",
        "description": (
            "The AutoCAD session itself. action=status says whether it is running and "
            "what is open; action=start launches it (optional dwg, waits for COM); "
            "list/open/new/save/saveas/close manage documents."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "default": "status",
                           "enum": ["status", "start", "list", "open", "new",
                                    "save", "saveas", "close"]},
                "dwg": {"type": "string", "description": "For start: drawing to open"},
                "wait": {"type": "integer", "default": 240,
                         "description": "For start: seconds to wait for COM"},
                "path": {"type": "string", "description": "Absolute .dwg path for open/saveas"},
                "save_changes": {"type": "boolean", "default": False,
                                 "description": "For close: save first"},
            },
        },
    },
    {
        "name": "autocad_run",
        "description": (
            "Escape hatch. mode=eval (default) evaluates one AutoLISP expression and "
            "returns its value; multi-line and Chinese are safe. mode=command sends one "
            "command line and returns immediately, which is what interactive commands "
            "need. Load the autocad-2025-drafting skill before writing entmake by hand."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {"type": "string", "enum": ["eval", "command"], "default": "eval"},
                "expr": {"type": "string", "description": "AutoLISP expression for mode=eval"},
                "command": {"type": "string", "description": "Command line for mode=command"},
                "timeout": {"type": "integer", "default": 45},
                "settle": {"type": "number", "default": 0.4,
                           "description": "For mode=command: seconds to let it run"},
            },
        },
    },
    {
        "name": "autocad_headless",
        "description": (
            "The headless core (accoreconsole): no window, no COM, no effect on the open "
            "session, about half a second a drawing. mode=read lints a .dwg or a whole "
            "folder; mode=write applies ONE LISP form to every drawing, in scratch copies "
            "that are saved, verified and published to out_dir (never the originals "
            "unless inplace=true). The form is inlined into a .scr, so (load ...) is "
            "cancelled by SECURELOAD and the form must be self-contained."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "mode": {"type": "string", "enum": ["read", "write"], "default": "read"},
                "path": {"type": "string", "description": "Absolute .dwg path, or a folder"},
                "lisp": {"type": "string",
                         "description": "For mode=write: one (progn ...) to evaluate in each drawing"},
                "out_dir": {"type": "string",
                            "description": "For mode=write: default <dir>\\batch-out"},
                "inplace": {"type": "boolean", "default": False,
                            "description": "For mode=write: overwrite originals (keeps .bak-<stamp>)"},
                "limit": {"type": "integer", "default": 10},
                "timeout": {"type": "integer", "default": 180, "description": "Per file"},
                "verify": {"type": "boolean", "default": True,
                           "description": "For mode=write: re-lint each output"},
                "digest": {"type": "string", "enum": ["off", "auto", "model"],
                           "default": "off",
                           "description": "For mode=read: compress a multi-drawing sweep"},
            },
            "required": ["path"],
        },
    },
    {
        "name": "autocad_draw",
        "description": (
            "Start a sheet the GB way. action=setup applies units, the discipline layer "
            "set, text and dimension styles and linetypes (idempotent - run it first); "
            "action=sheet draws the frame, the title block and the first-angle projection "
            "symbol; action=section fills a closed boundary with 剖面线 (hatch) given its "
            "entity handles; action=both does setup then sheet."),
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["setup", "sheet", "section", "both"],
                           "default": "setup"},
                "discipline": {"type": "string", "enum": ["mech", "elec", "process"]},
                "handles": {"type": "array", "items": {"type": "string"},
                            "description": "action=section: handles of the closed boundary"},
                "pattern": {"type": "string", "default": "ANSI31",
                            "description": "action=section: hatch pattern name"},
                "scale": {"type": "number", "description": "Drawing scale denominator"},
                "angle": {"type": "number", "description": "action=section: hatch angle in degrees"},
                "layer": {"type": "string", "description": "action=section: put the hatch on this layer"},
                "sheet": {"type": "string", "description": "A0-A4 for setup's plotting default"},
                "size": {"type": "string", "description": "Frame size for action=sheet"},
                "landscape": {"type": "boolean", "default": True},
                "fields": {"type": "object", "description": "Title-block field values"},
                "with_title": {"type": "boolean", "default": True},
            },
        },
    },
]

# The three tools that survive keep their names but grow the parameter they absorbed.
_cap = _by_name("autocad_capture")
if _cap:
    _cap["description"] += (" frame=extents|window|center|entity|scale frames the view "
                            "first (the old view verb); bbox is frame=window in drawing "
                            "coordinates.")
    _cap["inputSchema"]["properties"].update({
        "frame": {"type": "string",
                  "enum": ["extents", "window", "center", "entity", "scale"]},
        "p1": {"type": "array", "items": {"type": "number"}},
        "p2": {"type": "array", "items": {"type": "number"}},
        "center": {"type": "array", "items": {"type": "number"}},
        "height": {"type": "number"},
        "handles": {"type": "array", "items": {"type": "string"}},
        "factor": {"type": "number"},
    })
_ins = _by_name("autocad_inspect")
if _ins:
    _ins["description"] += (" detail=handles returns bare handle|type|layer rows instead "
                            "of geometry (the old query verb).")
    _ins["inputSchema"]["properties"]["detail"] = {
        "type": "string", "enum": ["geometry", "handles", "tables"],
        "default": "geometry"}
_rec = _by_name("autocad_recognize")
if _rec:
    _rec["description"] += (" checks=true also runs the connectivity and audit verdicts "
                            "(the old extract verb).")
    _rec["inputSchema"]["properties"]["checks"] = {"type": "boolean", "default": False}


def call_tool(name, a):
    if name == "autocad_app":
        act = (a.get("action") or "status").strip()
        if act == "status":
            return _status()
        if act == "start":
            return _start(a)
        return _docs(a)
    if name == "autocad_run":
        if (a.get("mode") or "eval").strip() == "command":
            return _command(a)
        expr = a.get("expr") or ""
        if not expr:
            raise ToolError("run needs expr for mode=eval, or mode=command + command")
        return lisp(expr, timeout=int(a.get("timeout", 45)))
    if name == "autocad_headless":
        if (a.get("mode") or "read").strip() == "write":
            return _batch(a)
        return _lint(a)
    if name == "autocad_draw":
        act = (a.get("action") or "setup").strip()
        if act == "sheet":
            return _sheet(a)
        if act == "section":
            return _section(a)
        if act == "both":
            return _setup(a) + "\n" + _sheet(a)
        return _setup(a)
    if name == "autocad_inspect":
        if (a.get("detail") or "geometry").strip() == "handles":
            return _query(a)
        return _inspect(a)
    if name == "autocad_capture":
        frame = (a.get("frame") or "").strip()
        if frame and frame != "extents":
            try:
                _view({"mode": frame, "p1": a.get("p1"), "p2": a.get("p2"),
                       "center": a.get("center"), "height": a.get("height"),
                       "handles": a.get("handles"), "factor": a.get("factor")})
            except Exception:  # noqa: BLE001 - framing is best effort
                pass
        return _capture(a)
    if name == "autocad_recognize":
        out = _recognize(a)
        if a.get("checks"):
            for extra in ("connectivity", "audit"):
                try:
                    out += "\n" + extra + ":\n" + str(_extract({"mode": extra})).strip()
                except Exception as exc:  # noqa: BLE001
                    out += "\n" + extra + ": failed " + str(exc)
        return out
    if name == "autocad_symbol":
        return _symbol(a)
    if name == "autocad_connect":
        return _connect(a)
    if name == "autocad_annotate":
        return _annotate(a)
    if name == "autocad_table":
        return _table(a)
    if name == "autocad_edit":
        return _edit(a)
    if name == "autocad_attrib":
        return _attrib(a)
    if name == "autocad_block":
        return _block(a)
    if name == "autocad_sentry":
        return _sentry(a)
    if name == "autocad_plot":
        return _plot(a)
    if name == "autocad_watch":
        return _watch(a)
    if name == "autocad_layer":
        return _layer(a)
    raise ValueError("unknown tool: " + str(name))


def _thumb_b64(path, box=(1100, 1100)):
    """Downscaled PNG as base64 for the inline image block ('' on failure)."""
    try:
        import io

        from PIL import Image
        img = Image.open(path)
        img.thumbnail(box)
        buf = io.BytesIO()
        img.save(buf, "PNG", optimize=True)
        return base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:  # noqa: BLE001
        return ""


def _heartbeat():
    try:
        path = os.path.join(tempfile.gettempdir(), "dsh-autocad-" + PROFILE + ".alive")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"pid": os.getpid(), "at": int(time.time()), "born": BORN}, fh)
    except Exception:  # noqa: BLE001
        pass


_STANDARDS_DAY = None


def _standards_note():
    """Once per local day: chain the standards registry into the first tool call."""
    global _STANDARDS_DAY
    import datetime as _dt
    today = _dt.date.today()
    if _STANDARDS_DAY == today:
        return None
    _STANDARDS_DAY = today
    try:
        try:
            import standards_refresh as _sr
        except Exception:  # noqa: BLE001 - older installs only ship the trigger
            import standards_trigger as _sr
        return _sr.on_first_call(today=today)
    except Exception:  # noqa: BLE001 - bookkeeping must never break a CAD call
        return None


def send(obj):
    _heartbeat()
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main():
    # Warm COM and probe the hot channel before the first tool call arrives.
    # The switch starts this process when CAD mode is selected, so "loaded" and
    # "ready" are the same moment.
    threading.Thread(target=_warm, daemon=True).start()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        method = msg.get("method")
        mid = msg.get("id")
        if method == "initialize":
            send({"jsonrpc": "2.0", "id": mid, "result": {
                "protocolVersion": PROTOCOL, "capabilities": {"tools": {}},
                "serverInfo": SERVER_INFO}})
        elif method == "notifications/initialized":
            continue
        elif method == "tools/list":
            send({"jsonrpc": "2.0", "id": mid, "result": {"tools": TOOLS}})
        elif method == "tools/call":
            params = msg.get("params") or {}
            name = params.get("name")
            try:
                result = call_tool(name, params.get("arguments") or {})
                note = _standards_note()
                if note:
                    result = str(result) + "\n\n" + note
                first = str(result).splitlines()[0].strip() if result else ""
                if name == "autocad_capture" and os.path.exists(first):
                    # The full-resolution PNG stays on disk for the read-image
                    # tool; inline a downscaled copy because a multi-megapixel
                    # payload overflows the host's image path.
                    thumb = _thumb_b64(first)
                    text_block = {"type": "text", "text": "captured: " + str(result)}
                    if thumb:
                        content = [{"type": "image", "data": thumb,
                                    "mimeType": "image/png"}, text_block]
                    else:
                        content = [text_block]
                    send({"jsonrpc": "2.0", "id": mid, "result": {"content": content}})
                else:
                    send({"jsonrpc": "2.0", "id": mid, "result": {
                        "content": [{"type": "text", "text": str(result)}]}})
            except Exception as exc:  # noqa: BLE001
                send({"jsonrpc": "2.0", "id": mid, "result": {
                    "content": [{"type": "text", "text": "error: " + str(exc)}],
                    "isError": True}})
        elif method == "ping":
            send({"jsonrpc": "2.0", "id": mid, "result": {}})
        elif mid is not None:
            send({"jsonrpc": "2.0", "id": mid,
                  "error": {"code": -32601, "message": "unknown method " + str(method)}})


if __name__ == "__main__":
    main()
