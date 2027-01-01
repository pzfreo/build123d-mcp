"""Tests for cgb-pd inspection, contact-sheet render, diff summary, and STEP validity helpers."""

import io
import json
import re

import pytest
from PIL import Image

from build123d_mcp.session import Session
from build123d_mcp.tools.diff_step import diff_step
from build123d_mcp.tools.export import bank_candidate, export_file
from build123d_mcp.tools.inspect_surfaces import inspect_surfaces
from build123d_mcp.tools.render import render_view
from build123d_mcp.tools.validate import MeshGateResult, _gate_report, validate_step_file


def test_inspect_surfaces_largest_first_sense_and_stacks():
    session = Session()
    out = session.execute(
        "from build123d import *\n"
        "with BuildPart() as bp:\n"
        "    Cylinder(radius=60, height=50, align=(Align.CENTER, Align.CENTER, Align.MIN))\n"
        "    # Stepped coaxial bore: upper Ø80 (z=25..50), lower throat Ø40 (z=0..25)\n"
        "    with Locations((0, 0, 25)):\n"
        "        Cylinder(radius=40, height=30, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)\n"
        "    Cylinder(radius=20, height=55, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)\n"
        "    # Four small Ø6 bolt holes on R=48\n"
        "    with PolarLocations(48, 4):\n"
        "        Cylinder(radius=3, height=55, align=(Align.CENTER, Align.CENTER, Align.MIN), mode=Mode.SUBTRACT)\n"
        "show(bp.part, 'hub')\n"
    )
    assert not out.startswith("Error:"), out

    # 1. Largest-first ordering + sense classification
    all_cyls = json.loads(inspect_surfaces(session, "hub", kinds="cylinder"))
    assert "error" not in all_cyls
    radii = [r["radius"] for r in all_cyls["surfaces"]]
    assert radii == sorted(radii, reverse=True)
    assert all_cyls["surfaces"][0]["sense"] == "convex"
    assert all_cyls["surfaces"][0]["diameter"] == 120.0

    # 2. Concave + min_radius filters out both the convex OD and the four Ø6 holes
    bores = json.loads(
        inspect_surfaces(
            session, "hub", kinds="cylinder", sense="concave", min_radius=15.0, stacks=True
        )
    )
    assert bores["matched"] == 2
    assert [r["diameter"] for r in bores["surfaces"]] == [80.0, 40.0]
    assert len(bores["coaxial_stacks"]) == 1
    stack = bores["coaxial_stacks"][0]
    assert stack["step_count"] == 2
    assert stack["senses"] == ["concave"]
    assert [s["diameter"] for s in stack["steps"]] == [40.0, 80.0]
    assert stack["steps"][0]["axial_span"] == [0.0, 25.0]
    assert stack["steps"][1]["axial_span"] == [25.0, 50.0]

    # 3. Every returned descriptor resolves uniquely via select_faces() inside execute(),
    #    and inspect_surfaces() is callable directly in execute().
    exec_out = session.execute(
        "inv = inspect_surfaces(hub, kinds='cylinder', sense='concave', min_radius=15.0)\n"
        "assert len(inv['surfaces']) == 2\n"
        "upper_desc = inv['surfaces'][0]['descriptor']\n"
        "matched = select_faces(hub, faces=upper_desc)\n"
        "assert len(matched) == 1\n"
    )
    assert not exec_out.startswith(("Error:", "Constraint failed")), exec_out


def test_inspect_surfaces_spatial_near_filter_and_step_path(tmp_path):
    session = Session()
    session.execute(
        "from build123d import *\n"
        "plate = Box(100, 40, 10) - Pos(-35, 0, 0) * Cylinder(4, 15) - Pos(35, 0, 0) * Cylinder(4, 15)\n"
        "show(plate, 'plate')\n"
    )
    step_file = tmp_path / "plate.step"
    export_file(session, str(step_file), "step", "plate")

    near_right = json.loads(
        inspect_surfaces(session, str(step_file), kinds="cylinder", near="35,0,0", near_radius=8.0)
    )
    assert "error" not in near_right
    assert near_right["matched"] == 1
    assert near_right["surfaces"][0]["centroid"][0] == pytest.approx(35.0, abs=1e-2)


def test_diff_step_summary_unchanged_and_localized_bbox():
    session = Session()
    session.execute(
        "from build123d import *\n"
        "base = Box(60, 40, 10, align=(Align.MIN, Align.CENTER, Align.MIN))\n"
        "same = Box(60, 40, 10, align=(Align.MIN, Align.CENTER, Align.MIN))\n"
        "edited = base - Pos(50, 0, 0) * Cylinder(4, 25, align=(Align.CENTER, Align.CENTER, Align.MIN))\n"
        "show(base, 'base')\n"
        "show(same, 'same')\n"
        "show(edited, 'edited')\n"
    )

    same_diff = json.loads(diff_step(session, "base", "same"))
    assert same_diff["unchanged"] is True
    assert same_diff["summary"]["unchanged"] is True
    assert same_diff["summary"]["delta_volume_mm3"] == 0.0
    assert same_diff["summary"]["changed_region_bbox_mm"] is None

    edit_diff = json.loads(diff_step(session, "base", "edited"))
    assert edit_diff["unchanged"] is False
    summary = edit_diff["summary"]
    assert summary["unchanged"] is False
    assert summary["delta_volume_mm3"] < -400.0
    assert summary["delta_through_openings"] == 1
    assert summary["delta_bbox_min_mm"] == [0.0, 0.0, 0.0]
    assert summary["delta_bbox_max_mm"] == [0.0, 0.0, 0.0]
    # The hole's wall lies inside the top and bottom faces, which changed too.
    assert summary["changed_region_bbox_mm"] == {
        "min": [0.0, -20.0, 0.0],
        "max": [60.0, 20.0, 10.0],
    }


def test_render_view_sheet_produces_2x2_png():
    session = Session()
    session.execute(
        "from build123d import *\nshow(Box(30, 20, 10) + Pos(0, 0, 10) * Cylinder(5, 8), 'p')"
    )
    res = render_view(session, direction="sheet", format="png")
    assert "png" in res, res
    img = Image.open(io.BytesIO(res["png"]))
    assert img.size == (1200, 900)

    with pytest.raises(ValueError, match="only supported for format='png'"):
        render_view(session, direction="sheet", format="svg")


def test_validate_step_file(tmp_path):
    session = Session()
    session.execute("from build123d import *\nshow(Box(10, 10, 10), 'b')")
    step_path = tmp_path / "b.step"
    bank_res = json.loads(bank_candidate(session, str(step_path), "b", "floor"))
    assert bank_res["banked"] is True

    rep = validate_step_file(str(step_path))
    assert rep["passes_gate"] is True
    assert rep["file_bytes"] > 0
    assert rep["mesh_triangles"] >= 12

    too_big = validate_step_file(str(step_path), max_file_bytes=10)
    assert too_big["passes_gate"] is False
    assert any("byte ceiling" in r for r in too_big["reasons"])


def test_a_dense_mesh_alone_does_not_fail_the_gate():
    session = Session()
    session.execute("from build123d import *\nshow(Box(10, 10, 10), 'b')")
    mesh = MeshGateResult(triangle_count=2_000_000, ok=True, refined_verified=True)
    assert _gate_report(session.objects["b"], exact=True, mesh_override=mesh)["passes_gate"]


def test_inverted_solid_caught_by_show_and_validate():
    from build123d_mcp.tools.validate import validate

    session = Session()
    # A solid with reversed shell orientation has negative signed volume (hidden by Shape.volume's abs())
    bad_out = session.execute(
        "from build123d import *\n"
        "inv_box = Solid(Box(10, 10, 10).wrapped.Reversed())\n"
        "show(inv_box, 'inv_box')\n"
    )
    assert "Warning: 'inv_box' has 1 inverted solid(s)" in bad_out
    v_bad = validate(session, "inv_box")
    assert v_bad.startswith("Validity gate: FAIL")
    rep_bad = json.loads(v_bad.split("\n", 1)[1])
    assert rep_bad["inverted_solids"] == 1
    assert any("negative signed volume" in r for r in rep_bad["reasons"])

    # Normal outward-oriented solid has no warning and passes cleanly
    good_out = session.execute("good_box = Box(10, 10, 10)\nshow(good_box, 'good_box')\n")
    assert "inverted solid" not in good_out
    v_good = validate(session, "good_box")
    assert v_good.startswith("Validity gate: PASS")


def test_validate_escalates_touching_assembly_past_inline_tri_budget(monkeypatch):
    import build123d_mcp.tools.validate as v

    # Force inline exact check to bail out (>1 triangle) so _gate_report hits fast weld,
    # and confirm validate() escalates to the isolated subprocess gate where touching
    # multi-solid Compounds pass 1:1 with bank_candidate().
    monkeypatch.setattr(v, "_EXACT_INLINE_MAX_TRIS", 1)
    session = Session()
    session.execute(
        "from build123d import *\n"
        "a = Box(10, 10, 10)\n"
        "b = Pos(0, 0, 10) * Box(10, 10, 10)\n"
        "show(Compound(label='assy', children=[a, b]), 'assy')\n"
    )
    out = v.validate(session, "assy")
    assert out.startswith("Validity gate: PASS"), out
    rep = json.loads(out.split("\n", 1)[1])
    assert rep["passes_gate"] is True
    assert rep["mesh_check"] == "exact-subprocess"
    assert rep["overlapping_pairs"] == 0


def test_render_view_camera_facing_and_quarter_wedge_clip():
    from build123d_mcp.tools.render import _resolve_clip_spec

    # Unsigned 'y' from iso (+1,+1,+1) keeps -Y so the cut interior faces the camera
    mode, planes = _resolve_clip_spec("y", (1.0, 1.0, 1.0))
    assert mode == "single" and planes == [("y", (0.0, -1.0, 0.0))]
    # Unsigned 'y' from front (0,-1,0) keeps +Y so the cut interior faces the -Y camera
    _, planes_front = _resolve_clip_spec("y", (0.0, -1.0, 0.0))
    assert planes_front == [("y", (0.0, 1.0, 0.0))]
    # Explicit '+y' overrides auto-orientation
    _, planes_plus = _resolve_clip_spec("+y", (1.0, 1.0, 1.0))
    assert planes_plus == [("y", (0.0, 1.0, 0.0))]
    # 'xy' quarter-wedge removes (+X, +Y) camera quadrant
    w_mode, w_planes = _resolve_clip_spec("xy", (1.0, 1.0, 1.0))
    assert w_mode == "wedge"
    assert w_planes == [("x", (-1.0, 0.0, 0.0)), ("y", (0.0, -1.0, 0.0))]

    session = Session()
    session.execute(
        "from build123d import *\n"
        "outer = Cylinder(20, 30) - Cylinder(12, 30)\n"
        "inner = Cylinder(12, 30) - Cylinder(8, 30)\n"
        "show(outer, 'outer', color='#8D949E')\n"
        "show(inner, 'inner', color='#C8A84B')\n"
    )
    res = render_view(session, direction="iso", clip_plane="xy", format="png")
    assert "png" in res, res
    img = Image.open(io.BytesIO(res["png"]))
    assert img.size == (800, 600)


def test_export_propagates_registered_bom_names_into_compound_step(tmp_path):
    session = Session()
    session.execute(
        "from build123d import *\n"
        "body = Box(30, 30, 10)\n"
        "bush = Pos(0, 0, 10) * Cylinder(8, 12, align=(Align.CENTER, Align.CENTER, Align.MIN))\n"
        "show(body, 'Body', color='#9FA5AD')\n"
        "show(bush, 'Bush', color='#C8A84B')\n"
        "assy = Compound(label='bushing_assembly', children=[get_object('Body'), get_object('Bush')])\n"
        "show(assy, 'bushing_assembly')\n"
    )
    assy_step = tmp_path / "assy.step"
    export_file(session, str(assy_step), "step", "bushing_assembly")
    txt = assy_step.read_text(errors="ignore")
    assert "PRODUCT('Body'" in txt
    assert "PRODUCT('Bush'" in txt
    assert "PRODUCT('COMPOUND'" not in txt

    # Exporting '*' skips the redundant aggregate Compound so solids aren't duplicated (2, not 4)
    star_step = tmp_path / "star.step"
    export_file(session, str(star_step), "step", "*")
    from build123d import import_step

    reimp = import_step(str(star_step))
    assert len(reimp.solids()) == 2


def _bbox(shape):
    b = shape.bounding_box()
    return [round(v, 3) + 0.0 for v in (*tuple(b.min), *tuple(b.max))]


@pytest.mark.parametrize("name", ["asm", "outer", "turned", "imported", "*", ""])
def test_exported_assemblies_stay_where_they_are(tmp_path, name):
    """Moving a Compound leaves its children's own locations behind."""
    from build123d import import_step

    session = Session()
    source = tmp_path / "source.step"
    out = session.execute(
        "from build123d import *\n"
        "a = Box(10, 10, 10)\n"
        "b = Pos(0, 0, 20) * Cylinder(3, 8)\n"
        "asm = Pos(100, 0, 0) * Compound(label='asm', children=[a, b])\n"
        "outer = Pos(0, 50, 0) * Compound(label='outer', children=[asm, Pos(5, 5, 50) * Box(2, 3, 4)])\n"
        "turned = Compound(label='turned', children=[Box(4, 6, 8), Pos(20, 0, 0) * Box(1, 2, 3)])\n"
        "turned.location = Location((7, 8, 9), (0, 0, 30))\n"
    )
    assert not out.startswith("Error"), out
    if name == "imported":
        session.execute("show(outer, 'outer')")
        export_file(session, str(source), "step", "outer")
        session.objects.clear()
        session.register_object("imported", import_step(str(source)).moved(_loc(0, 0, 70)))
        session.current_shape = session.objects["imported"]
    elif name == "*":
        session.execute("show(asm, 'asm')\nshow(turned, 'turned')")
    else:
        session.execute(f"show({name or 'outer'}, 'shown')")
        name = name and "shown"

    shapes = list(session.objects.values()) if name == "*" else [session.current_shape]
    boxes = [_bbox(s) for s in shapes]
    want = [min(b[i] for b in boxes) for i in range(3)]
    want += [max(b[i] for b in boxes) for i in range(3, 6)]
    before = [_bbox(s) for s in shapes]
    path = tmp_path / "out.step"
    export_file(session, str(path), "step", name)
    assert _bbox(import_step(str(path))) == pytest.approx(want, abs=2e-3)
    assert [_bbox(s) for s in shapes] == before


def _loc(*xyz):
    from build123d import Location

    return Location(xyz)


@pytest.mark.parametrize("op", ["+", "-"])
def test_turning_an_oval_feature_is_not_unchanged(op):
    session = Session()
    out = session.execute(
        "from build123d import *\n"
        "oval = extrude(Ellipse(12, 6), 10)\n"
        "base = Box(60, 60, 10)\n"
        f"show(base {op} oval, 'old')\n"
        f"show(base {op} Rot(0, 0, 90) * oval, 'new')\n"
    )
    assert not out.startswith("Error"), out
    diff = json.loads(diff_step(session, "old", "new"))
    assert diff["unchanged"] is False
    assert json.loads(diff_step(session, "old", "old"))["unchanged"] is True


@pytest.mark.parametrize("tilt", [0, 10, 30, 45, 60])
def test_coaxial_stacks_survive_a_tilt(tilt):
    session = Session()
    out = session.execute(
        "from build123d import *\n"
        "part = Cylinder(20, 40) - Cylinder(5, 40) - Pos(0, 0, 10) * Cylinder(9, 20)\n"
        f"show(Pos(31, 17, 5) * Rot({tilt}, {tilt}, 0) * part, 'p')\n"
    )
    assert not out.startswith("Error"), out
    data = json.loads(inspect_surfaces(session, "p", kinds="cylinder", stacks=True))
    (stack,) = data["coaxial_stacks"]
    assert stack["step_count"] == 3
    assert stack["total_length"] == pytest.approx(40, abs=1e-3)


def test_inspect_surfaces_output_is_bounded_and_pages():
    session = Session()
    out = session.execute(
        "from build123d import *\n"
        "with BuildPart() as bp:\n"
        "    Box(200, 200, 5)\n"
        "    with GridLocations(12, 12, 14, 14):\n"
        "        CounterBoreHole(2, 3, 2)\n"
        "show(bp.part, 'p')\n"
    )
    assert not out.startswith("Error"), out
    seen, offset = 0, 0
    while offset is not None:
        text = inspect_surfaces(session, "p", kinds="cylinder", stacks=True, limit=0, offset=offset)
        assert len(text) < 34_000
        page = json.loads(text)
        seen += page["returned"]
        offset = page.get("next_offset")
    assert seen == page["matched"] == 392
    assert page["coaxial_stacks_omitted"] + len(page["coaxial_stacks"]) == 196


@pytest.mark.parametrize("kwargs", [{"near": "a,b,c", "near_radius": 1}, {"near_radius": 1}])
def test_inspect_surfaces_explains_a_bad_near(kwargs):
    session = Session()
    session.execute("from build123d import *\nshow(Box(1, 1, 1), 'p')")
    assert "near" in json.loads(inspect_surfaces(session, "p", **kwargs))["error"]


def test_sheet_shows_a_raised_feature_from_above():
    session = Session()
    session.execute(
        "from build123d import *\nshow(Box(40, 40, 4) + Pos(0, 0, 12) * Box(10, 10, 20), 'p')"
    )
    image = Image.open(io.BytesIO(render_view(session, direction="sheet")["png"])).convert("L")
    width = image.width // 2
    row = [image.getpixel((x, image.height // 4)) for x in range(width)]
    groups = sum(1 for x in range(1, width) if row[x] < 90 <= row[x - 1])
    assert groups >= 4  # both sides of the plate and both sides of the post


@pytest.mark.parametrize(
    "clip,kept", [("x", 0.5), ("+x", 0.5), ("z", 0.5), ("xy", 0.75), ("yz", 0.75)]
)
def test_vector_clip_removes_the_requested_region(clip, kept):
    from build123d_mcp.tools.render import _clip_shapes

    session = Session()
    session.execute(
        "from build123d import *\n"
        "show(Box(20, 20, 20) - Cylinder(4, 20), 'a')\n"
        "show(Compound(children=[Pos(0, 0, 0) * Cylinder(3, 20)]), 'b')\n"
    )
    shapes = [(n, s, None) for n, s in session.objects.items()]
    cut = _clip_shapes(shapes, clip, None)
    for (_, before, _), (_, after, _) in zip(shapes, cut, strict=True):
        assert after.volume == pytest.approx(before.volume * kept, rel=1e-6)
    assert b"<svg" in render_view(session, clip_plane=clip, format="svg")["svg"]


def test_clip_that_removes_everything_says_so():
    session = Session()
    session.execute("from build123d import *\nshow(Box(10, 10, 10), 'p')")
    with pytest.raises(ValueError, match="removes everything"):
        render_view(session, clip_plane="+x", clip_at=50)


def test_show_color_keeps_the_registered_object_and_reports_a_bad_color():
    session = Session()
    out = session.execute(
        "from build123d import *\n"
        "p = Box(1, 1, 1)\n"
        "show(p, 'p', color='red')\n"
        "assert get_object('p') is p and p.color is not None\n"
        "show(Box(1, 1, 1), 'q', color='notacolor')\n"
    )
    assert "Error" not in out.split("Warning")[0], out
    assert "Warning: color 'notacolor' ignored" in out


@pytest.mark.parametrize("child", [None, MeshGateResult.unchecked()])
def test_an_unfinished_escalation_keeps_the_inline_defects(monkeypatch, child):
    import time

    import build123d_mcp.tools.validate as v

    inline = {"passes_gate": False, "mesh_check": "fast", "reasons": ["defect"]}
    started = []

    def escalate(session, shape, start):
        started.append(start)
        return child

    monkeypatch.setattr(v, "_gate_report", lambda s: inline)
    monkeypatch.setattr(v, "_mesh_gate_out_of_process", escalate)
    session = Session()
    session.execute("from build123d import *\nshow(Box(1, 1, 1), 'p')")
    before = time.monotonic()
    assert v._validate_gate(session, session.objects["p"]) is inline
    assert before <= started[0] <= time.monotonic()


def test_parts_of_a_moved_nested_assembly_keep_their_names(tmp_path):
    session = Session()
    out = session.execute(
        "from build123d import *\n"
        "show(Box(30, 30, 10), 'Body')\n"
        "show(Cylinder(2, 20), 'Bolt')\n"
        "inner = Pos(0, 0, 40) * Compound(label='inner', children=[Pos(5, 5, 0) * Bolt, Pos(-5, -5, 0) * Bolt])\n"
        "show(Pos(100, 0, 0) * Compound(label='x', children=[Body, inner]), 'rig')\n"
    )
    assert not out.startswith("Error"), out
    path = tmp_path / "rig.step"
    export_file(session, str(path), "step", "rig")
    names = re.findall(r"PRODUCT\('([^']*)'", path.read_text())
    assert sorted(set(names)) == ["Body", "Bolt", "inner", "rig"]


@pytest.mark.parametrize("turn", [0, 22.5, 45])
def test_axial_span_is_exact_on_an_oblique_cut(turn):
    session = Session()
    out = session.execute(
        "from build123d import *\n"
        f"cut = Rot(0, 0, {turn}) * Rot(40, 0, 0) * Pos(0, 0, 50) * Box(200, 200, 100)\n"
        "show(Cylinder(10, 60) - cut, 'cyl')\n"
        "show(Cone(10, 4, 60) - cut, 'cone')\n"
        "show(Rot(180, 0, 0) * (Cone(10, 4, 60) - cut), 'flipped')\n"
        "show(mirror(Cone(10, 4, 60) - cut, Plane.XY), 'mirrored')\n"
    )
    assert not out.startswith("Error"), out
    for name in session.objects:
        kind = "cylinder" if name == "cyl" else "cone"
        (row,) = json.loads(inspect_surfaces(session, name, kinds=kind))["surfaces"]
        want = [row["bbox"]["min"][2], row["bbox"]["max"][2]]
        assert row["axial_span"] == pytest.approx(want, abs=2e-3)
        if kind == "cone":
            narrow = 20 - 12 * row["length"] / 60
            assert row["diameter_range"] == pytest.approx([narrow, 20], abs=2e-3)


def _false_edges(shape, clip):
    """Drawn edge length away from both the cut and the part's own edges."""
    import vtk

    from build123d_mcp.tools import render as r

    meshes, _ = r._tessellate_shapes_bounded([("p", shape, None)], r._QUALITY["standard"], 60)
    views = [r._view_direction_vector(d, 0, 0) for d in ("top", "front", "side")]
    stray = 0
    for view in views:
        ((poly, _rgb),) = r._build_vtk_meshes([("p", *meshes["p"], None)], clip, None, view)
        edges = r._edge_actor(poly).GetMapper()
        edges.Update()
        lines = edges.GetInput()
        box = shape.bounding_box()
        for i in range(lines.GetNumberOfCells()):
            b = lines.GetCell(i).GetBounds()
            centre = [(b[k] + b[k + 1]) / 2 for k in (0, 2, 4)]
            at = tuple(box.center())
            on_cut = any(abs(centre["xyz".index(a)] - at["xyz".index(a)]) < 1e-3 for a in clip)
            on_end = min(abs(centre[2] - box.min.Z), abs(centre[2] - box.max.Z)) < 1e-3
            stray += not (on_cut or on_end)
    assert isinstance(lines, vtk.vtkPolyData)
    return stray


@pytest.mark.parametrize("clip", ["y", "xy"])
@pytest.mark.parametrize("radius,x", [(7.5, 0), (5, 3), (3, 0), (7.5, -15)])
def test_cut_round_parts_have_no_false_edges(radius, x, clip):
    from build123d import Cylinder, Pos

    assert _false_edges(Pos(x, 0, 4) * Cylinder(radius, 30), clip) == 0


def test_svg_uses_shown_colors_and_keeps_palette_order_when_clipped():
    from build123d_mcp.tools.render import _PALETTE, _color_to_rgb

    def strokes(svg):
        return set(re.findall(rb"rgb\((\d+),(\d+),(\d+)\)", svg))

    session = Session()
    session.execute(
        "from build123d import *\n"
        "show(Box(4, 4, 4), 'a', color='red')\n"
        "show(Pos(-20, 0, 0) * Box(4, 4, 4), 'gone')\n"
        "show(Pos(20, 0, 0) * Box(4, 4, 4), 'b')\n"
    )
    seen = strokes(render_view(session, clip_plane="+x", format="svg")["svg"])
    want = [int(c * 255 + 0.5) for c in _color_to_rgb(_PALETTE[2])]
    assert (b"255", b"0", b"0") in seen and len(seen) == 2
    assert any(all(abs(int(s) - w) <= 1 for s, w in zip(row, want)) for row in seen)


def test_vector_clip_keeps_loose_faces_and_edges():
    from build123d import Box, Compound, Line, Pos, Rectangle

    from build123d_mcp.tools.render import _clip_shapes

    mixed = Compound([Box(10, 10, 10), Pos(0, 0, 20) * Rectangle(10, 10).face()])
    wire = Compound([Line((-5, 0, 0), (5, 0, 30)).edge()])
    a, b = (s for _, s, _ in _clip_shapes([("a", mixed, None), ("b", wire, None)], "x", None))
    assert a.volume == pytest.approx(500)
    assert a.area == pytest.approx(2 * 100 + 4 * 50 + 50)
    assert sum(e.length for e in b.edges()) == pytest.approx(wire.edges()[0].length / 2)


@pytest.mark.parametrize("other", ["bp", "sk", "ShapeList([Box(1, 1, 1)])", "Plane.XY"])
def test_registered_builders_and_lists_do_not_break_export(tmp_path, other):
    from build123d import import_step

    session = Session()
    out = session.execute(
        "from build123d import *\n"
        "with BuildPart() as bp:\n    Box(10, 10, 10)\n"
        "with BuildSketch() as sk:\n    Rectangle(5, 5)\n"
        "show(Compound(children=[Box(1, 1, 1), Pos(5, 0, 0) * Box(1, 1, 1)]), 'asm')\n"
        "show(bp, 'builder')\n"
    )
    assert not out.startswith("Error"), out
    from build123d import Box, Plane, ShapeList  # noqa: F401

    session.objects["other"] = eval(other, {**session.namespace, **locals()})  # noqa: S307
    for name, volume in (("asm", 2), ("builder", 1000)):
        path = tmp_path / f"{name}.step"
        export_file(session, str(path), "step", name)
        assert sum(s.volume for s in import_step(str(path)).solids()) == pytest.approx(volume)


def test_repeated_parts_keep_their_own_labels_and_colors(tmp_path):
    from build123d import import_step

    session = Session()
    session.execute(
        "from build123d import *\n"
        "bolt = Cylinder(2, 9)\n"
        "parts = [Pos(20 * i, 0, 0) * bolt for i in range(4)]\n"
        "for part, name, color in zip(parts, ('b1', 'b2', 'b3', 'b3'), ('red', 'blue', 'red', 'red')):\n"
        "    part.label, part.color = name, color\n"
        "show(Compound(children=parts), 'asm')\n"
    )
    path = tmp_path / "asm.step"
    export_file(session, str(path), "step", "asm")
    back = import_step(str(path)).children
    assert [c.label for c in back] == ["b1", "b2", "b3", "b3"]
    assert [round(tuple(c.color)[0]) for c in back] == [1, 0, 1, 1]
    assert path.read_text().count("MANIFOLD_SOLID_BREP") == 3  # equal parts stay shared


def test_export_and_render_leave_inherited_colors_alone(tmp_path):
    session = Session()
    session.execute(
        "from build123d import *\n"
        "part = Box(1, 1, 1)\n"
        "asm = Compound(children=[part, Pos(5, 0, 0) * Box(1, 1, 1)])\n"
        "asm.color = Color('green')\n"
        "show(part, 'part')\nshow(asm, 'asm')\n"
    )
    for name in ("asm", "*"):
        export_file(session, str(tmp_path / "a.step"), "step", name)
    render_view(session, format="svg")
    assert [c._color for c in session.objects["asm"].children] == [None, None]


def test_named_assembly_copy_does_not_grow_quadratically():
    import time

    from build123d_mcp.tools.export import _resolve_shape

    session = Session()
    session.execute(
        "from build123d import *\n"
        "show(Compound(children=[Pos(3 * i, 0, 0) * Box(1, 1, 1) for i in range(160)]), 'asm')\n"
    )
    start = time.perf_counter()
    assert len(_resolve_shape(session, "asm").children) == 160
    assert time.perf_counter() - start < 2


def test_a_moved_seam_is_not_a_change():
    session = Session()
    session.execute(
        "from build123d import *\n"
        "show(Box(20, 20, 5) - Cylinder(5, 5), 'a')\n"
        "show(Box(20, 20, 5) - Rot(0, 0, 90) * Cylinder(5, 5), 'b')\n"
    )
    assert json.loads(diff_step(session, "a", "b"))["unchanged"] is True
