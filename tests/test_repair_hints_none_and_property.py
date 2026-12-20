"""Hints for an empty Solid intersection (None) and for calling is_valid()."""

import pytest
from build123d import Box, Pos

from build123d_mcp.session import Session
from build123d_mcp.tools.execute import execute_code


def _run(code: str) -> str:
    session = Session()
    session.execute("from build123d import *")
    return execute_code(session, code)


@pytest.mark.skipif(
    (Box(1, 1, 1).solid() & (Pos(5, 0, 0) * Box(1, 1, 1)).solid()) is not None,
    reason="build123d 0.14+ returns an empty shape, not None, so there is no error",
)
def test_empty_solid_intersection_hint():
    result = _run(
        "a = Box(1, 1, 1).solid()\nb = (Pos(5, 0, 0) * Box(1, 1, 1)).solid()\nr = a & b\nr.volume\n"
    )
    assert result.startswith("Error: AttributeError: 'NoneType'"), result
    assert "test `if r is None`" in result
    assert "`Part & Part`" in result


def test_is_valid_called_as_method_hint():
    result = _run("Box(1, 1, 1).is_valid()\n")
    assert result.startswith("Error: TypeError: 'bool' object is not callable"), result
    assert "`is_valid` is a property" in result
