"""acad_attrib.py - block attributes and block-definition management.

Attributes are what makes a symbol block production data rather than lines:
equipment tags, line numbers, BOM columns. They are also what ATTEDIT and
AutoCAD's data extraction see, which is why they are worth doing natively
instead of parking a TEXT next to the symbol.

Block management exists because block names here carry a content hash: when the
library geometry improves, drawings already on disk keep the old block. Listing
and redefining under the existing name is how those drawings get upgraded.
"""

import acad_domain as DOM
from acad_domain import P3, q, rad


# ------------------------------------------------------------------ reading
def read_attrs_lisp(ss_lisp):
    """handle | block | x,y | TAG=value;TAG=value per INSERT."""
    return (
        "(progn (vl-load-com) (setq ss " + ss_lisp + " out \"\")"
        " (if ss (progn (setq i 0 n (sslength ss))"
        " (repeat n"
        "  (setq e (ssname ss i) d (entget e))"
        "  (setq atts (vl-catch-all-apply 'vlax-safearray->list"
        "   (list (vlax-variant-value (vla-getattributes (vlax-ename->vla-object e))))))"
        "  (setq kvs \"\")"
        "  (if (not (vl-catch-all-error-p atts))"
        "   (foreach an atts"
        "    (setq kvs (strcat kvs (vla-get-tagstring an) \"=\" (vla-get-textstring an) \";\"))))"
        "  (setq p (cdr (assoc 10 d)))"
        "  (setq out (strcat out (cdr (assoc 5 d)) \"|\" (cdr (assoc 2 d)) \"|\""
        "   (rtos (car p) 2 2) \",\" (rtos (cadr p) 2 2) \"|\" kvs \"\\n\"))"
        "  (setq i (1+ i))))) out)")


# ------------------------------------------------------------------ writing
_SET_FN = (
    "(defun dsh:setatt (h tag val / ats an hit)"
    " (setq ats (vlax-safearray->list (vlax-variant-value"
    "  (vla-getattributes (vlax-ename->vla-object (handent h))))))"
    " (setq hit nil)"
    " (foreach an ats"
    "  (if (= (strcase (vla-get-tagstring an)) (strcase tag))"
    "   (progn (vla-put-textstring an val) (setq hit T))))"
    " hit)")


def set_attr_lisp(assignments):
    """assignments: [{'handle': h, 'tag': tag, 'value': v}]"""
    if not assignments:
        raise ValueError("no assignments")
    parts = ["(progn (vl-load-com)", " " + _SET_FN, " (setq ok 0 bad 0)"]
    for a in assignments:
        parts.append(
            " (if (vl-catch-all-error-p (setq r (vl-catch-all-apply 'dsh:setatt"
            " (list " + q(a["handle"]) + " " + q(a["tag"]) + " " +
            q(str(a.get("value", ""))) + "))))"
            " (setq bad (1+ bad)) (if r (setq ok (1+ ok)) (setq bad (1+ bad))))")
    parts.append(' (strcat "set=" (itoa ok) " failed=" (itoa bad)))')
    return "\n".join(parts)


# --------------------------------------------------------------- block list
def block_list_lisp():
    """name | reference count | attribute tags.

    The tags come from an actual INSERT's attributes, not from walking the block
    definition: (entnext (tblobjname "BLOCK" ...)) does not reliably terminate at
    ENDBLK and spun AutoCAD's evaluator at 100% CPU. Reading references is both
    safe and what the caller actually cares about.
    """
    return (
        "(progn (vl-load-com)"
        " (setq counts '() tags '())"
        " (setq s (ssget \"_X\" '((0 . \"INSERT\"))))"
        " (if s (progn (setq i 0 n (sslength s))"
        "  (repeat n"
        "   (setq e (ssname s i) bn (cdr (assoc 2 (entget e))))"
        "   (setq hit (assoc bn counts))"
        "   (if hit (setq counts (subst (cons bn (1+ (cdr hit))) hit counts))"
        "           (setq counts (cons (cons bn 1) counts)))"
        "   (if (not (assoc bn tags))"
        "    (progn"
        "     (setq ats (vl-catch-all-apply 'vlax-safearray->list"
        "      (list (vlax-variant-value (vla-getattributes (vlax-ename->vla-object e))))))"
        "     (setq ts \"\")"
        "     (if (not (vl-catch-all-error-p ats))"
        "      (foreach an ats (setq ts (strcat ts (vla-get-tagstring an) \",\"))))"
        "     (setq tags (cons (cons bn ts) tags))))"
        "   (setq i (1+ i)))))"
        " (setq out \"\")"
        " (setq b (tblnext \"BLOCK\" T))"
        " (while b"
        "  (setq nm (cdr (assoc 2 b)))"
        "  (if (/= (substr nm 1 1) \"*\")"
        "   (setq out (strcat out nm \"|\" (itoa (cond ((cdr (assoc nm counts))) (0)))"
        "    \"|\" (cond ((cdr (assoc nm tags))) (\"\")) \"\\n\")))"
        "  (setq b (tblnext \"BLOCK\")))"
        " out)")


# ------------------------------------------------------------- redefinition
def block_redefine_lisp(specs):
    """Rebuild block definitions in place: [(existing_name, library_symbol, attrs)].

    Redefining under the *existing* name is the point - every INSERT that
    references it picks up the new geometry and keeps its position, scale and
    rotation. AutoCAD drops the old ATTDEFs, so attribute-bearing blocks are
    skipped by the caller unless the attribute set is supplied again.
    """
    parts = ["(progn (setq ok 0 bad 0)"]
    for old, base, attrs in specs:
        if base not in DOM.SYMBOLS:
            continue
        prims = DOM.SYMBOLS[base]["prims"]
        attrs = tuple(attrs or ())
        body = [
            " (if (tblsearch \"BLOCK\" " + q(old) + ")",
            "  (progn",
            "   (entmake (list '(0 . \"BLOCK\") '(100 . \"AcDbEntity\")"
            " '(100 . \"AcDbBlockBegin\") (cons 2 " + q(old) + ") (cons 70 " +
            ("2" if attrs else "0") + ") (cons 10 (list 0.0 0.0 0.0)) (cons 3 " +
            q(old) + ")))",
        ]
        for p in prims:
            body.append("   " + DOM.prim_lisp(p))
        for i, tag in enumerate(attrs):
            body.append("   " + DOM.attdef_lisp(
                tag, DOM.attr_offset(i, DOM.SYMBOLS[base].get("size", 10))[1]))
        body.append("   (entmake (list '(0 . \"ENDBLK\") '(100 . \"AcDbEntity\")"
                    " '(100 . \"AcDbBlockEnd\")))")
        body.append("   (setq ok (1+ ok))) (setq bad (1+ bad)))")
        parts.append("\n".join(body))
    parts.append(' (strcat "redefined=" (itoa ok) " missing=" (itoa bad)))')
    return "\n".join(parts)


def block_purge_lisp(names):
    if not names:
        raise ValueError("no block names")
    lst = " ".join(q(n) for n in names)
    return (
        "(progn (vl-load-com)"
        " (setq bl (vla-get-blocks (vla-get-activedocument (vlax-get-acad-object))))"
        " (setq ok 0 bad 0)"
        " (foreach nm (list " + lst + ")"
        "  (if (vl-catch-all-error-p (vl-catch-all-apply 'vla-delete"
        "   (list (vl-catch-all-apply 'vla-item (list bl nm)))))"
        "   (setq bad (1+ bad)) (setq ok (1+ ok))))"
        ' (strcat "purged=" (itoa ok) " failed=" (itoa bad)))')
