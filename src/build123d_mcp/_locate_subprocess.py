"""Out-of-process defect locator for ``locate_gate_defects`` (see tools/locate.py).

Run as ``python -m build123d_mcp._locate_subprocess <in.step> <out.json> [budget_s]``.
Imports the STEP, runs the same checks the validity gate uses, and writes a JSON list
of defects **with 3D coordinates** — so the agent can repair a specific edge/face
instead of guessing blindly (the validate/export gate reports only counts).
``budget_s`` is the wall-clock the parent will wait before killing us; the mesh
checks bound themselves below it so a slow check returns a per-check error instead
of losing every defect the cheap checks already found.

Why a subprocess: the mesh non-manifold check tessellates (OCC ``BRepMesh``, an
un-interruptible native call that can run for minutes on a complex part). The
worker is a daemon, so — like the export gate and the render fix — this runs as a
real ``subprocess.run`` the parent hard-bounds, never blocking/SIGKILLing the
worker. The B-rep checks (BRepCheck, edge→face map) are cheap and run here too.
"""

import json
import math
import sys
import time
from typing import cast

# Base triangle budget for the vertex-deflection exact pass. The wall-clock bound
# comes from the caller's deadline (the parent's own subprocess budget, less the
# margin below); with no deadline the gate applies its own _GATE_MESH_BUDGET_S.
# Either way the deadline is finite, which is what activates the gate's finer-rung
# triangle ceiling — so the same bounds apply when process creation is unavailable
# and collect_defects() runs in-process.
_VERTEX_DEFLECTION_MAX_TRIS = 300_000

# Wall-clock reserved out of the parent's budget for importing the STEP and writing
# the JSON, so we finish reporting before the parent's hard kill lands.
_OUTPUT_MARGIN_S = 5.0
# A native OCC mesh call cannot be interrupted in-process. Do not start another
# one when only output/teardown-scale time remains before the caller's deadline.
_MESH_START_MIN_S = 5.0


def _require_mesh_budget(deadline: float | None, operation: str) -> None:
    if deadline is not None and deadline - time.monotonic() < _MESH_START_MIN_S:
        raise RuntimeError(
            f"not enough time remains to start {operation} safely — "
            "skipped, other locators still ran"
        )


def _domain_overrun(
    surface_bounds: tuple[float, float, float, float],
    trim_bounds: tuple[float, float, float, float],
    tolerance: float = 1e-9,
) -> dict[str, float]:
    """Return how far a face trim lies outside its finite surface domain."""
    su0, su1, sv0, sv1 = surface_bounds
    tu0, tu1, tv0, tv1 = trim_bounds
    values = {
        "u_below": max(0.0, su0 - tu0),
        "u_above": max(0.0, tu1 - su1),
        "v_below": max(0.0, sv0 - tv0),
        "v_above": max(0.0, tv1 - sv1),
    }
    return {key: value for key, value in values.items() if value > tolerance}


def _near_tangent_circle_pairs(circles: list[dict], tolerance_mm: float = 0.05) -> list[dict]:
    """Find coplanar circle pairs whose radii are nearly tangent."""
    out = []
    for pos, first in enumerate(circles):
        for second in circles[pos + 1 :]:
            a1 = first["axis"]
            a2 = second["axis"]
            alignment = abs(sum(a * b for a, b in zip(a1, a2, strict=True)))
            if alignment < 0.999:
                continue
            delta = tuple(b - a for a, b in zip(first["center"], second["center"], strict=True))
            plane_separation = abs(sum(d * a for d, a in zip(delta, a1, strict=True)))
            if plane_separation > tolerance_mm:
                continue
            center_distance = math.sqrt(sum(d * d for d in delta))
            if center_distance <= tolerance_mm:
                continue
            external = abs(center_distance - (first["radius"] + second["radius"]))
            internal = abs(center_distance - abs(first["radius"] - second["radius"]))
            mode, residual = min(
                (("external", external), ("internal", internal)), key=lambda item: item[1]
            )
            if residual <= tolerance_mm:
                out.append(
                    {
                        "edge_indices": [first["edge_index"], second["edge_index"]],
                        "mode": mode,
                        "center_distance_mm": round(center_distance, 9),
                        "tangency_residual_mm": round(residual, 9),
                    }
                )
    return out


def _face_geometry_diagnostics(face) -> dict:
    """Compact generic evidence for repairing one malformed/fragile face."""
    from build123d_mcp._ocp_compat import to_edge, to_face
    from build123d_mcp.occt.BRep import BRep_Tool
    from build123d_mcp.occt.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
    from build123d_mcp.occt.BRepGProp import BRepGProp
    from build123d_mcp.occt.BRepTools import BRepTools
    from build123d_mcp.occt.GProp import GProp_GProps
    from build123d_mcp.occt.TopAbs import TopAbs_EDGE
    from build123d_mcp.occt.TopExp import TopExp_Explorer

    typed_face = to_face(face)
    details: dict = {
        "surface": str(BRepAdaptor_Surface(typed_face).GetType())
        .split(".")[-1]
        .replace("GeomAbs_", "")
    }
    try:
        surface = BRep_Tool.Surface_s(typed_face)
        surface_bounds = cast(
            tuple[float, float, float, float], tuple(float(value) for value in surface.Bounds())
        )
        trim_bounds = cast(
            tuple[float, float, float, float],
            tuple(float(value) for value in BRepTools.UVBounds_s(typed_face)),
        )
        if all(math.isfinite(value) for value in surface_bounds + trim_bounds):
            details["surface_uv_domain"] = [round(value, 9) for value in surface_bounds]
            details["trim_uv_bounds"] = [round(value, 9) for value in trim_bounds]
            overrun = _domain_overrun(surface_bounds, trim_bounds)
            if overrun:
                details["trim_outside_surface_domain"] = {
                    key: round(value, 9) for key, value in overrun.items()
                }
    except Exception:  # noqa: BLE001 - diagnostics are best effort
        pass

    edges = []
    circles = []
    explorer = TopExp_Explorer(typed_face, TopAbs_EDGE)
    edge_index = -1
    while explorer.More():
        edge_index += 1
        edge = to_edge(explorer.Current())
        try:
            adaptor = BRepAdaptor_Curve(edge)
            props = GProp_GProps()
            BRepGProp.LinearProperties_s(edge, props)
            start = adaptor.Value(adaptor.FirstParameter())
            end = adaptor.Value(adaptor.LastParameter())
            item = {
                "edge_index": edge_index,
                "curve": str(adaptor.GetType()).split(".")[-1].replace("GeomAbs_", ""),
                "length_mm": round(props.Mass(), 6),
                "start": [round(start.X(), 6), round(start.Y(), 6), round(start.Z(), 6)],
                "end": [round(end.X(), 6), round(end.Y(), 6), round(end.Z(), 6)],
            }
            try:
                circle = adaptor.Circle()
                center = circle.Location()
                axis = circle.Axis().Direction()
                radius = float(circle.Radius())
                center_coords = (float(center.X()), float(center.Y()), float(center.Z()))
                axis_coords = (float(axis.X()), float(axis.Y()), float(axis.Z()))
                circle_item = {
                    "edge_index": edge_index,
                    "radius": radius,
                    "center": center_coords,
                    "axis": axis_coords,
                }
                item["radius_mm"] = round(radius, 9)
                item["center"] = [round(value, 6) for value in center_coords]
                circles.append(circle_item)
            except Exception:  # noqa: BLE001 - only circular curves expose Circle()
                pass
            edges.append(item)
        except Exception:  # noqa: BLE001 - keep other face evidence
            pass
        explorer.Next()
    if edges:
        details["edge_profile"] = edges
    tangencies = _near_tangent_circle_pairs(circles)
    if tangencies:
        details["near_tangent_circle_pairs"] = tangencies
    return details


def _brep_invalid_faces(solid) -> list:
    """BRepCheck-invalid faces, each with face index, center, surface type, status."""
    from build123d_mcp._ocp_compat import to_face
    from build123d_mcp.occt.BRepAdaptor import BRepAdaptor_Surface
    from build123d_mcp.occt.BRepCheck import BRepCheck_Analyzer
    from build123d_mcp.occt.BRepGProp import BRepGProp
    from build123d_mcp.occt.GProp import GProp_GProps
    from build123d_mcp.occt.TopAbs import TopAbs_FACE
    from build123d_mcp.occt.TopExp import TopExp_Explorer

    a = BRepCheck_Analyzer(solid)
    out = []
    e = TopExp_Explorer(solid, TopAbs_FACE)
    idx = -1
    while e.More():
        idx += 1
        f = to_face(e.Current())
        if not a.IsValid(f):
            g = GProp_GProps()
            BRepGProp.SurfaceProperties_s(f, g)
            c = g.CentreOfMass()
            try:
                status = [str(s).split(".")[-1] for s in a.Result(f).Status()]
            except Exception:  # noqa: BLE001 - status is best-effort detail
                status = []
            surf = str(BRepAdaptor_Surface(f).GetType()).split(".")[-1].replace("GeomAbs_", "")
            out.append(
                {
                    "kind": "brep_invalid_face",
                    "face_index": idx,
                    "where": [round(c.X(), 3), round(c.Y(), 3), round(c.Z(), 3)],
                    "surface": surf,
                    "status": status,
                    "hint": (
                        "malformed face — remove/replace this local face explicitly in "
                        "execute() or rebuild the patch"
                    ),
                    "geometry_diagnostics": _face_geometry_diagnostics(f),
                }
            )
        e.Next()
    return out


def _brep_edge_defects(solid) -> list:
    """Open (1-face) and non-manifold (>2-face) B-rep edges, with edge midpoint."""
    from build123d_mcp._ocp_compat import (
        IndexedDataMapOfShapeListOfShape,
        to_edge,
    )
    from build123d_mcp.occt.BRep import BRep_Tool
    from build123d_mcp.occt.BRepGProp import BRepGProp
    from build123d_mcp.occt.GProp import GProp_GProps
    from build123d_mcp.occt.TopAbs import TopAbs_EDGE, TopAbs_FACE
    from build123d_mcp.occt.TopExp import TopExp

    m = IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(solid, TopAbs_EDGE, TopAbs_FACE, m)
    out = []
    for i in range(1, m.Extent() + 1):
        edge = to_edge(m.FindKey(i))
        if BRep_Tool.Degenerated_s(edge):  # seam/pole edges aren't boundaries
            continue
        faces = m.FindFromIndex(i).Extent()
        if faces != 1 and faces <= 2:  # 0 = free wire (PMI); 2 = manifold
            continue
        g = GProp_GProps()
        BRepGProp.LinearProperties_s(edge, g)
        c = g.CentreOfMass()
        if faces == 1:
            kind = "open_edge"
            hint = "open boundary — an unsewn or missing face; sew the shell or add the face"
        else:
            kind = "nonmanifold_edge"
            hint = (
                "edge shared by 3+ faces — a self-touch / coincident face from a boolean; "
                "cut a thin relief here or redo the cut"
            )
        out.append(
            {
                "kind": kind,
                "where": [round(c.X(), 3), round(c.Y(), 3), round(c.Z(), 3)],
                "faces_incident": faces,
                "hint": hint,
            }
        )
    return out


def _weld(shape, deadline: float | None = None) -> tuple[list, dict]:
    """Tessellate and coordinate-weld (exactly as the gate's mesh check). Returns
    ``(welded_tris, coord)`` where welded_tris is a list of (a, b, c) welded-node
    triangles and coord maps a welded node to a representative (x, y, z)."""
    bb = shape.bounding_box()
    diag = math.dist((bb.min.X, bb.min.Y, bb.min.Z), (bb.max.X, bb.max.Y, bb.max.Z))
    if diag <= 0:
        return [], {}
    _require_mesh_budget(deadline, "the welded-mesh locator")
    from build123d_mcp._ocp_compat import tessellate
    from build123d_mcp.tools.validate import _WELD_TOLERANCE

    verts, tris = tessellate(shape, max(diag * 1e-3, 1e-4))
    if not verts or not tris:
        return [], {}
    q = _WELD_TOLERANCE
    remap: list[int] = []
    keys: dict = {}
    coord: dict = {}  # welded index -> representative (x, y, z)
    for v in verts:
        k = (round(v.X / q), round(v.Y / q), round(v.Z / q))
        wi = keys.setdefault(k, len(keys))
        remap.append(wi)
        coord.setdefault(wi, (v.X, v.Y, v.Z))
    welded = []
    for t in tris:
        a, b, c = remap[t[0]], remap[t[1]], remap[t[2]]
        if len({a, b, c}) == 3:  # drop degenerate triangles after welding
            welded.append((a, b, c))
    return welded, coord


def _mesh_nonmanifold_edges(welded, coord) -> list:
    """Mesh edges shared by >2 triangles (self-touch strict consumers reject), with midpoint."""
    from collections import Counter

    edge_count: Counter = Counter()
    for a, b, c in welded:
        for e in ((a, b), (b, c), (a, c)):
            edge_count[tuple(sorted(e))] += 1
    out = []
    for (a, b), n in edge_count.items():
        if n > 2:
            pa, pb = coord[a], coord[b]
            mid = [round((pa[i] + pb[i]) / 2, 3) for i in range(3)]
            out.append(
                {
                    "kind": "mesh_nonmanifold_edge",
                    "where": mid,
                    "shared_by_triangles": n,
                    "hint": (
                        "two surface sheets meet >2-ways here (BRepCheck-valid but strict CAD/mesh consumers "
                        "reject it) — a self-touch; cut a thin relief or redo the boolean"
                    ),
                }
            )
    return out


def _mesh_open_edges(welded, coord) -> list:
    """Mesh edges shared by exactly 1 triangle (an unclosed tessellated boundary —
    ``mesh_open_edges`` in the gate report), with midpoint. Same welded mesh as
    ``_mesh_nonmanifold_edges``; a coordinate weld rather than the gate's own
    topology-stitched exact check, so treat a location here as a starting point to
    inspect, not a guaranteed match to the gate's count — re-check with the export
    gate after any fix."""
    from collections import Counter

    edge_count: Counter = Counter()
    for a, b, c in welded:
        for e in ((a, b), (b, c), (a, c)):
            edge_count[tuple(sorted(e))] += 1
    out = []
    for (a, b), n in edge_count.items():
        if n == 1:
            pa, pb = coord[a], coord[b]
            mid = [round((pa[i] + pb[i]) / 2, 3) for i in range(3)]
            out.append(
                {
                    "kind": "mesh_open_edge",
                    "where": mid,
                    "hint": (
                        "unclosed tessellated boundary here — an unsewn or missing face; "
                        "sew the shell or add the face"
                    ),
                }
            )
    return out


def _mesh_nonmanifold_vertices(welded, coord) -> list:
    """Mesh vertices where ≥2 surface sheets meet at a single point (corner-to-corner
    touch) — edge-manifold and watertight but not a 2-manifold surface, which strict CAD/mesh
    consumers reject (#298). Mirrors the gate's _nonmanifold_vertex_count: a manifold
    vertex's incident triangles form one connected fan, a pinch forms ≥2."""
    from collections import defaultdict

    spokes: dict = defaultdict(list)
    for a, b, c in welded:
        spokes[a].append((b, c))
        spokes[b].append((a, c))
        spokes[c].append((a, b))
    out = []
    for vi, edges in spokes.items():
        par: dict = {}

        def root(x: int, par: dict = par) -> int:
            par.setdefault(x, x)
            r = x
            while par[r] != r:
                r = par[r]
            while par[x] != r:
                par[x], x = r, par[x]
            return r

        for a, b in edges:
            ra, rb = root(a), root(b)
            if ra != rb:
                par[ra] = rb
        if len({root(x) for x in par}) > 1:
            c = coord[vi]
            out.append(
                {
                    "kind": "mesh_nonmanifold_vertex",
                    "where": [round(c[0], 3), round(c[1], 3), round(c[2], 3)],
                    "hint": (
                        "two surface sheets meet at a single point (corner-to-corner touch) — "
                        "BRepCheck-valid but strict CAD/mesh consumers reject it; separate the bodies or add "
                        "material so they fuse into one manifold solid"
                    ),
                }
            )
    return out


def _mesh_vertex_deflection_defects(shape, deadline: float | None = None) -> list:
    """Return the exact gate's vertex-deflection evidence with coordinates.

    The gate owns the deflection ladder and stops at the first rung that closes
    the tessellated boundary. Reusing its result here prevents the locator from
    missing defects found only at a visited finer rung or inventing defects from
    finer rungs the gate never reached.
    """
    from build123d_mcp.tools.validate import _mesh_defects_exact

    _require_mesh_budget(deadline, "the exact vertex-deflection locator")
    evidence: dict[tuple[float, float, float], tuple[float, float]] = {}
    result = _mesh_defects_exact(
        shape,
        max_triangles=_VERTEX_DEFLECTION_MAX_TRIS,
        deadline=deadline,
        vertex_deflection_evidence=evidence,
        run_refined_probe=False,
    )
    if not result.ok:
        # The gate could not reach a verdict — too large to mesh/stitch in budget,
        # or open at the base rung and above the ladder's base-triangle cap so the
        # finer rungs never ran. Either way the ladder-only vertices this locator
        # exists to find were not examined; say so rather than return an empty list
        # the caller would read as "no vertex-deflection defects".
        raise RuntimeError(
            "the exact mesh gate could not analyse this shape within its triangle/time "
            "budget, so vertex-deflection defects were not located — other locators "
            "still ran"
        )

    out = []
    for (x, y, z), (worst, deflection) in sorted(evidence.items()):
        out.append(
            {
                "kind": "mesh_vertex_deflection_defect",
                "where": [round(x, 3), round(y, 3), round(z, 3)],
                "max_deviation_mm": round(worst, 4),
                "deflection_mm": round(deflection, 6),
                "hint": (
                    "a tessellated edge endpoint here misses this BREP vertex by "
                    f"{worst:.3g}mm (> deflection {deflection:.3g}mm) — a patched/healed "
                    "face's boundary is topologically closed but geometrically off-vertex; "
                    "re-patch or re-sew this face at a tighter tolerance"
                ),
            }
        )
    return out


def _mesh_untriangulated_faces(shape, deadline: float | None = None) -> list:
    """Faces missing triangulation at the gate's base deflection, with coordinates."""
    from build123d_mcp._ocp_compat import (
        IndexedMapOfShape,
        to_face,
    )
    from build123d_mcp.occt.BRep import BRep_Tool
    from build123d_mcp.occt.BRepGProp import BRepGProp
    from build123d_mcp.occt.BRepMesh import BRepMesh_IncrementalMesh
    from build123d_mcp.occt.BRepTools import BRepTools
    from build123d_mcp.occt.GProp import GProp_GProps
    from build123d_mcp.occt.TopAbs import TopAbs_FACE
    from build123d_mcp.occt.TopExp import TopExp
    from build123d_mcp.occt.TopLoc import TopLoc_Location

    occ = shape.wrapped
    bb = shape.bounding_box()
    diag = math.dist((bb.min.X, bb.min.Y, bb.min.Z), (bb.max.X, bb.max.Y, bb.max.Z))
    if diag <= 0:
        return []
    deflection = min(0.5, max(0.005, diag * 1e-3))
    _require_mesh_budget(deadline, "the base untriangulated-face locator")
    BRepTools.Clean_s(occ)
    BRepMesh_IncrementalMesh(occ, deflection, False, 0.5, True)

    faces = IndexedMapOfShape()
    TopExp.MapShapes_s(occ, TopAbs_FACE, faces)
    out = []
    for fi in range(1, faces.Size() + 1):
        face = to_face(faces.FindKey(fi))
        if BRep_Tool.Triangulation_s(face, TopLoc_Location()) is not None:
            continue
        props = GProp_GProps()
        BRepGProp.SurfaceProperties_s(face, props)
        center = props.CentreOfMass()
        out.append(
            {
                "kind": "mesh_untriangulated_face",
                "face_index": fi,
                "where": [round(center.X(), 3), round(center.Y(), 3), round(center.Z(), 3)],
                "deflection_mm": round(deflection, 6),
                "hint": (
                    "this face has no triangulation at the gate's base tolerance; "
                    "simplify or rebuild the local face before export"
                ),
            }
        )
    return out


def _mesh_refined_untriangulated_faces(shape, deadline: float | None = None) -> list:
    """Faces that tessellate at the gate's base deflection but fail at base/4.

    This mirrors the refined probe in ``tools.validate._mesh_defects_exact`` and
    reports a face center for repair. It deliberately does not stitch the mesh; the
    defect is simply that OCC cannot provide a per-face triangulation at the finer
    tolerance a downstream consumer may request.
    """
    from build123d_mcp._ocp_compat import (
        IndexedMapOfShape,
        to_face,
    )
    from build123d_mcp.occt.BRep import BRep_Tool
    from build123d_mcp.occt.BRepGProp import BRepGProp
    from build123d_mcp.occt.BRepMesh import BRepMesh_IncrementalMesh
    from build123d_mcp.occt.BRepTools import BRepTools
    from build123d_mcp.occt.GProp import GProp_GProps
    from build123d_mcp.occt.TopAbs import TopAbs_FACE
    from build123d_mcp.occt.TopExp import TopExp
    from build123d_mcp.occt.TopLoc import TopLoc_Location
    from build123d_mcp.tools.validate import (
        _REFINED_UNTRIANGULATED_FACTOR,
        _REFINED_UNTRIANGULATED_MAX_TRIS,
    )

    occ = shape.wrapped
    bb = shape.bounding_box()
    diag = math.dist((bb.min.X, bb.min.Y, bb.min.Z), (bb.max.X, bb.max.Y, bb.max.Z))
    if diag <= 0:
        return []
    base_deflection = min(0.5, max(0.005, diag * 1e-3))
    refined_deflection = base_deflection / _REFINED_UNTRIANGULATED_FACTOR

    # The defect class is "present at the base gate deflection, missing after a
    # modest refinement". Clear any cached triangulation first so an in-process
    # fallback after another mesh-heavy tool does not mistake a retained refined
    # mesh for the base pass.
    _require_mesh_budget(deadline, "the refined untriangulated-face base pass")
    BRepTools.Clean_s(occ)
    BRepMesh_IncrementalMesh(occ, base_deflection, False, 0.5, True)

    faces = IndexedMapOfShape()
    TopExp.MapShapes_s(occ, TopAbs_FACE, faces)
    base_triangulated: set[int] = set()
    base_tris = 0
    for fi in range(1, faces.Size() + 1):
        face = to_face(faces.FindKey(fi))
        loc = TopLoc_Location()
        tri = BRep_Tool.Triangulation_s(face, loc)
        if tri is None:
            continue
        base_triangulated.add(fi)
        base_tris += tri.NbTriangles()
    if not base_triangulated:
        return []
    if base_tris > _REFINED_UNTRIANGULATED_MAX_TRIS:
        raise RuntimeError(
            f"shape too large for the refined untriangulated-face locator ({base_tris} "
            f"base triangles > {_REFINED_UNTRIANGULATED_MAX_TRIS}) — skipped, other locators still ran"
        )

    _require_mesh_budget(deadline, "the refined untriangulated-face finer pass")
    BRepMesh_IncrementalMesh(occ, refined_deflection, False, 0.5, True)

    out = []
    n_tris = 0
    for fi in range(1, faces.Size() + 1):
        face = to_face(faces.FindKey(fi))
        loc = TopLoc_Location()
        tri = BRep_Tool.Triangulation_s(face, loc)
        if tri is not None:
            n_tris += tri.NbTriangles()
            continue
        if fi not in base_triangulated:
            continue
        g = GProp_GProps()
        BRepGProp.SurfaceProperties_s(face, g)
        c = g.CentreOfMass()
        out.append(
            {
                "kind": "mesh_refined_untriangulated_face",
                "face_index": fi,
                "where": [round(c.X(), 3), round(c.Y(), 3), round(c.Z(), 3)],
                "deflection_mm": round(refined_deflection, 6),
                "hint": (
                    "this face meshes at the base gate deflection but fails at a finer "
                    "tolerance; treat it as a fragile/unmeshable sliver and re-patch or "
                    "re-sew the local face before export"
                ),
                "geometry_diagnostics": _face_geometry_diagnostics(face),
            }
        )
    if n_tris > _REFINED_UNTRIANGULATED_MAX_TRIS and not out:
        raise RuntimeError(
            f"shape too large for the refined untriangulated-face locator ({n_tris} "
            f"triangles > {_REFINED_UNTRIANGULATED_MAX_TRIS}) — skipped, other locators still ran"
        )
    return out


def collect_defects(
    shape, deadline: float | None = None, *, include_mesh_checks: bool = True
) -> list:
    """Run every locator on a build123d shape and return the defect list.

    B-rep checks run on the WHOLE shape (not just the first solid) so a multi-solid
    compound's later bodies aren't missed — matching the gate, which checks the
    whole shape. The mesh soup is welded once and shared by the edge + vertex
    checks. One failing check records a ``locator_error`` rather than losing the
    rest. Shared by the subprocess ``main`` and the tool's in-process fallback.

    ``deadline`` is a ``time.monotonic()`` instant the exact vertex-deflection pass
    must stay under — the caller's own budget, so that pass cannot overrun the hard
    kill (or the worker op-timeout on the in-process path) and lose the defects the
    cheap checks already collected. ``None`` leaves the gate's own budget in force.
    """
    defects: list = []
    for finder in (
        lambda: _brep_invalid_faces(shape.wrapped),
        lambda: _brep_edge_defects(shape.wrapped),
    ):
        try:
            defects += finder()
        except Exception as exc:  # noqa: BLE001 - one check failing shouldn't lose the rest
            defects.append({"kind": "locator_error", "detail": repr(exc)[:200]})
    if not include_mesh_checks:
        defects.append(
            {
                "kind": "locator_error",
                "detail": (
                    "mesh defect location was skipped because this host blocks the "
                    "bounded child process required for uninterruptible OCC tessellation"
                ),
            }
        )
        return defects
    try:
        welded, coord = _weld(shape, deadline)
        defects += _mesh_open_edges(welded, coord)
        defects += _mesh_nonmanifold_edges(welded, coord)
        defects += _mesh_nonmanifold_vertices(welded, coord)
    except Exception as exc:  # noqa: BLE001
        try:
            base_untriangulated = _mesh_untriangulated_faces(shape, deadline)
        except Exception:  # noqa: BLE001 - preserve the original, more useful failure
            base_untriangulated = []
        if base_untriangulated:
            defects += base_untriangulated
        else:
            defects.append({"kind": "locator_error", "detail": repr(exc)[:200]})
    # The refined-face probe is cheaper and, when the export gate has reported an
    # untriangulated face, directly identifies the repair target. Run it before the
    # broader exact vertex-deflection ladder so that ladder cannot consume the
    # shared deadline and hide the more actionable face evidence on large parts.
    try:
        defects += _mesh_refined_untriangulated_faces(shape, deadline)
    except Exception as exc:  # noqa: BLE001
        defects.append({"kind": "locator_error", "detail": repr(exc)[:200]})
    try:
        defects += _mesh_vertex_deflection_defects(shape, deadline)
    except Exception as exc:  # noqa: BLE001
        defects.append({"kind": "locator_error", "detail": repr(exc)[:200]})
    return defects


def main(in_step: str, out_json: str, budget_s: float | None = None) -> None:
    from build123d import import_step

    deadline = None if budget_s is None else time.monotonic() + budget_s - _OUTPUT_MARGIN_S
    defects = collect_defects(import_step(in_step), deadline)
    with open(out_json, "w") as f:
        json.dump({"defects": defects}, f)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], float(sys.argv[3]) if len(sys.argv) > 3 else None)
