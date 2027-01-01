"""Open CASCADE binding compatibility (#488, #518).

OCP 8 (build123d 0.13+) dropped the ``TopoDS.*_s`` downcasts and moved the NCollection
instantiations (``TopTools_*Of*``, ``TColgp_*``, most ``TColStd_*``) to ``OCP.collections``.
Server code must go through ``build123d_mcp._ocp_compat``, and the packaged skill recipes
(which run in the sandbox) use build123d's own ``downcast``, so both run on either OCP.
Plain imports go through ``build123d_mcp.occt`` so no module names a binding.
"""

import re
from pathlib import Path

import pytest
from build123d import Box

from build123d_mcp import _ocp_compat, occt

SRC = Path(__file__).resolve().parent.parent / "src" / "build123d_mcp"

REMOVED_IN_OCP8 = re.compile(
    r"\bTopoDS\.\w+_s\b"
    r"|\bTopTools_\w*(Of|Map|Sequence|List)\w*\b"
    r"|\bTColgp_\w+"
    r"|\bTColStd_(?!H?PackedMap)\w+"
)


def test_no_ocp7_only_names_outside_the_compat_module():
    offenders = [
        f"{path.relative_to(SRC)}:{lineno}: {line.strip()}"
        for path in (*SRC.rglob("*.py"), *SRC.rglob("*.md"))
        if path.name != "_ocp_compat.py"
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if REMOVED_IN_OCP8.search(line)
    ]
    assert not offenders, "use build123d_mcp._ocp_compat instead:\n" + "\n".join(offenders)


def test_compat_names_work_on_the_installed_ocp():
    from build123d_mcp.occt.TopAbs import (
        TopAbs_EDGE,
        TopAbs_FACE,
        TopAbs_SHELL,
        TopAbs_SOLID,
        TopAbs_VERTEX,
        TopAbs_WIRE,
    )
    from build123d_mcp.occt.TopExp import TopExp

    box = Box(1, 2, 3)
    faces = _ocp_compat.IndexedMapOfShape()
    TopExp.MapShapes_s(box.wrapped, TopAbs_FACE, faces)
    assert faces.Extent() == 6
    assert _ocp_compat.to_face(faces.FindKey(1)).ShapeType() == TopAbs_FACE

    ancestors = _ocp_compat.IndexedDataMapOfShapeListOfShape()
    TopExp.MapShapesAndAncestors_s(box.wrapped, TopAbs_EDGE, TopAbs_FACE, ancestors)
    assert ancestors.Extent() == 12
    assert ancestors.FindFromIndex(1).Extent() == 2
    assert _ocp_compat.to_edge(ancestors.FindKey(1)).ShapeType() == TopAbs_EDGE

    seq = _ocp_compat.HSequenceOfShape()
    seq.Append(box.edges()[0].wrapped)
    assert seq.Length() == 1

    assert _ocp_compat.to_vertex(box.vertices()[0].wrapped).ShapeType() == TopAbs_VERTEX
    assert _ocp_compat.to_solid(box.solids()[0].wrapped).ShapeType() == TopAbs_SOLID
    wire = _ocp_compat.to_wire(box.faces()[0].outer_wire().wrapped)
    assert wire.ShapeType() == TopAbs_WIRE
    assert _ocp_compat.to_shell(box.shells()[0].wrapped).ShapeType() == TopAbs_SHELL


def test_topods_downcasts_import_the_same_way_on_every_binding():
    """Models write this import in ``execute()``; nanocct has no ``TopoDS`` object itself."""
    from build123d_mcp.occt.TopoDS import TopoDS, TopoDS_Face

    face = Box(1, 2, 3).faces()[0].wrapped
    assert isinstance(TopoDS.Face(face), TopoDS_Face)


def test_server_code_never_imports_a_binding_directly():
    """A direct ``from OCP...`` breaks on build123d 0.15, which ships nanocct."""
    direct = re.compile(r"^\s*(from|import) (OCP|nanocct)\b")
    offenders = [
        f"{path.relative_to(SRC)}:{lineno}: {line.strip()}"
        for path in SRC.rglob("*.py")
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1)
        if direct.match(line)
    ]
    assert not offenders, "use build123d_mcp.occt instead:\n" + "\n".join(offenders)


def test_helpers_for_differing_signatures():
    from build123d_mcp.occt.gp import gp_Pnt
    from build123d_mcp.occt.TopAbs import TopAbs_EDGE
    from build123d_mcp.occt.TopExp import TopExp_Explorer

    assert _ocp_compat.xyz(gp_Pnt(1, 2, 3)) == (1, 2, 3)

    edges = _ocp_compat.HSequenceOfShape()
    explorer = TopExp_Explorer(Box(1, 2, 3).faces()[0].wrapped, TopAbs_EDGE)
    while explorer.More():
        edges.Append(explorer.Current())
        explorer.Next()
    assert _ocp_compat.connect_edges_to_wires(edges, 1e-7).Length() == 1


@pytest.mark.parametrize(
    ("requires", "binding"),
    [(["nanocct<8.1,>=8.0.2.1"], "nanocct"), (["cadquery-ocp-novtk<8.1,>=8.0"], "OCP")],
)
def test_binding_follows_build123d_not_what_else_is_installed(monkeypatch, requires, binding):
    monkeypatch.setattr("importlib.metadata.requires", lambda name: requires)
    assert occt._build123d_binding() == binding


def test_binding_is_the_one_build123d_shapes_come_from():
    assert type(Box(1, 1, 1).wrapped).__module__.split(".")[0] == occt.BINDING
