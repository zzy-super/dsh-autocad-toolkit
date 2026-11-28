"""A declarative rule library for the in-AutoCAD guardrails.

Until now a rule was a LISP string pushed once and forgotten: it died with the
AutoCAD session and nothing recorded what was armed. This module makes the set
declarative and persistent.

* built-ins ship with the plugin, each with a one-line `about`
* the installed set is saved to rules.json and restored by `action=load`
* a rule body is still plain AutoLISP - the library is a registry, not an
  interpreter - so anything the agent can evaluate can be a rule

Bodies are deliberately read-mostly and idempotent: they run inside
`vlr-commandEnded`, after the command, and a rule that throws is caught and
logged by `dsh:log` rather than interrupting the user.
"""
import json
import os

STORE = os.path.join(
    os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "dsh-autocad", "rules.json")

# Every body must be ONE form that returns a short string; dsh:log writes it.
BUILTINS = {
    "cjk-guard": {
        "trigger": "always",
        "about": "report text that lost Chinese (contains '?')",
        "body": ('(progn (setq s (ssget "_X" (list (cons 0 "TEXT"))))'
                 ' (if (null s) "no-text"'
                 '  (progn (setq n 0 i 0)'
                 '   (repeat (sslength s)'
                 '    (setq tx (cdr (assoc 1 (entget (ssname s i)))))'
                 '    (if (and tx (vl-string-search "?" tx)) (setq n (1+ n)))'
                 '    (setq i (1+ i)))'
                 '   (if (> n 0) (strcat "LOST-CJK " (itoa n)) "cjko-ok"))))'),
    },
    "layer0-fix": {
        "trigger": "always",
        "about": "move anything stranded on layer 0 to 文字 (writes)",
        "body": ('(progn (setq s (ssget "_X" (list (cons 8 "0"))))'
                 ' (if (null s) "layer0-clean"'
                 '  (progn (setq n 0 i 0)'
                 '   (repeat (sslength s)'
                 '    (setq d (entget (ssname s i)))'
                 '    (setq d (subst (cons 8 "文字") (assoc 8 d) d))'
                 '    (if (not (vl-catch-all-error-p'
                 '          (vl-catch-all-apply (quote entmod) (list d))))'
                 '      (setq n (1+ n)))'
                 '    (setq i (1+ i)))'
                 '   (if (> n 0) (strcat "layer0-fixed " (itoa n)) "layer0-clean"))))'),
    },
    "tag-dup": {
        "trigger": "always",
        "about": "report duplicated symbol tags written as XDATA",
        "body": ('(progn (setq s (ssget "_X" (list (cons 0 "INSERT")))'
                 ' tags nil dup 0 i 0)'
                 ' (repeat (if s (sslength s) 0)'
                 '  (setq xl (assoc -3 (entget (ssname s i) (list "DSH_META"))))'
                 '  (if xl'
                 '   (progn (setq v "")'
                 '    (foreach p (cdr (car (cdr xl)))'
                 '     (if (and (= (car p) 1000) (= (substr (cdr p) 1 4) "tag="))'
                 '       (setq v (cdr p))))'
                 '    (if (/= v "")'
                 '      (if (member v tags) (setq dup (1+ dup))'
                 '        (setq tags (cons v tags))))))'
                 '  (setq i (1+ i)))'
                 ' (if (> dup 0) (strcat "DUP-TAGS " (itoa dup)) "tags-ok"))'),
    },
    "dim-style": {
        "trigger": "always",
        "about": "report dimensions not using the DSH_DIM style",
        "body": ('(progn (setq s (ssget "_X" (list (cons 0 "DIMENSION"))))'
                 ' (if (null s) "no-dims"'
                 '  (progn (setq n 0 i 0)'
                 '   (repeat (sslength s)'
                 '    (if (/= (cdr (assoc 3 (entget (ssname s i)))) "DSH_DIM")'
                 '      (setq n (1+ n)))'
                 '    (setq i (1+ i)))'
                 '   (if (> n 0) (strcat "BAD-DIMSTYLE " (itoa n)) "dims-ok"))))'),
    },
    "unlabelled": {
        "trigger": "always",
        "about": "report block references that carry no DSH_META tag",
        "body": ('(progn (setq s (ssget "_X" (list (cons 0 "INSERT"))) n 0 i 0)'
                 ' (repeat (if s (sslength s) 0)'
                 '  (if (null (assoc -3 (entget (ssname s i) (list "DSH_META"))))'
                 '    (setq n (1+ n)))'
                 '  (setq i (1+ i)))'
                 ' (if (> n 0) (strcat "UNLABELLED " (itoa n)) "all-labelled"))'),
    },
}


def library():
    return [{"name": k, "trigger": v["trigger"], "about": v["about"]}
            for k, v in sorted(BUILTINS.items())]


def resolve(name):
    spec = BUILTINS.get(name)
    if not spec:
        raise KeyError("unknown rule '" + str(name) + "'; try action=library")
    return spec


def load_store():
    try:
        with open(STORE, encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            data.setdefault("installed", [])
            data.setdefault("custom", [])
            return data
    except (OSError, ValueError):
        pass
    return {"installed": [], "custom": []}


def save_store(data):
    try:
        os.makedirs(os.path.dirname(STORE), exist_ok=True)
        with open(STORE, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
        return True
    except OSError:
        return False


def arm(data, name):
    """Add to the installed list (idempotent) and persist."""
    if name not in data["installed"]:
        data["installed"].append(name)
    save_store(data)
    return data
