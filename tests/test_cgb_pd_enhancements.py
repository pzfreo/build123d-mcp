"""Tests for cgb-pd inspection, contact-sheet render, diff summary, and STEP validity helpers."""

import io
import json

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
    cb = summary["changed_region_bbox_mm"]
    assert cb is not None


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


def test_validate_step_file_and_triangle_ceiling(tmp_path):
    session = Session()
    session.execute("from build123d import *\nshow(Box(10, 10, 10), 'b')")
    step_path = tmp_path / "b.step"
    bank_res = json.loads(bank_candidate(session, str(step_path), "b", "floor"))
    assert bank_res["banked"] is True

    rep = validate_step_file(str(step_path))
    assert rep["passes_gate"] is True
    assert rep["file_bytes"] > 0
    assert rep["mesh_triangles"] >= 12

    # File-size ceiling fails closed
    too_big = validate_step_file(str(step_path), max_file_bytes=10)
    assert too_big["passes_gate"] is False
    assert any("byte ceiling" in r for r in too_big["reasons"])

    # Triangle-count ceiling (>1,000,000) fails closed even if unchecked
    over_tri = _gate_report(
        session.objects["b"],
        exact=True,
        mesh_override=MeshGateResult.unchecked(triangle_count=1_000_001),
    )
    assert over_tri["passes_gate"] is False
    assert any("1,000,000-triangle ceiling" in r for r in over_tri["reasons"])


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
