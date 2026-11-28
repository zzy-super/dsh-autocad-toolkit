"""acad_ops.py - read, edit and frame what is already in the drawing.

Three capabilities the drawing tools do not give an agent:

  describe  what is there, with real geometry (not just handle/type/layer)
  edit      move/copy/rotate/mirror/scale/erase/offset/properties on handles
  view      deterministic framing, so a capture shows something legible

Everything that changes an object goes through ActiveX (vla-*) rather than the
interactive commands: EDIT/MOVE/ROTATE stop and re-prompt when a selection does
not match, and a re-prompt hangs the bridge. vla-rotate takes radians.
"""

import math

from acad_domain import P2, P3, f, q, rad

# ---------------------------------------------------------------- describe
# One entity per line, tab separated, first three fields always
# handle, type, layer. The rest depends on the type. Angles are reported in
# degrees even though the DXF holds radians.
_BODY = r'''
(setq d (entget (ssname ss i)))
(setq h (cdr (assoc 5 d)) ty (cdr (assoc 0 d)) lay (cdr (assoc 8 d)))
(setq s (strcat h "|" ty "|" lay))
(cond
 ((= ty "LINE")
  (setq p (cdr (assoc 10 d)) r (cdr (assoc 11 d)))
  (setq s (strcat s "|" (rtos (car p) 2 3) "," (rtos (cadr p) 2 3)
                    "|" (rtos (car r) 2 3) "," (rtos (cadr r) 2 3))))
 ((= ty "CIRCLE")
  (setq p (cdr (assoc 10 d)))
  (setq s (strcat s "|c=" (rtos (car p) 2 3) "," (rtos (cadr p) 2 3)
                    "|r=" (rtos (cdr (assoc 40 d)) 2 3))))
 ((= ty "ARC")
  (setq p (cdr (assoc 10 d)))
  (setq s (strcat s "|c=" (rtos (car p) 2 3) "," (rtos (cadr p) 2 3)
                    "|r=" (rtos (cdr (assoc 40 d)) 2 3)
                    "|a=" (rtos (* 180.0 (/ (cdr (assoc 50 d)) pi)) 2 1)
                    ".." (rtos (* 180.0 (/ (cdr (assoc 51 d)) pi)) 2 1))))
 ((or (= ty "TEXT") (= ty "MTEXT"))
  (setq p (cdr (assoc 10 d)))
  (setq rot (if (assoc 50 d) (* 180.0 (/ (cdr (assoc 50 d)) pi)) 0.0))
  (setq s (strcat s "|txt=" (cdr (assoc 1 d))
                    "|p=" (rtos (car p) 2 3) "," (rtos (cadr p) 2 3)
                    "|h=" (rtos (cdr (assoc 40 d)) 2 2)
                    "|rot=" (rtos rot 2 1))))
 ((= ty "INSERT")
  (setq p (cdr (assoc 10 d)))
  (setq rot (if (assoc 50 d) (* 180.0 (/ (cdr (assoc 50 d)) pi)) 0.0))
  (setq s (strcat s "|blk=" (cdr (assoc 2 d))
                    "|p=" (rtos (car p) 2 3) "," (rtos (cadr p) 2 3)
                    "|rot=" (rtos rot 2 1)
                    "|s=" (rtos (if (assoc 41 d) (cdr (assoc 41 d)) 1.0) 2 3))))
 ((= ty "LWPOLYLINE")
  (setq pts (mapcar 'cdr (vl-remove-if-not '(lambda (g) (= (car g) 10)) d)))
  (setq vs "")
  (foreach g pts (setq vs (strcat vs (rtos (car g) 2 3) "," (rtos (cadr g) 2 3) ";")))
  (setq s (strcat s "|closed=" (if (= 1 (logand 1 (cdr (assoc 70 d)))) "1" "0")
                    "|pts=" vs)))
 ((= ty "DIMENSION")
  (setq s (strcat s "|text=" (if (assoc 1 d) (cdr (assoc 1 d)) "")
                    "|val=" (rtos (cdr (assoc 42 d)) 2 2))))
 ((= ty "POINT")
  (setq p (cdr (assoc 10 d)))
  (setq s (strcat s "|p=" (rtos (car p) 2 3) "," (rtos (cadr p) 2 3))))
 ((= ty "HATCH")
  (setq s (strcat s "|pat=" (if (assoc 2 d) (cdr (assoc 2 d)) "SOLID")
                    "|solid=" (if (= 1 (logand 1 (cdr (assoc 70 d)))) "1" "0")
                    "|paths=" (itoa (if (assoc 91 d) (cdr (assoc 91 d)) 0)))))
 ((= ty "ELLIPSE")
  (setq p (cdr (assoc 10 d)) m (cdr (assoc 11 d)))
  (setq s (strcat s "|c=" (rtos (car p) 2 3) "," (rtos (cadr p) 2 3)
                    "|maj=" (rtos (sqrt (+ (* (car m) (car m)) (cadr m) (cadr m))) 2 3)
                    "|ratio=" (rtos (cdr (assoc 40 d)) 2 3))))
 ((= ty "SPLINE")
  (setq s (strcat s "|deg=" (itoa (if (assoc 71 d) (cdr (assoc 71 d)) 0))
                    "|ctrl=" (itoa (if (assoc 73 d) (cdr (assoc 73 d)) 0))
                    "|fit=" (itoa (if (assoc 74 d) (cdr (assoc 74 d)) 0)))))
 ((= ty "ATTRIB")
  (setq p (cdr (assoc 10 d)))
  (setq s (strcat s "|tag=" (cdr (assoc 2 d))
                    "|val=" (cdr (assoc 1 d))
                    "|p=" (rtos (car p) 2 3) "," (rtos (cadr p) 2 3)
                    "|h=" (rtos (cdr (assoc 40 d)) 2 2))))
 ((= ty "LEADER")
  (setq vs "")
  (foreach g d (if (= (car g) 10)
    (setq vs (strcat vs (rtos (car (cdr g)) 2 3) "," (rtos (cadr (cdr g)) 2 3) ";"))))
  (setq s (strcat s "|pts=" vs)))
 ((= ty "ACAD_TABLE")
  (setq s (strcat s "|note=table object (rows/cols need the table API)")))
 ((and (assoc 10 d) (not (member ty (list "VIEWPORT" "DIMENSION"))))
  (setq p (cdr (assoc 10 d)))
  (if (listp p)
    (setq s (strcat s "|p=" (rtos (car p) 2 3) "," (rtos (cadr p) 2 3))))))
'''


def describe_lisp(ss_lisp):
    """Dump every entity in the selection expression, one per line."""
    return (
        "(progn (setq ss " + ss_lisp + " out \"\")"
        " (if ss (progn (setq i 0 n (sslength ss))"
        " (repeat n" + _BODY +
        " (setq out (strcat out s \"\\n\")) (setq i (1+ i)))))"
        " out)")


# Every cell of every native ACAD_TABLE, as handle|row|col|text.
#
# This exists because the obvious channel misses table text entirely: cell
# contents are not TEXT entities, so ssget on TEXT,MTEXT sees nothing inside a
# table, and OCR was reading them off the pixels. The ActiveX table object holds
# the real strings - exact, ordered, no recognition involved.
TABLE_TEXT_LISP = r'''(progn
 (vl-load-com)
 (setq doc (vla-get-activedocument (vlax-get-acad-object)))
 (setq ss (ssget "_X" (list (cons 410 "Model") (cons 0 "ACAD_TABLE"))) out "")
 (if ss
  (progn
   (setq i 0)
   (repeat (sslength ss)
    (setq en (ssname ss i))
    (setq tb (vl-catch-all-apply 'vlax-ename->vla-object (list en)))
    (if (not (vl-catch-all-error-p tb))
     (progn
      (setq hd (cdr (assoc 5 (entget en))))
      (setq nr (vl-catch-all-apply 'vla-get-rows (list tb)))
      (setq nc (vl-catch-all-apply 'vla-get-columns (list tb)))
      (if (and (not (vl-catch-all-error-p nr)) (not (vl-catch-all-error-p nc)))
       (progn
        (setq r 0)
        (repeat (min nr 200)
         (setq c 0)
         (repeat (min nc 60)
          (setq cv (vl-catch-all-apply 'vla-gettext (list tb r c)))
          (if (and (not (vl-catch-all-error-p cv)) (/= cv ""))
           (setq out (strcat out hd "|" (itoa r) "|" (itoa c) "|"
             (vl-string-translate "|\r\n" "   " cv) "\n")))
          (setq c (1+ c)))
         (setq r (1+ r)))))))
    (setq i (1+ i)))))
 out)'''


def parse_table_rows(text):
    """-> {handle: {"grid": {(r,c): text}, "rows": n, "cols": n}}"""
    out = {}
    for line in str(text or "").splitlines():
        parts = line.split("|", 3)
        if len(parts) < 4:
            continue
        try:
            r, c = int(parts[1]), int(parts[2])
        except ValueError:
            continue
        slot = out.setdefault(parts[0], {"grid": {}, "rows": 0, "cols": 0})
        slot["grid"][(r, c)] = parts[3]
        slot["rows"] = max(slot["rows"], r + 1)
        slot["cols"] = max(slot["cols"], c + 1)
    return out


def table_grid_text(slot):
    """Render one table as aligned rows."""
    lines = []
    for r in range(slot["rows"]):
        cells = [slot["grid"].get((r, c), "") for c in range(slot["cols"])]
        if any(c.strip() for c in cells):
            lines.append(" | ".join(cells))
    return "\n".join(lines)


# A TABLE entity is stored under the DXF type ACAD_TABLE, so a caller asking for
# TABLE (the obvious name) matched nothing at all.
TYPE_ALIASES = {"TABLE": "ACAD_TABLE", "DIMENSION": "DIMENSION"}


def _filter(layer=None, etype=None, text=None):
    extra = ""
    if layer:
        extra += " (cons 8 " + q(layer) + ")"
    if etype:
        name = etype.upper()
        name = TYPE_ALIASES.get(name, name)
        extra += " (cons 0 " + q(name) + ")"
    if text:
        extra += " (cons 1 " + q("*" + text + "*") + ")"
    if not extra:
        return "'((410 . \"Model\"))"
    return "(list (cons 410 \"Model\")" + extra + ")"


def window_ss(p1, p2, crossing=False, layer=None, etype=None, text=None):
    """Selection set expression for a rectangle (window or crossing)."""
    mode = "_C" if crossing else "_W"
    return ("(ssget \"" + mode + "\" " + P2(*p1) + " " + P2(*p2) + " " +
            _filter(layer, etype, text) + ")")


def near_ss(x, y, radius, layer=None, etype=None, text=None, crossing=True):
    p1 = (x - radius, y - radius)
    p2 = (x + radius, y + radius)
    return window_ss(p1, p2, crossing=crossing, layer=layer, etype=etype, text=text)


def all_ss(layer=None, etype=None, text=None):
    return "(ssget \"_X\" " + _filter(layer, etype, text) + ")"


def ss_from_handles(handles):
    """Selection-set expression built from handles (nil when none resolve)."""
    body = "".join(" (if (handent " + q(h) + ") (ssadd (handent " + q(h) + ") ss))"
                   for h in handles)
    return "(progn (setq ss (ssadd))" + body + " (if (> (sslength ss) 0) ss nil))"


# ------------------------------------------------------- geometry distance
def _pt(s):
    try:
        a, b = str(s).split(",")
        return (float(a), float(b))
    except Exception:  # noqa: BLE001
        return None


def _seg_dist(p, a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    if dx == 0.0 and dy == 0.0:
        return math.hypot(p[0] - a[0], p[1] - a[1])
    t = ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / (dx * dx + dy * dy)
    t = max(0.0, min(1.0, t))
    return math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy))


def _point_in_poly(p, pts):
    inside = False
    n = len(pts)
    for i in range(n):
        a, b = pts[i], pts[(i + 1) % n]
        if (a[1] > p[1]) != (b[1] > p[1]):
            x = a[0] + (p[1] - a[1]) / (b[1] - a[1]) * (b[0] - a[0])
            if p[0] < x:
                inside = not inside
    return inside


def distance_to_entity(pt, etype, fields):
    """Distance from pt to what the entity occupies (None when it cannot be judged).

    Two things make this different from "distance to the outline":
      * ssget's crossing window cannot find a shape that entirely encloses the
        query point, so the near search needs a real geometric measure;
      * a point inside a circle or a closed polyline is *at* that shape, distance
        0 - measuring to the outline would report a 20 mm circle as 20 mm away
        and miss exactly the case the caller cares about.
    """
    kv = {}
    for fld in fields:
        if "=" in fld:
            k, v = fld.split("=", 1)
            kv[k] = v
    if etype == "LINE" and len(fields) >= 2:
        a, b = _pt(fields[0]), _pt(fields[1])
        if a and b:
            return _seg_dist(pt, a, b)
    if etype in ("CIRCLE", "ARC") and "c" in kv and "r" in kv:
        c = _pt(kv["c"])
        try:
            r = float(kv["r"])
        except ValueError:
            return None
        if c:
            d = math.hypot(pt[0] - c[0], pt[1] - c[1])
            if etype == "CIRCLE" and d <= r:
                return 0.0
            return abs(d - r)
    if etype == "LWPOLYLINE" and "pts" in kv:
        pts = [_pt(t) for t in kv["pts"].split(";") if t.strip()]
        pts = [p for p in pts if p]
        if len(pts) >= 2:
            d = min(_seg_dist(pt, pts[i], pts[i + 1]) for i in range(len(pts) - 1))
            if kv.get("closed") == "1":
                d = min(d, _seg_dist(pt, pts[-1], pts[0]))
                if d > 0.0 and _point_in_poly(pt, pts):
                    return 0.0
            return d
    if "p" in kv:
        p = _pt(kv["p"])
        if p:
            return math.hypot(pt[0] - p[0], pt[1] - p[1])
    return None


# -------------------------------------------------------------------- edit
def _obj(h):
    return "(vlax-ename->vla-object (handent " + q(h) + "))"


def edit_lisp(handles, op, a):
    """Build one batch. Every handle is handled defensively: one bad handle must
    not abort the rest, so each op is wrapped in vl-catch-all-apply."""
    handles = [h for h in handles if h]
    if not handles:
        raise ValueError("no handles given")
    parts = ["(progn", " (vl-load-com)", " (setq ok 0 bad 0)"]

    def per(obj_lisp, call):
        return (" (if (vl-catch-all-error-p (vl-catch-all-apply '"
                + call[0] + " (list " + obj_lisp + call[1] + ")))"
                " (setq bad (1+ bad)) (setq ok (1+ ok)))")

    if op == "move":
        dx, dy = a["delta"]
        call = ("vla-move", " (vlax-3d-point " + P3(0, 0) + ") (vlax-3d-point " +
                P3(dx, dy) + ")")
        for h in handles:
            parts.append(per(_obj(h), call))

    elif op == "copy":
        dx, dy = a["delta"]
        n = int(a.get("count", 1))
        for h in handles:
            for k in range(1, n + 1):
                cp = "(vla-copy " + _obj(h) + ")"
                parts.append(" (if (vl-catch-all-error-p (setq nn (vl-catch-all-apply "
                             "'(lambda () (vla-move " + cp + " (vlax-3d-point " +
                             P3(0, 0) + ") (vlax-3d-point " +
                             P3(dx * k, dy * k) + "))))))"
                             " (setq bad (1+ bad)) (setq ok (1+ ok)))")

    elif op == "array":
        rows = int(a.get("rows", 2))
        cols = int(a.get("cols", 2))
        dx, dy = a.get("dx", 0.0), a.get("dy", 0.0)
        for h in handles:
            for r in range(rows):
                for c in range(cols):
                    if r == 0 and c == 0:
                        continue
                    cp = "(vla-copy " + _obj(h) + ")"
                    parts.append(" (if (vl-catch-all-error-p (setq nn (vl-catch-all-apply "
                                 "'(lambda () (vla-move " + cp + " (vlax-3d-point " +
                                 P3(0, 0) + ") (vlax-3d-point " +
                                 P3(dx * c, dy * r) + "))))))"
                                 " (setq bad (1+ bad)) (setq ok (1+ ok)))")

    elif op == "rotate":
        bx, by = a["base"]
        ang = rad(a["angle"])
        for h in handles:
            parts.append(per(_obj(h), ("vla-rotate",
                                       " (vlax-3d-point " + P3(bx, by) + ") " + f(ang))))

    elif op == "scale":
        bx, by = a["base"]
        factor = float(a["factor"])
        for h in handles:
            parts.append(per(_obj(h), ("vla-scaleentity",
                                       " (vlax-3d-point " + P3(bx, by) + ") " + f(factor))))

    elif op == "mirror":
        p1, p2 = a["p1"], a["p2"]
        erase = bool(a.get("erase_source", False))
        for h in handles:
            if erase:
                parts.append(per(_obj(h), ("vla-mirror",
                                           " (vlax-3d-point " + P3(*p1) + ") (vlax-3d-point " +
                                           P3(*p2) + ")")))
            else:
                cp = "(vla-copy " + _obj(h) + ")"
                parts.append(" (if (vl-catch-all-error-p (setq nn (vl-catch-all-apply "
                             "'(lambda () (vla-mirror " + cp + " (vlax-3d-point " +
                             P3(*p1) + ") (vlax-3d-point " + P3(*p2) + "))))))"
                             " (setq bad (1+ bad)) (setq ok (1+ ok)))")

    elif op == "erase":
        for h in handles:
            parts.append(per(_obj(h), ("vla-delete", "")))

    elif op == "offset":
        dist = float(a["distance"])
        for h in handles:
            parts.append(" (if (vl-catch-all-error-p (vl-catch-all-apply 'vla-offset "
                         "(list " + _obj(h) + " " + f(dist) + ")))"
                         " (setq bad (1+ bad)) (setq ok (1+ ok)))")

    elif op == "setprop":
        props = []
        if a.get("layer"):
            props.append(("vla-put-layer", q(a["layer"])))
        if a.get("color") is not None:
            props.append(("vla-put-color", str(int(a["color"]))))
        if a.get("linetype"):
            props.append(("vla-put-linetype", q(a["linetype"])))
        if not props:
            raise ValueError("setprop needs layer, color or linetype")
        for h in handles:
            for fn, val in props:
                parts.append(per(_obj(h), (fn, " " + val)))

    elif op == "settext":
        txt = a.get("text")
        hgt = a.get("height")
        for h in handles:
            if txt is not None:
                parts.append(per(_obj(h), ("vla-put-textstring", " " + q(txt))))
            if hgt is not None:
                parts.append(per(_obj(h), ("vla-put-height", " " + f(hgt))))

    else:
        raise ValueError("unknown op " + repr(op))

    parts.append(' (strcat "changed=" (itoa ok) " failed=" (itoa bad)))')
    return "\n".join(parts)


# -------------------------------------------------------------------- view
def view_lisp(mode, a):
    """Deterministic framing, so a screenshot shows something readable.

    ZOOM is one of the few commands whose prompts can be answered positionally
    without risk of a re-prompt, and it never modifies the drawing.
    """
    if mode == "extents":
        body = '(command "_.ZOOM" "_E")'
    elif mode == "window":
        body = ('(command "_.ZOOM" "_W" ' + P2(*a["p1"]) + " " + P2(*a["p2"]) + ")")
    elif mode == "center":
        body = ('(command "_.ZOOM" "_C" ' + P2(*a["center"]) + " " +
                f(a.get("height", 100.0)) + ")")
    elif mode == "entity":
        hs = a.get("handles") or []
        if not hs:
            raise ValueError("entity zoom needs handles")
        body = ("(progn (setq ss (ssadd)) " + " ".join(
            "(if (handent " + q(h) + ") (ssadd (handent " + q(h) + ") ss))" for h in hs) +
            ' (if (> (sslength ss) 0) (command "_.ZOOM" "_O" ss "") (command "_.ZOOM" "_E")))')
    elif mode == "scale":
        body = '(command "_.ZOOM" "_S" ' + f(a.get("factor", 2.0)) + "X)"
    else:
        raise ValueError("unknown view mode " + repr(mode))
    return ("(progn (setvar \"CMDECHO\" 0) " + body +
            ' (setvar "CMDECHO" 1) (strcat "viewsize=" (rtos (getvar "VIEWSIZE") 2 2)'
            ' " center=" (rtos (car (getvar "VIEWCTR")) 2 2) ",'
            ' " (rtos (cadr (getvar "VIEWCTR")) 2 2)))')
