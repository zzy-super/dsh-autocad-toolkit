"""Structural lint of a .dwg on disk, without opening it in the GUI.

`accoreconsole.exe` is AutoCAD's headless core: it loads a drawing, runs a
script, and exits - no window, no COM, no interference with the session the user
is working in. One drawing takes about a second, so a whole folder can be checked
in one call.

Two traps were measured on this install (AutoCAD 2025 / V.58.0.0):

* `/l file.lsp` on the command line is accepted and then ignored - the script
  reports "no function definition" for everything the file defined.
* `(load "…")` *inside* the script is cancelled by SECURELOAD ("文件加载已取消")
  because the temp folder is not in TRUSTEDPATHS.

So the checks are inlined into the script as one `(progn …)` per line. Script
input is command input, which is not a file load, so security never applies.
"""
import os
import re
import subprocess
import tempfile

def _find_accore():
    """env > next to acad.exe > the usual Autodesk roots; empty when missing."""
    env = os.environ.get("DSH_ACCORE")
    if env:
        return env
    acad = os.environ.get("DSH_ACAD_EXE")
    if acad:
        cand = os.path.join(os.path.dirname(acad), "accoreconsole.exe")
        if os.path.exists(cand):
            return cand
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
                    exe = os.path.join(base, name, "accoreconsole.exe")
                    if os.path.exists(exe):
                        return exe
        except OSError:
            continue
    return ""


ACCORE = _find_accore()


def _q(value):
    return '"' + str(value).replace("\\", "/") + '"'


def _program(out_path):
    """One (progn …) that writes a key=value report. Kept on a single line."""
    forms = [
        "(vl-load-com)",
        "(setq o (open " + _q(out_path) + " \"w\"))",
        "(write-line (strcat \"dwg=\" (getvar \"DWGNAME\")) o)",
        "(write-line (strcat \"ver=\" (getvar \"ACADVER\")) o)",
        "(write-line (strcat \"units=\" (itoa (getvar \"INSUNITS\"))) o)",
        "(setq s (ssget \"_X\" (list (cons 410 \"Model\"))))",
        "(write-line (strcat \"model=\" (itoa (if s (sslength s) 0))) o)",
        "(setq i 0 tt nil lt nil l0 0 qm 0 tb 0 ins 0 junk 0)",
        "(if s (repeat (sslength s)"
        " (setq d (entget (ssname s i)) ty (cdr (assoc 0 d)) ly (cdr (assoc 8 d)))"
        " (setq th (assoc ty tt))"
        " (if th (setq tt (subst (cons ty (1+ (cdr th))) th tt))"
        "   (setq tt (cons (cons ty 1) tt)))"
        " (setq lh (assoc ly lt))"
        " (if lh (setq lt (subst (cons ly (1+ (cdr lh))) lh lt))"
        "   (setq lt (cons (cons ly 1) lt)))"
        " (if (= ly \"0\") (setq l0 (1+ l0)))"
        " (if (member ty (list \"TEXT\" \"MTEXT\"))"
        "   (progn (setq tx (cdr (assoc 1 d)))"
        "     (if (and tx (vl-string-search \"?\" tx)) (setq qm (1+ qm)))))"
        " (if (= ty \"ACAD_TABLE\") (setq tb (1+ tb)))"
        " (if (= ty \"INSERT\") (setq ins (1+ ins)))"
        " (setq i (1+ i))))",
        "(foreach p tt (write-line (strcat \"type|\" (car p) \"|\" (itoa (cdr p))) o))",
        "(foreach p lt (write-line (strcat \"layer|\" (car p) \"|\" (itoa (cdr p))) o))",
        "(write-line (strcat \"layer0=\" (itoa l0)) o)",
        "(write-line (strcat \"question=\" (itoa qm)) o)",
        "(write-line (strcat \"tables=\" (itoa tb)) o)",
        "(write-line (strcat \"inserts=\" (itoa ins)) o)",
        "(setq nb 0 bn (tblnext \"BLOCK\" T))",
        "(while bn (if (not (member (cdr (assoc 2 bn)) (list \"*Model_Space\" \"*Paper_Space\")))"
        " (setq nb (1+ nb))) (setq bn (tblnext \"BLOCK\")))",
        "(write-line (strcat \"blocks=\" (itoa nb)) o)",
        "(setq nl 0 ln (tblnext \"LAYER\" T))",
        "(while ln (setq nl (1+ nl)) (setq ln (tblnext \"LAYER\")))",
        "(write-line (strcat \"layercount=\" (itoa nl)) o)",
        "(setq em (getvar \"EXTMIN\") ex (getvar \"EXTMAX\"))",
        "(write-line (strcat \"extmin=\" (rtos (car em) 2 1) \",\" (rtos (cadr em) 2 1)) o)",
        "(write-line (strcat \"extmax=\" (rtos (car ex) 2 1) \",\" (rtos (cadr ex) 2 1)) o)",
        "(close o)",
        "(princ)",
    ]
    return "(progn " + " ".join(forms) + ")"


def _read_report(path):
    """AutoLISP `open`/`write-line` writes the ANSI codepage (GBK here), not UTF-8.

    Parsing it as UTF-8 mojibakes every Chinese layer name, which is exactly the
    data worth reading.
    """
    with open(path, "rb") as fh:
        raw = fh.read()
    for enc in ("utf-8", "gbk", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "replace")


def run(path, timeout=180):
    """Lint one drawing. Returns the parsed report plus the raw log tail."""
    path = os.path.abspath(path)
    if not os.path.exists(path):
        raise FileNotFoundError("dwg not found: " + path)
    if not os.path.exists(ACCORE):
        raise FileNotFoundError("accoreconsole.exe not found (set DSH_ACCORE): " + ACCORE)

    work = tempfile.mkdtemp(prefix="dsh-lint-")
    out_path = os.path.join(work, "report.txt")
    scr_path = os.path.join(work, "run.scr")
    log_path = os.path.join(work, "console.log")

    with open(scr_path, "w", encoding="ascii", errors="replace") as fh:
        fh.write(_program(out_path) + "\n")
        fh.write("_.QUIT\n")

    flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
    with open(log_path, "wb") as log:
        try:
            proc = subprocess.run(
                [ACCORE, "/i", path, "/s", scr_path],
                stdout=log, stderr=subprocess.STDOUT,
                creationflags=flags, timeout=timeout)
            code = proc.returncode
        except subprocess.TimeoutExpired:
            raise RuntimeError("accoreconsole timed out after %ds on %s" % (timeout, path))

    if not os.path.exists(out_path):
        tail = ""
        try:
            with open(log_path, encoding="utf-16-le", errors="replace") as fh:
                tail = fh.read()[-600:]
        except OSError:
            pass
        raise RuntimeError("headless run produced no report (exit %s). log tail: %s"
                           % (code, tail.replace("\x00", "").strip()))

    report = {"path": path, "exit": code, "types": {}, "layers": {}}
    for line in _read_report(out_path).splitlines():
        line = line.strip()
        if not line:
            continue
        if "|" in line:
            kind, name, count = line.split("|", 2)
            bucket = report["types"] if kind == "type" else report["layers"]
            try:
                bucket[name] = int(count)
            except ValueError:
                pass
            continue
        key, _, value = line.partition("=")
        report[key] = value
    try:
        os.remove(out_path)
        os.remove(scr_path)
        os.remove(log_path)
        os.rmdir(work)
    except OSError:
        pass
    return report


_SCALE = re.compile(r"^-?\d+(\.\d+)?$")


def format_report(report):
    lines = []
    name = report.get("dwg") or os.path.basename(report["path"])
    lines.append("file: " + report["path"])
    lines.append("drawing=%s  acadver=%s  units=%s  layers=%s  blocks=%s"
                 % (name, report.get("ver"), report.get("units"),
                    report.get("layercount"), report.get("blocks")))
    lines.append("model entities=%s  inserts=%s  tables=%s"
                 % (report.get("model"), report.get("inserts"), report.get("tables")))
    if report["types"]:
        top = sorted(report["types"].items(), key=lambda kv: -kv[1])[:9]
        lines.append("types: " + ", ".join("%s %d" % (k, v) for k, v in top))
    if report["layers"]:
        top = sorted(report["layers"].items(), key=lambda kv: -kv[1])[:9]
        lines.append("layers: " + ", ".join("%s %d" % (k, v) for k, v in top))
    lines.append("extents: %s -> %s" % (report.get("extmin"), report.get("extmax")))

    problems = []
    try:
        if int(report.get("model") or 0) == 0:
            problems.append("model space is empty")
    except ValueError:
        pass
    for key, label in (("layer0", "entities on layer 0"),
                       ("question", "text with lost Chinese (?)")):
        try:
            n = int(report.get(key) or 0)
        except ValueError:
            n = 0
        if n:
            problems.append("%d %s" % (n, label))
    ex = report.get("extmin") or ""
    if ex.startswith("1.0E+20") or ex.startswith("1e+20"):
        problems.append("no extents - nothing has ever been drawn")
    if problems:
        lines.append("problems: " + "; ".join(problems))
    else:
        lines.append("problems: none detected")
    return "\n".join(lines)
