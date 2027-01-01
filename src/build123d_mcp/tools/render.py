import math
import os
import sys

_xvfb_started = False


def _ensure_display() -> None:
    """Spawn Xvfb on Linux when no DISPLAY is set, mirroring what
    pyvista.start_xvfb() did before pyvista 0.48 removed it.

    Idempotent. No-op on macOS/Windows (which have a display) or when
    DISPLAY is already set. If the Xvfb binary is missing, leaves
    DISPLAY unset and lets the VTK render fail; the caller's SVG
    fallback then takes over.
    """
    global _xvfb_started
    if _xvfb_started or sys.platform != "linux" or os.environ.get("DISPLAY"):
        return

    import random
    import shutil
    import subprocess
    import time

    if not shutil.which("Xvfb"):
        return

    for _ in range(5):
        display_num = random.randint(100, 999)
        lock_file = f"/tmp/.X{display_num}-lock"
        if os.path.exists(lock_file):
            continue
        try:
            proc = subprocess.Popen(
                ["Xvfb", f":{display_num}", "-screen", "0", "1024x768x24", "-ac"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            return

        for _ in range(30):
            time.sleep(0.1)
            if os.path.exists(lock_file):
                break

        if proc.poll() is None and os.path.exists(lock_file):
            os.environ["DISPLAY"] = f":{display_num}"
            _xvfb_started = True
            return

        try:
            proc.kill()
        except Exception:
            pass


_PALETTE = [
    "lightblue",
    "lightcoral",
    "lightgreen",
    "lightyellow",
    "plum",
    "peachpuff",
    "lightcyan",
]

_QUALITY = {
    "preview": {"linear_deflection": 0.01, "angular_deflection": 0.3},
    "standard": {"linear_deflection": 0.001, "angular_deflection": 0.1},
    "high": {"linear_deflection": 0.0005, "angular_deflection": 0.02},
}

_VALID_CLIP_PLANES = ("x", "y", "z", "+x", "-x", "+y", "-y", "+z", "-z", "xy", "xz", "yz")


def _shape_color_hex(shape) -> str | None:
    """The shape's own color as '#rrggbb', if it has one."""
    from matplotlib.colors import to_hex

    from build123d_mcp.tools.export import shape_color

    color = shape_color(shape)
    return None if color is None else to_hex(tuple(color)[:3])


def _view_direction_vector(
    direction: str, azimuth: float, elevation: float
) -> tuple[float, float, float]:
    """Effective camera position unit vector for clip-plane auto-orientation."""
    base_dir = "iso" if direction == "sheet" else direction
    dx, dy, dz = _camera_direction(base_dir)[0]
    up = _camera_direction(base_dir)[1]
    if azimuth == 0.0 and elevation == 0.0:
        return (dx, dy, dz)

    def _rot(v, k, rad):
        kl = math.sqrt(k[0] * k[0] + k[1] * k[1] + k[2] * k[2])
        if kl < 1e-12:
            return v
        kx, ky, kz = k[0] / kl, k[1] / kl, k[2] / kl
        ca, sa = math.cos(rad), math.sin(rad)
        dot = kx * v[0] + ky * v[1] + kz * v[2]
        cx = ky * v[2] - kz * v[1]
        cy = kz * v[0] - kx * v[2]
        cz = kx * v[1] - ky * v[0]
        return (
            v[0] * ca + cx * sa + kx * dot * (1.0 - ca),
            v[1] * ca + cy * sa + ky * dot * (1.0 - ca),
            v[2] * ca + cz * sa + kz * dot * (1.0 - ca),
        )

    d = (dx, dy, dz)
    if azimuth != 0.0:
        d = _rot(d, up, math.radians(azimuth))
    if elevation != 0.0:
        rx = d[1] * up[2] - d[2] * up[1]
        ry = d[2] * up[0] - d[0] * up[2]
        rz = d[0] * up[1] - d[1] * up[0]
        d = _rot(d, (rx, ry, rz), math.radians(elevation))
    return d


def _resolve_clip_spec(
    clip_plane: str, view_vec: tuple[float, float, float]
) -> tuple[str, list[tuple[str, tuple[float, float, float]]]]:
    """Return ('single'|'wedge', [(axis, keep_normal), ...]).

    - Explicit '+x'/'-x' keeps the requested +axis or -axis half-space.
    - Unsigned 'x'/'y'/'z' keeps the half-space AWAY from the camera so the cut plane
      faces the viewer instead of leaving the uncut exterior blocking the cut.
    - 'xy'/'xz'/'yz' performs a 270-deg 3/4 quarter-wedge cutaway removing the quadrant
      facing the camera while preserving the other three quadrants.
    """
    axis_idx = {"x": 0, "y": 1, "z": 2}
    unit_vec = {
        ("x", 1): (1.0, 0.0, 0.0),
        ("x", -1): (-1.0, 0.0, 0.0),
        ("y", 1): (0.0, 1.0, 0.0),
        ("y", -1): (0.0, -1.0, 0.0),
        ("z", 1): (0.0, 0.0, 1.0),
        ("z", -1): (0.0, 0.0, -1.0),
    }
    if clip_plane in ("+x", "-x", "+y", "-y", "+z", "-z"):
        sgn = 1 if clip_plane[0] == "+" else -1
        ax = clip_plane[1]
        return "single", [(ax, unit_vec[(ax, sgn)])]
    if clip_plane in ("x", "y", "z"):
        v_comp = view_vec[axis_idx[clip_plane]]
        keep_sgn = -1 if v_comp >= 0.0 else 1
        return "single", [(clip_plane, unit_vec[(clip_plane, keep_sgn)])]
    if clip_plane in ("xy", "xz", "yz"):
        planes = []
        for ax in (clip_plane[0], clip_plane[1]):
            v_comp = view_vec[axis_idx[ax]]
            keep_sgn = -1 if v_comp >= 0.0 else 1
            planes.append((ax, unit_vec[(ax, keep_sgn)]))
        return "wedge", planes
    raise ValueError(
        f"Unknown clip_plane '{clip_plane}'. Use: x, y, z, +x, -x, +y, -y, +z, -z, xy, xz, yz"
    )


# Wall-clock budget for tessellating ALL of a render's shapes out-of-process.
# Kept safely below WorkerSession._RENDER_TIMEOUT (120s) so the bounded subprocess
# is always killed — returning a clean error with the session intact — before the
# parent op-timeout SIGKILLs the whole worker (which would destroy session state).
# OCC BRepMesh is un-interruptible, so this is the only way to bound it; the
# worker is a daemon, so it must be a real subprocess, not multiprocessing.
_TESS_BUDGET_S = 75
# VTK's macOS render, likewise bounded in a real subprocess (#357). The two stages
# run sequentially, so _TESS_BUDGET_S + _VTK_BUDGET_S + _RENDER_OVERHEAD_MARGIN_S
# must stay <= WorkerSession._RENDER_TIMEOUT, so an overrun in either fires its own
# clean guard before the parent's watchdog SIGKILLs the whole session. The margin
# covers parent-side work (per-shape STEP export, pickle, subprocess spawn, PNG
# read) that runs outside either budget; test_worker_timeouts pins the inequality.
_VTK_BUDGET_S = 60
_RENDER_OVERHEAD_MARGIN_S = 15


class _RenderBudgetExceeded(RuntimeError):
    """A render stage (tessellation or VTK) blew its own subprocess budget. Raised
    instead of a bare RuntimeError so render_view can surface it directly rather
    than spending the *remaining* op-budget on the unbounded SVG fallback — which,
    after both stages are already near their limits, could push the op past the
    parent watchdog and SIGKILL the session (the very failure the budgets prevent)."""


_VALID_FORMATS = ("png", "svg", "dxf", "both")


def _resolve_shapes(session, objects: str):
    """Return list of (name, shape, color_or_None) tuples based on objects selector.

    Each entry in the comma-separated objects string may be 'name' or 'name:color'.
    """
    if objects:
        result = []
        for entry in [e.strip() for e in objects.split(",") if e.strip()]:
            if ":" in entry:
                name, color = entry.split(":", 1)
                name, color = name.strip(), color.strip()
            else:
                name, color = entry, None
            if name not in session.objects:
                raise ValueError(f"Unknown object(s): {name}")
            result.append((name, session.objects[name], color))
        return result
    if session.objects:
        grouped_members = {
            member
            for aggregate, members in getattr(session, "object_groups", {}).items()
            if aggregate in session.objects
            for member in members
        }
        return [
            (name, shape, None)
            for name, shape in session.objects.items()
            if name not in grouped_members
        ]
    if session.current_shape is not None:
        return [("shape", session.current_shape, None)]
    raise ValueError("No shape in session. Execute code to create geometry first.")


def _color_to_rgb(name: str) -> tuple[float, float, float]:
    from matplotlib.colors import to_rgb

    return to_rgb(name)


def _camera_direction(
    direction: str,
) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    """Return (position_unit_vector, view_up) for the named view direction."""
    if direction == "top":
        return (0.0, 0.0, 1.0), (0.0, 1.0, 0.0)
    if direction == "front":
        return (0.0, -1.0, 0.0), (0.0, 0.0, 1.0)
    if direction == "side":
        return (1.0, 0.0, 0.0), (0.0, 0.0, 1.0)
    return (1.0, 1.0, 1.0), (0.0, 0.0, 1.0)  # iso


def _resolve_object_labels(shapes) -> list[tuple[tuple[float, float, float], str]]:
    """Return [(position, name)] for each rendered shape with a non-default name."""
    out = []
    for name, shape, _color in shapes:
        if not name or name == "shape":
            # auto-name from bare current_shape — labelling it "shape" adds noise
            continue
        try:
            c = shape.center()
            out.append(((c.X, c.Y, c.Z), name))
        except Exception:
            try:
                bb = shape.bounding_box()
                c = bb.center
                out.append(((c.X, c.Y, c.Z), name))
            except Exception:
                pass
    return out


def _resolve_highlights(
    session, shapes, highlights
) -> list[tuple[tuple[float, float, float], str]]:
    """Validate and resolve highlight specs to [(position, label)].

    Each highlight must be a dict with keys: object, type, index, label.
    Raises ValueError for any malformed or unresolvable entry.
    """
    if not highlights:
        return []
    rendered_names = {name for name, _, _ in shapes}
    out = []
    for h in highlights:
        if not isinstance(h, dict):
            raise ValueError(f"highlight must be a dict, got {type(h).__name__}: {h!r}")
        missing = [k for k in ("object", "type", "index", "label") if k not in h]
        if missing:
            raise ValueError(f"highlight missing required key(s) {missing}: {h!r}")
        obj_name = h["object"]
        ent_type = h["type"]
        index = h["index"]
        label = str(h["label"])

        if obj_name not in session.objects:
            raise ValueError(
                f"highlight references unknown object '{obj_name}'. "
                f"Register it first with show(shape, '{obj_name}')."
            )
        if obj_name not in rendered_names:
            raise ValueError(
                f"highlight references '{obj_name}' which is registered but not in the rendered set. "
                f"Add it to objects= or omit the highlight."
            )
        if ent_type not in ("face", "edge", "vertex"):
            raise ValueError(
                f"highlight type must be 'face', 'edge', or 'vertex', got '{ent_type}'"
            )
        if not isinstance(index, int):
            raise ValueError(f"highlight index must be int, got {type(index).__name__}: {index!r}")

        shape = session.objects[obj_name]
        items = {"face": shape.faces(), "edge": shape.edges(), "vertex": shape.vertices()}[ent_type]
        n = len(items)
        if not (0 <= index < n):
            raise ValueError(
                f"highlight {ent_type} index {index} out of range for '{obj_name}' (valid: 0..{n - 1})"
            )
        entity = items[index]
        try:
            c = entity.center()
            position = (c.X, c.Y, c.Z)
        except Exception:
            try:
                position = (entity.X, entity.Y, entity.Z)
            except Exception as exc:
                raise ValueError(
                    f"could not compute position for {obj_name}.{ent_type}[{index}]: {exc}"
                )
        out.append((position, label))
    return out


def _add_label_actors(renderer, labels) -> None:
    """Add billboard text actors at each (position, text) pair.

    The renderer should be a depth-cleared overlay layer so labels at interior
    points (e.g. a solid's centroid) aren't occluded by the geometry.
    """
    if not labels:
        return
    import vtk

    for position, text in labels:
        actor = vtk.vtkBillboardTextActor3D()
        actor.SetPosition(*position)
        actor.SetInput(str(text))
        prop = actor.GetTextProperty()
        prop.SetFontSize(16)
        prop.SetColor(0.0, 0.0, 0.0)
        prop.SetBold(True)
        prop.SetBackgroundColor(1.0, 1.0, 1.0)
        prop.SetBackgroundOpacity(0.85)
        prop.SetFrame(True)
        prop.SetFrameColor(0.2, 0.2, 0.2)
        renderer.AddActor(actor)


def _vtk_clip_half(poly, origin, normal):
    import vtk

    plane = vtk.vtkPlane()
    plane.SetOrigin(*origin)
    plane.SetNormal(*normal)
    clipper = vtk.vtkClipPolyData()
    clipper.SetInputData(poly)
    clipper.SetClipFunction(plane)
    clipper.SetInsideOut(False)
    clipper.Update()
    return clipper.GetOutput()


def _build_vtk_meshes(
    shape_data,
    clip_plane: str,
    clip_at: float | None,
    view_vec: tuple[float, float, float] = (1.0, 1.0, 1.0),
):
    """Build clipped, normal-oriented (vtkPolyData, (r, g, b)) items once per render."""
    import vtk

    # Middle of the box around all shapes, so multi-part assemblies clip on one shared plane
    all_xs: list[float] = []
    all_ys: list[float] = []
    all_zs: list[float] = []
    if clip_plane and clip_at is None:
        for _n, vert_tuples, _t, _c in shape_data:
            if vert_tuples:
                xs = [v[0] for v in vert_tuples]
                ys = [v[1] for v in vert_tuples]
                zs = [v[2] for v in vert_tuples]
                all_xs.extend((min(xs), max(xs)))
                all_ys.extend((min(ys), max(ys)))
                all_zs.extend((min(zs), max(zs)))
    gcx = (min(all_xs) + max(all_xs)) / 2.0 if all_xs else 0.0
    gcy = (min(all_ys) + max(all_ys)) / 2.0 if all_ys else 0.0
    gcz = (min(all_zs) + max(all_zs)) / 2.0 if all_zs else 0.0

    def _plane_origin(ax: str) -> tuple[float, float, float]:
        val = clip_at if clip_at is not None else {"x": gcx, "y": gcy, "z": gcz}[ax]
        return {"x": (val, 0.0, 0.0), "y": (0.0, val, 0.0), "z": (0.0, 0.0, val)}[ax]

    clip_mode, clip_planes = (
        _resolve_clip_spec(clip_plane, view_vec) if clip_plane else ("none", [])
    )

    built = []
    for i, (_name, vert_tuples, tri_list, obj_color) in enumerate(shape_data):
        points = vtk.vtkPoints()
        for v in vert_tuples:
            points.InsertNextPoint(v[0], v[1], v[2])

        cells = vtk.vtkCellArray()
        for tri in tri_list:
            cells.InsertNextCell(3)
            cells.InsertCellPoint(tri[0])
            cells.InsertCellPoint(tri[1])
            cells.InsertCellPoint(tri[2])

        poly = vtk.vtkPolyData()
        poly.SetPoints(points)
        poly.SetPolys(cells)

        if clip_mode == "single":
            ax, normal = clip_planes[0]
            poly = _vtk_clip_half(poly, _plane_origin(ax), normal)
        elif clip_mode == "wedge":
            # Disjoint 3/4 wedge decomposition: (~A) U (A & ~B) removes only the
            # camera-facing quadrant (A & B) with zero duplicate triangles.
            (ax_a, keep_a), (ax_b, keep_b) = clip_planes
            orig_a, orig_b = _plane_origin(ax_a), _plane_origin(ax_b)
            front_a_normal = (-keep_a[0], -keep_a[1], -keep_a[2])
            part_back_a = _vtk_clip_half(poly, orig_a, keep_a)
            part_front_a = _vtk_clip_half(poly, orig_a, front_a_normal)
            part_wedge_b = _vtk_clip_half(part_front_a, orig_b, keep_b)
            appender = vtk.vtkAppendPolyData()
            appender.AddInputData(part_back_a)
            appender.AddInputData(part_wedge_b)
            appender.Update()
            poly = appender.GetOutput()

        if clip_mode != "none":
            poly = _weld(poly)

        # Compute vertex normals so Phong shading works on both B-rep tessellations
        # and imported mesh shells (STL), where face orientations may be inconsistent.
        normals_filter = vtk.vtkPolyDataNormals()
        normals_filter.SetInputData(poly)
        normals_filter.ComputePointNormalsOn()
        normals_filter.ConsistencyOn()
        normals_filter.AutoOrientNormalsOn()
        normals_filter.Update()
        poly = normals_filter.GetOutput()

        rgb = _color_to_rgb(obj_color if obj_color else _PALETTE[i % len(_PALETTE)])
        built.append((poly, rgb))
    return built


def _weld(poly):
    """Join coincident points: the per-face meshes meet only up to rounding, and a cut
    along existing vertices leaves slivers. Both would otherwise show as false edges."""
    import vtk

    clean = vtk.vtkCleanPolyData()
    clean.SetInputData(poly)
    clean.ToleranceIsAbsoluteOn()
    clean.SetAbsoluteTolerance(poly.GetLength() * 1e-6)
    clean.ConvertPolysToLinesOff()
    clean.ConvertLinesToPointsOff()
    clean.Update()
    return clean.GetOutput()


def _edge_actor(poly):
    """Dark lines along sharp edges and cut outlines."""
    import vtk

    edges = vtk.vtkFeatureEdges()
    edges.SetInputData(_weld(poly))
    edges.SetFeatureAngle(25.0)
    edges.NonManifoldEdgesOff()
    edges.ManifoldEdgesOff()
    edges.ColoringOff()
    mapper = vtk.vtkPolyDataMapper()
    mapper.SetInputConnection(edges.GetOutputPort())
    mapper.ScalarVisibilityOff()
    mapper.SetResolveCoincidentTopologyToPolygonOffset()
    actor = vtk.vtkActor()
    actor.SetMapper(mapper)
    actor.GetProperty().SetColor(0.1, 0.1, 0.1)
    actor.GetProperty().SetLineWidth(1.5)
    actor.GetProperty().LightingOff()
    return actor


def _attach_actors(renderer, built_meshes, edges: bool = False) -> int:
    import vtk

    count = 0
    for poly, (r, g, b) in built_meshes:
        mapper = vtk.vtkPolyDataMapper()
        mapper.SetInputData(poly)
        actor = vtk.vtkActor()
        actor.SetMapper(mapper)
        prop = actor.GetProperty()
        prop.SetColor(r, g, b)
        prop.SetAmbient(0.3)
        prop.SetDiffuse(0.7)
        prop.SetSpecular(0.2)
        prop.SetInterpolationToPhong()
        renderer.AddActor(actor)
        if edges:
            renderer.AddActor(_edge_actor(poly))
        count += 1
    return count


def _vtk_render_tesselated(
    shape_data, direction, clip_plane, clip_at, azimuth, elevation, labels=None
) -> bytes:
    """Pure VTK render from pre-tessellated mesh data.

    shape_data: list of (name, [(x,y,z), ...], [(i,j,k), ...], color_or_None)

    Separated from _do_render_png so it can be called in a subprocess on macOS,
    where VTK's Cocoa context creation freezes the window server on cold-start.
    """
    import tempfile

    import vtk

    # Silence VTK's warning stream before any VTK object is created. On macOS the
    # Cocoa backend floods the caller's terminal with "Failed to get alpha color
    # buffer size" warnings via its own output channel, escaping stderr
    # redirection (#208). These warnings do not affect the rendered output.
    # Guard to macOS only: on Linux, VTK uses its warning channel for OSMesa/EGL
    # init failures; silencing it there would make blank-PNG returns undiagnosable.
    if sys.platform == "darwin":
        vtk.vtkObject.GlobalWarningDisplayOff()

    _ensure_display()

    view_vec = _view_direction_vector(direction, azimuth, elevation)
    built_meshes = _build_vtk_meshes(shape_data, clip_plane, clip_at, view_vec=view_vec)
    if not built_meshes:
        raise RuntimeError("No geometry to render")

    render_window = vtk.vtkRenderWindow()
    render_window.SetOffScreenRendering(1)
    if labels:
        render_window.SetNumberOfLayers(2)

    if direction == "sheet":
        # Standard 3rd-angle 2x2 contact sheet: TOP (+Z) above FRONT (-Y),
        # RIGHT (+X) beside FRONT (-Y), ISO at top-right. Orthographic panels use
        # parallel projection so walls/holes align 1:1 without perspective parallax.
        render_window.SetSize(1200, 900)
        panels = (
            ((0.0, 0.5, 0.5, 1.0), "top", "TOP (+Z)", True, (0.985, 0.99, 1.0)),
            ((0.5, 0.5, 1.0, 1.0), "iso", "ISO", False, (1.0, 1.0, 1.0)),
            ((0.0, 0.0, 0.5, 0.5), "front", "FRONT (-Y)", True, (1.0, 1.0, 1.0)),
            ((0.5, 0.0, 1.0, 0.5), "side", "RIGHT (+X)", True, (0.985, 0.99, 1.0)),
        )
        for vp, cam_dir, title, parallel, bg in panels:
            ren = vtk.vtkRenderer()
            ren.SetViewport(*vp)
            ren.SetBackground(*bg)
            # Each panel removes the half nearest its own camera.
            if clip_plane:
                turn = (azimuth, elevation) if cam_dir == "iso" else (0.0, 0.0)
                built_meshes = _build_vtk_meshes(
                    shape_data, clip_plane, clip_at, _view_direction_vector(cam_dir, *turn)
                )
            # Seen square on, a raised face shades like the one below it, so draw edges.
            _attach_actors(ren, built_meshes, edges=parallel)

            title_actor = vtk.vtkTextActor()
            title_actor.SetInput(title)
            title_actor.GetPositionCoordinate().SetCoordinateSystemToNormalizedViewport()
            title_actor.SetPosition(0.03, 0.92)
            tprop = title_actor.GetTextProperty()
            tprop.SetFontSize(16)
            tprop.SetBold(True)
            tprop.SetColor(0.15, 0.18, 0.22)
            ren.AddViewProp(title_actor)

            cam = ren.GetActiveCamera()
            cam.SetParallelProjection(parallel)
            pos, up = _camera_direction(cam_dir)
            cam.SetPosition(*pos)
            cam.SetFocalPoint(0.0, 0.0, 0.0)
            cam.SetViewUp(*up)
            ren.ResetCamera()
            if cam_dir == "iso" and (azimuth != 0.0 or elevation != 0.0):
                cam.Azimuth(azimuth)
                cam.Elevation(elevation)
                cam.OrthogonalizeViewUp()
                ren.ResetCameraClippingRange()
            render_window.AddRenderer(ren)

            if labels:
                lren = vtk.vtkRenderer()
                lren.SetViewport(*vp)
                lren.SetActiveCamera(cam)
                lren.SetLayer(1)
                _add_label_actors(lren, labels)
                render_window.AddRenderer(lren)
    else:
        renderer = vtk.vtkRenderer()
        renderer.SetBackground(1.0, 1.0, 1.0)
        render_window.SetSize(800, 600)
        render_window.AddRenderer(renderer)

        _attach_actors(renderer, built_meshes)

        if labels:
            label_renderer = vtk.vtkRenderer()
            label_renderer.SetActiveCamera(renderer.GetActiveCamera())
            label_renderer.SetLayer(1)
            render_window.AddRenderer(label_renderer)
            _add_label_actors(label_renderer, labels)

        # Camera setup
        camera = renderer.GetActiveCamera()
        camera.SetParallelProjection(False)
        pos, up = _camera_direction(direction)
        camera.SetPosition(*pos)
        camera.SetFocalPoint(0.0, 0.0, 0.0)
        camera.SetViewUp(*up)
        renderer.ResetCamera()

        if azimuth != 0.0 or elevation != 0.0:
            camera.Azimuth(azimuth)
            camera.Elevation(elevation)
            camera.OrthogonalizeViewUp()
            renderer.ResetCameraClippingRange()

    render_window.Render()

    w2i = vtk.vtkWindowToImageFilter()
    w2i.SetInput(render_window)
    w2i.Update()

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        png_path = os.path.join(tmpdir, "render.png")
        writer = vtk.vtkPNGWriter()
        writer.SetFileName(png_path)
        writer.SetInputConnection(w2i.GetOutputPort())
        writer.Write()

        with open(png_path, "rb") as f:
            return f.read()


def _tessellate_in_process(shapes, tess) -> tuple[dict, list[str]]:
    """Tessellate in the current process — the fallback for hosts that block
    child-process creation (#143 / InProcessSession), where ``subprocess.run``
    raises ``OSError``. Unbounded, but those hosts also run no worker op-timeout,
    so there is no worker to SIGKILL — nothing to bound against."""
    from build123d_mcp._tessellate_subprocess import (
        record_tessellation_result,
        tessellate_shape_faces,
    )

    meshes: dict = {}
    failed: list[str] = []
    for name, shape, _color in shapes:
        try:
            verts, tris, missing_faces = tessellate_shape_faces(
                shape, tess["linear_deflection"], tess["angular_deflection"]
            )
            record_tessellation_result(meshes, failed, name, verts, tris, missing_faces)
        except Exception as exc:  # noqa: BLE001 - skip a shape that won't tessellate
            failed.append(f"{name}: {exc}")
    return meshes, failed


def _tessellate_shapes_bounded(
    shapes, tess, budget_s: int = _TESS_BUDGET_S
) -> tuple[dict, list[str]]:
    """Tessellate every shape OUT OF PROCESS, hard-bounded by ``_TESS_BUDGET_S``.

    Each shape is written to a temp BREP, then ONE subprocess imports and
    tessellates all of them (interpreter startup amortised across the render). On
    timeout the subprocess is hard-killed and a clean RuntimeError is raised — the
    worker and the whole session survive, instead of the un-interruptible BRepMesh
    blowing the op-timeout and SIGKILLing the session. Returns
    ``({name: (verts_xyz, tris)}, [failure strings])``.
    """
    import json
    import os
    import pickle
    import subprocess
    import sys
    import tempfile

    from build123d import export_brep

    work = tempfile.mkdtemp(prefix="b123d_tess_")
    out_pkl = os.path.join(work, "meshes.pkl")
    man_path = os.path.join(work, "manifest.json")
    temp_files = [out_pkl, man_path]
    manifest, failed = [], []
    try:
        for i, (name, shape, _color) in enumerate(shapes):
            # BREP, not STEP: it keeps triangulation, which is all an imported
            # mesh (STL) has — STEP writes such a face as nothing at all.
            brep = os.path.join(work, f"s{i}.brep")
            try:
                export_brep(shape, brep)
                manifest.append({"name": name, "brep": brep})
                temp_files.append(brep)
            except Exception as exc:  # noqa: BLE001 - skip an un-exportable shape
                failed.append(f"{name}: export for render failed: {exc}")
        if not manifest:
            return {}, failed
        with open(man_path, "w") as f:
            json.dump(manifest, f)
        try:
            proc = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "build123d_mcp._tessellate_subprocess",
                    man_path,
                    out_pkl,
                    repr(tess["linear_deflection"]),
                    repr(tess["angular_deflection"]),
                ],
                capture_output=True,
                text=True,
                timeout=budget_s,
            )
        except subprocess.TimeoutExpired as exc:
            raise _RenderBudgetExceeded(
                f"Rendering exceeded the {budget_s}s tessellation budget — this part is too "
                "complex to render at this quality. Try quality='standard', render fewer objects, "
                "or inspect it numerically with measure()/cross_sections()."
            ) from exc
        except OSError:
            # The host blocks child-process creation (#143 / InProcessSession) —
            # no subprocess available, and no worker op-timeout to kill us, so fall
            # back to tessellating in-process (the pre-subprocess behaviour).
            meshes, in_failed = _tessellate_in_process(shapes, tess)
            return meshes, failed + in_failed
        if proc.returncode != 0 or not os.path.exists(out_pkl):
            raise RuntimeError("Tessellation subprocess failed: " + (proc.stderr or "")[-300:])
        try:
            with open(out_pkl, "rb") as f:
                result = pickle.load(f)
            meshes = result["meshes"]
            sub_failed = result.get("failed", [])
        except (pickle.UnpicklingError, EOFError, KeyError, TypeError) as exc:
            raise RuntimeError(
                "Tessellation produced an unreadable result (the render may be too large or "
                "complex). Try quality='standard' or render fewer objects."
            ) from exc
        return meshes, failed + sub_failed
    finally:
        for p in temp_files:
            try:
                os.unlink(p)
            except OSError:
                pass
        try:
            os.rmdir(work)
        except OSError:
            pass


def _do_render_png(
    shapes,
    tess,
    direction,
    clip_plane,
    clip_at,
    azimuth,
    elevation,
    labels=None,
    tess_budget_s: int = _TESS_BUDGET_S,
) -> tuple[bytes, list[str]]:
    # Tessellate shapes out-of-process (bounded) so an un-interruptible BRepMesh
    # on a complex part can't blow the op-timeout and SIGKILL the session.
    meshes, failed = _tessellate_shapes_bounded(shapes, tess, tess_budget_s)
    shape_data = [
        (name, meshes[name][0], meshes[name][1], obj_color)
        for name, shape, obj_color in shapes
        if name in meshes
    ]

    if not shape_data:
        msg = (
            "All shapes failed to tessellate: " + "; ".join(failed)
            if failed
            else "No geometry to render"
        )
        raise RuntimeError(msg)

    if sys.platform == "darwin":
        png_bytes = _vtk_render_subprocess(
            shape_data, direction, clip_plane, clip_at, azimuth, elevation, labels
        )
    else:
        png_bytes = _vtk_render_tesselated(
            shape_data, direction, clip_plane, clip_at, azimuth, elevation, labels
        )
    return png_bytes, failed


def _vtk_render_subprocess(
    shape_data, direction, clip_plane, clip_at, azimuth, elevation, labels, timeout=_VTK_BUDGET_S
) -> bytes:
    """Render the tessellated shapes with VTK in an isolated subprocess (macOS).

    VTK's Cocoa backend touches the macOS window server on first context creation,
    which can freeze GUI apps — and hang — when called from a non-foreground
    process. Running it in a real ``subprocess.run`` child (a daemon worker cannot
    spawn ``multiprocessing`` children — the #357 bug, where this whole isolation
    silently degraded to an unbounded in-process render) both isolates the freeze
    and hard-bounds the render: on ``timeout`` the child is killed and a clean
    ``RuntimeError`` is raised, so the worker and its session survive instead of
    the parent's ``_RENDER_TIMEOUT`` watchdog SIGKILLing the whole session.

    ``timeout`` (``_VTK_BUDGET_S``) + ``_TESS_BUDGET_S`` must stay under
    ``WorkerSession._RENDER_TIMEOUT`` so this guard always fires first.
    """
    import os
    import pickle
    import subprocess
    import sys
    import tempfile

    work = tempfile.mkdtemp(prefix="b123d_vtk_")
    in_pkl = os.path.join(work, "in.pkl")
    out_png = os.path.join(work, "out.png")
    try:
        with open(in_pkl, "wb") as f:
            pickle.dump(
                {
                    "shape_data": shape_data,
                    "direction": direction,
                    "clip_plane": clip_plane,
                    "clip_at": clip_at,
                    "azimuth": azimuth,
                    "elevation": elevation,
                    "labels": labels,
                },
                f,
                protocol=pickle.HIGHEST_PROTOCOL,
            )
        try:
            proc = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "build123d_mcp._vtk_render_subprocess_worker",
                    in_pkl,
                    out_png,
                ],
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            raise _RenderBudgetExceeded(
                f"VTK rendering exceeded the {timeout}s budget — the offscreen render did not "
                "complete. Try quality='standard', render fewer objects, or a different direction."
            ) from exc
        except OSError:
            # Host blocks child-process creation (#143 / InProcessSession): no
            # subprocess, and no worker op-timeout to kill us — render in-process.
            return _vtk_render_tesselated(
                shape_data, direction, clip_plane, clip_at, azimuth, elevation, labels
            )
        if proc.returncode != 0 or not os.path.exists(out_png):
            raise RuntimeError("VTK render subprocess failed: " + (proc.stderr or "")[-300:])
        with open(out_png, "rb") as f:
            return f.read()
    finally:
        for p in (in_pkl, out_png):
            try:
                os.unlink(p)
            except OSError:
                pass
        try:
            os.rmdir(work)
        except OSError:
            pass


def _viewport_origin_for(direction: str, shapes, azimuth: float, elevation: float):
    """Compute (origin, up, look_at) for build123d's project_to_viewport.

    Distance is chosen large enough to be effectively orthographic. Azimuth/
    elevation rotate the iso baseline around the look-at point. For top/front/
    side they rotate around the cardinal axis-aligned baseline.
    """
    from build123d import Vector

    # Direction vector matches the VTK camera baseline
    dx, dy, dz = {
        "top": (0.0, 0.0, 1.0),
        "front": (0.0, -1.0, 0.0),
        "side": (1.0, 0.0, 0.0),
    }.get(direction, (1.0, 1.0, 1.0))
    up = (0.0, 1.0, 0.0) if direction == "top" else (0.0, 0.0, 1.0)

    # Apply azimuth/elevation mirroring VTK camera semantics: Azimuth()
    # rotates the position about the view-up axis, Elevation() about the
    # camera's right axis (direction x up); up is carried along with the
    # elevation rotation (OrthogonalizeViewUp).
    def _rodrigues(v, axis, angle_rad):
        k = Vector(*axis).normalized()
        vv = Vector(*v)
        cos_a, sin_a = math.cos(angle_rad), math.sin(angle_rad)
        out = vv * cos_a + k.cross(vv) * sin_a + k * (k.dot(vv) * (1.0 - cos_a))
        return (out.X, out.Y, out.Z)

    d = (dx, dy, dz)
    if azimuth != 0.0:
        d = _rodrigues(d, up, math.radians(azimuth))
    if elevation != 0.0:
        right = Vector(*d).cross(Vector(*up))
        if right.length > 1e-9:
            axis = (right.X, right.Y, right.Z)
            e = math.radians(elevation)
            d = _rodrigues(d, axis, e)
            up = _rodrigues(up, axis, e)
    dx, dy, dz = d

    # Distance: 10x the largest bounding extent across all shapes (effectively orthographic)
    extents = []
    for _n, s, _c in shapes:
        bb = s.bounding_box()
        extents.extend([bb.size.X, bb.size.Y, bb.size.Z])
    distance = max(extents + [1.0]) * 10.0

    # Anchor the projection at the WORLD ORIGIN, not the part centroid. The 2D
    # coordinates project_to_viewport returns are relative to look_at, so an
    # aggregate-centroid anchor silently displaced every DXF/SVG coordinate by
    # the centre of mass: exact geometry at a wrong origin, which looks right
    # until the file is placed against other geometry, and which scales with how
    # asymmetric the part is so it cannot be corrected once and forgotten (#455).
    #
    # Safe because the HLR projection is PARALLEL: moving the camera along the
    # view direction changes only where the 2D origin sits, never the projected
    # shape. Verified identical spans with the part 1e6 mm off-origin and across
    # a 10,000x range of camera distance.
    origin = (dx * distance, dy * distance, dz * distance)
    look_at = (0.0, 0.0, 0.0)
    return origin, up, look_at


def _bounds(shapes) -> tuple[list[float], list[float]]:
    boxes = [shape.bounding_box() for _name, shape, _color in shapes]
    return (
        [min(getattr(b.min, k) for b in boxes) for k in "XYZ"],
        [max(getattr(b.max, k) for b in boxes) for k in "XYZ"],
    )


def _check_clip_leaves_something(shapes, clip_plane, clip_at, view_vecs) -> None:
    low, high = _bounds(shapes)
    for view_vec in view_vecs:
        cuts = _resolve_clip_spec(clip_plane, view_vec)[1]
        axes = [("xyz".index(axis), sum(keep)) for axis, keep in cuts]
        if all(high[i] <= clip_at if sign > 0 else low[i] >= clip_at for i, sign in axes):
            spans = ", ".join(f"{'xyz'[i]} {low[i]:g} to {high[i]:g}" for i, _ in axes)
            raise ValueError(
                f"clip_at={clip_at:g} with clip_plane='{clip_plane}' removes everything "
                f"(the model spans {spans})"
            )


def _loose_bodies(shape):
    """(body, kind) for each solid, each face outside a solid and each edge outside a face."""
    from build123d import Compound

    solids, faces, edges = shape.solids(), shape.faces(), shape.edges()
    bodies = [(solid, "solids") for solid in solids]
    if solids:
        owned = set(solids.faces())
        faces = [face for face in faces if face not in owned]
    if faces:
        bodies.append((Compound(faces), "faces"))
    owned_edges = set(shape.faces().edges())
    return bodies + [(edge, "edges") for edge in edges if edge not in owned_edges]


def _clip_shapes(shapes, clip_plane, clip_at, view_vec=(1.0, 1.0, 1.0)):
    """Cut the half or quarter that clip_plane removes off every shape, matching the PNG:
    one shared plane, at the middle of everything drawn unless clip_at is given."""
    if not clip_plane:
        return shapes

    from build123d import Align, Box, Compound, Pos

    low, high = _bounds(shapes)
    margin = 1.0 + max(h - lo for lo, h in zip(low, high))
    start, stop = [v - margin for v in low], [v + margin for v in high]
    for axis, keep in _resolve_clip_spec(clip_plane, view_vec)[1]:
        i = "xyz".index(axis)
        at = (low[i] + high[i]) / 2.0 if clip_at is None else clip_at
        if sum(keep) > 0:
            stop[i] = at
        else:
            start[i] = at
    sizes = [b - a for a, b in zip(start, stop)]
    if min(sizes) <= 0:
        return shapes
    removed = Pos(*start) * Box(*sizes, align=(Align.MIN, Align.MIN, Align.MIN))

    clipped = []
    for name, shape, color in shapes:
        pieces = []
        for body, kind in _loose_bodies(shape):
            cut = body.cut(removed)
            for part in cut if isinstance(cut, (list, tuple)) else [cut]:
                if part is not None:
                    pieces.extend(getattr(part, kind)())
        if pieces:
            clipped.append((name, Compound(pieces), color))
    return clipped


def _require_surfaces(shapes, fmt: str) -> None:
    """Refuse hidden-line projection of mesh-only geometry.

    An imported STL is a face with triangles and no surface; OCC's HLR
    segfaults on it, which would take the worker and its session down.
    """
    from build123d_mcp.occt.BRep import BRep_Tool

    for name, shape, _color in shapes:
        if any(BRep_Tool.Surface_s(face.wrapped) is None for face in shape.faces()):
            raise ValueError(
                f"{fmt} output needs B-rep surfaces, but '{name or 'shape'}' is mesh geometry "
                "(e.g. an imported STL). Use format='png'."
            )


def _do_render_svg(shapes, direction, clip_plane, clip_at, azimuth, elevation) -> bytes:
    """Produce an SVG via build123d's HLR projection.

    Multi-shape: each shape gets its own colored layer (matching the PNG palette).
    Visible edges are drawn solid; hidden edges dashed and lighter.
    Clip plane is honoured by splitting each shape at the plane and projecting
    only the keep-side.
    """
    import tempfile

    from build123d import ExportSVG

    _require_surfaces(shapes, "SVG")
    view_vec = _view_direction_vector(direction, azimuth, elevation)
    clipped_shapes = _clip_shapes(shapes, clip_plane, clip_at, view_vec=view_vec)

    origin, up, look_at = _viewport_origin_for(direction, clipped_shapes, azimuth, elevation)

    exporter = ExportSVG(margin=5, line_weight=0.25)
    for i, (name, shape, obj_color) in enumerate(clipped_shapes):
        try:
            visible, hidden = shape.project_to_viewport(
                viewport_origin=origin,
                viewport_up=up,
                look_at=look_at,
            )
        except Exception:
            continue

        from build123d import Color

        rgb = _color_to_rgb(obj_color if obj_color else _PALETTE[i % len(_PALETTE)])
        line_color = Color(*rgb)

        layer_visible = f"{name or f'shape_{i}'}_visible"
        layer_hidden = f"{name or f'shape_{i}'}_hidden"
        exporter.add_layer(layer_visible, line_color=line_color, line_weight=0.4)
        exporter.add_layer(layer_hidden, line_color=line_color, line_weight=0.15)
        if visible:
            exporter.add_shape(visible, layer=layer_visible)
        if hidden:
            exporter.add_shape(hidden, layer=layer_hidden)

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        svg_path = os.path.join(tmpdir, "render.svg")
        exporter.write(svg_path)
        with open(svg_path, "rb") as f:
            return f.read()


def _do_render_dxf(shapes, direction, clip_plane, clip_at, azimuth, elevation) -> bytes:
    """Produce a DXF via build123d's HLR projection.

    DXF is the standard 2D CAD interchange format. Use it when the LLM (or a
    downstream tool) needs the projected geometry as parseable entities —
    true CIRCLE and LINE entities, so arcs stay exact rather than tessellated —
    rather than as a raster — e.g. building a matplotlib annotation overlay
    on top of a faithful base layer instead of redrawing the shape by hand.

    Each input shape becomes two layers: <name>_visible (solid) and
    <name>_hidden (dashed). Clip-plane handling mirrors the SVG path.
    """
    import tempfile

    from build123d import ExportDXF, LineType

    _require_surfaces(shapes, "DXF")
    view_vec = _view_direction_vector(direction, azimuth, elevation)
    clipped_shapes = _clip_shapes(shapes, clip_plane, clip_at, view_vec=view_vec)

    origin, up, look_at = _viewport_origin_for(direction, clipped_shapes, azimuth, elevation)

    exporter = ExportDXF()
    for i, (name, shape, _obj_color) in enumerate(clipped_shapes):
        try:
            visible, hidden = shape.project_to_viewport(
                viewport_origin=origin,
                viewport_up=up,
                look_at=look_at,
            )
        except Exception:
            continue

        layer_visible = f"{name or f'shape_{i}'}_visible"
        layer_hidden = f"{name or f'shape_{i}'}_hidden"
        exporter.add_layer(layer_visible)
        exporter.add_layer(layer_hidden, line_type=LineType.HIDDEN)
        if visible:
            exporter.add_shape(visible, layer=layer_visible)
        if hidden:
            exporter.add_shape(hidden, layer=layer_hidden)

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        dxf_path = os.path.join(tmpdir, "render.dxf")
        exporter.write(dxf_path)
        with open(dxf_path, "rb") as f:
            return f.read()


def _shapes_are_2d(shapes) -> bool:
    """True if every input shape is purely 2D (no solids, flat in Z).

    Sketches, edges, wires, and Compounds composed via build123d.drafting
    have no solids AND lie flat in the XY plane (bbox Z extent ≈ 0). The
    z-extent check is essential — STL imports are 3D shells with no solids
    but real Z extent, and they belong on the 3D render path.
    """
    for _name, shape, _color in shapes:
        try:
            if len(shape.solids()) > 0:
                return False
            bb = shape.bounding_box()
            if bb.size.Z > 1e-6:
                return False
        except Exception:
            return False
    return True


def _resolve_2d_colors(shapes, colors: dict | None):
    """Build the per-name colour lookup for the 2D path.

    Resolution priority for an object's part colour:
        colors[name]  >  name:color from objects=  >  shared palette
    Special layer keys:
        colors["_dims"]   — dimensions/annotations colour (default dark blue)
        colors["_labels"] — object label colour (default = dims colour)
    Returns (part_color_for_index_fn, dim_color, label_color).
    """
    from build123d import Color

    colors = colors or {}

    def _to_color(token: str, fallback: "Color") -> "Color":
        try:
            return Color(*_color_to_rgb(token))
        except Exception:
            return fallback

    default_dim = Color(0, 0.2, 0.7)
    dim_color = _to_color(colors["_dims"], default_dim) if "_dims" in colors else default_dim
    label_color = _to_color(colors["_labels"], dim_color) if "_labels" in colors else dim_color

    def part_color_for(name: str | None, supplied: str | None, index: int) -> "Color":
        if name and colors.get(name):
            token = colors[name]
        elif supplied:
            token = supplied
        else:
            token = _PALETTE[index % len(_PALETTE)]
        return _to_color(token, Color(0, 0, 0))

    return part_color_for, dim_color, label_color


def _do_render_png_2d(shapes, label_objects: bool = False, colors: dict | None = None) -> bytes:
    """Rasterise a 2D dimensioned drawing to PNG via build123d ExportSVG +
    resvg-py.

    Why this pipeline: build123d.drafting renders witness ticks and arrowheads
    as thin closed polygons (filled rectangles, not strokes). The ezdxf+matplotlib
    path renders these as outlined rectangles (a "doubled" look) and converts
    text to outlined character boundaries. ExportSVG with the right layer
    settings produces clean strokes + filled text, and resvg-py rasterises
    cleanly with bundled Rust wheels (no native cairo dependency).

    Engineering convention applied:
    - Part geometry: black, line_weight=0.5
    - Dimensions/annotations: blue, line_weight=0.05, fill_color=line_color
      (the fill_color match makes the closed-rect witness ticks render as
      solid coloured lines instead of outlines). The same trick is documented
      in the build123d://drafting cookbook so an LLM doing custom exports
      can apply it directly.
    - Background: white (cairosvg default)

    label_objects: when True, adds a Text annotation below each named
    object's bbox (not on top of it) so the LLM can identify what it's
    looking at.
    """
    import os as _os
    import re as _re
    import tempfile as _tempfile

    import resvg_py
    from build123d import ExportSVG, Text

    part_color_for, dim_color, label_color = _resolve_2d_colors(shapes, colors)

    # Augment shapes with label Text if requested.
    label_shapes = []
    if label_objects:
        for name, shape, _color in shapes:
            if not name or name == "shape":
                continue
            try:
                bb = shape.bounding_box()
                cx = (bb.min.X + bb.max.X) / 2
                label_y = bb.min.Y - 6
                txt = Text(str(name), font_size=3.0)
                # Text builds at origin; translate to position
                txt = txt.translate((cx, label_y, 0))
                label_shapes.append(txt)
            except Exception:
                continue

    exporter = ExportSVG(margin=10)
    if len(shapes) == 1:
        name, shape, obj_color = shapes[0]
        single_part_color = part_color_for(name, obj_color, 0)
        # Per-object part colour, shared blue for dimensions/annotations
        exporter.add_layer("part", line_color=single_part_color, line_weight=0.5)
        exporter.add_layer(
            "dims",
            line_color=dim_color,
            fill_color=dim_color,
            line_weight=0.05,
        )
        # Walk children: edges → part layer; Sketch faces → dims layer
        for child in getattr(shape, "children", None) or [shape]:
            try:
                if len(child.faces()) > 0:
                    exporter.add_shape(child, layer="dims")
                else:
                    exporter.add_shape(child, layer="part")
            except Exception:
                try:
                    exporter.add_shape(child, layer="part")
                except Exception:
                    continue
    else:
        # Multi-object: each named object gets its own colour-coded part layer
        # plus a per-object dims layer in the shared annotation colour. Splits
        # children the same way as the single-object path so dims read clearly
        # against any part colour.
        for i, (name, shape, obj_color) in enumerate(shapes):
            base = name if name and name != "shape" else f"shape_{i}"
            obj_part_color = part_color_for(name, obj_color, i)
            part_layer = f"{base}_part"
            dims_layer = f"{base}_dims"
            exporter.add_layer(part_layer, line_color=obj_part_color, line_weight=0.5)
            exporter.add_layer(
                dims_layer,
                line_color=dim_color,
                fill_color=dim_color,
                line_weight=0.05,
            )
            for child in getattr(shape, "children", None) or [shape]:
                try:
                    if len(child.faces()) > 0:
                        exporter.add_shape(child, layer=dims_layer)
                    else:
                        exporter.add_shape(child, layer=part_layer)
                except Exception:
                    try:
                        exporter.add_shape(child, layer=part_layer)
                    except Exception:
                        continue

    if label_shapes:
        exporter.add_layer(
            "_labels",
            line_color=label_color,
            fill_color=label_color,
            line_weight=0.05,
        )
        for txt in label_shapes:
            try:
                exporter.add_shape(txt, layer="_labels")
            except Exception:
                continue

    with _tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmpdir:
        svg_path = _os.path.join(tmpdir, "drawing.svg")
        exporter.write(svg_path)
        with open(svg_path) as f:
            svg = f.read()
        # resvg requires unitless or pixel sizes; build123d emits mm. Strip
        # the unit suffix from the top-level width/height attributes.
        svg = _re.sub(
            r'(width|height)="([\d.]+)(mm|cm|in)"',
            r'\1="\2"',
            svg,
            count=2,
        )
        png_data = resvg_py.svg_to_bytes(
            svg_string=svg,
            width=1200,
            background="#ffffff",
        )
        return bytes(png_data)


def render_view(
    session,
    direction: str = "iso",
    objects: str = "",
    quality: str = "standard",
    clip_plane: str = "",
    clip_at: float | None = None,
    azimuth: float = 0.0,
    elevation: float = 0.0,
    save_to: str = "",
    format: str = "png",
    label_objects: bool = False,
    highlights: list[dict] | None = None,
    colors: dict[str, str] | None = None,
    mode: str = "auto",
) -> dict:
    """Render the active session geometry.

    Returns a dict with optional keys:
      - "png": bytes of the rasterised PNG (when format in ("png","both")
        or as automatic fallback failed)
      - "svg": bytes of the SVG document (when format in ("svg","both") or
        as automatic fallback when raster rendering failed)
      - "fallback": str, present when SVG was returned in place of a
        requested PNG because the VTK renderer failed
    """
    direction = direction.lower()
    aliases = {
        "right": ("side", 0.0, 0.0),
        "left": ("side", 180.0, 0.0),
        "rear": ("front", 180.0, 0.0),
        "back": ("front", 180.0, 0.0),
        "bottom": ("top", 0.0, 180.0),
    }
    if direction in aliases:
        direction, alias_azimuth, alias_elevation = aliases[direction]
        azimuth += alias_azimuth
        elevation += alias_elevation
    elif direction not in ("top", "front", "side", "iso", "sheet"):
        raise ValueError(
            f"Unknown direction '{direction}'. Use: top, bottom, front, rear (or back), side, left, right, iso, sheet"
        )

    quality = quality.lower()
    if quality not in _QUALITY:
        raise ValueError(f"Unknown quality '{quality}'. Use: preview, standard, high")

    clip_plane = clip_plane.lower().strip()
    if clip_plane and clip_plane not in _VALID_CLIP_PLANES:
        raise ValueError(
            f"Unknown clip_plane '{clip_plane}'. Use: x, y, z, +x, -x, +y, -y, +z, -z, xy, xz, yz"
        )

    format = format.lower()
    if format not in _VALID_FORMATS:
        raise ValueError(f"Unknown format '{format}'. Use: png, svg, dxf, both")
    if direction == "sheet" and format != "png":
        raise ValueError("direction='sheet' is only supported for format='png'")

    # Settle colors once, so every format agrees even when a clip removes an object.
    shapes = [
        (name, shape, color or _shape_color_hex(shape) or _PALETTE[i % len(_PALETTE)])
        for i, (name, shape, color) in enumerate(_resolve_shapes(session, objects))
    ]
    tess = _QUALITY[quality]
    result: dict = {}

    mode = mode.lower()
    if mode not in ("auto", "2d", "3d"):
        raise ValueError(f"Unknown mode '{mode}'. Use: auto, 2d, 3d")

    # Decide which render path to use. "auto" applies the heuristic; "2d"/"3d"
    # force a path and error if the shapes don't fit. result["render_mode"]
    # always reports which path actually ran so the LLM can verify.
    detected_2d = _shapes_are_2d(shapes)
    if mode == "auto":
        use_2d = detected_2d
    elif mode == "2d":
        if not detected_2d:
            raise ValueError(
                "mode='2d' was requested but at least one shape is 3D "
                "(has solids or non-zero Z extent). Use mode='auto' or "
                "mode='3d', or pass shapes built via build123d.drafting."
            )
        use_2d = True
    else:  # mode == "3d"
        if detected_2d:
            raise ValueError(
                "mode='3d' was requested but every shape is flat 2D "
                "(no solids, zero Z extent). Use mode='auto' or "
                "mode='2d', or pass an actual 3D shape."
            )
        use_2d = False

    if use_2d:
        if direction == "sheet":
            raise ValueError("direction='sheet' is only supported for 3D shapes")
        result["render_mode"] = "2d"
        if highlights:
            result["label_warnings"] = [
                "highlights are only supported for 3D shapes; ignored for 2D drawings."
            ]
        if format in ("png", "both"):
            try:
                result["png"] = _do_render_png_2d(
                    shapes,
                    label_objects=label_objects,
                    colors=colors,
                )
            except Exception as exc:
                result["png_error"] = f"{type(exc).__name__}: {exc}"
        if format in ("svg", "both"):
            # 2D Sketches → SVG via ExportSVG with per-object colour and
            # part/dims layer split (mirrors the PNG path).
            import tempfile as _tempfile

            from build123d import ExportSVG

            part_color_for, dim_col, _label_col = _resolve_2d_colors(shapes, colors)
            with _tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
                svg_exporter = ExportSVG(margin=5)
                for i, (name, shape, obj_color) in enumerate(shapes):
                    base = name if name and name != "shape" else f"shape_{i}"
                    part_col = part_color_for(name, obj_color, i)
                    part_layer = f"{base}_part"
                    dims_layer = f"{base}_dims"
                    svg_exporter.add_layer(part_layer, line_color=part_col, line_weight=0.4)
                    svg_exporter.add_layer(
                        dims_layer, line_color=dim_col, fill_color=dim_col, line_weight=0.05
                    )
                    for child in getattr(shape, "children", None) or [shape]:
                        try:
                            target = dims_layer if len(child.faces()) > 0 else part_layer
                            svg_exporter.add_shape(child, layer=target)
                        except Exception:
                            try:
                                svg_exporter.add_shape(child, layer=part_layer)
                            except Exception:
                                continue
                svg_path = os.path.join(tmp, "drawing.svg")
                svg_exporter.write(svg_path)
                with open(svg_path, "rb") as f:
                    result["svg"] = f.read()
        if format == "dxf":
            # 2D Sketches → DXF via ExportDXF. DXF colours use the small ACI
            # palette, so per-object hues are layer-only here — most DXF
            # viewers let users colour by layer in their own preferences.
            import tempfile as _tempfile

            from build123d import ExportDXF

            with _tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
                dxf_exporter = ExportDXF()
                for i, (name, shape, _obj_color) in enumerate(shapes):
                    base = name if name and name != "shape" else f"shape_{i}"
                    part_layer = f"{base}_part"
                    dims_layer = f"{base}_dims"
                    dxf_exporter.add_layer(part_layer)
                    dxf_exporter.add_layer(dims_layer)
                    for child in getattr(shape, "children", None) or [shape]:
                        try:
                            target = dims_layer if len(child.faces()) > 0 else part_layer
                            dxf_exporter.add_shape(child, layer=target)
                        except Exception:
                            try:
                                dxf_exporter.add_shape(child, layer=part_layer)
                            except Exception:
                                continue
                dxf_path = os.path.join(tmp, "drawing.dxf")
                dxf_exporter.write(dxf_path)
                with open(dxf_path, "rb") as f:
                    result["dxf"] = f.read()
        if save_to:
            from build123d_mcp.tools._paths import safe_output_path

            base, ext = os.path.splitext(save_to)
            if ext.lower() in (".png", ".svg", ".dxf"):
                save_to = base
            for key, suffix in (("png", ".png"), ("svg", ".svg"), ("dxf", ".dxf")):
                if key in result:
                    abs_path = safe_output_path(save_to + suffix)
                    with open(abs_path, "wb") as f:
                        f.write(result[key])
                    # Record the on-disk path so the MCP wrapper can use it
                    # for [SEND:] markers instead of writing a duplicate
                    # tempfile copy.
                    result[f"{key}_path"] = abs_path
        return result

    result["render_mode"] = "3d"
    if clip_plane and clip_at is not None:
        panels = ("top", "front", "side", "iso") if direction == "sheet" else (direction,)
        views = [
            _view_direction_vector(d, *((azimuth, elevation) if d == panels[-1] else (0.0, 0.0)))
            for d in panels
        ]
        _check_clip_leaves_something(shapes, clip_plane, clip_at, views)

    # Resolve labels up-front so validation errors surface before any rendering work.
    labels: list[tuple[tuple[float, float, float], str]] = []
    if label_objects:
        labels.extend(_resolve_object_labels(shapes))
    labels.extend(_resolve_highlights(session, shapes, highlights))

    if (label_objects or highlights) and format in ("svg", "dxf", "both"):
        result["label_warnings"] = [
            "Labels are only rendered in PNG output; SVG/DXF output is unlabelled."
        ]

    if format in ("png", "both"):
        try:
            png_bytes, png_failed = _do_render_png(
                shapes,
                tess,
                direction,
                clip_plane,
                clip_at,
                azimuth,
                elevation,
                labels=labels,
            )
            result["png"] = png_bytes
            if png_failed:
                result["png_warnings"] = [f"Tessellation warnings: {', '.join(png_failed)}"]
        except _RenderBudgetExceeded as initial_exc:
            # Retry once with deliberately coarse tessellation and a shorter
            # second-stage budget. 75s + 40s + overhead remains below the worker's
            # render watchdog, unlike an unbounded SVG/HLR fallback (#357).
            if quality == "preview":
                raise
            try:
                png_bytes, png_failed = _do_render_png(
                    shapes,
                    _QUALITY["preview"],
                    direction,
                    clip_plane,
                    clip_at,
                    azimuth,
                    elevation,
                    labels=labels,
                    tess_budget_s=40,
                )
                result["png"] = png_bytes
                result["fallback"] = (
                    f"Requested quality '{quality}' exceeded its tessellation budget; "
                    "returned a coarse preview render instead."
                )
                warnings = ["Automatic preview-quality fallback was used."]
                if png_failed:
                    warnings.append(f"Tessellation warnings: {', '.join(png_failed)}")
                result["png_warnings"] = warnings
            except _RenderBudgetExceeded:
                raise initial_exc
        except Exception as exc:
            if format == "png":
                # Auto-fallback: produce SVG so the AI still gets a visual.
                svg_dir = "iso" if direction == "sheet" else direction
                result["svg"] = _do_render_svg(
                    shapes,
                    svg_dir,
                    clip_plane,
                    clip_at,
                    azimuth,
                    elevation,
                )
                result["format"] = "svg"
                result["fallback"] = (
                    f"VTK raster render failed ({type(exc).__name__}: {exc}). "
                    f"Returning SVG via build123d HLR projection. "
                    f"Common causes: no DISPLAY and no OSMesa/EGL backend on a headless host."
                )
            else:
                # 'both' was requested. Record the PNG failure and continue to SVG.
                result["png_error"] = f"{type(exc).__name__}: {exc}"

    if format in ("svg", "both") and "svg" not in result:
        result["svg"] = _do_render_svg(
            shapes,
            direction,
            clip_plane,
            clip_at,
            azimuth,
            elevation,
        )

    if format == "dxf":
        result["dxf"] = _do_render_dxf(
            shapes,
            direction,
            clip_plane,
            clip_at,
            azimuth,
            elevation,
        )

    if save_to:
        from build123d_mcp.tools._paths import safe_output_path

        # Strip a known extension so format='both' produces consistent <base>.png and <base>.svg
        base, ext = os.path.splitext(save_to)
        if ext.lower() in (".png", ".svg", ".dxf"):
            save_to = base
        for key, suffix in (("png", ".png"), ("svg", ".svg"), ("dxf", ".dxf")):
            if key in result:
                abs_path = safe_output_path(save_to + suffix)
                with open(abs_path, "wb") as f:
                    f.write(result[key])
                result[f"{key}_path"] = abs_path

    return result
