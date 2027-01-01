"""Filtered, largest-first analytic surface and coaxial bore/boss stack inspection."""

from __future__ import annotations

import json
import math
import os
from typing import Any

from build123d_mcp.selection import _descriptor
from build123d_mcp.tools._paths import check_input_size, safe_input_path
from build123d_mcp.tools._recognition import _instance_geometry, session_cache
from build123d_mcp.tools.measure import _resolve_shape

_ALL_KINDS = ("cylinder", "cone", "torus", "sphere", "plane", "bspline")
_KIND_ALIASES = {
    "cyl": "cylinder",
    "cylinders": "cylinder",
    "cylinder": "cylinder",
    "cones": "cone",
    "cone": "cone",
    "tori": "torus",
    "toruses": "torus",
    "torus": "torus",
    "spheres": "sphere",
    "sphere": "sphere",
    "planes": "plane",
    "plane": "plane",
    "bsplines": "bspline",
    "bsplinesurface": "bspline",
    "bspline": "bspline",
    "nurbs": "bspline",
    "freeform": "bspline",
}
_HARD_LIMIT = 500
_MAX_BYTES = 32_000


def _parse_kinds(kinds: str | list[str] | tuple[str, ...]) -> set[str]:
    if isinstance(kinds, (list, tuple)):
        tokens = [str(k).strip().lower() for k in kinds if str(k).strip()]
    else:
        tokens = [k.strip().lower() for k in str(kinds).split(",") if k.strip()]
    if not tokens or "all" in tokens:
        return set(_ALL_KINDS) | {"other"}
    if tokens == ["curved"]:
        return {"cylinder", "cone", "torus", "sphere"}
    out: set[str] = set()
    for tok in tokens:
        if tok == "curved":
            out.update({"cylinder", "cone", "torus", "sphere"})
            continue
        if tok == "other":
            out.add("other")
            continue
        mapped = _KIND_ALIASES.get(tok.replace("_", "").replace("-", ""))
        if mapped is None:
            raise ValueError(
                f"unknown surface kind {tok!r}; choose from cylinder, cone, torus, sphere, "
                "plane, bspline, curved, all"
            )
        out.add(mapped)
    return out


def _vec3(v: Any) -> tuple[float, float, float]:
    return (float(v[0]), float(v[1]), float(v[2]))


def _parse_near(
    near: str | list[float] | tuple[float, ...] | None,
) -> tuple[float, float, float] | None:
    if near is None or near == "":
        return None
    parts: list[Any]
    if isinstance(near, str):
        parts = [p.strip() for p in near.split(",") if p.strip()]
    elif isinstance(near, (list, tuple)):
        parts = list(near)
    else:
        raise ValueError("near must be 'x,y,z' or [x, y, z]")
    if len(parts) != 3:
        raise ValueError("near must have exactly 3 coordinates (x, y, z)")
    try:
        coords = (float(parts[0]), float(parts[1]), float(parts[2]))
    except (TypeError, ValueError):
        raise ValueError(f"near must be three numbers 'x,y,z', got {near!r}") from None
    if not all(math.isfinite(c) for c in coords):
        raise ValueError("near coordinates must be finite")
    return coords


def _canonical_axis(direction: tuple[float, float, float]) -> tuple[float, float, float]:
    """Canonicalize an undirected rotational axis so its dominant component is positive."""
    ax, ay, az = direction
    norm = math.sqrt(ax * ax + ay * ay + az * az)
    if norm <= 0:
        return (0.0, 0.0, 1.0)
    ux, uy, uz = ax / norm, ay / norm, az / norm
    # Prefer +Z, then +Y, then +X for clean world-coordinate axial spans; otherwise dominant axis > 0.
    # Rounded so numerical noise cannot flip one of two coaxial faces at exactly 45 degrees.
    dominant = max((round(abs(ux), 6), 0), (round(abs(uy), 6), 1), (round(abs(uz), 6), 2))[1]
    val = (ux, uy, uz)[dominant]
    if val < -1e-12 or (abs(val) <= 1e-12 and (uz < 0 or (uz == 0 and (uy < 0 or ux < 0)))):
        return (-ux, -uy, -uz)
    return (ux, uy, uz)


def _dot(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _sub(
    a: tuple[float, float, float], b: tuple[float, float, float]
) -> tuple[float, float, float]:
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _norm(v: tuple[float, float, float]) -> float:
    return math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])


def _perp_origin(
    origin: tuple[float, float, float], axis: tuple[float, float, float]
) -> tuple[float, float, float]:
    """Foot of perpendicular from world origin (0,0,0) onto the line (origin, axis)."""
    proj = _dot(origin, axis)
    return (
        origin[0] - proj * axis[0],
        origin[1] - proj * axis[1],
        origin[2] - proj * axis[2],
    )


def _sample_boundary_points(face: Any) -> list[tuple[float, float, float]]:
    pts: list[tuple[float, float, float]] = []
    for v in face.vertices():
        pts.append((float(v.X), float(v.Y), float(v.Z)))
    for edge in face.edges():
        for t in (0.0, 0.25, 0.5, 0.75, 1.0):
            try:
                p = edge.position_at(t)
                pts.append((float(p.X), float(p.Y), float(p.Z)))
            except Exception:
                continue
    if not pts:
        bb = face.bounding_box()
        pts.extend(
            [
                (float(bb.min.X), float(bb.min.Y), float(bb.min.Z)),
                (float(bb.max.X), float(bb.max.Y), float(bb.max.Z)),
            ]
        )
    return pts


def _curved_sense(
    face: Any,
    kind: str,
    origin: tuple[float, float, float],
    axis: tuple[float, float, float],
    major_radius: float = 0.0,
) -> str:
    """Classify curved analytic face as 'concave' (internal bore/fillet) or 'convex' (boss/round)."""
    for uv in ((0.5, 0.5), (0.37, 0.63), (0.61, 0.41)):
        try:
            p_vec = face.position_at(uv[0], uv[1])
            n_vec = face.normal_at(p_vec)
            p = (float(p_vec.X), float(p_vec.Y), float(p_vec.Z))
            n = (float(n_vec.X), float(n_vec.Y), float(n_vec.Z))
        except Exception:
            continue
        rel = _sub(p, origin)
        if kind in {"cylinder", "cone"}:
            along = _dot(rel, axis)
            radial = (
                rel[0] - along * axis[0],
                rel[1] - along * axis[1],
                rel[2] - along * axis[2],
            )
        elif kind == "sphere":
            radial = rel
        elif kind == "torus":
            along = _dot(rel, axis)
            in_plane = (
                rel[0] - along * axis[0],
                rel[1] - along * axis[1],
                rel[2] - along * axis[2],
            )
            plen = _norm(in_plane)
            if plen <= 1e-9:
                continue
            ring = (
                origin[0] + major_radius * in_plane[0] / plen,
                origin[1] + major_radius * in_plane[1] / plen,
                origin[2] + major_radius * in_plane[2] / plen,
            )
            radial = _sub(p, ring)
        else:
            return "freeform"
        if _norm(radial) <= 1e-9:
            continue
        dot = _dot(n, radial)
        if abs(dot) > 1e-9:
            return "convex" if dot > 0 else "concave"
    return "unknown"


def _round_vec(v: tuple[float, float, float] | list[float], ndigits: int = 4) -> list[float]:
    return [round(float(x), ndigits) or 0.0 for x in v]


def _resolve_target_shape(session: Any, target: str = "") -> Any:
    if not target or (session is not None and target in getattr(session, "objects", {})):
        return _resolve_shape(session, target)
    path = safe_input_path(target)
    check_input_size(path, "cad")
    ext = os.path.splitext(path)[1].lower()
    if ext not in {".step", ".stp"}:
        raise ValueError("target must be a registered object name or a .step/.stp path")
    if session is not None:
        import hashlib

        with open(path, "rb") as stream:
            data = stream.read()
        digest = hashlib.sha256(data).hexdigest()
        cache = session_cache(session)
        if digest in cache:
            cache.move_to_end(digest)
            return cache[digest].shape
        try:
            shape, _placement = _instance_geometry(data)
            return shape
        except Exception:
            pass
    from build123d import import_step

    return import_step(path)


def _build_coaxial_stacks(
    rows: list[tuple[dict[str, Any], tuple[float, float, float], tuple[float, float, float]]],
) -> list[dict[str, Any]]:
    """Group coaxial cylinders and cones into axial stacks (stepped bores / stepped shafts).

    Each row comes with its unrounded axis and origin: the displayed four decimals
    are too coarse to recognise a shared axis on a tilted part.
    """
    groups: list[dict[str, Any]] = []
    for row, axis, foot in rows:
        placed = False
        for grp in groups:
            g_axis = grp["_axis"]
            g_foot = grp["_foot"]
            if abs(_dot(axis, g_axis)) >= 1.0 - 1e-5 and _norm(_sub(foot, g_foot)) <= 1e-2:
                grp["steps"].append(row)
                placed = True
                break
        if not placed:
            groups.append({"_axis": axis, "_foot": foot, "steps": [row]})

    stacks: list[dict[str, Any]] = []
    for grp in groups:
        steps = sorted(grp["steps"], key=lambda r: (r["axial_span"][0], r["axial_span"][1]))
        if len(steps) < 2:
            continue
        senses = sorted({s["sense"] for s in steps})
        diams = [
            s["diameter"]
            if "diameter" in s
            else max(s.get("diameter_range", [2.0 * s.get("radius", 0.0)]))
            for s in steps
        ]
        span_min = min(s["axial_span"][0] for s in steps)
        span_max = max(s["axial_span"][1] for s in steps)
        compact_steps = []
        for s in steps:
            entry: dict[str, Any] = {
                "kind": s["kind"],
                "sense": s["sense"],
                "axial_span": s["axial_span"],
                "length": s["length"],
                "area": s["area"],
                "centroid": s["centroid"],
                "descriptor": s["descriptor"],
            }
            if "diameter" in s:
                entry["diameter"] = s["diameter"]
                entry["radius"] = s["radius"]
            if "diameter_range" in s:
                entry["diameter_range"] = s["diameter_range"]
                entry["semi_angle_deg"] = s["semi_angle_deg"]
            compact_steps.append(entry)
        stacks.append(
            {
                "axis": _round_vec(grp["_axis"], 4),
                "axis_origin": _round_vec(grp["_foot"], 4),
                "step_count": len(steps),
                "senses": senses,
                "max_diameter": round(max(diams), 4),
                "min_diameter": round(min(diams), 4),
                "total_axial_span": [round(span_min, 4), round(span_max, 4)],
                "total_length": round(span_max - span_min, 4),
                "steps": compact_steps,
            }
        )
    stacks.sort(key=lambda st: (-st["max_diameter"], -st["step_count"]))
    return stacks


def inspect_surfaces_data(
    shape: Any,
    *,
    kinds: str | list[str] | tuple[str, ...] = "cylinder,cone,torus,plane",
    min_radius: float = 0.0,
    min_area: float = 0.0,
    sense: str = "",
    near: str | list[float] | tuple[float, ...] | None = None,
    near_radius: float = 0.0,
    stacks: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> dict[str, Any]:
    """Inspect analytic/freeform faces of a build123d Shape, sorted largest-radius then area first."""
    from build123d import Vertex

    wanted_kinds = _parse_kinds(kinds)
    sense_norm = sense.strip().lower()
    if sense_norm not in {"", "concave", "convex", "planar"}:
        raise ValueError("sense must be '', 'concave', 'convex', or 'planar'")
    if not math.isfinite(min_radius) or min_radius < 0:
        raise ValueError("min_radius must be finite and >= 0")
    if not math.isfinite(min_area) or min_area < 0:
        raise ValueError("min_area must be finite and >= 0")
    near_pt = _parse_near(near)
    if not math.isfinite(near_radius) or near_radius < 0:
        raise ValueError("near_radius must be finite and >= 0")
    if near_pt is not None and near_radius <= 0:
        raise ValueError("near_radius must be > 0 when near is provided")
    if near_pt is None and near_radius > 0:
        raise ValueError("near_radius needs near='x,y,z'")
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
        raise ValueError("limit must be an integer >= 0 (0 = up to 500)")
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        raise ValueError("offset must be 0 or more")
    eff_limit = _HARD_LIMIT if limit == 0 else min(limit, _HARD_LIMIT)

    near_vertex = Vertex(*near_pt) if near_pt is not None else None

    rows: list[tuple[float, float, dict[str, Any]]] = []
    coaxial = []
    for face in shape.faces():
        desc = _descriptor(face)
        raw_kind = desc["kind"]
        norm_kind = raw_kind if raw_kind in _ALL_KINDS else "other"
        if norm_kind not in wanted_kinds:
            continue
        area = float(desc["area"])
        if area < min_area:
            continue

        if near_vertex is not None and near_pt is not None:
            c = desc["centroid"]
            cdist = math.dist(c, near_pt)
            if cdist > near_radius:
                try:
                    fdist = float(near_vertex.distance_to(face))
                except Exception:
                    fdist = cdist
                if fdist > near_radius:
                    continue

        bb = face.bounding_box()
        row: dict[str, Any] = {
            "kind": raw_kind,
            "area": round(area, 4),
            "centroid": _round_vec(desc["centroid"], 4),
            "bbox": {
                "min": _round_vec((bb.min.X, bb.min.Y, bb.min.Z), 4),
                "max": _round_vec((bb.max.X, bb.max.Y, bb.max.Z), 4),
            },
        }

        sort_radius = 0.0
        face_sense = "freeform"
        if raw_kind == "plane":
            face_sense = "planar"
            normal = _vec3(desc["direction"])
            row["sense"] = face_sense
            row["normal"] = _round_vec(normal, 4)
            row["offset"] = round(_dot(normal, _vec3(desc["centroid"])), 4)
        elif raw_kind == "cylinder":
            radius = float(desc["radius"])
            sort_radius = radius
            axis = _canonical_axis(_vec3(desc["direction"]))
            raw_origin = _vec3(desc["origin"])
            foot = _perp_origin(raw_origin, axis)
            face_sense = _curved_sense(face, "cylinder", foot, axis)
            pts = _sample_boundary_points(face)
            projs = [_dot(p, axis) for p in pts]
            s_min, s_max = min(projs), max(projs)
            row.update(
                {
                    "sense": face_sense,
                    "radius": round(radius, 4),
                    "diameter": round(2.0 * radius, 4),
                    "axis": _round_vec(axis, 4),
                    "axis_origin": _round_vec(foot, 4),
                    "axial_span": [round(s_min, 4), round(s_max, 4)],
                    "length": round(s_max - s_min, 4),
                }
            )
        elif raw_kind == "cone":
            axis = _canonical_axis(_vec3(desc["direction"]))
            raw_origin = _vec3(desc["origin"])
            foot = _perp_origin(raw_origin, axis)
            face_sense = _curved_sense(face, "cone", raw_origin, axis)
            pts = _sample_boundary_points(face)
            projs = [_dot(p, axis) for p in pts]
            radii = []
            for p in pts:
                rel = _sub(p, foot)
                along = _dot(rel, axis)
                rad_vec = (
                    rel[0] - along * axis[0],
                    rel[1] - along * axis[1],
                    rel[2] - along * axis[2],
                )
                radii.append(_norm(rad_vec))
            r_min = min(radii) if radii else float(desc["radius"])
            r_max = max(radii) if radii else float(desc["radius"])
            sort_radius = r_max
            s_min, s_max = min(projs), max(projs)
            row.update(
                {
                    "sense": face_sense,
                    "radius": round(r_max, 4),
                    "diameter_range": [round(2.0 * r_min, 4), round(2.0 * r_max, 4)],
                    "semi_angle_deg": round(abs(math.degrees(float(desc["semi_angle"]))), 3),
                    "axis": _round_vec(axis, 4),
                    "axis_origin": _round_vec(foot, 4),
                    "axial_span": [round(s_min, 4), round(s_max, 4)],
                    "length": round(s_max - s_min, 4),
                }
            )
        elif raw_kind == "torus":
            major_r = float(desc["major_radius"])
            minor_r = float(desc["minor_radius"])
            sort_radius = major_r
            axis = _canonical_axis(_vec3(desc["direction"]))
            raw_origin = _vec3(desc["origin"])
            face_sense = _curved_sense(face, "torus", raw_origin, axis, major_radius=major_r)
            row.update(
                {
                    "sense": face_sense,
                    "major_radius": round(major_r, 4),
                    "minor_radius": round(minor_r, 4),
                    "radius": round(minor_r, 4),
                    "axis": _round_vec(axis, 4),
                    "center": _round_vec(raw_origin, 4),
                }
            )
        elif raw_kind == "sphere":
            radius = float(desc["radius"])
            sort_radius = radius
            raw_origin = _vec3(desc["origin"])
            face_sense = _curved_sense(face, "sphere", raw_origin, (0.0, 0.0, 1.0))
            row.update(
                {
                    "sense": face_sense,
                    "radius": round(radius, 4),
                    "diameter": round(2.0 * radius, 4),
                    "center": _round_vec(raw_origin, 4),
                }
            )
        else:
            row["sense"] = face_sense

        if min_radius > 0.0 and sort_radius < min_radius:
            continue
        if sense_norm and row["sense"] != sense_norm:
            continue

        row["descriptor"] = desc
        rows.append((sort_radius, area, row))
        if raw_kind in {"cylinder", "cone"}:
            coaxial.append((row, axis, foot))

    # Largest primary radius first, then largest area first (partup#319 ordering).
    rows.sort(key=lambda item: (-item[0], -item[1]))
    all_rows = [item[2] for item in rows]
    returned = all_rows[offset : offset + eff_limit]
    end = offset + len(returned)
    out: dict[str, Any] = {
        "matched": len(all_rows),
        "returned": len(returned),
        "truncated": end < len(all_rows),
        "surfaces": returned,
    }
    if end < len(all_rows):
        out["next_offset"] = end
    if stacks:
        out["coaxial_stacks"] = _build_coaxial_stacks(coaxial)
    return out


def _fit(rows: list[dict[str, Any]], max_bytes: int) -> list[dict[str, Any]]:
    """Leading rows within max_bytes, always at least one."""
    size = 0
    for count, row in enumerate(rows):
        size += len(json.dumps(row, separators=(",", ":"))) + 1
        if size > max_bytes and count:
            return rows[:count]
    return rows


def _bound_output(data: dict[str, Any], offset: int) -> None:
    """Keep the reply near _MAX_BYTES, stating what was left out."""
    stacks = data.get("coaxial_stacks")
    budget = _MAX_BYTES
    if stacks:
        budget //= 2
        kept = _fit(stacks, budget)
        steps = _fit(kept[0]["steps"], budget)
        if len(steps) < len(kept[0]["steps"]):
            kept = [
                {**kept[0], "steps": steps, "steps_omitted": kept[0]["step_count"] - len(steps)}
            ]
        if len(kept) < len(stacks):
            data["coaxial_stacks_omitted"] = len(stacks) - len(kept)
        data["coaxial_stacks"] = kept
    surfaces = _fit(data["surfaces"], budget)
    if len(surfaces) < len(data["surfaces"]):
        data.update(
            surfaces=surfaces,
            returned=len(surfaces),
            truncated=True,
            next_offset=offset + len(surfaces),
        )


def inspect_surfaces(
    session: Any,
    target: str = "",
    kinds: str = "cylinder,cone,torus,plane",
    min_radius: float = 0.0,
    min_area: float = 0.0,
    sense: str = "",
    near: str = "",
    near_radius: float = 0.0,
    stacks: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> str:
    """MCP tool entrypoint: inspect filtered analytic surfaces sorted largest-first."""
    try:
        shape = _resolve_target_shape(session, target)
        data = inspect_surfaces_data(
            shape,
            kinds=kinds,
            min_radius=min_radius,
            min_area=min_area,
            sense=sense,
            near=near or None,
            near_radius=near_radius,
            stacks=stacks,
            limit=limit,
            offset=offset,
        )
        _bound_output(data, offset)
        return json.dumps(data, separators=(",", ":"))
    except Exception as exc:
        return json.dumps({"error": f"{type(exc).__name__}: {exc}"[:1500]})
