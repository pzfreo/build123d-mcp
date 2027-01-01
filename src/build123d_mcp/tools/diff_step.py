"""STEP revision diff with an index-independent analytic face supplement."""

from __future__ import annotations

import json
import math
from collections import defaultdict

from build123d_mcp.tools._recognition import resolve_analysis, transform_vector
from build123d_mcp.tools.inspect_features import compact
from build123d_mcp.tools.measure import _betti, _inertia

_MAX_ROWS = 50


def _signature(face):
    # Surface origins are parameterisation choices. For rotational surfaces,
    # compare the axis line's perpendicular origin rather than its axial gauge.
    row = {k: v for k, v in face.items() if k != "id"}
    if "origin" in row and "direction" in row:
        axis, origin = row["direction"], row["origin"]
        dot = sum(a * b for a, b in zip(axis, origin))
        row["origin"] = [p - dot * a for p, a in zip(origin, axis)]

    def rounded(value):
        if isinstance(value, float):
            return round(value, 5) or 0.0
        if isinstance(value, list):
            return [rounded(v) for v in value]
        if isinstance(value, dict):
            return {k: rounded(v) for k, v in value.items()}
        return value

    return json.dumps(rounded(row), sort_keys=True)


def _feature_hosts(analysis, report, side):
    if analysis is None:
        return {}
    changed = {f.get(side) for f in report.get("features", [])}
    hosts = defaultdict(set)
    for feature in analysis.document["features"]:
        if feature["id"] not in changed:
            continue
        for index in feature["faces"]:
            for neighbor in analysis.adjacency.get(index, ()):
                hosts[neighbor].add(analysis.bind_id(feature["id"]))
    return hosts


def _edge_signature(shape, shift=(0, 0, 0), seams=True):
    def point(value):
        return tuple(round(float(v) + d, 5) or 0.0 for v, d in zip(value, shift))

    rows = []
    skipped = set() if seams else _seams(shape)
    for edge in shape.edges():
        if edge in skipped:
            continue
        kind = str(edge.geom_type).rsplit(".", 1)[-1]
        if kind == "CIRCLE" and edge.is_closed:
            geometry = (point(edge.arc_center), round(edge.radius, 5))
        else:
            geometry = (
                *sorted((point(edge.position_at(0)), point(edge.position_at(1)))),
                point(edge.position_at(0.5)),
            )
        rows.append((kind, round(edge.length, 5), geometry))
    return sorted(rows)


def _translated_boundary(before, old_id, after, new_id, delta):
    """An area centroid shift is motion only if the whole boundary follows it."""
    if before is None or after is None:
        return False
    old_face, new_face = before.mapped_faces.get(old_id), after.mapped_faces.get(new_id)
    if old_face is None or new_face is None:
        return False

    return _edge_signature(old_face, delta) == _edge_signature(new_face)


def face_diff(
    old: dict, new: dict, report: dict, before_geometry=None, after_geometry=None
) -> dict:
    """Match multisets of analytic signatures before pairing changed planes.

    Caller-frame signatures own all face accounting. Upstream may pair changed
    planes, but its aligned comparison and feature/context exclusions must not
    hide caller-frame curved changes or change our unchanged-face count.
    """
    buckets = defaultdict(list)
    for face in new["faces"]:
        buckets[_signature(face)].append(face)
    unmatched_old = []
    unchanged = 0
    for face in old["faces"]:
        matches = buckets[_signature(face)]
        if matches:
            matches.pop()
            unchanged += 1
        else:
            unmatched_old.append(face)
    unmatched_new = [f for group in buckets.values() for f in group]
    claimed = []
    for side, document in (("old", old), ("new", new)):
        ids = {f.get(side) for f in report.get("features", [])}
        claimed.append({i for f in document["features"] if f["id"] in ids for i in f["faces"]})
    before = [f for f in unmatched_old if f["id"] not in claimed[0]]
    after = [f for f in unmatched_new if f["id"] not in claimed[1]]

    def distance(a, b):
        if a["kind"] != "plane" or b["kind"] != "plane":
            return math.inf
        if sum(x * y for x, y in zip(a["direction"], b["direction"])) < 1 - 1e-8:
            return math.inf
        return math.dist(a["centroid"], b["centroid"]) + abs(
            math.sqrt(a["area"]) - math.sqrt(b["area"])
        )

    def nearest(face, candidates):
        ranked = sorted((distance(face, f), i) for i, f in enumerate(candidates))
        if not ranked or not math.isfinite(ranked[0][0]):
            return None
        if len(ranked) > 1 and abs(ranked[1][0] - ranked[0][0]) < 1e-5:
            return None  # ambiguous pairing is reported as removed/added instead
        return ranked[0][1]

    old_hosts = _feature_hosts(before_geometry, report, "old")
    new_hosts = _feature_hosts(after_geometry, report, "new")
    paired_old, paired_new, planar = set(), set(), []
    boundary_changes, modified = [], []
    native_pairs = {c["old"]: c["new"] for c in report["other_faces"] if "old" in c and "new" in c}
    new_indices = {f["id"]: i for i, f in enumerate(after)}
    for i, face in enumerate(before):
        if face["kind"] != "plane":
            continue
        j = new_indices.get(native_pairs.get(face["id"]))
        if j is None or not math.isfinite(distance(face, after[j])):
            # Native context faces are counted but not indexed, and aligned
            # rigid motion can omit caller-frame moves. Pair only those gaps.
            j = nearest(face, after)
            if j is None or nearest(after[j], before) != i:
                continue
        if j in paired_new:
            continue
        other = after[j]
        delta = [b - a for a, b in zip(face["centroid"], other["centroid"])]
        offset = sum(d * n for d, n in zip(delta, face["direction"]))
        area_delta = other["area"] - face["area"]
        explaining = sorted(old_hosts.get(face["id"], set()) | new_hosts.get(other["id"], set()))
        translated = (
            abs(area_delta) <= 1e-5
            and math.dist(delta, (0, 0, 0)) > 1e-5
            and _translated_boundary(
                before_geometry, face["id"], after_geometry, other["id"], delta
            )
        )
        if abs(offset) <= 1e-5 and explaining and not translated:
            boundary_changes.append(
                {
                    "face_id": face["id"],
                    "new_face_id": other["id"],
                    "area_delta": round(area_delta, 6),
                    "explaining_feature_ids": explaining,
                }
            )
        elif abs(offset) <= 1e-5 and (abs(area_delta) > 1e-5 or not translated):
            modified.append(
                {
                    "old": compact(face),
                    "new": compact(other),
                    "reason": "boundary change without verified feature adjacency",
                }
            )
        else:
            planar.append(
                {
                    "old": compact(face),
                    "new": compact(other),
                    "normal_offset": round(offset, 6),
                    "tangential_displacement": compact(
                        [d - offset * n for d, n in zip(delta, face["direction"])]
                    ),
                    "area_delta": round(area_delta, 6),
                }
            )
        paired_old.add(i)
        paired_new.add(j)
    removed = [compact(f) for i, f in enumerate(before) if i not in paired_old]
    added = [compact(f) for i, f in enumerate(after) if i not in paired_new]
    changed_region_bbox = _changed_region_bbox(
        unmatched_old, unmatched_new, before_geometry, after_geometry
    )
    return {
        "unchanged_faces": unchanged,
        "changed_region_bbox_mm": changed_region_bbox,
        "planar_deltas": planar[:_MAX_ROWS],
        "planar_deltas_count": len(planar),
        "feature_boundary_changes": boundary_changes[:_MAX_ROWS],
        "feature_boundary_changes_count": len(boundary_changes),
        "unclaimed_face_changes": {
            "modified": modified[:_MAX_ROWS],
            "modified_count": len(modified),
            "removed": removed[:_MAX_ROWS],
            "added": added[:_MAX_ROWS],
            "removed_count": len(removed),
            "added_count": len(added),
        },
        "truncated": any(
            len(rows) > _MAX_ROWS for rows in (planar, removed, added, boundary_changes, modified)
        ),
        "basis": "analytic descriptors (kind, area, centroid and surface parameters); trim contours are not compared",
    }


def _node_count(value):
    if isinstance(value, dict):
        return 1 + sum(_node_count(v) for k, v in value.items() if k != "verdict")
    if isinstance(value, list):
        return 1 + sum(_node_count(v) for v in value)
    return 1


def _bounded(value, budget=1800):
    """A fresh budget per top-level key; every omitted subtree is counted.

    Strings carry explicit character counts when shortened. List/dict omissions
    count immediate entries; a whole omitted subtree counts all of its nodes.
    Measures and small independent sections can never be consumed by features.
    """
    remaining = [budget]

    def visit(item):
        if remaining[0] <= 0:
            return {"omitted": _node_count(item), "unit": "nodes"}
        remaining[0] -= 1
        if isinstance(item, dict):
            out = {}
            entries = [(k, v) for k, v in item.items() if k != "verdict"]
            for i, (key, child) in enumerate(entries):
                if remaining[0] <= 0:
                    out["omitted"] = len(entries) - i
                    out["omitted_unit"] = "fields"
                    break
                out[key] = visit(child)
            return out
        if isinstance(item, list):
            out = []
            for i, child in enumerate(item):
                if i >= _MAX_ROWS or remaining[0] <= 0:
                    out.append({"omitted": len(item) - i, "unit": "items"})
                    break
                out.append(visit(child))
            return out
        if isinstance(item, str) and len(item) > 1000:
            return {"text": item[:1000], "omitted": len(item) - 1000, "unit": "characters"}
        return compact(item)

    return visit(value)


def _caller_changes(changes, before, after):
    out = {}
    for key, item in changes.items():
        if key.startswith("sizes.") or key in {"bottom", "cbore", "spotface", "csink"}:
            out[key] = item
        elif key in {
            "position",
            "location",
            "center",
            "origin",
            "at",
            "axis",
            "direction",
            "normal",
        }:
            if isinstance(item, dict) and all(
                isinstance(item.get(side), list) and len(item[side]) == 3 for side in ("old", "new")
            ):
                out[key] = {
                    side: transform_vector(
                        item[side],
                        source.placement,
                        point=key not in {"axis", "direction", "normal"},
                    )
                    for side, source in (("old", before), ("new", after))
                }
    return out


def _bind_references(value, before, after, side="new"):
    if isinstance(value, dict):
        return {
            key: _bind_references(item, before, after, key if key in {"old", "new"} else side)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_bind_references(item, before, after, side) for item in value]
    if isinstance(value, str):
        source = before if side == "old" else after
        if value in {f["id"] for f in source.document["features"]}:
            return source.bind_id(value)
    return value


def _changed_region_bbox(unmatched_old, unmatched_new, before_geometry, after_geometry):
    """Caller-frame box around every changed, added or removed face, each taken whole.

    None if a changed face cannot be located: a smaller box would be misleading.
    """
    from build123d import CenterOf

    boxes = []
    for rows, geom in ((unmatched_old, before_geometry), (unmatched_new, after_geometry)):
        if geom is None:
            continue
        candidates = None
        for row in rows:
            faces = [geom.mapped_faces[row["id"]]] if row["id"] in geom.mapped_faces else []
            if not faces:
                # Free-form kinds are named differently on each side, so match on size
                # and position; several equal matches are all included.
                if candidates is None:
                    candidates = [
                        (f, f.area, tuple(f.center(CenterOf.MASS))) for f in geom.shape.faces()
                    ]
                faces = [
                    f
                    for f, area, centre in candidates
                    if abs(area - row["area"]) <= 1e-4
                    and math.dist(centre, row["centroid"]) <= 1e-4
                ]
            if not faces:
                return None
            boxes += [f.bounding_box() for f in faces]
    if not boxes:
        return None
    return {
        "min": [round(min(getattr(b.min, k) for b in boxes), 4) or 0.0 for k in "XYZ"],
        "max": [round(max(getattr(b.max, k) for b in boxes), 4) or 0.0 for k in "XYZ"],
    }


def _same_geometry(before, after) -> bool:
    """Edges and mass distribution agree, which face areas and centroids cannot show:
    an oval boss turned on its centre keeps both."""
    if before.source_sha256 == after.source_sha256:
        return True
    a, b = _inertia(before.shape), _inertia(after.shape)
    scale = max(1.0, *(abs(v) for v in a.values()))
    if any(abs(a[k] - b[k]) > 1e-6 * scale for k in a):
        return False
    return _edge_signature(before.shape, seams=False) == _edge_signature(after.shape, seams=False)


def _seams(shape) -> set:
    """Edges where a closed surface meets itself: bookkeeping, not geometry."""
    from build123d_mcp.occt.BRep import BRep_Tool

    return {
        edge
        for face in shape.faces()
        for edge in face.edges()
        if BRep_Tool.IsClosed_s(edge.wrapped, face.wrapped)
    }


def _build_diff_summary(before, after, feature_changes_count: int, fdiff: dict) -> dict:
    old_m, new_m = before.measures, after.measures
    old_vol, new_vol = float(old_m["volume"]), float(new_m["volume"])
    dvol = new_vol - old_vol
    dpct = (dvol / old_vol * 100.0) if abs(old_vol) > 1e-9 else 0.0
    dmin = [round(float(b) - float(a), 6) or 0.0 for a, b in zip(old_m["min"], new_m["min"])]
    dmax = [round(float(b) - float(a), 6) or 0.0 for a, b in zip(old_m["max"], new_m["max"])]
    old_dims = [float(b) - float(a) for a, b in zip(old_m["min"], old_m["max"])]
    new_dims = [float(b) - float(a) for a, b in zip(new_m["min"], new_m["max"])]
    ddims = [round(b - a, 6) or 0.0 for a, b in zip(old_dims, new_dims)]

    old_betti = _betti(before.shape) if before is not None and before.shape is not None else {}
    new_betti = _betti(after.shape) if after is not None and after.shape is not None else {}
    old_solids = old_betti.get("solids")
    new_solids = new_betti.get("solids")
    d_solids = (
        int(new_solids) - int(old_solids)
        if isinstance(old_solids, int) and isinstance(new_solids, int)
        else None
    )
    old_open = old_betti.get("through_openings")
    new_open = new_betti.get("through_openings")
    d_open = (
        int(new_open) - int(old_open)
        if isinstance(old_open, int) and isinstance(new_open, int)
        else None
    )
    unclaimed = fdiff.get("unclaimed_face_changes") or {}
    no_face_deltas = (
        fdiff.get("planar_deltas_count", 0) == 0
        and fdiff.get("feature_boundary_changes_count", 0) == 0
        and unclaimed.get("modified_count", 0) == 0
        and unclaimed.get("removed_count", 0) == 0
        and unclaimed.get("added_count", 0) == 0
    )
    vol_tol = max(1e-3, abs(old_vol) * 1e-6)
    bbox_max_shift = max(abs(x) for x in (*dmin, *dmax)) if dmin and dmax else 0.0
    unchanged = bool(
        feature_changes_count == 0
        and no_face_deltas
        and abs(dvol) <= vol_tol
        and bbox_max_shift <= 1e-3
        and (d_solids in (0, None))
        and (d_open in (0, None))
        and _same_geometry(before, after)
    )
    out = {
        "unchanged": unchanged,
        "delta_volume_mm3": round(dvol, 6) or 0.0,
        "delta_volume_pct": round(dpct, 6) or 0.0,
        "delta_area_mm2": round(float(new_m["area"]) - float(old_m["area"]), 6) or 0.0,
        "delta_faces": int(new_m["faces"]) - int(old_m["faces"]),
        "delta_solids": d_solids,
        "delta_through_openings": d_open,
        "delta_bbox_min_mm": dmin,
        "delta_bbox_max_mm": dmax,
        "delta_dimensions_mm": ddims,
        "changed_region_bbox_mm": None if unchanged else fdiff.get("changed_region_bbox_mm"),
    }
    if not unchanged and feature_changes_count == 0 and no_face_deltas:
        out["note"] = (
            "The shape changed although every face kept its area and centre, so no face is "
            "listed: compare renders, or the volume of a boolean difference."
        )
    return out


def diff_step(session, old: str, new: str, render: bool = False) -> str | dict:
    """Compare STEP paths or session objects with specify-pmi and analytic faces.

    Reports adapted/orphaned/new features plus bare plane offsets and tangential
    moves. Counts are exact; expanded lists are bounded. render=True includes
    specify-pmi's before/after picture from the same comparison. A registered name
    wins over an identical path string. matching_tie warns that a symmetric part
    fits more than one way, so old/new pairs are a choice. Feature ids include their STEP digest.
    The picture adds little time next to recognition, but neither has its own
    deadline: a part whose recognition is very slow can exhaust the worker
    budget and lose the session, with or without render.
    """
    try:
        from specify_pmi import api

        before = resolve_analysis(session, old)
        after = resolve_analysis(session, new)
        # The CLI's width: before and after side by side, 900 px each.
        comparison = api.diff(before.loaded, after.loaded, image_width=1824 if render else None)
        report = comparison["report"]
        report["measures"] = {"old": before.measures, "new": after.measures}
        for feature in report.get("features", []):
            if "changes" in feature:
                feature["changes"] = _caller_changes(feature["changes"], before, after)
            source = after if feature.get("class") == "new" else before
            if isinstance(feature.get("at"), list):
                feature["at"] = transform_vector(feature["at"], source.placement, point=True)
            old_feature = next(
                (f for f in before.document["features"] if f["id"] == feature.get("old")), None
            )
            new_feature = next(
                (f for f in after.document["features"] if f["id"] == feature.get("new")), None
            )
            if old_feature and new_feature:
                for field in ("location", "axis"):
                    a, b = old_feature["record"].get(field), new_feature["record"].get(field)
                    if isinstance(a, list) and isinstance(b, list) and math.dist(a, b) > 1e-5:
                        feature.setdefault("changes", {})["caller." + field] = {"old": a, "new": b}
        # place is upstream's product-frame prose; omit it when placement is
        # non-identity rather than returning misleading caller-frame labels.
        identity = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0]]
        if before.placement != identity or after.placement != identity:
            for feature in report.get("features", []):
                feature.pop("place", None)
        # Exclude PMI workflow prose/answers: they are not CAD edit acceptance
        # criteria. Keep structural feature changes, measures and PMI facts.
        result = {
            key: _bounded(_bind_references(report[key], before, after))
            for key in ("features", "measures", "pmi")
            if key in report
        }
        if report.get("frame_tie"):
            # Not upstream's own note: it names product-frame axes, like place.
            result["matching_tie"] = (
                "Another orientation of the part fits equally well, so these old/new pairs "
                "are one choice of several."
            )
        result["feature_changes_count"] = len(report.get("features", []))
        shown = sum("class" in f for f in result.get("features", []))
        if shown != result["feature_changes_count"]:
            result["features_truncated"] = {
                "shown": shown,
                "total": result["feature_changes_count"],
            }
        fdiff = face_diff(before.document, after.document, report, before, after)
        result.update(fdiff)
        summary = _build_diff_summary(before, after, result["feature_changes_count"], fdiff)
        result["unchanged"] = summary["unchanged"]
        result["summary"] = summary
        if summary["unchanged"]:
            result["changed_region_bbox_mm"] = None
        text = json.dumps(result, separators=(",", ":"))
        if render:
            return {"report": text, "png": comparison["image"]}
        return text
    except Exception as exc:
        error = json.dumps({"error": f"{type(exc).__name__}: {exc}"[:1500]})
        return {"report": error} if render else error
