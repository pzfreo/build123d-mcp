"""Names and calls that differ between the Open CASCADE bindings (#488, #518).

Three generations are supported: OCP 7.x, OCP 8 (build123d 0.13/0.14) and
nanocct (build123d 0.15+). Plain imports go through ``build123d_mcp.occt``;
anything whose name or signature differs is defined here.
"""

from typing import Any

from build123d_mcp.occt import BINDING
from build123d_mcp.occt.BRep import BRep_Tool
from build123d_mcp.occt.BRepOffset import BRepOffset, BRepOffset_Good
from build123d_mcp.occt.ShapeAnalysis import ShapeAnalysis_FreeBounds
from build123d_mcp.occt.TopLoc import TopLoc_Location

if BINDING == "nanocct":
    from build123d_mcp.occt.NCollection import (
        NCollection_HSequence,
        NCollection_IndexedDataMap,
        NCollection_IndexedMap,
        NCollection_List,
        NCollection_Sequence,
    )
    from build123d_mcp.occt.TDF import TDF_Label
    from build123d_mcp.occt.TopoDS import TopoDS_Shape
    from build123d_mcp.occt.TopTools import TopTools_ShapeMapHasher

    HSequenceOfShape = NCollection_HSequence[TopoDS_Shape]
    IndexedDataMapOfShapeListOfShape = NCollection_IndexedDataMap[
        TopoDS_Shape, NCollection_List[TopoDS_Shape], TopTools_ShapeMapHasher
    ]
    IndexedMapOfShape = NCollection_IndexedMap[TopoDS_Shape, TopTools_ShapeMapHasher]
    LabelSequence = NCollection_Sequence[TDF_Label]

    # ``nanocct.TopoDS`` is itself the namespace holding the downcasts.
    from build123d_mcp.occt import TopoDS  # type: ignore[attr-defined]
else:
    from build123d_mcp.occt.TopoDS import TopoDS

    try:
        from build123d_mcp.occt.TDF import TDF_LabelSequence as LabelSequence  # type: ignore[no-redef]
        from build123d_mcp.occt.TopTools import (  # type: ignore[no-redef]
            TopTools_HSequenceOfShape as HSequenceOfShape,
        )
        from build123d_mcp.occt.TopTools import (  # type: ignore[no-redef]
            TopTools_IndexedDataMapOfShapeListOfShape as IndexedDataMapOfShapeListOfShape,
        )
        from build123d_mcp.occt.TopTools import (  # type: ignore[no-redef]
            TopTools_IndexedMapOfShape as IndexedMapOfShape,
        )
    except ImportError:  # OCP 8+
        from build123d_mcp.occt.collections import (  # type: ignore[no-redef]
            HSequence_TopoDS_Shape as HSequenceOfShape,
        )
        from build123d_mcp.occt.collections import (  # type: ignore[no-redef]
            IndexedDataMap_TopoDS_Shape_List_TopoDS_Shape_TopTools_ShapeMapHasher as IndexedDataMapOfShapeListOfShape,
        )
        from build123d_mcp.occt.collections import (  # type: ignore[no-redef]
            IndexedMap_TopoDS_Shape_TopTools_ShapeMapHasher as IndexedMapOfShape,
        )
        from build123d_mcp.occt.collections import (  # type: ignore[no-redef]
            Sequence_TDF_Label as LabelSequence,
        )


def _downcast(name: str):
    return getattr(TopoDS, f"{name}_s", None) or getattr(TopoDS, name)


to_face = _downcast("Face")
to_edge = _downcast("Edge")
to_vertex = _downcast("Vertex")
to_wire = _downcast("Wire")
to_solid = _downcast("Solid")
to_shell = _downcast("Shell")


def xyz(value: Any) -> tuple[float, float, float]:
    """Coordinates of a gp point, vector or direction (``Coord()`` differs)."""
    return (value.X(), value.Y(), value.Z())


def tessellate(shape: Any, *args: float) -> Any:
    """``shape.tessellate``, failing on a face that could not be meshed.

    build123d 0.15 skips such a face silently where earlier releases raised,
    which would pass a mesh with a hole in it off as complete.
    """
    result = shape.tessellate(*args)
    missing = sum(
        BRep_Tool.Triangulation_s(face.wrapped, TopLoc_Location()) is None for face in shape.faces()
    )
    if missing:
        raise RuntimeError(f"{missing} face(s) could not be tessellated")
    return result


def connect_edges_to_wires(edges: Any, tolerance: float) -> Any:
    """``ConnectEdgesToWires``: OCP fills an output sequence, nanocct returns it."""
    if BINDING == "nanocct":
        return ShapeAnalysis_FreeBounds.ConnectEdgesToWires_s(edges, tolerance, False)
    wires = HSequenceOfShape()
    ShapeAnalysis_FreeBounds.ConnectEdgesToWires_s(edges, tolerance, False, wires)
    return wires


def offset_surface(surface: Any, distance: float) -> Any:
    """``BRepOffset::Surface``: nanocct returns the status instead of taking it."""
    if BINDING == "nanocct":
        return BRepOffset.Surface_s(surface, distance)[0]
    return BRepOffset.Surface_s(surface, distance, BRepOffset_Good)


__all__ = [
    "HSequenceOfShape",
    "IndexedDataMapOfShapeListOfShape",
    "IndexedMapOfShape",
    "LabelSequence",
    "connect_edges_to_wires",
    "offset_surface",
    "tessellate",
    "to_edge",
    "to_face",
    "to_shell",
    "to_solid",
    "to_vertex",
    "to_wire",
    "xyz",
]
