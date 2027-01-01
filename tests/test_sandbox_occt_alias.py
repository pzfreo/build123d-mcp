"""``build123d_mcp.occt`` in the sandbox: the binding's rules, and no way into the server."""

import pytest

from build123d_mcp.occt import BINDING
from build123d_mcp.security import check_ast, make_restricted_builtins


def run(code: str) -> dict:
    check_ast(code)
    return run_without_ast_check(code)


def run_without_ast_check(code: str) -> dict:
    namespace = {"__builtins__": make_restricted_builtins()}
    exec(code, namespace)
    return namespace


@pytest.mark.parametrize(
    "code",
    [
        "from build123d_mcp.occt.gp import gp_Pnt\nx = gp_Pnt(1, 2, 3).X()",
        "import build123d_mcp.occt.gp\nx = build123d_mcp.occt.gp.gp_Pnt(1, 2, 3).X()",
        "import build123d_mcp.occt.gp as gp\nx = gp.gp_Pnt(1, 2, 3).X()",
        "from build123d_mcp.occt import gp\nx = gp.gp_Pnt(1, 2, 3).X()",
    ],
)
def test_every_import_form_works(code):
    assert run(code)["x"] == 1


def test_topods_downcast():
    code = (
        "from build123d import Box\n"
        "from build123d_mcp.occt.TopoDS import TopoDS, TopoDS_Face\n"
        "ok = isinstance(TopoDS.Face(Box(1, 2, 3).faces()[0].wrapped), TopoDS_Face)"
    )
    assert run(code)["ok"]


BLOCKED = [
    "import build123d_mcp",
    "import build123d_mcp.session",
    "import build123d_mcp.occtx",
    "from build123d_mcp import occt",
    "from build123d_mcp import session",
    "import build123d_mcp.occt.OSD",
    "from build123d_mcp.occt import OSD",
    "from build123d_mcp.occt.STEPControl import STEPControl_Writer",
]


@pytest.mark.parametrize("code", BLOCKED)
def test_blocked_by_the_ast_check(code):
    with pytest.raises(ValueError, match="not allowed"):
        check_ast(code)


@pytest.mark.parametrize("code", BLOCKED)
def test_blocked_by_the_runtime_import_as_well(code):
    with pytest.raises(ImportError):
        run_without_ast_check(code)


@pytest.mark.parametrize(
    "path",
    [
        "build123d_mcp.session",
        "build123d_mcp.security",
        "build123d_mcp.occt.sys",
        "build123d_mcp.occt.importlib",
        "build123d_mcp.occt.OSD",
        f"build123d_mcp.occt.{BINDING}",
    ],
)
def test_attributes_do_not_lead_to_the_server_or_blocked_modules(path):
    import build123d_mcp.session  # noqa: F401  (loaded, so a leak would be reachable)

    with pytest.raises(AttributeError):
        run(f"import build123d_mcp.occt.gp\n{path}")


@pytest.mark.parametrize("name", ["sys", "importlib", "ModuleType", "BINDING"])
def test_the_alias_package_itself_is_not_exposed(name):
    with pytest.raises(ImportError):
        run_without_ast_check(f"from build123d_mcp.occt import {name}")
