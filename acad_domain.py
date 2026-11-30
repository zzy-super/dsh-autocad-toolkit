"""acad_domain.py - compiles the standards data into AutoLISP for the MCP server.

Pure functions: each returns one AutoLISP expression that the server hands to
`(load ...)` inside AutoCAD. Nothing here talks to COM, so it can be tested by
calling the builders directly.

The recurring constraint that shapes this file: entmake is inconsistent about
(100 . "AcDbXxx") subclass markers on AutoCAD 2025 - LWPOLYLINE and every
symbol-table record need them, LINE/CIRCLE/ARC/TEXT/SOLID must not have them.
"""

import hashlib
import math

from acad_standards import (
    DEFAULT_LAYERS, DIM_VARS, LAYERS, SHEETS, SYMBOLS, TEXT_STYLES,
    TITLE_CELLS, TITLE_H, TITLE_LINES, TITLE_W, symbol_ports,
)


# ------------------------------------------------------------------ routing

def port_world(name, port, x, y, rot=0.0, scale=1.0):
    """World position and outward direction of a symbol port after placement."""
    ports = symbol_ports(name)
    if port not in ports:
        raise ValueError("symbol '" + str(name) + "' has no port '" + str(port) +
                         "'; ports: " + (", ".join(sorted(ports)) or "none"))
    px, py, pdir = ports[port]
    a = math.radians(rot)
    wx = px * math.cos(a) - py * math.sin(a)
    wy = px * math.sin(a) + py * math.cos(a)
    return (x + wx * scale, y + wy * scale), (pdir + rot) % 360.0


def _is_horizontal(deg):
    return round(deg) % 180 == 0


def _dedupe(pts, eps=1e-6):
    out = []
    for p in pts:
        if not out or abs(p[0] - out[-1][0]) > eps or abs(p[1] - out[-1][1]) > eps:
            out.append(p)
    return out


def route_orthogonal(start, dir_start, end, dir_end, stub=12.0):
    """An orthogonal polyline from a port to a port, leaving and entering along
    each port's own direction. This is what keeps routes flush with the symbol."""
    def advance(p, d, s):
        a = math.radians(d)
        return (p[0] + s * math.cos(a), p[1] + s * math.sin(a))

    hs, he = _is_horizontal(dir_start), _is_horizontal(dir_end)
    dx, dy = end[0] - start[0], end[1] - start[1]

    # Ports already facing each other on a shared axis: a straight run is right,
    # and stubbing it would overshoot past the other port.
    if hs and he and abs(dy) < 1e-6 and dx * math.cos(math.radians(dir_start)) > 0:
        return [start, end]
    if (not hs) and (not he) and abs(dx) < 1e-6 and dy * math.sin(math.radians(dir_start)) > 0:
        return [start, end]

    # A fixed stub overshoots on short runs, so cap it at a third of the span.
    span = math.hypot(dx, dy)
    stub = min(float(stub), max(span / 3.0, 2.0))

    a = advance(start, dir_start, stub)
    b = advance(end, dir_end, stub)
    pts = [start, a]
    if hs and he:
        mx = (a[0] + b[0]) / 2.0
        pts += [(mx, a[1]), (mx, b[1])]
    elif not hs and not he:
        my = (a[1] + b[1]) / 2.0
        pts += [(a[0], my), (b[0], my)]
    elif hs:
        pts += [(b[0], a[1])]
    else:
        pts += [(a[0], b[1])]
    pts += [b, end]
    pts = _dedupe(pts)
    # A stub that doubles back over the previous segment reads as a mistake;
    # drop it and join the corner straight to the end.
    if len(pts) >= 3:
        v1 = (pts[-2][0] - pts[-3][0], pts[-2][1] - pts[-3][1])
        v2 = (pts[-1][0] - pts[-2][0], pts[-1][1] - pts[-2][1])
        if v1[0] * v2[0] + v1[1] * v2[1] < 0:
            pts = _dedupe(pts[:-2] + [end])
    return pts


def polyline_lisp(pts, layer):
    body = "".join(" (cons 10 " + P2(x, y) + ")" for x, y in pts)
    return ("(entmake (list '(0 . \"LWPOLYLINE\") '(100 . \"AcDbEntity\") "
            "'(100 . \"AcDbPolyline\") (cons 8 " + q(layer) + ") (cons 90 " +
            str(len(pts)) + ") '(70 . 0)" + body + "))")


def connect_lisp(runs):
    """runs: [{'pts': [[x,y],...], 'layer': '管道', 'junction': bool}]"""
    parts = ["(progn"]
    for run in runs:
        pts = run["pts"]
        if len(pts) < 2:
            continue
        parts.append(polyline_lisp(pts, run.get("layer") or "管道"))
        if run.get("junction"):
            x, y = pts[0]
            parts.append("(entmake (list '(0 . \"SOLID\") (cons 8 " + q(run.get("layer") or "管道") +
                         ") (cons 10 " + P3(x - 0.8, y - 0.8) + ") (cons 11 " +
                         P3(x + 0.8, y - 0.8) + ") (cons 12 " + P3(x - 0.8, y + 0.8) +
                         ") (cons 13 " + P3(x + 0.8, y + 0.8) + ")))")
    parts.append("(princ))")
    return "\n".join(parts)


def q(s):
    """Quote a Python string as an AutoLISP string literal."""
    body = (str(s).replace("\\", "\\\\")
                 .replace('"', '\\"')
                 .replace("\r\n", "\n").replace("\r", "\n")
                 .replace("\n", "\\n"))
    return '"' + body + '"'


def f(v):
    """Format a number so LISP always sees a real, not an int."""
    return repr(float(v))


def rad(deg):
    """Degrees -> radians.

    entmake's angle groups (ARC 50/51, INSERT/TEXT 50) are in radians, not the
    degrees that the DXF *file* format uses. Passing degrees rotates a symbol by
    tens of degrees: 90 goes in as 90 rad and comes back as 116.6.
    """
    return math.radians(float(deg))


# part of the block-name hash: bump it when the way prims are *interpreted*
# changes, so drawings pick up new block definitions instead of the stale ones.
GEOMETRY_VERSION = "v2"


def P2(x, y):
    return "(list " + f(x) + " " + f(y) + ")"


def P3(x, y):
    return "(list " + f(x) + " " + f(y) + " 0.0)"


# --------------------------------------------------------------- primitives

def prim_lisp(p):
    kind = p[0]
    if kind == "L":
        (x1, y1), (x2, y2) = p[1], p[2]
        return ("(entmake (list '(0 . \"LINE\") '(8 . \"0\") (cons 10 " + P3(x1, y1) +
                ") (cons 11 " + P3(x2, y2) + ")))")
    if kind == "C":
        (cx, cy), r = p[1], p[2]
        return ("(entmake (list '(0 . \"CIRCLE\") '(8 . \"0\") (cons 10 " + P3(cx, cy) +
                ") (cons 40 " + f(r) + ")))")
    if kind == "A":
        (cx, cy), r, a1, a2 = p[1], p[2], p[3], p[4]
        return ("(entmake (list '(0 . \"ARC\") '(8 . \"0\") (cons 10 " + P3(cx, cy) +
                ") (cons 40 " + f(r) + ") (cons 50 " + f(rad(a1)) + ") (cons 51 " +
                f(rad(a2)) + ")))")
    if kind == "P":
        pts, closed = p[1], p[2]
        head = ("(entmake (list '(0 . \"LWPOLYLINE\") '(100 . \"AcDbEntity\") "
                "'(100 . \"AcDbPolyline\") '(8 . \"0\") (cons 90 " + str(len(pts)) +
                ") (cons 70 " + ("1" if closed else "0") + ")")
        body = "".join(" (cons 10 " + P2(x, y) + ")" for (x, y) in pts)
        return head + body + "))"
    if kind == "D":
        (cx, cy), r = p[1], p[2]
        # SOLID vertices run 1,2,4,3 - so 10=BL 11=BR 12=TL 13=TR gives a square
        return ("(entmake (list '(0 . \"SOLID\") '(8 . \"0\") (cons 10 " +
                P3(cx - r, cy - r) + ") (cons 11 " + P3(cx + r, cy - r) +
                ") (cons 12 " + P3(cx - r, cy + r) + ") (cons 13 " +
                P3(cx + r, cy + r) + ")))")
    if kind == "TX":
        s, (x, y), h = p[1], p[2], p[3]
        return ("(entmake (list '(0 . \"TEXT\") '(8 . \"0\") (cons 1 " + q(s) +
                ") (cons 10 " + P3(x, y) + ") (cons 40 " + f(h) + ")))")
    raise ValueError("unknown primitive " + repr(kind))


ATTR_HEIGHT = 3.0
ATTR_STEP = 4.2


def attr_offset(i, size):
    """Block-space position of the i-th attribute: stacked clear of the symbol."""
    return (0.0, -(size * 0.75 + 3.0) - i * ATTR_STEP)


def block_id(base, attrs=()):
    """Stable block name that changes when the geometry or the attribute set does.

    Redefining a block in a drawing that already references it is messy, so the
    content hash is part of the name: a library edit produces a new block and old
    references stay intact.
    """
    spec = SYMBOLS[base]
    key = GEOMETRY_VERSION + repr(spec["prims"]) + "|" + ",".join(attrs or ())
    digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:8]
    return "DSH_" + base.upper() + "_" + digest


def attdef_lisp(tag, y, height=ATTR_HEIGHT):
    """Attribute definition inside a block. Like TEXT it takes no subclass markers.

    The text style must be named explicitly: ATTDEF/ATTRIB default to "Standard",
    which has no CJK glyphs, so a Chinese tag renders as ??? .
    """
    st = '(if (tblsearch "STYLE" "DSH_GB") "DSH_GB" "Standard")'
    return ("(entmake (list '(0 . \"ATTDEF\") '(8 . \"0\") (cons 7 " + st +
            ") (cons 10 " + P3(0.0, y) +
            ") (cons 40 " + f(height) + ") (cons 1 " + q(tag) + ") (cons 2 " + q(tag) +
            ") (cons 3 " + q(tag) + ") '(70 . 0)))")


def block_lisp(base, attrs=()):
    name = block_id(base, attrs)
    spec = SYMBOLS[base]
    prims = spec["prims"]
    parts = [
        "(progn",
        " (if (not (tblsearch \"BLOCK\" " + q(name) + "))",
        "  (progn",
        "   (entmake (list '(0 . \"BLOCK\") '(100 . \"AcDbEntity\") "
        "'(100 . \"AcDbBlockBegin\") (cons 2 " + q(name) + ") (cons 70 " +
        ("2" if attrs else "0") + ") (cons 10 (list 0.0 0.0 0.0)) (cons 3 " +
        q(name) + ")))",
    ]
    for p in prims:
        parts.append("   " + prim_lisp(p))
    for i, tag in enumerate(attrs or ()):
        parts.append("   " + attdef_lisp(tag, attr_offset(i, spec.get("size", 10))[1]))
    parts.append("   (entmake (list '(0 . \"ENDBLK\") '(100 . \"AcDbEntity\") "
                 "'(100 . \"AcDbBlockEnd\")))))")
    parts.append(" " + q(name) + ")")
    return "\n".join(parts)


# ------------------------------------------------------------------- setup

def num(v):
    """Format a number as an int when integral - setvar rejects 8.0 for DIMZIN."""
    fv = float(v)
    if fv == int(fv):
        return str(int(fv))
    return repr(fv)


def setup_lisp(discipline="mech", scale=1.0, sheet=None, with_title=True):
    """Drawing standards for one discipline.

    Everything here is non-interactive: linetype loading and dimension-style
    creation go through ActiveX (vla-load / vla-add) rather than the -LINETYPE
    and -DIMSTYLE commands, because those two stop and prompt when the item
    already exists - which hangs the bridge and poisons every later call. Every
    setvar is wrapped in vl-catch-all for the same reason: one rejected value
    must not abort the rest.
    """
    disc = discipline if discipline in LAYERS else "mech"
    layer_sets = LAYERS["common"] + LAYERS.get(disc, [])
    parts = ["(progn",
             " (vl-load-com)",
             " (setq dsh:doc (vla-get-activedocument (vlax-get-acad-object)))",
             " (setvar \"FILEDIA\" 0)",
             " (setvar \"MEASUREMENT\" 1)",
             " (setvar \"LUNITS\" 2) (setvar \"LUPREC\" 1)",
             " (setvar \"INSUNITS\" 4) (setvar \"AUNITS\" 0) (setvar \"AUPREC\" 1)",
             " (setvar \"OSMODE\" 0)",
             " (setvar \"MIRRTEXT\" 0) (setvar \"TEXTFILL\" 1)"]

    # linetypes first: the layers below reference them
    for lt in ("CENTER", "HIDDEN", "DASHED", "PHANTOM"):
        parts.append(" (if (not (tblsearch \"LTYPE\" " + q(lt) + "))"
                     " (vl-catch-all-apply 'vla-load (list (vla-get-linetypes dsh:doc) "
                     + q(lt) + " \"acadiso.lin\")))")

    for name, colour, ltype, lw in layer_sets:
        parts.append(
            " (if (not (tblsearch \"LAYER\" " + q(name) + "))"
            " (entmake (list '(0 . \"LAYER\") '(100 . \"AcDbSymbolTableRecord\")"
            " '(100 . \"AcDbLayerTableRecord\") (cons 2 " + q(name) + ")"
            " '(70 . 0) (cons 62 " + str(colour) + ") (cons 6 " + q(ltype) + ")"
            " (cons 370 " + str(lw) + "))))")

    for name, font, big, width in TEXT_STYLES:
        parts.append(
            " (if (not (tblsearch \"STYLE\" " + q(name) + "))"
            " (entmake (list '(0 . \"STYLE\") '(100 . \"AcDbSymbolTableRecord\")"
            " '(100 . \"AcDbTextStyleTableRecord\") (cons 2 " + q(name) + ")"
            " '(70 . 0) '(40 . 0.0) (cons 41 " + f(width) + ") '(50 . 0.0)"
            " '(71 . 0) '(42 . 2.5) (cons 3 " + q(font) + ") (cons 4 " + q(big) + "))))")

    parts.append(" (setvar \"LTSCALE\" " + f(scale) + ")")
    parts.append(" (setvar \"CELTSCALE\" 1.0)")

    parts.append(" (if (not (tblsearch \"DIMSTYLE\" \"DSH_DIM\"))"
                 " (vl-catch-all-apply 'vla-add (list (vla-get-dimstyles dsh:doc) \"DSH_DIM\")))")
    parts.append(" (vl-catch-all-apply 'setvar (list \"DIMSTYLE\" \"DSH_DIM\"))")
    parts.append(" (vl-catch-all-apply 'setvar (list \"DIMSCALE\" " + f(scale) + "))")
    for k, v in DIM_VARS.items():
        val = q(v) if isinstance(v, str) else num(v)
        parts.append(" (vl-catch-all-apply 'setvar (list " + q(k) + " " + val + "))")

    parts.append(" (vl-catch-all-apply 'setvar (list \"TEXTSTYLE\" \"DSH_GB\"))")
    parts.append(" (vl-catch-all-apply 'setvar (list \"CLAYER\" " +
                 q(DEFAULT_LAYERS.get(disc, "细实线")) + "))")
    parts.append(" (princ))")
    expr = "\n".join(parts)

    if sheet:
        # sheet_lisp draws the frame at 1:1 mm; the drawing scale already went
        # into DIMSCALE/text size above, so it must not be passed here (it is
        # not a parameter - doing so raised TypeError for every setup call).
        expr = ("(progn " + expr + " " +
                sheet_lisp(sheet, with_title=with_title) + ")")
    return expr


# ------------------------------------------------------------------- sheet

def sheet_lisp(size="A3", with_title=True, fields=None, landscape=True):
    size = size.upper()
    if size not in SHEETS:
        raise ValueError("sheet size must be one of " + ", ".join(sorted(SHEETS)))
    w, h = SHEETS[size]
    if not landscape:
        w, h = h, w
    left_margin = 25.0
    x0, y0 = left_margin, 5.0
    x1, y1 = w - 5.0, h - 5.0
    parts = ["(progn"]

    # outer trim line + inner frame
    parts.append(" (entmake (list '(0 . \"LWPOLYLINE\") '(100 . \"AcDbEntity\") "
                 "'(100 . \"AcDbPolyline\") '(8 . \"图框\") (cons 90 4) (cons 70 1)"
                 " (cons 10 " + P2(0, 0) + ") (cons 10 " + P2(w, 0) + ")"
                 " (cons 10 " + P2(w, h) + ") (cons 10 " + P2(0, h) + ")))")
    parts.append(" (entmake (list '(0 . \"LWPOLYLINE\") '(100 . \"AcDbEntity\") "
                 "'(100 . \"AcDbPolyline\") '(8 . \"图框\") (cons 90 4) (cons 70 1)"
                 " (cons 10 " + P2(x0, y0) + ") (cons 10 " + P2(x1, y0) + ")"
                 " (cons 10 " + P2(x1, y1) + ") (cons 10 " + P2(x0, y1) + ")))")

    if with_title:
        tx = x1 - TITLE_W
        ty = y0
        for (ax, ay), (bx, by) in TITLE_LINES:
            parts.append(" (entmake (list '(0 . \"LINE\") '(8 . \"标题栏\") (cons 10 " +
                         P3(tx + ax, ty + ay) + ") (cons 11 " + P3(tx + bx, ty + by) + ")))")
        vals = fields or {}
        for key, label, cx, cy, cw, ch, vh in TITLE_CELLS:
            if label:
                parts.append(" (entmake (list '(0 . \"TEXT\") '(8 . \"标题栏\") "
                             "(cons 7 (if (tblsearch \"STYLE\" \"DSH_GB\") \"DSH_GB\" \"Standard\"))"
                             " (cons 1 " + q(label) + ") (cons 10 " +
                             P3(tx + cx + 1.2, ty + cy + ((ch - 5.6) if str(vals.get(key, "") or "") else ((ch - 5.0) / 2.0))) +
                             ") (cons 40 5.0)))")
            val = str(vals.get(key, "") or "")
            if val:
                parts.append(" (entmake (list '(0 . \"TEXT\") '(8 . \"标题栏\") "
                             "(cons 7 (if (tblsearch \"STYLE\" \"DSH_GB\") \"DSH_GB\" \"Standard\"))"
                             " (cons 1 " + q(val) + ") (cons 10 " +
                             P3(tx + cx + 1.5, ty + cy + ((ch - 5.0 - vh) / 2.0 if label else (ch - vh) / 2.0)) +
                             ") (cons 40 " + f(vh) + ")))")
        # 第一角投影法识别符号（GB/T 14692）：圆台侧视（梯形）+ 两个同心圆。
        # 第一角的判据是“梯形窄端背向同心圆”，所以圆在右、窄端朝左。
        mx, my = tx + 6.0, ty + TITLE_H + 8.0
        parts.append(" (entmake (list '(0 . \"LWPOLYLINE\") '(100 . \"AcDbEntity\") "
                     "'(100 . \"AcDbPolyline\") '(8 . \"图框\") (cons 90 4) (cons 70 1)"
                     " (cons 10 " + P2(mx, my + 3.0) + ") (cons 10 " + P2(mx, my + 5.0) + ")"
                     " (cons 10 " + P2(mx + 9.0, my + 8.0) + ") (cons 10 " + P2(mx + 9.0, my) + ")))")
        parts.append(" (entmake (list '(0 . \"CIRCLE\") '(8 . \"图框\") (cons 10 " +
                     P3(mx + 16.0, my + 4.0) + ") (cons 40 4.4)))")
        parts.append(" (entmake (list '(0 . \"CIRCLE\") '(8 . \"图框\") (cons 10 " +
                     P3(mx + 16.0, my + 4.0) + ") (cons 40 2.2)))")
    parts.append(" (princ))")
    return "\n".join(parts)


# ------------------------------------------------------------ symbol insert

CAT_LAYER = {"mech": "标准件", "elec": "电气符号", "process": "设备"}


def _text_ent(layer, txt, x, y, h, centre=False):
    st = '(if (tblsearch "STYLE" "DSH_GB") "DSH_GB" "Standard")'
    if centre:
        return ("(entmake (list '(0 . \"TEXT\") (cons 8 " + q(layer) + ") (cons 7 " + st +
                ") (cons 1 " + q(txt) + ") (cons 10 " + P3(x, y) + ") (cons 11 " +
                P3(x, y) + ") '(72 . 1) '(73 . 2) (cons 40 " + f(h) + ")))")
    return ("(entmake (list '(0 . \"TEXT\") (cons 8 " + q(layer) + ") (cons 7 " + st +
            ") (cons 1 " + q(txt) + ") (cons 10 " + P3(x, y) + ") (cons 40 " + f(h) + ")))")


# ------------------------------------------------------------------ metadata
# XDATA is the only place a drawing can carry semantics that survives save, copy
# and reopening: which library symbol this is, its tag, its label. Without it,
# recognition has to guess by proximity, and a valve 27 mm from a vessel quietly
# steals the vessel's tag.

META_APP = "DSH_META"


def xdata_attach(var, pairs):
    """LISP that writes key=value pairs as XDATA on the entity in variable `var`.

    One 1000-group per pair. Strings are capped at 255 characters by the format,
    so long values are truncated rather than making entmod fail silently.
    """
    items = []
    for key, value in pairs:
        text = str(key) + "=" + str(value)
        if len(text) > 250:
            text = text[:250]
        items.append("(cons 1000 " + q(text) + ")")
    if not items:
        return ""
    return ("(if (not (tblsearch \"APPID\" " + q(META_APP) + "))"
            " (regapp " + q(META_APP) + "))"
            " (if (and " + var + " (not (vl-catch-all-error-p (vl-catch-all-apply "
            "'entmod (list (append (entget " + var + ") (list (list -3 (list " +
            q(META_APP) + " " + " ".join(items) + "))))))))) (princ))")


def symbol_insert_lisp(name, x, y, rot=0.0, scale=1.0, layer=None, label="",
                       label_h=5.0, label_dy=None, attrs=(), values=None,
                       meta_tag=None):
    if name not in SYMBOLS:
        raise ValueError("unknown symbol '" + str(name) + "'")
    spec = SYMBOLS[name]
    lay = layer or CAT_LAYER.get(spec["cat"], "细实线")
    attrs = tuple(str(a).strip() for a in (attrs or ()) if str(a).strip())
    bid = block_id(name, attrs)
    parts = [block_lisp(name, attrs)]

    # 66=1 tells AutoCAD that ATTRIB entities follow the INSERT; without it the
    # attributes are orphan entities that ATTEDIT will not see.
    flag = " (cons 66 1)" if attrs else ""
    parts.append("(entmake (list '(0 . \"INSERT\") (cons 8 " + q(lay) + ") (cons 2 " +
                 q(bid) + ") (cons 10 " + P3(x, y) + ") (cons 41 " + f(scale) +
                 ") (cons 42 " + f(scale) + ") (cons 43 " + f(scale) +
                 ") (cons 50 " + f(rad(rot)) + ")" + flag + "))")
    # Capture the INSERT before the ATTRIBs exist - entlast would be SEQEND later.
    parts.append("(setq dsh:ins (entlast))")
    parts.append(xdata_attach("dsh:ins", [
        ("kind", name),
        ("lib", spec.get("cat", "")),
        ("tag", meta_tag or ""),
        ("label", label or ""),
    ]))

    vals = values or {}
    if attrs:
        a = math.radians(rot)
        ca, sa = math.cos(a), math.sin(a)
        st = '(if (tblsearch "STYLE" "DSH_GB") "DSH_GB" "Standard")'
        for i, tag in enumerate(attrs):
            ax, ay = attr_offset(i, spec.get("size", 10))
            wx = x + (ax * ca - ay * sa) * scale
            wy = y + (ax * sa + ay * ca) * scale
            parts.append("(entmake (list '(0 . \"ATTRIB\") (cons 8 " + q(lay) +
                         ") (cons 7 " + st + ") (cons 10 " + P3(wx, wy) +
                         ") (cons 40 " + f(ATTR_HEIGHT * scale) + ") (cons 1 " +
                         q(str(vals.get(tag, tag))) + ") (cons 2 " + q(tag) +
                         ") '(70 . 0)))")
        parts.append("(entmake (list '(0 . \"SEQEND\") (cons 8 " + q(lay) + ")))")

    if label:
        dy = label_dy if label_dy is not None else -(spec.get("size", 10) * 0.55 + 2.0)
        parts.append(_text_ent(lay, label, x, y + dy, label_h, centre=True))
    return "(progn " + " ".join(parts) + " (princ))"


def symbol_sheet_lisp(cats=None, cols=8, dx=34.0, dy=30.0, cap_h=2.8):
    """Lay every symbol out in a captioned grid - the visual check of the library."""
    want = [n for n, s in sorted(SYMBOLS.items())
            if cats is None or s["cat"] in cats]
    parts = ["(progn"]
    for i, name in enumerate(want):
        spec = SYMBOLS[name]
        col = i % cols
        row = i // cols
        x = col * dx
        y = -row * dy
        lay = CAT_LAYER.get(spec["cat"], "细实线")
        parts.append(block_lisp(name))
        parts.append("(entmake (list '(0 . \"INSERT\") (cons 8 " + q(lay) + ") (cons 2 " +
                     q(block_id(name)) + ") (cons 10 " + P3(x, y) +
                     ") (cons 41 1.0) (cons 42 1.0) (cons 43 1.0) (cons 50 0.0)))")
        parts.append(_text_ent(lay, name, x, y - 12.0, cap_h, centre=True))
    parts.append("(princ))")
    return "\n".join(parts)


# ----------------------------------------------------------------- annotate

def annotate_lisp(items):
    """Turn a list of annotation dicts into one AutoLISP batch.

    linear/aligned go through the DIM commands: they take their three points in
    one shot and never re-prompt. Radial, diametric and angular dimensions are
    built through ActiveX instead - the DIMRADIUS/DIMDIAMETER/DIMANGULAR commands
    re-prompt for a *selection* when the entity is not what they expected, and a
    re-prompt hangs the bridge until the timeout.
    """
    parts = ["(progn",
             " (vl-load-com)",
             " (setq dsh:doc (vla-get-activedocument (vlax-get-acad-object)))",
             " (setq dsh:ms (vla-get-modelspace dsh:doc))",
             " (setq dsh:oldcl (getvar \"CLAYER\"))"]
    for it in items:
        kind = it.get("kind")
        layer = it.get("layer") or "尺寸"
        if kind in ("linear", "aligned", "radius", "diameter", "angular"):
            parts.append(" (setvar \"CLAYER\" " + q(layer) + ")")
        if kind == "linear":
            parts.append(" (command \"_.DIMLINEAR\" " + P2(*it["p1"]) + " " +
                         P2(*it["p2"]) + " " + P2(*it["pos"]) + ")")
        elif kind == "aligned":
            parts.append(" (command \"_.DIMALIGNED\" " + P2(*it["p1"]) + " " +
                         P2(*it["p2"]) + " " + P2(*it["pos"]) + ")")
        elif kind == "radius":
            cx, cy = it["center"]
            r = float(it["r"])
            parts.append(" (vla-adddimradial dsh:ms (vlax-3d-point " + P2(cx, cy) +
                         ") (vlax-3d-point " + P2(cx + r, cy) + ") 0.0)")
        elif kind == "diameter":
            cx, cy = it["center"]
            r = float(it["r"])
            parts.append(" (vla-adddimdiametric dsh:ms (vlax-3d-point " +
                         P2(cx + r, cy) + ") (vlax-3d-point " + P2(cx - r, cy) +
                         ") 0.0)")
        elif kind == "angular":
            vx, vy = it["vertex"]
            parts.append(" (vla-adddimangular dsh:ms (vlax-3d-point " + P2(vx, vy) +
                         ") (vlax-3d-point " + P2(*it["p1"]) + ") (vlax-3d-point " +
                         P2(*it["p2"]) + "))")
        elif kind == "leader":
            pts = it["pts"]
            tx = it.get("text", "")
            th = it.get("h", 6.0)
            parts.append("(entmake (list '(0 . \"LWPOLYLINE\") '(100 . \"AcDbEntity\") "
                         "'(100 . \"AcDbPolyline\") (cons 8 " + q(layer) + ") (cons 90 " +
                         str(len(pts)) + ") '(70 . 0)" +
                         "".join(" (cons 10 " + P2(*p) + ")" for p in pts) + "))")
            end = pts[-1]
            parts.append(_text_ent(layer, tx, end[0] + 1.5, end[1] + 0.8, th))
        elif kind == "balloon":
            x, y = it["at"]
            r = it.get("r", 5.0)
            parts.append("(entmake (list '(0 . \"CIRCLE\") (cons 8 " + q(layer) +
                         ") (cons 10 " + P3(x, y) + ") (cons 40 " + f(r) + ")))")
            parts.append(_text_ent(layer, str(it.get("number", "1")), x, y, r * 0.9,
                                   centre=True))
            if it.get("to"):
                parts.append("(entmake (list '(0 . \"LINE\") (cons 8 " + q(layer) +
                             ") (cons 10 " + P3(x - r, y) + ") (cons 11 " +
                             P3(it["to"][0], it["to"][1]) + ")))")
        elif kind == "centerline":
            cx, cy = it["at"]
            dx = it.get("dx", 10.0)
            dy = it.get("dy", 10.0)
            parts.append("(entmake (list '(0 . \"LINE\") (cons 8 " + q(layer) +
                         ") (cons 10 " + P3(cx - dx, cy) + ") (cons 11 " +
                         P3(cx + dx, cy) + ")))")
            parts.append("(entmake (list '(0 . \"LINE\") (cons 8 " + q(layer) +
                         ") (cons 10 " + P3(cx, cy - dy) + ") (cons 11 " +
                         P3(cx, cy + dy) + ")))")
        elif kind == "text":
            parts.append(_text_ent(it.get("layer") or "文字", it.get("text", ""),
                                   it["at"][0], it["at"][1], it.get("h", 3.5),
                                   centre=bool(it.get("centre"))))
        else:
            raise ValueError("unknown annotation kind " + repr(kind))
    parts.append(" (setvar \"CLAYER\" dsh:oldcl)")
    parts.append("(princ))")
    return "\n".join(parts)


# -------------------------------------------------------------------- table

def native_table_lisp(x, y, headers, rows, col_w=None, row_h=7.0, layer="文字",
                      title=None, text_h=4.0):
    """A real ACAD_TABLE, not ruled lines.

    A native table is a single object: double-click editing, a table style, and
    AutoCAD's data extraction all see it. Rows are counted from the insertion
    point downward, so the caller's (x, y) - which the drawn table treats as its
    bottom-left - is converted to a top-left insertion point here.
    """
    ncol = len(headers)
    if col_w is None:
        col_w = [180.0 / ncol] * ncol
    if len(col_w) != ncol:
        raise ValueError("col_w needs one width per column")
    nrow = len(rows) + 1 + (1 if title else 0)
    total_h = nrow * row_h
    top = y + total_h

    parts = ["(progn (vl-load-com)",
             " (setq doc (vla-get-activedocument (vlax-get-acad-object)))",
             " (setq ms (vla-get-modelspace doc))",
             " (setq t (vla-addtable ms (vlax-3d-point " + f(x) + " " + f(top) +
             ") " + str(nrow) + " " + str(ncol) + " " + f(row_h) + " " +
             f(col_w[0]) + "))",
             " (vla-put-regeneratetableSuppressed t :vlax-true)",
             " (vl-catch-all-apply 'vla-put-layer (list t " + q(layer) + "))"]
    for i, w in enumerate(col_w):
        parts.append(" (vla-setcolumnwidth t " + str(i) + " " + f(w) + ")")

    r0 = 0
    if title:
        parts.append(" (vla-settext t 0 0 " + q(str(title)) + ")")
        parts.append(" (vl-catch-all-apply 'vla-settextheight (list t 0 0 " + f(text_h) + "))")
        parts.append(" (vl-catch-all-apply 'vla-mergecells (list t 0 0 0 " +
                     str(ncol - 1) + "))")
        r0 = 1
    for c, h in enumerate(headers):
        parts.append(" (vla-settext t " + str(r0) + " " + str(c) + " " +
                     q(str(h)) + ")")
        parts.append(" (vl-catch-all-apply 'vla-settextheight (list t " + str(r0) + " " +
                     str(c) + " " + f(text_h) + "))")
    for ri, row in enumerate(rows, start=r0 + 1):
        for ci, cell in enumerate(row[:ncol]):
            parts.append(" (vla-settext t " + str(ri) + " " + str(ci) + " " +
                         q(str(cell)) + ")")
            parts.append(" (vl-catch-all-apply 'vla-settextheight (list t " + str(ri) + " " +
                         str(ci) + " " + f(text_h) + "))")
    parts.append(" (vla-put-regeneratetableSuppressed t :vlax-false)")
    parts.append(" (princ))")
    return "\n".join(parts)


def table_lisp(x, y, headers, rows, col_w=None, row_h=7.0, layer="文字",
               text_h=6.0, title=None):
    """A ruled table growing upward from (x, y) - BOM / 设备表 / 材料表."""
    ncol = len(headers)
    if col_w is None:
        col_w = [180.0 / ncol] * ncol
    if len(col_w) != ncol:
        raise ValueError("col_w needs one width per column")
    total_w = sum(col_w)
    nrow = len(rows) + 1 + (1 if title else 0)
    total_h = row_h * nrow
    parts = ["(progn"]

    def hline(yy):
        parts.append("(entmake (list '(0 . \"LINE\") (cons 8 " + q(layer) +
                     ") (cons 10 " + P3(x, yy) + ") (cons 11 " + P3(x + total_w, yy) + ")))")

    def vline(xx, y1, y2):
        parts.append("(entmake (list '(0 . \"LINE\") (cons 8 " + q(layer) +
                     ") (cons 10 " + P3(xx, y1) + ") (cons 11 " + P3(xx, y2) + ")))")

    for i in range(nrow + 1):
        hline(y + i * row_h)
    cx = x
    for w in col_w[:-1]:
        cx += w
        vline(cx, y, y + total_h)
    vline(x, y, y + total_h)
    vline(x + total_w, y, y + total_h)

    top = y + nrow * row_h
    if title:
        parts.append(_text_ent(layer, title, x + total_w / 2.0, top - row_h + 2.3,
                               text_h + 0.9, centre=True))
        top -= row_h
    hy = top - row_h
    cx = x
    for i, h in enumerate(headers):
        parts.append(_text_ent(layer, str(h), cx + col_w[i] / 2.0, hy + row_h / 2.0 - 1.0,
                               text_h, centre=True))
        cx += col_w[i]
    for r, row in enumerate(rows):
        ry = hy - (r + 1) * row_h
        cx = x
        for i, cell in enumerate(row):
            parts.append(_text_ent(layer, str(cell), cx + col_w[i] / 2.0,
                                   ry + row_h / 2.0 - 1.0, text_h, centre=True))
            cx += col_w[i]
    parts.append("(princ))")
    return "\n".join(parts)


# ------------------------------------------------------------------ extract

EXTRACT_LISP = (
    '(progn'
    ' (setq ss (ssget "_X" (list (cons 410 "Model"))) out "")'
    ' (if ss'
    '  (progn'
    '   (setq i 0 n (sslength ss))'
    '   (repeat n'
    '    (setq d (entget (ssname ss i)))'
    '    (setq ty (cdr (assoc 0 d)))'
    '    (setq out (strcat out (cdr (assoc 5 d)) "|" ty "|" (cdr (assoc 8 d))))'
    '    (if (member ty (list "TEXT" "MTEXT"))'
    '      (setq out (strcat out "|" (cdr (assoc 1 d)))))'
    '    (if (= ty "INSERT")'
    '      (setq out (strcat out "|" (cdr (assoc 2 d)))))'
    '    (setq out (strcat out "\\n"))'
    '    (setq i (1+ i)))))'
    ' out)')


# Geometry dump for the connectivity check: block transform for INSERTs, all
# vertices for LWPOLYLINE, both ends for LINE. Pipe-separated, one per line.
GEOMETRY_LISP = r'''(progn
 (setq ss (ssget "_X" (list (cons 410 "Model"))) out "")
 (if ss
  (progn
   (setq i 0 n (sslength ss))
   (repeat n
    (setq d (entget (ssname ss i)) ty (cdr (assoc 0 d)) h (cdr (assoc 5 d)))
    (cond
     ((= ty "INSERT")
      (setq p (cdr (assoc 10 d)))
      (setq rot (if (assoc 50 d) (* 180.0 (/ (cdr (assoc 50 d)) pi)) 0.0))
      (setq sx (if (assoc 41 d) (cdr (assoc 41 d)) 1.0))
      (setq out (strcat out h "|INSERT|" (cdr (assoc 2 d)) "|"
        (rtos (car p) 2 4) "," (rtos (cadr p) 2 4) "|"
        (rtos rot 2 4) "|" (rtos sx 2 4) "\n")))
     ((= ty "LWPOLYLINE")
      (setq pts (mapcar 'cdr (vl-remove-if-not '(lambda (q) (= (car q) 10)) d)))
      (setq s2 "")
      (foreach q pts
        (setq s2 (strcat s2 (rtos (car q) 2 4) "," (rtos (cadr q) 2 4) ";")))
      (setq out (strcat out h "|LWPOLYLINE|" (cdr (assoc 8 d)) "|" s2 "\n")))
     ((= ty "LINE")
      (setq p1 (cdr (assoc 10 d)) p2 (cdr (assoc 11 d)))
      (setq out (strcat out h "|LINE|" (cdr (assoc 8 d)) "|"
        (rtos (car p1) 2 4) "," (rtos (cadr p1) 2 4) ";"
        (rtos (car p2) 2 4) "," (rtos (cadr p2) 2 4) "\n"))))
    (setq i (1+ i)))))
 out)'''


# One row per model-space entity: handle|type|layer|x,y|text|block. Positions are
# what turn a census into recognition - a symbol can be paired with the label next
# to it, and an entity can be tested against the sheet frame.
RECOGNIZE_LISP = (
    '(progn'
    ' (setq ss (ssget "_X" (list (cons 410 "Model"))) out "")'
    ' (if ss'
    '  (progn'
    '   (setq i 0 n (sslength ss))'
    '   (repeat n'
    '    (setq d (entget (ssname ss i)))'
    '    (setq ty (cdr (assoc 0 d)) ly (cdr (assoc 8 d)) h (cdr (assoc 5 d)))'
    '    (setq p (cdr (assoc 10 d)) tx "" bn "")'
    '    (if (member ty (list "TEXT" "MTEXT")) (setq tx (cdr (assoc 1 d))))'
    '    (if (= ty "INSERT") (setq bn (cdr (assoc 2 d))))'
    '    (setq tx (vl-string-translate (strcat (chr 13) (chr 10) "|") "   " tx))'
    '    (setq xl (assoc -3 (entget (ssname ss i) (list "DSH_META"))) mx "")'
    '    (if xl'
    '      (foreach p (cdr (car (cdr xl)))'
    '        (if (= (car p) 1000) (setq mx (strcat mx (cdr p) ";")))))'
    '    (setq out (strcat out h "|" ty "|" ly "|"'
    '      (if p (strcat (rtos (car p) 2 2) "," (rtos (cadr p) 2 2)) "") "|"'
    '      tx "|" bn "|" mx "\\n"))'
    '    (setq i (1+ i)))))'
    ' out)')

# Bounding box of everything on one layer, as minx,miny,maxx,maxy. Used to find
# the sheet frame and then ask what was drawn outside it.
SHEET_BBOX_LISP = r'''(progn
 (vl-load-com)
 (setq s (ssget "_X" (list (cons 8 LAYERNAME))))
 (if (null s) ""
  (progn
   (setq i 0 mnx nil mny nil mxx nil mxy nil)
   (repeat (sslength s)
    (setq o (vlax-ename->vla-object (ssname s i)))
    (if (not (vl-catch-all-error-p (vl-catch-all-apply 'vla-getboundingbox (list o 'mn 'mx))))
     (progn
      (setq m1 (vlax-safearray->list mn) m2 (vlax-safearray->list mx))
      (setq mnx (if mnx (min mnx (car m1)) (car m1)))
      (setq mny (if mny (min mny (cadr m1)) (cadr m1)))
      (setq mxx (if mxx (max mxx (car m2)) (car m2)))
      (setq mxy (if mxy (max mxy (cadr m2)) (cadr m2)))))
    (setq i (1+ i)))
   (if mnx (strcat (rtos mnx 2 2) "," (rtos mny 2 2) "," (rtos mxx 2 2) "," (rtos mxy 2 2)) "")))'''


def sheet_bbox_lisp(layer):
    return SHEET_BBOX_LISP.replace("LAYERNAME", q(layer))


def symbol_from_block(blockname):
    """Recover the library symbol name from a hashed block name."""
    b = str(blockname)
    if not b.startswith("DSH_"):
        return None
    b = b[4:]
    if "_" in b:
        head, _, tail = b.rpartition("_")
        if len(tail) == 8 and all(c in "0123456789abcdef" for c in tail.lower()):
            b = head
    return b.lower()

