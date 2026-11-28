"""A change journal written from inside AutoCAD by an AutoLISP reactor.

The point of 联动 is that hand edits stop being invisible. Nothing here polls
AutoCAD or holds COM: a `vlr-command-reactor` appends one line per finished
command to a file, and the server reads that file.

Why this shape and not an object reactor:

* `:vlr-commandEnded` fires once per command, after it finished, with the command
  name - cheap, and it cannot observe or alter the command itself.
* `vlr-object-reactor` would give per-entity events but needs a persistent
  watched-object list, and a reactor that writes the database while AutoCAD is
  mid-edit is exactly the class of thing that crashed it earlier in this project.

The callback opens, appends and closes the journal per command. That is a few
syscalls, and it means a stuck AutoCAD cannot leave the file locked.
"""
import os

JOURNAL = os.path.join(
    os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "dsh-autocad", "reactor.log")


def _q(value):
    return '"' + str(value).replace("\\", "/") + '"'


def install_lisp(journal=None, cap=300, objects=False):
    """Install the command reactor, and optionally an object reactor.

    The command reactor answers "what ran". The object reactor answers "what
    changed", which is the half that actually matters for 联动: a handle plus
    :vlr-modified / :vlr-erased tells the agent which entity moved even when the
    command name says nothing (a grip drag is not a command).

    Both callbacks only append to the journal. Mutating the database from inside
    a notification callback is the pattern that breaks AutoCAD - the callbacks run
    mid-edit - so this deliberately records and nothing else. The agent acts on
    the next turn, through the normal write path.
    """
    path = journal or JOURNAL
    return (
        "(progn"
        " (setq dsh:jfile " + _q(path) + ")"
        " (defun dsh:jr (reac args / f)"
        "   (setq f (vl-catch-all-apply 'open (list dsh:jfile \"a\")))"
        "   (if (not (vl-catch-all-error-p f))"
        "     (progn"
        "       (vl-catch-all-apply 'write-line"
        "         (list (strcat (rtos (getvar \"CDATE\") 2 6) \"|cmd|\" (car args) \"|\""
        "                       (itoa (getvar \"DBMOD\"))) f))"
        "       (vl-catch-all-apply 'close (list f))))"
        "   (dsh:runrules (car args))"
        "   (princ))"
        # Rules: the agent writes the body once, AutoCAD runs it after every
        # matching command. This is the part that makes the bridge a policy
        # engine rather than a remote control: judgment keeps working after the
        # turn that installed it has ended.
        " (defun dsh:log (name txt / f s)"
        "   (setq s (if (vl-catch-all-error-p txt)"
        "             (strcat \"ERR \" (vl-catch-all-error-message txt))"
        "             (vl-princ-to-string txt)))"
        "   (setq f (vl-catch-all-apply 'open (list dsh:jfile \"a\")))"
        "   (if (not (vl-catch-all-error-p f))"
        "     (progn"
        "       (vl-catch-all-apply 'write-line"
        "         (list (strcat (rtos (getvar \"CDATE\") 2 6) \"|rule|\" name \"|\""
        "                       (substr s 1 400)) f))"
        "       (vl-catch-all-apply 'close (list f))))"
        "   (princ))"
        " (defun dsh:runrules (cmd / r b)"
        "   (if (boundp 'dsh:jrules)"
        "     (foreach r dsh:jrules"
        "       (if (or (= (car r) \"always\") (= (car r) cmd))"
        "         (progn"
        "           (setq b (vl-catch-all-apply 'read (list (caddr r))))"
        "           (dsh:log (cadr r)"
        "             (if (vl-catch-all-error-p b)"
        "               (strcat \"ERR read \" (vl-catch-all-error-message b))"
        "               (vl-catch-all-apply 'eval (list b)))))))))"
        # An object reactor's args list is empty for :vlr-modified, so the event
        # name has to come from which callback fired - hence one wrapper per event.
        " (defun dsh:objw (obj ev / f e h)"
        "   (setq e (vl-catch-all-apply 'vlax-vla-object->ename (list obj)))"
        "   (setq h (if (vl-catch-all-error-p e) \"?\""
        "             (cdr (assoc 5 (entget e)))))"
        "   (if h"
        "     (progn"
        "       (setq f (vl-catch-all-apply 'open (list dsh:jfile \"a\")))"
        "       (if (not (vl-catch-all-error-p f))"
        "         (progn"
        "           (vl-catch-all-apply 'write-line"
        "             (list (strcat (rtos (getvar \"CDATE\") 2 6) \"|obj|\" h \"|\" ev) f))"
        "           (vl-catch-all-apply 'close (list f))))))"
        "   (princ))"
        " (defun dsh:objmod (o r a) (dsh:objw o \"modified\"))"
        " (defun dsh:objera (o r a) (dsh:objw o \"erased\"))"
        " (defun dsh:objuna (o r a) (dsh:objw o \"unerased\"))"
        # (if test) with no then-form is a syntax error in AutoLISP, and reading
        # an unbound symbol raises - so both guards are explicit.
        " (if (and (boundp 'dsh:cmdreactor) dsh:cmdreactor)"
        "   (vlr-remove dsh:cmdreactor))"
        " (setq dsh:cmdreactor (vlr-command-reactor nil '((:vlr-commandEnded . dsh:jr))))"
        " (if (and (boundp 'dsh:objreactor) dsh:objreactor)"
        "   (progn (vlr-remove dsh:objreactor) (setq dsh:objreactor nil)))"
        " (setq dsh:objn 0)"
        " (if (and (boundp 'dsh:WANT_OBJECTS) dsh:WANT_OBJECTS)"
        "   (progn"
        "     (vl-load-com)"
        "     (setq ss (ssget \"_X\" (list (cons 410 \"Model\"))) lst nil i 0)"
        "     (repeat (if ss (sslength ss) 0)"
        "       (if (< i " + str(int(cap)) + ")"
        "         (setq lst (cons (vlax-ename->vla-object (ssname ss i)) lst)))"
        "       (setq i (1+ i)))"
        "     (setq dsh:objn (length lst))"
        "     (if lst (setq dsh:objreactor"
        "       (vlr-object-reactor lst nil"
        "         '((:vlr-modified . dsh:objmod) (:vlr-erased . dsh:objera)"
        "           (:vlr-unerased . dsh:objuna)))))))"
        " (strcat \"reactor-installed|\" (itoa dsh:objn)))")


def want_objects_lisp(flag):
    """Set the module-level switch the installer reads (kept across reloads)."""
    return "(progn (setq dsh:WANT_OBJECTS %s) %s)" % (
        "T" if flag else "nil", "T" if flag else "nil")


def _lit(text):
    """A LISP string literal that survives Chinese and quotes."""
    out = []
    for ch in str(text):
        if ch == "\\":
            out.append("\\\\")
        elif ch == '"':
            out.append("\\\"")
        else:
            out.append(ch)
    return "\"" + "".join(out) + "\""


def addrule_lisp(name, trigger, body):
    """Install a rule: (trigger name body), run by the command reactor."""
    return (
        "(progn"
        " (if (not (boundp 'dsh:jrules)) (setq dsh:jrules nil))"
        " (setq dsh:jrules (vl-remove-if"
        "   '(lambda (r) (= (cadr r) " + _lit(name) + ")) dsh:jrules))"
        " (setq dsh:jrules (append dsh:jrules"
        "   (list (list " + _lit(trigger) + " " + _lit(name) + " " + _lit(body) + "))))"
        " (if (> (length dsh:jrules) 12) (setq dsh:jrules (cdr dsh:jrules)))"
        " (strcat \"rules=\" (itoa (length dsh:jrules))))")


def clearrule_lisp(name=None):
    if name:
        return ("(progn (if (boundp 'dsh:jrules)"
                " (setq dsh:jrules (vl-remove-if '(lambda (r) (= (cadr r) " +
                _lit(name) + ")) dsh:jrules)))"
                " (strcat \"rules=\" (itoa (length (if (boundp 'dsh:jrules) dsh:jrules nil)))))")
    return "(progn (setq dsh:jrules nil) \"rules=0\")"


def rules_lisp():
    return ("(progn (if (boundp 'dsh:jrules)"
            " (if dsh:jrules"
            "   (apply 'strcat (mapcar '(lambda (r) (strcat (car r) \":\" (cadr r) \" \"))"
            "     dsh:jrules))"
            "   \"none\") \"none\"))")


def stop_lisp():
    return ("(progn"
            " (if (and (boundp 'dsh:cmdreactor) dsh:cmdreactor)"
            "   (progn (vlr-remove dsh:cmdreactor) (setq dsh:cmdreactor nil)))"
            " (if (and (boundp 'dsh:cmdreactor) dsh:cmdreactor)"
            "   \"still-installed\" \"reactor-removed\"))")


def status_lisp():
    return ("(progn"
            " (if (and (boundp 'dsh:cmdreactor) dsh:cmdreactor)"
            "   (strcat \"installed|\" (vl-princ-to-string"
            "     (vlr-reactors :vlr-command-reactor)))"
            "   \"not-installed\"))")


def reset(journal=None):
    """Truncate the journal. Returns (path, bytes_before)."""
    path = journal or JOURNAL
    before = 0
    try:
        before = os.path.getsize(path)
    except OSError:
        pass
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8"):
            pass
    except OSError:
        pass
    return path, before


def read(journal=None, limit=200):
    """Parsed events plus tallies, oldest first.

    Two record kinds share the file:
        cdate|cmd|COMMAND|dbmod
        cdate|obj|HANDLE|event
    Older journals only have the command form, so a bare name is still accepted.
    """
    path = journal or JOURNAL
    events = []
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.rstrip("\r\n")
                if not line:
                    continue
                parts = line.split("|")
                if len(parts) < 2:
                    continue
                if parts[1] in ("cmd", "obj", "rule"):
                    kind = parts[1]
                    what = parts[2] if len(parts) > 2 else ""
                    extra = parts[3] if len(parts) > 3 else ""
                else:
                    kind, what, extra = "cmd", parts[1], parts[2] if len(parts) > 2 else ""
                events.append({"at": parts[0], "kind": kind, "what": what, "extra": extra})
    except OSError:
        return {"path": path, "exists": False, "events": [], "commands": {},
                "objects": {}, "rules": {}, "total": 0}

    commands, objects, rules = {}, {}, {}
    for e in events:
        if e["kind"] == "cmd":
            commands[e["what"] or "?"] = commands.get(e["what"] or "?", 0) + 1
        elif e["kind"] == "rule":
            rules[e["what"]] = rules.get(e["what"], 0) + 1
        else:
            objects[e["what"]] = objects.get(e["what"], 0) + 1
    return {"path": path, "exists": True, "events": events[-limit:],
            "commands": commands, "objects": objects, "rules": rules, "total": len(events)}
