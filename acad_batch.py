"""Headless write: apply one LISP operation across many drawings, no GUI.

The read side (`acad_lint`) proved accoreconsole works: about half a second a
file, no window, no COM. This is the write side, and the only thing that makes it
safe is that it never touches the original:

    copy -> run the operation on the copy -> QSAVE -> verify -> publish

`inplace` exists but is not the default, and even then the original is kept as a
`.bak-<stamp>` next to it. A batch that half-succeeds on 40 production drawings is
not a batch, it is an incident.

Second constraint, learned from the read side: script input is *command* input,
so the operation is inlined as one `(progn ...)`. `(load ...)` is cancelled by
SECURELOAD in this context.
"""
import os
import shutil
import subprocess
import tempfile
import time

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


def _script(lisp_body, save=True):
    """The .scr: one inline form, then QSAVE, then QUIT."""
    lines = []
    body = " ".join(str(lisp_body).split())
    lines.append(body)
    if save:
        lines.append("_.QSAVE")
    lines.append("_.QUIT")
    return "\n".join(lines) + "\n"


def run_one(src, lisp_body, work_dir, timeout=180, save=True):
    """Apply lisp_body to a copy of src. Returns dict(ok, out, log, seconds)."""
    name = os.path.basename(src)
    work = os.path.join(work_dir, name)
    try:
        shutil.copy2(src, work)
    except OSError as exc:
        return {"ok": False, "error": "copy failed: " + str(exc), "out": None}

    before = os.path.getsize(work)
    scr = os.path.join(work_dir, os.path.splitext(name)[0] + ".scr")
    log = os.path.join(work_dir, os.path.splitext(name)[0] + ".log")
    with open(scr, "w", encoding="ascii", errors="replace") as fh:
        fh.write(_script(lisp_body, save))

    flags = 0x08000000 if os.name == "nt" else 0
    t0 = time.time()
    try:
        with open(log, "wb") as out:
            proc = subprocess.run([ACCORE, "/i", work, "/s", scr],
                                  stdout=out, stderr=subprocess.STDOUT,
                                  creationflags=flags, timeout=timeout)
        code = proc.returncode
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "timed out after %ds" % timeout, "out": None}

    elapsed = round(time.time() - t0, 2)
    tail = ""
    try:
        with open(log, encoding="utf-16-le", errors="replace") as fh:
            tail = fh.read()[-800:].replace("\x00", "").strip()
    except OSError:
        pass

    after = os.path.getsize(work)
    if not os.path.exists(work) or after == 0:
        return {"ok": False, "error": "output missing or empty", "out": None,
                "log": tail}
    return {"ok": True, "out": work, "bytes": after, "before": before,
            "exit": code, "seconds": elapsed, "log": tail}


def apply(src_paths, lisp_body, timeout=180, save=True):
    """Run every file in its own scratch directory; return per-file results."""
    results = []
    work_root = tempfile.mkdtemp(prefix="dsh-batch-")
    for i, src in enumerate(src_paths):
        work_dir = os.path.join(work_root, "f%03d" % i)
        os.makedirs(work_dir, exist_ok=True)
        res = run_one(src, lisp_body, work_dir, timeout=timeout, save=save)
        res["src"] = src
        results.append(res)
    return results, work_root


def publish(res, out_dir=None, inplace=False):
    """Move a successful result to its destination. Returns the final path."""
    src = res["src"]
    out = res["out"]
    if not out or not os.path.exists(out):
        raise FileNotFoundError("nothing to publish for " + src)
    if inplace:
        backup = src + ".bak-" + time.strftime("%Y%m%d_%H%M%S")
        shutil.copy2(src, backup)
        shutil.copy2(out, src)
        return src
    target_dir = out_dir or os.path.join(os.path.dirname(src), "batch-out")
    os.makedirs(target_dir, exist_ok=True)
    final = os.path.join(target_dir, os.path.basename(src))
    shutil.copy2(out, final)
    return final


def cleanup(path):
    try:
        shutil.rmtree(path, ignore_errors=True)
    except OSError:
        pass
