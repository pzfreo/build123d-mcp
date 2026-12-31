"""Marshal worker render results into MCP content lists.

``render_view`` and ``render_drawing`` route through the worker and get back a
plain ``dict``; turning that into a ``list[ImageContent | TextContent]`` (with
tempfile fallback for file delivery) is the only real business logic left in those tool wrappers. Kept here so ``server.py`` stays
registration-only.
"""

import base64
import os
import tempfile

from mcp.types import ImageContent, TextContent

# Opt-in (--send-markers): add a ``[SEND: <path>]`` line for clients that deliver
# files by path. Off by default because other clients just see noise (#289).
SEND_MARKERS: bool = False


def _file_text(label: str, path: str) -> TextContent:
    text = f"{label} saved: {path}"
    if SEND_MARKERS:
        # Exactly what clients of the marker received before it became opt-in.
        marker = f"[SEND: {path}]"
        text = f"{text}\n{marker}" if label == "DXF" else marker
    return TextContent(type="text", text=text)


def marshal_render_view(result: dict) -> list:
    contents: list = []

    # Helper: prefer the user-requested save_to path (in result["<fmt>_path"])
    # over a fresh tempfile. When save_to is set, render_view has already
    # written the file at the requested path. When save_to is empty, fall back
    # to a tempfile.
    def _path_for(key: str, suffix: str) -> str:
        saved = result.get(f"{key}_path")
        if saved:
            return saved
        fd, p = tempfile.mkstemp(suffix=suffix, prefix="build123d_")
        os.close(fd)
        with open(p, "wb") as f:
            f.write(result[key])
        return p

    if "png" in result:
        contents.append(
            ImageContent(
                type="image",
                data=base64.b64encode(result["png"]).decode(),
                mime_type="image/png",
            )
        )
        # The image is already delivered inline, so write a file only if asked.
        if result.get("png_path") or SEND_MARKERS:
            contents.append(_file_text("PNG", _path_for("png", ".png")))

    if "svg" in result:
        contents.append(_file_text("SVG", _path_for("svg", ".svg")))

    # DXF is a CAD interchange format, not an image — return only the path,
    # without the ImageContent base64 round-trip.
    if "dxf" in result:
        contents.append(_file_text("DXF", _path_for("dxf", ".dxf")))
    if result.get("fallback"):
        contents.append(TextContent(type="text", text=result["fallback"]))
    if result.get("png_error"):
        contents.append(TextContent(type="text", text=f"PNG render failed: {result['png_error']}"))
    if result.get("png_warnings"):
        for w in result["png_warnings"]:
            contents.append(TextContent(type="text", text=f"Warning: {w}"))
    if result.get("label_warnings"):
        for w in result["label_warnings"]:
            contents.append(TextContent(type="text", text=f"Warning: {w}"))
    if result.get("render_mode"):
        contents.append(
            TextContent(
                type="text",
                text=f"Rendered via {result['render_mode']} pipeline.",
            )
        )
    return contents


def marshal_render_drawing(result: dict, svg_path: str, save_to: str) -> list:
    if "error" in result:
        return [TextContent(type="text", text=f"render_drawing error: {result['error']}")]

    contents: list = []
    if "png" in result:
        path = result.get("png_path") if save_to else None
        if not path and SEND_MARKERS:
            fd, path = tempfile.mkstemp(suffix=".png", prefix="build123d_drawing_")
            os.close(fd)
            with open(path, "wb") as f:
                f.write(result["png"])
        contents.append(
            ImageContent(
                type="image",
                data=base64.b64encode(result["png"]).decode(),
                mime_type="image/png",
            )
        )
        if path:
            contents.append(_file_text("PNG", path))
        contents.append(
            TextContent(
                type="text",
                text=f"Rasterised {svg_path} to PNG ({result['size_bytes']} bytes, width={result['width']}px).",
            )
        )
    return contents
