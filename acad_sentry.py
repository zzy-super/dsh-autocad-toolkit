"""acad_sentry.py - snapshot, structural diff and verdict for a drawing.

The UE workflow already had this shape: one command chains capture -> diff ->
verdict and returns an exit code, so CI or an agent reads one status instead of
eyeballing screenshots. The CAD version is easier and more exact, because the
drawing *is* the structure - there is no pixel heuristic needed for "what moved".

Judged from geometry first. A drawing database knows every handle and every
coordinate, so a diff here is exact; only the checks that need interpretation
(connectivity, lost Chinese) fall back to rules.

Verdicts, with exit codes:
    NO_CHANGE            nothing differs                         0
    ANNOTATION_ONLY      text / dimension / attribute edits      0
    GEOMETRY_MOVED       entities translated, shapes intact      2 needs review
    GEOMETRY_CHANGED     entity shape or size changed            2
    STRUCTURE_ADDED      new geometry appeared                   2
    STRUCTURE_REMOVED    geometry disappeared                    3 fail
    LAYER_CHANGED        layer table or membership changed       2
    CONNECTIVITY_BROKEN  a wire end stopped landing on anything  3 fail
    TEXT_LOST            Chinese or text content degraded        3 fail
    UNKNOWN              differs but matches no signature        2
"""

import json
import math

ANNOTATION_TYPES = {"TEXT", "MTEXT", "DIMENSION", "LEADER", "MULTILEADER"}
ANNOTATION_LAYERS = {"文字", "尺寸", "标题栏", "线号", "位号", "管号", "设备位号"}


# ---------------------------------------------------------------- parsing
def _pts(s):
    try:
        a, b = str(s).split(",")
        return (float(a), float(b))
    except Exception:  # noqa: BLE001
        return None


def parse_row(parts):
    """handle|type|layer|field...  ->  structured entity dict."""
    h, ty, lay = parts[0], parts[1], parts[2]
    kv = {}
    pts = []
    for fld in parts[3:]:
        if fld.startswith(("p=", "c=")) and "=" in fld:
            k, v = fld.split("=", 1)
            kv[k] = v
            p = _pts(v)
            if p:
                pts.append(p)
        elif fld.startswith("pts="):
            for tok in fld[4:].split(";"):
                p = _pts(tok) if tok.strip() else None
                if p:
                    pts.append(p)
        elif "=" in fld:
            k, v = fld.split("=", 1)
            kv[k] = v
        else:
            p = _pts(fld)          # unlabelled line endpoints
            if p:
                pts.append(p)
    return {"h": h, "t": ty, "l": lay, "kv": kv, "pts": pts}


def shape_key(e):
    """What the entity *is*, independent of where it sits.

    Everything returned here must be JSON-native (lists, strings, numbers). A
    tuple would survive in the in-memory snapshot but come back from the snapshot
    file as a list, so every unchanged entity would compare unequal and the diff
    would report a reshape on every run.
    """
    t = e["t"]
    kv = e["kv"]
    if t == "LINE" and len(e["pts"]) >= 2:
        a, b = e["pts"][0], e["pts"][1]
        return ["LINE", round(b[0] - a[0], 3), round(b[1] - a[1], 3)]
    if t == "LWPOLYLINE" and len(e["pts"]) >= 2:
        d = []
        for i in range(len(e["pts"]) - 1):
            a, b = e["pts"][i], e["pts"][i + 1]
            d.append([round(b[0] - a[0], 3), round(b[1] - a[1], 3)])
        return ["LWPOLYLINE", kv.get("closed"), d]
    if t == "CIRCLE":
        return ["CIRCLE", kv.get("r")]
    if t == "ARC":
        return ["ARC", kv.get("r"), kv.get("a")]
    if t in ("TEXT", "MTEXT"):
        return ["TEXT", kv.get("txt"), kv.get("h"), kv.get("rot")]
    if t == "INSERT":
        return ["INSERT", kv.get("blk"), kv.get("rot"), kv.get("s")]
    if t == "DIMENSION":
        return ["DIMENSION", kv.get("text"), kv.get("val")]
    if t == "POINT":
        return ["POINT"]
    return [t]


def pos_key(e):
    return e["pts"][0] if e["pts"] else None


def _delta(a, b):
    if not a or not b:
        return None
    return (round(b[0] - a[0], 3), round(b[1] - a[1], 3))


# ---------------------------------------------------------------- snapshot
def build_snapshot(rows, attrs, checks, drawing="", units=None):
    ents = {}
    for p in rows:
        if len(p) < 3:
            continue
        e = parse_row(p)
        ents[e["h"]] = {"t": e["t"], "l": e["l"], "shape": shape_key(e),
                        "pos": list(pos_key(e) or []), "kv": e["kv"]}
    return {
        "drawing": drawing,
        "units": units,
        "entities": ents,
        "attrs": attrs or {},
        "checks": checks or {},
        "count": len(ents),
    }


# -------------------------------------------------------------------- diff
def diff(base, variant):
    b = base.get("entities", {})
    v = variant.get("entities", {})
    added = [h for h in v if h not in b]
    removed = [h for h in b if h not in v]
    moved, reshaped, retexted, relayer = [], [], [], []

    for h in v:
        if h not in b:
            continue
        eb, ev = b[h], v[h]
        if eb["l"] != ev["l"]:
            relayer.append({"h": h, "from": eb["l"], "to": ev["l"],
                            "type": ev["t"]})
        if eb["shape"] != ev["shape"]:
            # A text-only change is annotation, not geometry.
            if eb["t"] in ("TEXT", "MTEXT") and eb["shape"][0] == ev["shape"][0]:
                retexted.append({"h": h, "from": eb["shape"][1],
                                 "to": ev["shape"][1]})
            elif eb["t"] == "DIMENSION":
                retexted.append({"h": h, "from": eb["shape"][1], "to": ev["shape"][1]})
            else:
                reshaped.append({"h": h, "type": ev["t"], "from": eb["shape"],
                                 "to": ev["shape"]})
        else:
            d = _delta(eb["pos"], ev["pos"])
            if d and (abs(d[0]) > 1e-6 or abs(d[1]) > 1e-6):
                moved.append({"h": h, "type": ev["t"], "delta": list(d),
                              "layer": ev["l"]})

    attr_changed = []
    ab = base.get("attrs", {})
    av = variant.get("attrs", {})
    for h in av:
        if h in ab and ab[h] != av[h]:
            diffkeys = {k: (ab[h].get(k), av[h].get(k))
                        for k in set(ab[h]) | set(av[h])
                        if ab[h].get(k) != av[h].get(k)}
            attr_changed.append({"h": h, "changes": diffkeys})

    layers_b = set(base.get("layers") or [])
    layers_v = set(variant.get("layers") or [])

    return {
        "added": added, "removed": removed, "moved": moved,
        "reshaped": reshaped, "retexted": retexted, "relayer": relayer,
        "attr_changed": attr_changed,
        "layers_added": sorted(layers_v - layers_b),
        "layers_removed": sorted(layers_b - layers_v),
        "count_base": len(b), "count_variant": len(v),
    }


def _is_annotation(handle, ent_map):
    e = ent_map.get(handle)
    if not e:
        return False
    return e["t"] in ANNOTATION_TYPES or e["l"] in ANNOTATION_LAYERS


# ----------------------------------------------------------------- verdict
def verdict(d, base, variant):
    """-> (name, exit_code, evidence lines)."""
    lines = []
    bc = base.get("checks", {})
    vc = variant.get("checks", {})

    # Regressions first: a broken drawing fails regardless of how little moved.
    if vc.get("loose", 0) > bc.get("loose", 0):
        lines.append("connectivity regressed: loose wire ends "
                     + str(bc.get("loose", 0)) + " -> " + str(vc.get("loose", 0)))
        return "CONNECTIVITY_BROKEN", 3, lines
    # Deleting a wire leaves its ports empty rather than a loose end, so an
    # increase in unattached ports is the other half of the same failure. It only
    # counts when nothing was added - a new symbol comes with unused ports.
    if (vc.get("open_ports", 0) > bc.get("open_ports", 0)) and not d["added"]:
        lines.append("connectivity regressed: unattached ports "
                     + str(bc.get("open_ports", 0)) + " -> " + str(vc.get("open_ports", 0)))
        return "CONNECTIVITY_BROKEN", 3, lines
    if vc.get("bad_text", 0) > bc.get("bad_text", 0):
        lines.append("text degraded: '???' entities "
                     + str(bc.get("bad_text", 0)) + " -> " + str(vc.get("bad_text", 0)))
        return "TEXT_LOST", 3, lines

    ent_map = variant.get("entities", {})
    base_map = base.get("entities", {})
    hard_removed = [h for h in d["removed"] if not _is_annotation(h, base_map)]
    all_added = [h for h in d["added"] if not _is_annotation(h, ent_map)]
    # Moving a label is a label change, not a geometry change: it stays
    # explainable so a sentinel run does not cry wolf over a text nudge.
    hard_moved = [m for m in d["moved"] if not _is_annotation(m["h"], ent_map)]

    for h in d["removed"][:20]:
        lines.append("removed  " + h + "  " + base_map.get(h, {}).get("t", "?")
                     + " [" + base_map.get(h, {}).get("l", "?") + "]")
    for h in d["added"][:20]:
        lines.append("added    " + h + "  " + ent_map.get(h, {}).get("t", "?")
                     + " [" + ent_map.get(h, {}).get("l", "?") + "]")
    for m in d["moved"][:20]:
        lines.append("moved    " + m["h"] + "  " + m["type"] + "  dx=%+.3f dy=%+.3f"
                     % (m["delta"][0], m["delta"][1]))
    for r in d["reshaped"][:20]:
        lines.append("reshaped " + r["h"] + "  " + r["type"] + "  "
                     + str(r["from"]) + " -> " + str(r["to"]))
    for t in d["retexted"][:20]:
        lines.append("text     " + t["h"] + "  " + str(t["from"]) + " -> " + str(t["to"]))
    for a in d["attr_changed"][:20]:
        lines.append("attr     " + a["h"] + "  " + str(a["changes"]))
    for l in d["relayer"][:20]:
        lines.append("relayer  " + l["h"] + "  " + l["from"] + " -> " + l["to"])
    if d["layers_added"]:
        lines.append("layers added: " + ", ".join(d["layers_added"]))
    if d["layers_removed"]:
        lines.append("layers removed: " + ", ".join(d["layers_removed"]))

    if hard_removed:
        return "STRUCTURE_REMOVED", 3, lines
    if d["reshaped"]:
        return "GEOMETRY_CHANGED", 2, lines
    if all_added:
        return "STRUCTURE_ADDED", 2, lines
    if hard_moved:
        return "GEOMETRY_MOVED", 2, lines
    if d["layers_added"] or d["layers_removed"] or d["relayer"]:
        return "LAYER_CHANGED", 2, lines
    if d["retexted"] or d["attr_changed"] or d["removed"] or d["added"] or d["moved"]:
        return "ANNOTATION_ONLY", 0, lines
    return "NO_CHANGE", 0, lines


def report(name, code, lines, d, base, variant):
    out = ["VERDICT " + name + "   exit=" + str(code)]
    out.append("entities " + str(d["count_base"]) + " -> " + str(d["count_variant"]))
    counts = ("added=" + str(len(d["added"])) + " removed=" + str(len(d["removed"])) +
              " moved=" + str(len(d["moved"])) + " reshaped=" + str(len(d["reshaped"])) +
              " text=" + str(len(d["retexted"])) +
              " attr=" + str(len(d["attr_changed"])))
    out.append(counts)
    bc, vc = base.get("checks", {}), variant.get("checks", {})
    out.append("checks: loose %s->%s  open-ports %s->%s  bad-text %s->%s" % (
        bc.get("loose"), vc.get("loose"), bc.get("open_ports"), vc.get("open_ports"),
        bc.get("bad_text"), vc.get("bad_text")))
    out.extend(lines[:60])
    if len(lines) > 60:
        out.append("... " + str(len(lines) - 60) + " more")
    return "\n".join(out)
