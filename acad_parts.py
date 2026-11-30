"""Standard parts as reusable AutoCAD blocks: define once, insert many times.

The 52 library symbols already work this way (block definition guarded by
`tblsearch`, then INSERTs). Standard parts need the same treatment plus
attributes, so "two M10 bolts" is one block definition and two INSERTs — not
geometry drawn twice.

A part block name encodes standard + spec (`DSH_PART_GB_T_5782_M10_<hash>`), so
changing the library cannot pollute drawings that already use an older spec.
"""
from __future__ import annotations

import hashlib
import json
import math
import re

# ---------------------------------------------------------------- geometry
# Primitive tuples match acad_domain.prim_lisp: ("L",p1,p2) ("C",c,r) ("A",c,r,a1,a2)
def _hex(cx, cy, r, rot_deg=0.0):
    import math
    pts = []
    for i in range(6):
        a = math.radians(rot_deg + 60.0 * i)
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return [("P", pts, True)]


def _bolt(spec: str, length: float):
    """六角头螺栓（GB/T 5782）：头部正视六边形 + 杆部双线，长度按调用方给。"""
    d = float(spec.upper().lstrip("M"))
    head_r = d * 0.95
    shank_r = d / 2.0
    prims = []
    prims += _hex(0.0, 0.0, head_r)
    prims.append(("L", (d / 2.0, d / 2.0), (length, d / 2.0)))
    prims.append(("L", (d / 2.0, -d / 2.0), (length, -d / 2.0)))
    prims.append(("L", (length, -d / 2.0), (length, d / 2.0)))
    return prims, {"head_r": head_r, "shank_r": shank_r, "size": max(head_r * 2, 10.0)}


def _nut(spec: str, length: float | None = None):
    """1 型六角螺母（GB/T 6170）：六边形 + 中心螺纹孔（小径约 0.85d）。"""
    d = float(spec.upper().lstrip("M"))
    r = d * 0.95
    prims = list(_hex(0.0, 0.0, r))
    prims.append(("C", (0.0, 0.0), d * 0.85 / 2.0))
    return prims, {"size": max(r * 2, 10.0)}


def _washer(spec: str, length: float | None = None):
    """平垫圈 A 级（GB/T 97.1）：内外两个同心圆。"""
    d = float(spec.upper().lstrip("M"))
    prims = [("C", (0.0, 0.0), d * 1.05), ("C", (0.0, 0.0), d / 2.0)]
    return prims, {"size": max(d * 2.1, 10.0)}


FAMILIES = {
    "bolt_hex": {"std": "GB/T 5782-2025", "zh": "六角头螺栓", "build": _bolt,
                 "attrs": ("STD", "SPEC", "LEN", "MAT")},
    "nut_hex": {"std": "GB/T 6170-2015", "zh": "1型六角螺母", "build": _nut,
                "attrs": ("STD", "SPEC", "MAT")},
    "washer_flat": {"std": "GB/T 97.1-2002", "zh": "平垫圈", "build": _washer,
                    "attrs": ("STD", "SPEC", "MAT")},
}


# ------------------------------------------------------------------ naming
def block_id(family: str, spec: str, length: float | None = None,
             show_attrs: bool = False) -> str:
    fam = FAMILIES[family]
    prims, _meta = fam["build"](spec, length or 1.0)
    geom = json.dumps({"prims": prims, "attrs": attr_offsets(family, spec, length),
                       "show": bool(show_attrs)}, sort_keys=True, default=str)
    key = "|".join([f"{fam['std']}", spec.upper(), str(length or ""), geom])
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:8]
    base = re.sub(r"[^A-Za-z0-9]+", "_", fam["std"].replace("GB/T ", "GBT")).strip("_")
    return f"DSH_PART_{base}_{spec.upper()}_{digest}"


def _f(v: float) -> str:
    return ("%.4f" % float(v)).rstrip("0").rstrip(".")


def _q(s: str) -> str:
    return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'


# ------------------------------------------------------------------- lisp
def attr_offsets(family: str, spec: str, length: float | None = None):
    """Block-space positions of the attribute stack (below the part)."""
    fam = FAMILIES[family]
    _prims, meta = fam["build"](spec, length or 1.0)
    y = -(meta.get("size", 10.0) / 2.0 + 5.0)
    out = []
    for tag in fam["attrs"]:
        y -= 3.0
        out.append((tag, 0.0, y))
    return out


def block_lisp(family: str, spec: str, length: float | None = None,
               show_attrs: bool = False) -> str:
    """Define the part block once; returns the block name as the LISP value.

    Attributes are metadata for BOM/attribute reads, so they are invisible by
    default (ATTDEF flag 70=1); show_attrs=True draws them for demos.
    """
    fam = FAMILIES[family]
    prims, _meta = fam["build"](spec, length or 1.0)
    name = block_id(family, spec, length, show_attrs)
    parts = [
        "(progn",
        " (if (not (tblsearch \"BLOCK\" " + _q(name) + "))",
        "  (progn",
        "   (entmake (list '(0 . \"BLOCK\") '(100 . \"AcDbEntity\") "
        "'(100 . \"AcDbBlockBegin\") (cons 2 " + _q(name) + ") (cons 70 2)"
        " (cons 10 (list 0.0 0.0 0.0)) (cons 3 " + _q(name) + ")))",
    ]
    for prim in prims:
        if prim[0] == "P":
            parts.append("   " + _polyline(prim[1], prim[2]))
        elif prim[0] == "L":
            parts.append("   (entmake (list '(0 . \"LINE\") (cons 8 \"0\") (cons 10 " +
                         _p3(prim[1]) + ") (cons 11 " + _p3(prim[2]) + ")))")
        elif prim[0] == "C":
            parts.append("   (entmake (list '(0 . \"CIRCLE\") (cons 8 \"0\") (cons 10 " +
                         _p3(prim[1]) + ") (cons 40 " + _f(prim[2]) + ")))")
    # attributes stacked below the part so they do not cover the geometry
    for tag, dx, dy in attr_offsets(family, spec, length):
        parts.append("   (entmake (list '(0 . \"ATTDEF\") (cons 8 \"0\") "
                     "(cons 7 (if (tblsearch \"STYLE\" \"DSH_GB\") \"DSH_GB\" \"Standard\"))"
                     " (cons 1 " + _q(tag) + ") (cons 2 " + _q(tag) + ") (cons 3 " + _q(tag) + ")"
                     " (cons 10 (list " + _f(dx) + " " + _f(dy) + " 0.0)) (cons 40 2.5) (cons 70 "
                     + ("0" if show_attrs else "1") + ")))")
    parts.append("   (entmake (list '(0 . \"ENDBLK\") '(100 . \"AcDbEntity\") "
                 "'(100 . \"AcDbBlockEnd\")))))")
    parts.append(" " + _q(name) + ")")
    return "\n".join(parts)


def insert_lisp(family: str, spec: str, points, rot: float = 0.0, scale: float = 1.0,
                layer: str = "标准件", length: float | None = None,
                show_attrs: bool = False) -> str:
    """One block definition + N INSERTs (the whole point: draw once, insert many)."""
    fam = FAMILIES[family]
    name = block_id(family, spec, length, show_attrs)
    attrs = {
        "STD": fam["std"],
        "SPEC": spec.upper(),
        "LEN": ("" if length is None else _f(length)),
        "MAT": "",
    }
    parts = ["(progn", " (setq dsh:blk " + block_lisp(family, spec, length, show_attrs) + ")"]
    idx = 0
    for pt in points:
        x, y = float(pt[0]), float(pt[1])
        rot_pt = float(pt[2]) if len(pt) > 2 else rot
        parts.append(
            " (entmake (list '(0 . \"INSERT\") (cons 8 " + _q(layer) + ") (cons 2 dsh:blk)"
            " (cons 10 (list " + _f(x) + " " + _f(y) + " 0.0))"
            " (cons 41 " + _f(scale) + ") (cons 42 " + _f(scale) + ") (cons 43 " + _f(scale) + ")"
            " (cons 50 " + _f(rot_pt * 3.141592653589793 / 180.0) + ") (cons 66 1)))"
        )
        th = math.radians(rot_pt)
        cos_t, sin_t = math.cos(th), math.sin(th)
        for tag, dx, dy in attr_offsets(family, spec, length):
            tx = x + (dx * cos_t - dy * sin_t) * scale
            ty = y + (dx * sin_t + dy * cos_t) * scale
            parts.append(
                " (entmake (list '(0 . \"ATTRIB\") (cons 8 " + _q(layer) + ")"
                " (cons 7 (if (tblsearch \"STYLE\" \"DSH_GB\") \"DSH_GB\" \"Standard\"))"
                " (cons 1 " + _q(attrs.get(tag, "")) + ") (cons 2 " + _q(tag) + ")"
                " (cons 10 (list " + _f(tx) + " " + _f(ty) + " 0.0)) (cons 40 2.5)"
                " (cons 50 " + _f(th) + ") (cons 70 " + ("0" if show_attrs else "1") + ")))"
            )
        parts.append(" (entmake (list '(0 . \"SEQEND\") (cons 8 " + _q(layer) + ")))")
        idx += 1
    parts.append(" (strcat \"block=\" dsh:blk \" inserts=" + str(idx) + "\"))")
    return "\n".join(parts)


def _p3(p) -> str:
    return "(list " + _f(p[0]) + " " + _f(p[1]) + " 0.0)"


def _polyline(pts, closed: bool) -> str:
    body = "".join(" (cons 10 " + _p3(p) + ")" for p in pts)
    return ("(entmake (list '(0 . \"LWPOLYLINE\") '(100 . \"AcDbEntity\") "
            "'(100 . \"AcDbPolyline\") (cons 8 \"0\") (cons 90 " + str(len(pts)) + ")"
            " (cons 70 " + ("1" if closed else "0") + ")" + body + "))")


def catalogue() -> list[dict]:
    return [{"family": k, "zh": v["zh"], "std": v["std"], "attrs": list(v["attrs"])}
            for k, v in FAMILIES.items()]
