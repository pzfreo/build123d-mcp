"""Unit tests for the render result-marshalling helpers (tools/_marshal.py).

render_view's marshalling is covered end-to-end by
test_outcomes.py::test_mcp_render_returns_image_and_file_path; render_drawing's
marshalled output (ImageContent + optional path + "Rasterised …" message) had
no test, so these lock it after the #183 part-B extraction.
"""

import base64
import os

import pytest

from build123d_mcp.tools import _marshal
from build123d_mcp.tools._marshal import marshal_render_drawing, marshal_render_view

_PNG = b"\x89PNG\r\n\x1a\nfake-bytes"


def test_marshal_render_drawing_error_branch():
    out = marshal_render_drawing({"error": "boom"}, "d.svg", "")
    assert len(out) == 1
    assert out[0].type == "text"
    assert out[0].text == "render_drawing error: boom"


def test_marshal_render_drawing_png_to_tempfile(monkeypatch):
    monkeypatch.setattr(_marshal, "SEND_MARKERS", True)
    out = marshal_render_drawing(
        {"png": _PNG, "size_bytes": len(_PNG), "width": 120}, "drawing.svg", ""
    )
    assert out[0].type == "image"
    assert out[0].mime_type == "image/png"
    assert out[0].data == base64.b64encode(_PNG).decode()

    assert out[1].text.startswith("[SEND: ")
    sent = out[1].text[len("[SEND: ") : -1]
    assert os.path.basename(sent).startswith("build123d_drawing_")
    assert os.path.isfile(sent)
    os.unlink(sent)

    assert out[2].text == f"Rasterised drawing.svg to PNG ({len(_PNG)} bytes, width=120px)."


def test_marshal_render_drawing_uses_save_to_path():
    # When save_to is set and the worker wrote the file, deliver that path
    # directly (no tempfile) — preserves the `if save_to and png_path` branch.
    out = marshal_render_drawing(
        {"png": _PNG, "png_path": "/tmp/out.png", "size_bytes": 9, "width": 50},
        "drawing.svg",
        "/tmp/out.png",
    )
    assert out[1].text == "PNG saved: /tmp/out.png"


def test_png_is_inline_only_by_default(monkeypatch):
    """No marker, and no tempfile nobody asked for (#289)."""

    def no_tempfile(*args, **kwargs):
        pytest.fail("wrote a tempfile for an inline PNG")

    monkeypatch.setattr(_marshal.tempfile, "mkstemp", no_tempfile)
    assert [c.type for c in marshal_render_view({"png": _PNG})] == ["image"]
    drawing = marshal_render_drawing({"png": _PNG, "size_bytes": 9, "width": 50}, "d.svg", "")
    assert [c.type for c in drawing] == ["image", "text"]
    assert "SEND" not in drawing[1].text


@pytest.mark.parametrize("fmt", ["png", "svg", "dxf"])
@pytest.mark.parametrize("markers", [False, True])
def test_saved_path_is_reported_and_marker_is_opt_in(monkeypatch, fmt, markers):
    monkeypatch.setattr(_marshal, "SEND_MARKERS", markers)
    path = f"/tmp/part.{fmt}"
    text = marshal_render_view({fmt: _PNG, f"{fmt}_path": path})[-1].text
    saved, marker = f"{fmt.upper()} saved: {path}", f"[SEND: {path}]"
    if not markers:
        assert text == saved
    else:  # the exact text sent before the marker became opt-in
        assert text == (f"{saved}\n{marker}" if fmt == "dxf" else marker)
