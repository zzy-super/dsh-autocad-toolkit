"""Pixel regression for the camera: the other half of the sentinel.

The structural sentinel can say "handle 2F2 moved". It cannot say "the label now
sits on top of the valve", because overlap is not a property of any single
entity - it only exists in the render. This module adds that check, and it is
deliberately model-free: a 1B on the CPU cannot see, and a pixel diff does not
need to reason.

Design, copied from the UE chain's `ue_judge`:

  * structure first - if the structure did not change, the pixels are noise;
  * when pixels differ, report *where*: a bounding box and connected components,
    mapped back into drawing units so the answer is "change at (118,97)", not
    "1934 pixels".

Baselines live next to the captures and are approved explicitly, so an
unexpected change is judged against what was signed off rather than against the
previous (possibly wrong) screenshot.
"""
import json
import os

BASELINE_DIR = os.path.join(
    os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "dsh-autocad", "baselines")

THRESHOLD = 24          # per-channel difference that counts as a changed pixel
MIN_REGION = 12         # components smaller than this many grid cells are noise
NOISE_PX = 40           # antialiasing on the UCS icon / crosshair moves a few px
GRID = 240              # downsample width used for component labelling


def _dir():
    os.makedirs(BASELINE_DIR, exist_ok=True)
    return BASELINE_DIR


def baseline_path(name):
    return os.path.join(_dir(), (name or "default") + ".png")


def meta_path(name):
    return os.path.join(_dir(), (name or "default") + ".json")


def approve(name, png_path, meta=None):
    """Copy a capture in as the approved reference for `name`."""
    import shutil
    target = baseline_path(name)
    shutil.copy2(png_path, target)
    payload = dict(meta or {})
    payload["baseline"] = name
    try:
        with open(meta_path(name), "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
    except OSError:
        pass
    return target


def list_baselines():
    try:
        return sorted(f[:-4] for f in os.listdir(_dir()) if f.endswith(".png"))
    except OSError:
        return []


def _load(path):
    from PIL import Image
    img = Image.open(path)
    img.load()
    return img.convert("RGB")


def _components(mask, size, min_cells=MIN_REGION, limit=6):
    """Connected components on a downsampled mask -> [(cx, cy, cells)] in percent."""
    w, h = size
    sx, sy = w / float(GRID), h / float(GRID)
    gw, gh = max(1, int(GRID)), max(1, int(h / sy)) if sy else 1
    small = mask.resize((gw, gh))
    px = small.load()
    # Row-major [y][x]: allocating [gw][gh] and indexing [y][x] is the classic
    # transpose bug, and it only shows up when the image is not square.
    seen = [[False] * gw for _ in range(gh)]
    out = []
    for y in range(gh):
        for x in range(gw):
            if seen[y][x] or not px[x, y]:
                continue
            stack = [(x, y)]
            seen[y][x] = True
            cells = 0
            minx = maxx = x
            miny = maxy = y
            while stack:
                cx, cy = stack.pop()
                cells += 1
                minx, maxx = min(minx, cx), max(maxx, cx)
                miny, maxy = min(miny, cy), max(maxy, cy)
                for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nx, ny = cx + dx, cy + dy
                    if 0 <= nx < gw and 0 <= ny < gh and not seen[ny][nx] and px[nx, ny]:
                        seen[ny][nx] = True
                        stack.append((nx, ny))
            if cells >= min_cells:
                out.append({"pct": round(100.0 * cells / (gw * gh), 2),
                            "px": (int(minx * sx), int(miny * sy),
                                   int((maxx + 1) * sx), int((maxy + 1) * sy))})
    out.sort(key=lambda c: -c["pct"])
    return out[:limit]


def ocr(png_path, language=None, timeout=60):
    """Read the text out of a capture with the OCR Windows already ships.

    No tesseract and no model: Windows.Media.Ocr has a zh-Hans-CN recognizer on
    this machine, which is exactly what a GB drawing contains. 0.3 s for a table,
    and it returns bounding boxes, so a caller can say *where* the text is.

    Two honest limits, measured on a real table: thin/coloured SHX text can be
    skipped entirely (the 位号 column was missed), and similar glyphs get swapped
    (離心泵 came back as 禺心泵, Q345R as "3 4 5 R"). It reads; it does not verify.
    """
    import subprocess
    # This module sits in <workspace>/plugins/autocad-workflow, so the helper
    # script is two levels up. Resolving it from BASELINE_DIR (the LOCALAPPDATA
    # state folder) looked tidy and pointed at nothing.
    here = os.path.dirname(os.path.abspath(__file__))
    workspace = os.environ.get("DSH_ACAD_WORKSPACE") or os.path.dirname(os.path.dirname(here))
    script = os.environ.get("DSH_OCR_SCRIPT") or os.path.join(workspace, "scripts",
                                                              "ocr-capture.ps1")
    if not os.path.exists(script):
        raise FileNotFoundError("ocr script missing: " + script)
    powershell = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                              "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    args = [powershell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", script,
            "-Path", png_path]
    if language:
        args += ["-Language", language]
    flags = 0x08000000 if os.name == "nt" else 0
    proc = subprocess.run(args, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", creationflags=flags, timeout=timeout)
    rows = []
    for line in (proc.stdout or "").splitlines():
        parts = line.split("\t")
        if len(parts) < 5:
            continue
        try:
            x, y, w, h = (int(float(v)) for v in parts[1:5])
        except ValueError:
            continue
        text = parts[0].replace(" ", "")
        if text:
            rows.append({"text": text, "x": x, "y": y, "w": w, "h": h})
    return rows, (proc.stderr or "").strip()[:300]


def px_to_units(rows, size, view):
    """Map OCR pixel boxes to drawing coordinates (top-left origin -> Y up)."""
    if not view:
        return rows
    cx, cy = view.get("center", (0.0, 0.0))
    vh = float(view.get("size") or 0) or 0.0
    w, h = size
    if vh <= 0 or not w or not h:
        return rows
    upp = vh / float(h)
    out = []
    for r in rows:
        px = r["x"] + r["w"] / 2.0
        py = r["y"] + r["h"] / 2.0
        out.append(dict(r, at=(round(cx + (px - w / 2.0) * upp, 2),
                               round(cy - (py - h / 2.0) * upp, 2)),
                        height=round(r["h"] * upp, 2)))
    return out


def compare(current_png, name, view=None, threshold=None, min_px=None, min_pct=None):
    """Diff a capture against its approved baseline.

    `view` maps pixels back to drawing units: {"center": (cx, cy), "size": h,
    "w": px, "h": px}. Without it the answer stays in pixels.

    `threshold` (0-255 per channel) and `min_px` (noise floor in pixels) can be
    lowered for fine work: threshold=6 catches a one-shade antialias change,
    min_px=0 reports it instead of calling it noise.
    """
    import numpy as np
    from PIL import ImageChops, Image

    path = baseline_path(name)
    if not os.path.exists(path):
        return {"have_baseline": False, "baseline": name, "path": path}

    try:
        a = _load(path)
        b = _load(current_png)
    except Exception as exc:  # noqa: BLE001
        return {"have_baseline": True, "error": str(exc)}

    if a.size != b.size:
        b = b.resize(a.size)

    thr = int(THRESHOLD if threshold is None else max(0, min(255, int(threshold))))
    floor = int(NOISE_PX if min_px is None else max(0, int(min_px)))
    diff = ImageChops.difference(a, b)
    arr = np.asarray(diff).max(axis=2)
    changed = int((arr > thr).sum())
    total = arr.size
    pct = 100.0 * changed / total if total else 0.0

    result = {"have_baseline": True, "baseline": name, "changed_px": changed,
              "changed_pct": round(pct, 3), "threshold": thr,
              "noise_floor": floor, "min_pct": float(min_pct or 0.0),
              "noise": (changed < floor) or (pct < float(min_pct or 0.0)),
              "size": a.size, "regions": [], "bbox_px": None}

    if changed < floor:
        # A rerender is not bit-identical: the crosshair and UCS icon antialias
        # differently each time. Treating a handful of pixels as "changed" would
        # train the caller to ignore the verdict.
        result["bbox_px"] = None
        return result

    ys, xs = np.where(arr > thr)
    bbox = (int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1)
    result["bbox_px"] = bbox

    mask = Image.fromarray(((arr > thr) * 255).astype("uint8"))
    result["regions"] = _components(mask, a.size)

    if view:
        cx, cy = view.get("center", (0.0, 0.0))
        vh = float(view.get("size") or 0) or 0.0
        w, h = a.size
        if vh > 0 and w > 0 and h > 0:
            units_per_px = vh / float(h)
            x0 = cx + (bbox[0] - w / 2.0) * units_per_px
            x1 = cx + (bbox[2] - w / 2.0) * units_per_px
            y1 = cy + (h / 2.0 - bbox[1]) * units_per_px
            y0 = cy + (h / 2.0 - bbox[3]) * units_per_px
            result["bbox_units"] = (round(x0, 2), round(y0, 2),
                                    round(x1, 2), round(y1, 2))
            result["units_per_px"] = round(units_per_px, 4)
    return result
