"""Hints for an empty Solid intersection (None) and for calling is_valid()."""

from build123d_mcp.session import Session
from build123d_mcp.tools.execute import execute_code


def _run(code: str) -> str:
    session = Session()
    session.execute("from build123d import *")
    return execute_code(session, code)


def test_empty_solid_intersection_hint():
    result = _run(
        "a = Box(1, 1, 1).solid()\n"
        "b = (Pos(5, 0, 0) * Box(1, 1, 1)).solid()\n"
        "r = a & b\n"
        "r.volume\n"
    )
    assert result.startswith("Error: AttributeError: 'NoneType'"), result
    assert "test `if r is None`" in result
    assert "`Part & Part`" in result


def test_is_valid_called_as_method_hint():
    result = _run("Box(1, 1, 1).is_valid()\n")
    assert result.startswith("Error: TypeError: 'bool' object is not callable"), result
    assert "`is_valid` is a property" in result
