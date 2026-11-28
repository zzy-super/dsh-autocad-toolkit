"""The mechanical tier, ported from the UE chain: compress, never judge.

Two mechanisms are copied from `ue-workflow`, because they solve the same problem
on a drawing instead of a level:

  * the full text goes to disk and only the digest enters the context
  * a 0.5B/1B on the CPU does the prose compression

Both are gated on the model actually being resident. The composer button owns
that: selecting CAD loads the model, leaving CAD unloads it. So when the button
is off there is no model to call, and the digest degrades to a deterministic
extract instead of silently doing nothing.

Honest limits, measured upstream: a 1B follows about three clauses. This tier can
summarise a clean, line-oriented report and nothing more - it cannot decide a
verdict and must never be asked to.
"""
import json
import os
import re
import time
import urllib.request

MODEL = os.environ.get("DSH_SMALL_MODEL", "llama3.2:1b")
BASE = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434")
if not BASE.startswith("http"):
    BASE = "http://" + BASE

OUT_DIR = os.environ.get(
    "DSH_CAD_TOOLOUT",
    os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
                 "dsh-autocad", "toolout"))

STYLE = ("只输出 4 行以内的中文结论，不要逐条列举，不要重复原文的行。"
         "必须保留：图纸数量、有问题的图纸数量、出现最多的两个图层名。"
         "不要推测，不要建议。")

MAX_INPUT = 8000


def _get(path, timeout=3):
    try:
        with urllib.request.urlopen(BASE.rstrip("/") + path, timeout=timeout) as fh:
            return json.load(fh)
    except Exception:  # noqa: BLE001
        return None


def loaded():
    """Is the small model resident right now (i.e. did the switch load it)?"""
    ps = _get("/api/ps")
    if not ps:
        return False
    for m in (ps.get("models") or []):
        name = m.get("name") or ""
        if name == MODEL or name.split(":")[0] == MODEL.split(":")[0]:
            return True
    return False


def available():
    tags = _get("/api/tags")
    if not tags:
        return False
    return any((m.get("name") or "").split(":")[0] == MODEL.split(":")[0]
               for m in (tags.get("models") or []))


def save_full(text, tool):
    """Write the complete output to disk; return the path."""
    try:
        os.makedirs(OUT_DIR, exist_ok=True)
        stem = "%s-%s.txt" % (re.sub(r"[^a-z0-9_-]", "", tool.lower()),
                              time.strftime("%Y%m%d_%H%M%S"))
        path = os.path.join(OUT_DIR, stem)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)
        try:
            old = sorted((os.path.join(OUT_DIR, f) for f in os.listdir(OUT_DIR)),
                         key=os.path.getmtime)
            for stale in old[:-200]:
                os.remove(stale)
        except OSError:
            pass
        return path
    except OSError:
        return None


def auto_digest(text, keep=18):
    """Deterministic compression - no model, no guessing."""
    picked, total = [], 0
    for line in text.splitlines():
        total += 1
        s = line.strip()
        if not s:
            continue
        if s.startswith(("problems:", "failed:", "file:", "drawing=", "events:",
                         "commands:", "entities changed:", "rules fired:")):
            picked.append(s)
        elif s.startswith("- "):          # a problem bullet
            picked.append(s)
        elif s.startswith("  - "):
            picked.append(s)
        elif re.search(r"(?i)(ERR|FAIL|DEGRADED|MISSING|0 loose|outside|LOST)", s):
            picked.append(s)
    if not picked:
        head = [ln for ln in text.splitlines() if ln.strip()][:6]
        return "（无非正常行，前 6 行）\n" + "\n".join(head)
    body = picked[:keep]
    more = "" if len(picked) <= keep else "\n…(+%d 行)" % (len(picked) - keep)
    return "\n".join(body) + more + "\n（共 %d 行，已按规则筛出 %d 行）" % (total, len(picked))


def summarize(text):
    """Model compression. None when the model is not resident."""
    if not loaded():
        return None
    payload = {
        "model": MODEL,
        "prompt": STYLE + "\n\n" + text[:MAX_INPUT],
        "stream": False,
        "options": {"num_gpu": 0, "num_predict": 180, "temperature": 0.2},
        "keep_alive": "30m",
    }
    try:
        req = urllib.request.Request(
            BASE.rstrip("/") + "/api/generate",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=180) as fh:
            doc = json.load(fh)
        return (doc.get("response") or "").strip() or None
    except Exception:  # noqa: BLE001
        return None


def digest(text, tool, want="auto"):
    """-> (digest text, full-text path, channel)."""
    full = save_full(text, tool) if len(text) > 1500 else None
    if want == "model" or (want == "auto" and loaded()):
        summary = summarize(text)
        if summary:
            return summary, full, "model:" + MODEL
    return auto_digest(text), full, "rules"
