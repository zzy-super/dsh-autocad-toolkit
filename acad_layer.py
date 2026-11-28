"""Layer control - the backbone of manipulating someone else's drawing.

Until now layers could only be *read* (a census in status/recognize). That is the
difference between describing a drawing and being able to reorganise it: moving a
pile of entities off layer 0, renaming a discipline layer, freezing everything
except the pipes you are working on.

Everything here runs through ActiveX (vla-*) plus ssget, so it takes the cold
path - deliberate, since these are writes.

The layer table is the only place AutoCAD keeps colour/linetype/visibility state,
and every entity references it by name, so two operations matter more than the
rest: `move` (reassign entities between layers) and `rename` (which AutoCAD
propagates to every reference).
"""
import os


def _q(value):
    return '"' + str(value).replace("\\", "/") + '"'


def _f(value):
    return repr(float(value))


def list_lisp():
    """One row per layer: name|color|linetype|frozen|locked|off|model-entities."""
    return (
        '(progn (vl-load-com)'
        ' (setq doc (vla-get-activedocument (vlax-get-acad-object)))'
        ' (setq lt (vla-get-layers doc) out "" tally nil i 0)'
        ' (setq ss (ssget "_X" (list (cons 410 "Model"))))'
        ' (repeat (if ss (sslength ss) 0)'
        '   (setq ly (cdr (assoc 8 (entget (ssname ss i)))))'
        '   (setq h (assoc ly tally))'
        '   (if h (setq tally (subst (cons ly (1+ (cdr h))) h tally))'
        '     (setq tally (cons (cons ly 1) tally)))'
        '   (setq i (1+ i)))'
        ' (vlax-for L lt'
        '   (setq nm (vla-get-name L))'
        '   (setq h (assoc nm tally))'
        '   (setq out (strcat out nm "|" (itoa (vla-get-color L)) "|"'
        '     (vla-get-linetype L) "|"'
        '     (if (= (vla-get-freeze L) :vlax-true) "1" "0") "|"'
        '     (if (= (vla-get-lock L) :vlax-true) "1" "0") "|"'
        '     (if (= (vla-get-layeron L) :vlax-true) "0" "1") "|"'
        '     (itoa (if h (cdr h) 0)) "\\n")))'
        ' out)')


def create_lisp(name, color=None, linetype=None):
    parts = ['(progn (vl-load-com)',
             ' (setq doc (vla-get-activedocument (vlax-get-acad-object)))',
             ' (setq lt (vla-get-layers doc))',
             ' (setq L (vl-catch-all-apply (quote vla-item) (list lt ' + _q(name) + ')))',
             ' (if (vl-catch-all-error-p L) (setq L (vla-add lt ' + _q(name) + ')))',
             ' (if (vl-catch-all-error-p L) "ERR add failed"',
             '  (progn']
    if color is not None:
        parts.append('   (vla-put-color L ' + str(int(color)) + ')')
    if linetype:
        parts.append('   (vla-put-linetype L ' + _q(linetype) + ')')
    parts.append('   (strcat "ok " (vla-get-name L)))')
    parts.append(' ))')
    return "".join(parts)


def set_lisp(name, color=None, linetype=None, frozen=None, locked=None, off=None,
             current=None):
    parts = ['(progn (vl-load-com)',
             ' (setq doc (vla-get-activedocument (vlax-get-acad-object)))',
             ' (setq L (vl-catch-all-apply (quote vla-item)',
             '   (list (vla-get-layers doc) ' + _q(name) + ')))',
             ' (if (vl-catch-all-error-p L) "ERR no such layer"',
             '  (progn']
    if color is not None:
        parts.append('   (vla-put-color L ' + str(int(color)) + ')')
    if linetype:
        parts.append('   (vla-put-linetype L ' + _q(linetype) + ')')
    if frozen is not None:
        parts.append('   (vla-put-freeze L ' + (":vlax-true" if frozen else ":vlax-false") + ')')
    if locked is not None:
        parts.append('   (vla-put-lock L ' + (":vlax-true" if locked else ":vlax-false") + ')')
    if off is not None:
        parts.append('   (vla-put-layeron L ' + (":vlax-false" if off else ":vlax-true") + ')')
    if current:
        parts.append('   (vla-put-activelayer doc L)')
    parts.append('   (strcat "ok " (vla-get-name L)))')
    parts.append(' ))')
    return "".join(parts)


def rename_lisp(old, new):
    """AutoCAD propagates the new name to every entity reference itself."""
    return (
        '(progn (vl-load-com)'
        ' (setq doc (vla-get-activedocument (vlax-get-acad-object)))'
        ' (setq L (vl-catch-all-apply (quote vla-item)'
        '   (list (vla-get-layers doc) ' + _q(old) + ')))'
        ' (if (vl-catch-all-error-p L) "ERR no such layer"'
        '  (progn (setq r (vl-catch-all-apply (quote vla-put-name)'
        '    (list L ' + _q(new) + ')))'
        '   (if (vl-catch-all-error-p r)'
        '     (strcat "ERR " (vl-catch-all-error-message r))'
        '     (strcat "ok " (vla-get-name L))))))')


def move_lisp(src, dst, also="model"):
    """Reassign every entity on src to dst. Returns how many moved."""
    scope = '(list (cons 410 "Model"))' if also == "model" else 'nil'
    return (
        '(progn'
        ' (setq s (ssget "_X" (list (cons 8 ' + _q(src) + ') (cons 410 "Model"))))'
        ' (if (null s) "moved 0"'
        '  (progn (setq n 0 i 0)'
        '   (repeat (sslength s)'
        '     (setq d (entget (ssname s i)))'
        '     (setq d (subst (cons 8 ' + _q(dst) + ') (assoc 8 d) d))'
        '     (if (not (vl-catch-all-error-p'
        '           (vl-catch-all-apply (quote entmod) (list d))))'
        '       (setq n (1+ n)))'
        '     (setq i (1+ i)))'
        '   (strcat "moved " (itoa n)))))')


def delete_lisp(name):
    return (
        '(progn (vl-load-com)'
        ' (setq doc (vla-get-activedocument (vlax-get-acad-object)))'
        ' (setq L (vl-catch-all-apply (quote vla-item)'
        '   (list (vla-get-layers doc) ' + _q(name) + ')))'
        ' (if (vl-catch-all-error-p L) "ERR no such layer"'
        '  (progn (setq r (vl-catch-all-apply (quote vla-delete) (list L)))'
        '   (if (vl-catch-all-error-p r)'
        '     (strcat "ERR in use: " (vl-catch-all-error-message r))'
        '     "ok deleted"))))')


def parse_rows(text):
    rows = []
    for line in str(text or "").splitlines():
        parts = line.split("|")
        if len(parts) < 7:
            continue
        try:
            rows.append({"name": parts[0], "color": int(parts[1]),
                         "linetype": parts[2], "frozen": parts[3] == "1",
                         "locked": parts[4] == "1", "off": parts[5] == "1",
                         "count": int(parts[6])})
        except ValueError:
            continue
    return rows
