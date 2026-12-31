"""Tests for failure_class classification in execute() error responses."""

import json

import pytest

from build123d_mcp.session import Session
from build123d_mcp.tools.execute import execute_code


@pytest.fixture
def session():
    s = Session()
    s.execute("from build123d import *")
    return s


def _get_failure_class(result: str) -> str | None:
    """Extract failure_class from the JSON appended to an error response."""
    # The JSON is appended after a blank line at the end of the error message.
    for line in reversed(result.splitlines()):
        line = line.strip()
        if line.startswith("{") and "failure_class" in line:
            return json.loads(line)["failure_class"]
    return None


def test_boolean_fail_classification(session):
    # Can't get geom adaptor message is triggered by ExtensionLine on short paths,
    # but we can simulate it directly via a string the classification checks for.
    # Easiest: force a ValueError whose message contains the sentinel.
    code = """
from build123d import *
raise ValueError("Can't get geom adaptor of empty wire")
"""
    result = execute_code(session, code)
    assert result.startswith("Error:")
    fc = _get_failure_class(result)
    assert fc == "boolean_fail", f"Expected boolean_fail, got {fc!r}. Full result:\n{result}"


def test_syntax_error_classification(session):
    code = "def foo(:\n    pass"
    result = execute_code(session, code)
    assert result.startswith("Error:")
    fc = _get_failure_class(result)
    assert fc == "syntax_error", f"Expected syntax_error, got {fc!r}. Full result:\n{result}"


def test_import_blocked_classification(session):
    code = "import os"
    result = execute_code(session, code)
    assert result.startswith("Error:")
    fc = _get_failure_class(result)
    assert fc == "import_blocked", f"Expected import_blocked, got {fc!r}. Full result:\n{result}"


def test_suggested_fix_present(session):
    code = "import os"
    result = execute_code(session, code)
    # Find the JSON block
    for line in reversed(result.splitlines()):
        line = line.strip()
        if line.startswith("{") and "failure_class" in line:
            data = json.loads(line)
            assert "suggested_fix" in data
            assert len(data["suggested_fix"]) > 10
            return
    pytest.fail("No failure_class JSON found in result")


def test_successful_execute_has_no_failure_class(session):
    result = execute_code(session, "x = 1 + 1")
    assert "failure_class" not in result


def test_shapelist_attr_classification(session):
    """AttributeError on ShapeList should classify as shapelist_attr, not selector_empty."""
    code = "result = ShapeList([Box(10,10,10), Cylinder(3,12)])\nv = result.volume"
    result = execute_code(session, code)
    assert result.startswith("Error:"), f"Expected error, got: {result!r}"
    fc = _get_failure_class(result)
    assert fc == "shapelist_attr", f"Expected shapelist_attr, got {fc!r}. Full result:\n{result}"


def test_shapelist_attr_hint_mentions_part(session):
    code = "result = ShapeList([Box(10,10,10), Cylinder(3,12)])\nv = result.volume"
    result = execute_code(session, code)
    assert "Part" in result


def test_allowed_but_absent_package_says_how_to_install_it(monkeypatch, session):
    """An allowed package that is not installed, like draftwright, is not 'unknown' (#475)."""
    import build123d_mcp.security as security

    monkeypatch.setattr(security, "EXTRA_ALLOWED_IMPORTS", {"absent_pkg_xyz"})
    result = execute_code(session, "import absent_pkg_xyz")
    assert _get_failure_class(result) == "module_missing"
    assert "'absent_pkg_xyz' is not installed" in result
    assert "--with" in result


@pytest.mark.parametrize("name", ["OCP", "nanocct", "build123d.nope"])
def test_missing_binding_or_submodule_is_not_an_install_problem(name):
    from build123d_mcp.tools.execute import _classify_from_error_string

    msg = f"Error: ModuleNotFoundError: No module named '{name}'"
    assert _classify_from_error_string(msg)["failure_class"] == "unknown"


def test_incompatible_package_is_not_reported_as_a_sandbox_block(monkeypatch, tmp_path, session):
    """Installed but broken is different from absent or blocked (#475)."""
    (tmp_path / "broken_pkg_xyz.py").write_text("from build123d import NoSuchName\n")
    monkeypatch.syspath_prepend(tmp_path)
    result = execute_code(session, "import broken_pkg_xyz")
    assert _get_failure_class(result) == "import_failed"
    assert "Import blocked" not in result


def test_blocked_occt_import_is_not_a_fillet_failure(session):
    from build123d_mcp.occt import BINDING

    result = execute_code(session, f"from {BINDING} import OSD")
    assert _get_failure_class(result) == "import_blocked"
    assert "Import blocked" in result
