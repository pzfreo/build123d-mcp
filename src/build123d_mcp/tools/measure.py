import json
import math

# Standard densities in g/cm³ for the measure(material=...) presets.
_DENSITIES = {
    "steel": 7.85,
    "stainless": 8.00,
    "aluminum": 2.70,
    "6061": 2.70,
    "brass": 8.50,
    "copper": 8.96,
    "titanium": 4.43,
    "abs": 1.04,
    "pla": 1.24,
    "petg": 1.27,
    "nylon": 1.15,
}


def _resolve_density(density: float, material: str) -> float:
    """Return the effective density in g/cm³, or 0.0 when none was requested."""
    if material:
        if density:
            raise ValueError("Pass either density or material, not both.")
        key = material.strip().lower()
        if key not in _DENSITIES:
            raise ValueError(
                f"Unknown material '{material}'. Presets: {', '.join(sorted(_DENSITIES))}. "
                "Or pass density in g/cm³ directly."
            )
        return _DENSITIES[key]
    if density < 0:
        raise ValueError("density must be positive (g/cm³).")
    return density


def _resolve_shape(session, object_name: str):
    if object_name:
        if object_name not in session.objects:
            raise ValueError(
                f"Unknown object '{object_name}'. Registered: {list(session.objects.keys())}"
            )
        return session.objects[object_name]
    if session.current_shape is None:
        raise ValueError("No shape in session. Execute code to create geometry first.")
    return session.current_shape


def _center_of_mass(shape) -> dict:
    from build123d_mcp.occt.BRepGProp import BRepGProp
    from build123d_mcp.occt.GProp import GProp_GProps

    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape.wrapped, props)
    com = props.CentreOfMass()
    return {"x": round(com.X(), 4), "y": round(com.Y(), 4), "z": round(com.Z(), 4)}


_SURFACE_NAMES = None


def _get_surface_names():
    global _SURFACE_NAMES
    if _SURFACE_NAMES is None:
        from build123d_mcp.occt.GeomAbs import (
            GeomAbs_BSplineSurface,
            GeomAbs_Cone,
            GeomAbs_Cylinder,
            GeomAbs_Plane,
            GeomAbs_Sphere,
            GeomAbs_Torus,
        )

        _SURFACE_NAMES = {
            GeomAbs_Plane: "Plane",
            GeomAbs_Cylinder: "Cylinder",
            GeomAbs_Cone: "Cone",
            GeomAbs_Sphere: "Sphere",
            GeomAbs_Torus: "Torus",
            GeomAbs_BSplineSurface: "BSpline",
        }
    return _SURFACE_NAMES


def _face_inventory(shape) -> list:
    from build123d_mcp._ocp_compat import to_face
    from build123d_mcp.occt.BRepAdaptor import BRepAdaptor_Surface
    from build123d_mcp.occt.BRepGProp import BRepGProp
    from build123d_mcp.occt.GeomAbs import (
        GeomAbs_Cone,
        GeomAbs_Cylinder,
        GeomAbs_Sphere,
        GeomAbs_Torus,
    )
    from build123d_mcp.occt.GProp import GProp_GProps
    from build123d_mcp.occt.TopAbs import TopAbs_FACE
    from build123d_mcp.occt.TopExp import TopExp_Explorer

    surface_names = _get_surface_names()
    explorer = TopExp_Explorer(shape.wrapped, TopAbs_FACE)
    faces = []
    while explorer.More():
        face = to_face(explorer.Current())
        adaptor = BRepAdaptor_Surface(face)
        stype = adaptor.GetType()
        type_name = surface_names.get(stype, f"Other({stype})")

        props = GProp_GProps()
        BRepGProp.SurfaceProperties_s(face, props)
        area = props.Mass()

        info = {"type": type_name, "area": round(area, 4)}

        if stype == GeomAbs_Cylinder:
            cyl = adaptor.Cylinder()
            info["diameter"] = round(cyl.Radius() * 2, 4)
            d = cyl.Axis().Direction()
            info["axis"] = (round(d.X(), 3), round(d.Y(), 3), round(d.Z(), 3))
        elif stype == GeomAbs_Cone:
            cone = adaptor.Cone()
            # abs(): a cone's half-angle is conventionally non-negative, and the raw
            # sign tracks the axis direction — which a STEP round-trip can flip, so
            # reporting the magnitude keeps the value stable in vs out of process (#360).
            info["semi_angle_deg"] = round(abs(math.degrees(cone.SemiAngle())), 2)
        elif stype == GeomAbs_Sphere:
            sph = adaptor.Sphere()
            info["radius"] = round(sph.Radius(), 4)
        elif stype == GeomAbs_Torus:
            t = adaptor.Torus()
            info["major_r"] = round(t.MajorRadius(), 4)
            info["minor_r"] = round(t.MinorRadius(), 4)

        faces.append(info)
        explorer.Next()

    return _condense_inventory(faces)


# Analytic surface types stay in the inventory verbatim — their parameters
# (diameters, axes, angles) are what lets a drawing be verified numerically.
_ANALYTIC_TYPES = frozenset({"Plane", "Cylinder", "Cone", "Sphere", "Torus"})


_MAX_INVENTORY_ROWS = 60
_MAX_FREEFORM_ROWS = 10
_MAX_FOLDED_DIAMETERS = 40


def _cap_inventory(rows: list) -> list:
    """Bound the inventory the measure() tool returns (#437).

    Free-form rows carry only an area, so few are kept. Rows with a diameter,
    angle or radius outlast planes, since they verify a drawing. The rest is
    totalled per type, with the diameters of folded cylinders so that a small
    hole is never lost without trace. measure() inside execute() still returns every row.
    """

    def largest(items):
        return sorted(items, key=lambda f: -f["area"])

    folded_slivers = [f for f in rows if f["type"] == "slivers_folded"]
    freeform = largest(
        f for f in rows if f["type"] not in _ANALYTIC_TYPES and f["type"] != "slivers_folded"
    )
    curved = largest(f for f in rows if f["type"] in _ANALYTIC_TYPES and f["type"] != "Plane")
    planes = largest(f for f in rows if f["type"] == "Plane")
    keep = freeform[:_MAX_FREEFORM_ROWS]
    rest = freeform[_MAX_FREEFORM_ROWS:]
    ranked = curved + planes
    room = _MAX_INVENTORY_ROWS - len(keep)
    keep += ranked[:room]
    rest += ranked[room:]
    keep.sort(key=lambda f: (f["type"], -f["area"]))
    totals: dict = {}
    diameters: dict = {}
    for f in rest:
        count = f.get("count", 1)
        if "diameter" in f:
            diameters[f["diameter"]] = diameters.get(f["diameter"], 0) + count
        total = totals.setdefault(f["type"], {"count": 0, "area": 0.0})
        total["count"] += count
        total["area"] += f["area"] * count
    folded = []
    for kind, total in sorted(totals.items()):
        row = {
            "type": "faces_folded",
            "of": kind,
            "count": total["count"],
            "total_area": round(total["area"], 4),
            "note": "not listed; measure(shape)['face_inventory'] in execute() lists all",
        }
        if kind == "Cylinder":
            shown = sorted(diameters)[:_MAX_FOLDED_DIAMETERS]
            row["faces_by_diameter"] = {str(d): diameters[d] for d in shown}
            if len(diameters) > len(shown):
                row["diameters_omitted"] = len(diameters) - len(shown)
        folded.append(row)
    return keep + folded_slivers + folded


def _condense_inventory(faces: list) -> list:
    """Cut inventory noise for LLM consumers (#238): fold non-analytic sliver
    faces (thread fades etc.) into one summary entry and collapse identical
    entries into a single record with a count."""
    total_area = sum(f["area"] for f in faces)
    # Relative threshold so big parts shed their sliver noise, with an absolute
    # floor so genuinely small parts keep their genuinely small faces.
    sliver_threshold = max(0.01, total_area * 1e-4)

    kept: list = []
    slivers: list = []
    for f in faces:
        if f["type"] not in _ANALYTIC_TYPES and f["area"] < sliver_threshold:
            slivers.append(f)
        else:
            kept.append(f)

    # Collapse bit-identical entries (after rounding) into one with a count.
    grouped: dict = {}
    for f in kept:
        key = tuple(sorted(f.items()))
        if key in grouped:
            grouped[key]["count"] = grouped[key].get("count", 1) + 1
        else:
            grouped[key] = f
    result = list(grouped.values())
    result.sort(key=lambda f: (f["type"], -f["area"]))

    if slivers:
        result.append(
            {
                "type": "slivers_folded",
                "count": len(slivers),
                "total_area": round(sum(f["area"] for f in slivers), 4),
                "note": f"non-analytic faces < {round(sliver_threshold, 4)} mm² each",
            }
        )
    return result


def _inertia(shape) -> dict:
    from build123d_mcp.occt.BRepGProp import BRepGProp
    from build123d_mcp.occt.GProp import GProp_GProps

    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape.wrapped, props)
    mat = props.MatrixOfInertia()
    return {
        "Ixx": round(mat.Value(1, 1), 4),
        "Iyy": round(mat.Value(2, 2), 4),
        "Izz": round(mat.Value(3, 3), 4),
        "Ixy": round(mat.Value(1, 2), 4),
        "Ixz": round(mat.Value(1, 3), 4),
        "Iyz": round(mat.Value(2, 3), 4),
    }


def _section_area(plane, wires) -> tuple[float, bool]:
    """Area enclosed by one slice's section wires, internal voids subtracted.

    Returns ``(area, resolved)``. ``resolved`` is False when the depth
    classification did not complete — see the end of this docstring.

    BRepAlgoAPI_Section hands back every closed loop of the cut — the outer
    boundary AND each internal void (hole, bore, cavity) — as a separate wire,
    with no record of which one contains which. Making each wire its own face
    and summing the magnitudes therefore ADDS the voids that should subtract,
    overstating any holed section by exactly twice the void area (#454). It
    reads correct along an axis where the holes cut full-height notches (no
    internal loops) and wrong along the axis where they are enclosed — which
    is the tool's advertised "detect internal voids" case.

    Classify by nesting depth instead: a loop enclosed by an odd number of
    other loops is a void and subtracts; an even number (zero included) is
    solid and adds. That covers the general slice, not just one outer boundary
    with holes — several disjoint solid regions, and islands standing inside a
    cavity (a boss in a pocket), both come out right. Depth is derived from
    containment rather than wire orientation, which Section does not promise.

    Where the classification cannot be completed the slice is reported as
    unresolved rather than returned as a plain number. An undecidable
    containment leaves a loop's sign a guess, and guessing it wrong reproduces
    exactly the overstatement above — a wrong area that looks like a
    measurement, which is the failure #454 was about. The caller flags those
    slices instead of letting them pass silently.
    """
    from build123d_mcp._ocp_compat import to_vertex, to_wire
    from build123d_mcp.occt.Bnd import Bnd_Box
    from build123d_mcp.occt.BRep import BRep_Tool
    from build123d_mcp.occt.BRepBndLib import BRepBndLib
    from build123d_mcp.occt.BRepBuilderAPI import BRepBuilderAPI_MakeFace
    from build123d_mcp.occt.BRepClass import BRepClass_FaceClassifier
    from build123d_mcp.occt.BRepGProp import BRepGProp
    from build123d_mcp.occt.GProp import GProp_GProps
    from build123d_mcp.occt.TopAbs import TopAbs_IN, TopAbs_VERTEX
    from build123d_mcp.occt.TopExp import TopExp_Explorer

    loops = []
    for j in range(1, wires.Length() + 1):
        wire = to_wire(wires.Value(j))
        try:
            face_maker = BRepBuilderAPI_MakeFace(plane, wire)
            if not face_maker.IsDone():
                continue
            face = face_maker.Face()
            props = GProp_GProps()
            BRepGProp.SurfaceProperties_s(face, props)
            area = abs(props.Mass())
            if area <= 0.0:
                continue
            # Any point ON this wire decides containment: section loops do not
            # intersect, so the wire is wholly inside or wholly outside another.
            vertices = TopExp_Explorer(wire, TopAbs_VERTEX)
            if not vertices.More():
                continue
            point = BRep_Tool.Pnt_s(to_vertex(vertices.Current()))
            box = Bnd_Box()
            BRepBndLib.Add_s(face, box, False)
            loops.append((area, face, point, box))
        except Exception:
            pass

    # Descending area, so a loop's possible containers are all earlier in the
    # list — only a strictly larger loop can enclose a smaller one.
    loops.sort(key=lambda loop: loop[0], reverse=True)

    total = 0.0
    resolved = True
    for index in range(len(loops)):
        area, _face, point, box = loops[index]
        depth = 0
        for j in range(index):
            _outer_area, outer_face, _outer_point, outer_box = loops[j]
            # Bounding-box reject first: on a plate with hundreds of bores each
            # hole tests against the one enclosing boundary instead of every
            # larger loop, which keeps this near-linear in practice.
            if outer_box.IsOut(box):
                continue
            try:
                classifier = BRepClass_FaceClassifier(outer_face, point, 1e-7)
                if classifier.State() == TopAbs_IN:
                    depth += 1
            except Exception:
                resolved = False
        total += area if depth % 2 == 0 else -area

    if total < 0.0:
        # Only subtracting voids left, so the loop that should enclose them
        # failed to become a face. Report no area rather than negative area —
        # and unresolved, because a clamped zero is not a measurement either.
        return 0.0, False
    return total, resolved


def _cross_sections(shape, axis: str = "Z", num_slices: int = 10) -> list:
    from build123d_mcp._ocp_compat import HSequenceOfShape, connect_edges_to_wires
    from build123d_mcp.occt.BRepAlgoAPI import BRepAlgoAPI_Section
    from build123d_mcp.occt.gp import gp_Dir, gp_Pln, gp_Pnt
    from build123d_mcp.occt.TopAbs import TopAbs_EDGE
    from build123d_mcp.occt.TopExp import TopExp_Explorer

    axis = axis.upper()
    bb = shape.bounding_box()

    if axis == "X":
        lo, hi = bb.min.X, bb.max.X
        pln_dir = gp_Dir(1, 0, 0)
        make_pnt = lambda pos: gp_Pnt(pos, 0, 0)
    elif axis == "Y":
        lo, hi = bb.min.Y, bb.max.Y
        pln_dir = gp_Dir(0, 1, 0)
        make_pnt = lambda pos: gp_Pnt(0, pos, 0)
    else:
        lo, hi = bb.min.Z, bb.max.Z
        pln_dir = gp_Dir(0, 0, 1)
        make_pnt = lambda pos: gp_Pnt(0, 0, pos)

    span = hi - lo
    lo_s = lo + span * 0.01
    hi_s = hi - span * 0.01
    num_slices = max(num_slices, 2)
    step = (hi_s - lo_s) / (num_slices - 1)

    results = []
    for i in range(num_slices):
        pos = lo_s + i * step
        plane = gp_Pln(make_pnt(pos), pln_dir)

        section = BRepAlgoAPI_Section(shape.wrapped, plane, False)
        section.Build()

        edges = HSequenceOfShape()
        exp = TopExp_Explorer(section.Shape(), TopAbs_EDGE)
        while exp.More():
            edges.Append(exp.Current())
            exp.Next()

        wires = connect_edges_to_wires(edges, 1e-7)

        area, resolved = _section_area(plane, wires)
        record = {"position": round(pos, 4), "area": round(area, 4)}
        if not resolved:
            # Only present when the area is not trustworthy, so the ordinary
            # record keeps its existing two-key shape.
            record["area_uncertain"] = True
        results.append(record)

    return results


def measure(session, object_name: str = "", density: float = 0.0, material: str = "") -> str:
    from build123d_mcp.tools._bounded import run_bounded_shape_op

    rho = _resolve_density(density, material)
    shape = _resolve_shape(session, object_name)
    report = run_bounded_shape_op(
        session,
        "measure",
        {"": shape},
        {"rho": rho},
        in_process=lambda: _measure_report(shape, rho),
    )
    if not report.startswith("{"):
        return report  # the bounded runner reports failure as plain text
    data = json.loads(report)
    inventory = data["face_inventory"]
    if len(inventory) <= _MAX_INVENTORY_ROWS:
        return report
    data["face_inventory"] = _cap_inventory(inventory)
    return json.dumps(data, indent=2)


def _betti(shape) -> dict:
    """Solid count, through-openings and internal voids, from B-rep counts alone.

    Per solid, Euler-Poincare gives V - E + F - (L - F) = 2 (S - G), with L the
    face wires and S the shells, so the genus (through-openings, summed over all
    shells, so a toroidal cavity counts too) is G = S - (V - E + 2F - L) / 2.
    Degenerate edges (the apex of a drill-point or countersink cone, a sphere
    pole) are not part of the surface's cell structure and are left out of E.
    Wires of one face that touch at a vertex bound it as a single loop and count
    once in L: a hole tangent to the face's outline leaves a disc, not an annulus.
    Voids are the inner shells. Returns {} when there is no solid. When a solid
    is invalid or has an open shell, `solids` is still reported but
    `through_openings` and `voids` are None: the formula needs closed shells.
    Never raises; measure() must not fail because of this block.
    """
    try:
        from build123d_mcp._ocp_compat import IndexedMapOfShape, to_edge, to_shell
        from build123d_mcp.occt.BRep import BRep_Tool
        from build123d_mcp.occt.TopAbs import (
            TopAbs_EDGE,
            TopAbs_FACE,
            TopAbs_SHELL,
            TopAbs_VERTEX,
            TopAbs_WIRE,
        )
        from build123d_mcp.occt.TopExp import TopExp

        def index(occ, kind):
            found = IndexedMapOfShape()
            TopExp.MapShapes_s(occ, kind, found)
            return found

        def boundary_loops(face) -> int:
            wires = index(face, TopAbs_WIRE)
            if wires.Extent() < 2:
                return wires.Extent()
            vertices = index(face, TopAbs_VERTEX)
            groups: list[set[int]] = []
            for i in range(1, wires.Extent() + 1):
                own = index(wires.FindKey(i), TopAbs_VERTEX)
                group = {vertices.FindIndex(own.FindKey(j)) for j in range(1, own.Extent() + 1)}
                touching = [g for g in groups if g & group]
                groups = [g for g in groups if not g & group] + [group.union(*touching)]
            return len(groups)

        solids = shape.solids()
        if not solids:
            return {}
        unavailable = {"solids": len(solids), "through_openings": None, "voids": None}
        openings = voids = 0
        for solid in solids:
            occ = solid.wrapped
            shell_map = index(occ, TopAbs_SHELL)
            shells = shell_map.Extent()
            closed = all(
                BRep_Tool.IsClosed_s(to_shell(shell_map.FindKey(i))) for i in range(1, shells + 1)
            )
            if not shells or not closed or not solid.is_valid:
                return unavailable
            edges = index(occ, TopAbs_EDGE)
            degenerate = sum(
                BRep_Tool.Degenerated_s(to_edge(edges.FindKey(i)))
                for i in range(1, edges.Extent() + 1)
            )
            faces = index(occ, TopAbs_FACE)
            loops = sum(boundary_loops(faces.FindKey(i)) for i in range(1, faces.Extent() + 1))
            chi = (
                index(occ, TopAbs_VERTEX).Extent()
                - (edges.Extent() - degenerate)
                + 2 * faces.Extent()
                - loops
            )
            if chi % 2 or shells - chi // 2 < 0:
                return unavailable
            openings += shells - chi // 2
            voids += shells - 1
        return {"solids": len(solids), "through_openings": openings, "voids": voids}
    except Exception:
        return {}


def _measure_report(shape, rho: float) -> str:
    bb = shape.bounding_box()
    cx = round((bb.min.X + bb.max.X) / 2, 4)
    cy = round((bb.min.Y + bb.max.Y) / 2, 4)
    cz = round((bb.min.Z + bb.max.Z) / 2, 4)

    inertia = _inertia(shape)
    mass_fields = {}
    if rho:
        # volume mm³ × g/cm³ → g (1 cm³ = 1000 mm³); OCCT's volume inertia
        # (mm³·mm² = mm⁵) × g/mm³ → true mass moment of inertia in g·mm².
        mass_fields = {
            "density_g_cm3": rho,
            "mass_g": round(shape.volume * rho / 1000, 4),
        }
        inertia = {k: round(v * rho / 1000, 4) for k, v in inertia.items()}

    return json.dumps(
        {
            "volume": round(shape.volume, 4),
            "area": round(shape.area, 4),
            **mass_fields,
            "topology": {
                "faces": len(shape.faces()),
                "edges": len(shape.edges()),
                "vertices": len(shape.vertices()),
                **_betti(shape),
            },
            "bbox": {
                "xmin": round(bb.min.X, 4),
                "xmax": round(bb.max.X, 4),
                "ymin": round(bb.min.Y, 4),
                "ymax": round(bb.max.Y, 4),
                "zmin": round(bb.min.Z, 4),
                "zmax": round(bb.max.Z, 4),
                "xsize": round(bb.size.X, 4),
                "ysize": round(bb.size.Y, 4),
                "zsize": round(bb.size.Z, 4),
                "center": {"x": cx, "y": cy, "z": cz},
            },
            "center_of_mass": _center_of_mass(shape),
            "inertia": inertia,
            "inertia_units": "g·mm²" if rho else "mm⁵ (volume inertia; pass density/material)",
            "face_inventory": _face_inventory(shape),
        },
        indent=2,
    )


def clearance(session, object_a: str, object_b: str) -> str:
    """Spatial relationship between two named shapes.

    Returns the literal min-surface-to-min-surface distance plus a `status`
    that disambiguates the four cases the same distance value can mean:

      apart            — surfaces don't touch; clearance = gap (mm)
      containing       — one shape fully inside the other; clearance = wall thickness
                         (smallest gap from inner surface to outer hull)
      touching         — surfaces meet exactly; clearance = 0, no overlap volume
      interpenetrating — partial overlap; clearance = 0, both shapes have volume
                         outside the other (the wall-piercing case)

    Always reports intersection_volume + a_volume_outside_b + b_volume_outside_a
    so the LLM can reason about the magnitude of overlap without a second call.
    """
    from build123d_mcp.tools._bounded import run_bounded_shape_op

    for name in (object_a, object_b):
        if name not in session.objects:
            raise ValueError(f"Unknown object '{name}'. Registered: {list(session.objects.keys())}")
    a = session.objects[object_a]
    b = session.objects[object_b]
    return run_bounded_shape_op(
        session,
        "clearance",
        {"a": a, "b": b},
        {},
        in_process=lambda: _clearance_report(a, b),
    )


def _as_compound(s):
    # Normalise a shape's wrapper to a Compound. Whether a build123d shape is a bare
    # Solid or a Compound is unstable — a STEP round-trip flips it either way, and a
    # .solids() extraction / moved import yields a Solid — and clearance answers differ
    # by wrapper: distance_to() reads 0 for a shape contained in a Solid (vs the true
    # surface gap for a Compound), and on older build123d an empty boolean (one shape
    # fully inside the other) returns a ShapeList with no .volume. A modeller shape is
    # already a Compound, so this is a no-op there and leaves the common case unchanged.
    from build123d import Compound

    return s if type(s.wrapped).__name__ == "TopoDS_Compound" else Compound([s])


def _clearance_report(a, b) -> str:
    # Normalise both wrappers so the distance AND the containment booleans are computed
    # the same way regardless of how each shape was built or serialised — clearance is
    # then identical in vs out of process, and correct for imported/extracted bare solids.
    a = _as_compound(a)
    b = _as_compound(b)
    dist = a.distance_to(b)

    # Boolean ops for containment / overlap detection. Each can fail for
    # degenerate or non-solid shapes; None means "couldn't tell".
    def _safe_volume(op):
        try:
            return op().volume
        except Exception:
            return None

    a_outside_b = _safe_volume(lambda: a - b)
    b_outside_a = _safe_volume(lambda: b - a)
    intersection = _safe_volume(lambda: a & b)

    a_in_b = a_outside_b is not None and a_outside_b < 1e-6
    b_in_a = b_outside_a is not None and b_outside_a < 1e-6
    overlapping = intersection is not None and intersection > 1e-6

    if a_in_b:
        containment = "a_in_b"
    elif b_in_a:
        containment = "b_in_a"
    else:
        containment = "neither"

    if a_in_b or b_in_a:
        status = "containing"
    elif overlapping:
        status = "interpenetrating"
    elif dist < 1e-9:
        status = "touching"
    else:
        status = "apart"

    return json.dumps(
        {
            "clearance": dist,
            "status": status,
            "containment": containment,
            "intersection_volume": intersection if intersection is not None else 0.0,
            "a_volume_outside_b": a_outside_b,
            "b_volume_outside_a": b_outside_a,
        },
        indent=2,
    )
