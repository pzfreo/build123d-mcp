import contextlib
import copy
import errno
import json
import os
import stat
import struct
import tempfile
import time
from collections.abc import Iterator

from build123d_mcp.tools._budget import op_budget
from build123d_mcp.tools._paths import safe_output_path

# Headroom under the op budget for the in-process B-rep checks + subprocess
# teardown + parent poll granularity; and the least time worth starting the
# out-of-process mesh gate with. Matches the locate/export convention.
_EXPORT_MESH_MARGIN_S = 15
_EXPORT_MESH_MIN_S = 10

_VALID_FORMATS = ("step", "stl", "3mf", "dxf", "svg")

# How many mesh elements to buffer before pushing them into the 3MF zip stream.
# Large enough that the per-write overhead is negligible, small enough that peak
# memory stays flat regardless of mesh size.
_MESH_XML_FLUSH_EVERY = 4096

# Prefix for the atomic-write temp file. Deliberately not dot-hidden, so a temp
# file stranded by a killed export is visible rather than accumulating unseen,
# and distinctive enough that the stale-temp sweep is unlikely to match anything
# but our own files.
_TMP_PREFIX = "export-tmp-"


def _labelled_copy(shape, label: str):
    """Return a shallow copy of `shape` with `.label` set, preserving any
    existing color. Used to carry session names through to the exported
    file without mutating the original shape in session.objects."""
    c = copy.copy(shape)
    c.label = label
    return c


def shape_color(shape, inherit: bool = True):
    """The shape's color without reading ``shape.color``, which stores an inherited
    color on the shape and so makes it ignore a later change to its assembly."""
    while shape is not None:
        color = getattr(shape, "_color", None)
        if color is not None or not inherit:
            return color
        shape = getattr(shape, "parent", None)
    return None


def _view(wrapped):
    """Any OCCT shape as a build123d object that can list and compare its contents."""
    from build123d import Compound

    return Compound(wrapped)


def _placed_children(source, wrapped):
    """(child, placed sub-shape, sub-shape within the assembly) triples, or None.

    Moving a Compound moves only its own ``wrapped``: ``children`` keep their old
    positions and can become separate copies. The sub-shapes inside ``wrapped`` are
    the truth. None when the two cannot be lined up.
    """
    from build123d_mcp.occt.TopoDS import TopoDS_Iterator

    children = tuple(getattr(source, "children", None) or ())
    subs: list[list] = []
    for move in (True, False):
        iterator = TopoDS_Iterator(wrapped, True, move)
        subs.append([])
        while iterator.More():
            subs[-1].append(iterator.Value())
            iterator.Next()
    if not children or len(subs[0]) != len(children):
        return None
    if any(len(c.faces()) != len(_view(s).faces()) for c, s in zip(children, subs[0])):
        return None
    return list(zip(children, *subs))


class _PartNamer:
    """Copies assemblies with unlabelled parts carrying their show() names and colors,
    so the STEP product tree names them. Geometry and the session stay unchanged."""

    def __init__(self, session):
        from build123d import Shape

        self._same: dict = {}  # registered geometry, in place -> (name, shape)
        self._shared: dict = {}  # registered geometry, anywhere -> (name, shape)
        self._used: dict = {}  # exported geometry -> {(name, color): geometry}
        for name, shape in session.objects.items():
            if isinstance(shape, Shape):
                for key in self._keys(shape.wrapped):
                    self._same[key] = self._shared[self._unplaced(key)] = (name, shape)

    @staticmethod
    def _keys(wrapped) -> list:
        shape = _view(wrapped)
        solids = shape.solids()
        return [shape, *(solids if len(solids) == 1 else [])]

    @staticmethod
    def _unplaced(key):
        from build123d_mcp.occt.TopLoc import TopLoc_Location

        return _view(key.wrapped.Located(TopLoc_Location()))

    def _registration(self, placed, local):
        """The show() registration a part is an instance of: one in the same place wins,
        otherwise the newest that shares its geometry."""
        keys = [*self._keys(placed), *self._keys(local)]
        for key in keys:
            if key in self._same:
                return self._same[key]
        for key in keys:
            if self._unplaced(key) in self._shared:
                return self._shared[self._unplaced(key)]
        return None

    def _leaf(self, source, wrapped, label, color):
        from build123d import Shape

        from build123d_mcp.occt.BRepBuilderAPI import BRepBuilderAPI_Copy

        # STEP stores one name and color per shared geometry, so a part that differs
        # from an earlier one needs geometry of its own.
        given = (label, color and tuple(color))
        key = self._unplaced(_view(wrapped))
        variants = self._used.setdefault(key, {})
        if given not in variants:
            variants[given] = BRepBuilderAPI_Copy(key.wrapped).Shape() if variants else key.wrapped
        wrapped = variants[given].Located(wrapped.Location())
        leaf = type(source).__new__(type(source))
        Shape.__init__(leaf, wrapped, label=label, color=color)
        return leaf

    def copy(self, source, label: str, wrapped=None, color=None):
        parts = _placed_children(source, source.wrapped if wrapped is None else wrapped)
        if parts is None:
            if wrapped is None:
                return _labelled_copy(source, label)
            return self._leaf(source, wrapped, label, color)
        named = []
        for child, placed, local in parts:
            match = self._registration(placed, local)
            own = getattr(child, "label", "") or ""
            if match and (not own or own.upper() == "COMPOUND"):
                own = match[0]
            child_color = shape_color(child, inherit=False)
            if child_color is None and match:
                child_color = shape_color(match[1], inherit=False)
            named.append(self.copy(child, own, placed, child_color))
        return _assembly(label, named, color or shape_color(source))


def _assembly(label: str, children: list, color=None):
    from build123d import Compound

    if color is None and len(children) == 1:
        color = shape_color(children[0])  # a lone part is written without its wrapper
    return Compound(label=label, children=children, color=color)


def _redundant_assemblies(session) -> list[str]:
    """Registered assemblies whose every solid is also registered on its own.

    Exporting "*" leaves them out, or each part would be written twice."""
    solids = {name: shape.solids() for name, shape in session.objects.items()}
    single = [
        found[0].wrapped
        for name, found in solids.items()
        if len(found) == 1 and not getattr(session.objects[name], "children", None)
    ]
    return [
        name
        for name, found in solids.items()
        if len(found) > 1 and all(any(s.wrapped.IsSame(one) for one in single) for s in found)
    ]


def _resolve_shape(session, object_name: str):
    if object_name == "*":
        if not session.objects:
            raise ValueError("No named objects in session. Use show() to register shapes first.")
        skipped = _redundant_assemblies(session)
        namer = _PartNamer(session)
        return _assembly(
            "assembly",
            [
                namer.copy(s, n, s.wrapped, shape_color(s))
                for n, s in session.objects.items()
                if n not in skipped
            ],
        )
    if object_name:
        if object_name not in session.objects:
            raise ValueError(
                f"Unknown object '{object_name}'. Registered: {list(session.objects.keys())}"
            )
        shape = session.objects[object_name]
        if not getattr(shape, "children", None):
            return _labelled_copy(shape, object_name)
        return _PartNamer(session).copy(shape, object_name)
    if session.current_shape is None:
        raise ValueError("No shape in session. Execute code to create geometry first.")
    shape = session.current_shape
    if not getattr(shape, "children", None):
        return shape
    return _PartNamer(session).copy(shape, getattr(shape, "label", "") or "")


def _stl_write(shape, abs_path: str) -> None:
    from build123d_mcp._ocp_compat import tessellate

    verts, tris = tessellate(shape, 0.001, 0.1)

    with open(abs_path, "wb") as f:
        f.write(b"\x00" * 80)  # header
        f.write(struct.pack("<I", len(tris)))
        for tri in tris:
            v0 = verts[tri[0]]
            v1 = verts[tri[1]]
            v2 = verts[tri[2]]
            # flat normal via cross product
            ax, ay, az = v1.X - v0.X, v1.Y - v0.Y, v1.Z - v0.Z
            bx, by, bz = v2.X - v0.X, v2.Y - v0.Y, v2.Z - v0.Z
            nx, ny, nz = ay * bz - az * by, az * bx - ax * bz, ax * by - ay * bx
            length = (nx * nx + ny * ny + nz * nz) ** 0.5
            if length > 0:
                nx, ny, nz = nx / length, ny / length, nz / length
            f.write(struct.pack("<3f", nx, ny, nz))
            for v in (v0, v1, v2):
                f.write(struct.pack("<3f", v.X, v.Y, v.Z))
            f.write(b"\x00\x00")  # attribute byte count


def _stream_model_part(fh, verts, tris, core_ns: str) -> None:
    """Serialise the 3MF model part straight into the open zip entry `fh`.

    The mesh is the only part of the package that scales with the model, and one
    ElementTree element per vertex/triangle costs ~8x the streaming STL writer
    while holding the whole tree *and* its serialised bytes in memory — enough
    to overrun the export op budget on large meshes (#441). Every attribute
    written here is a number, so no XML escaping is needed. Output matches what
    ElementTree produced, so exported files are unchanged."""
    from datetime import datetime, timezone

    buf: list[str] = []

    def flush() -> None:
        fh.write("".join(buf).encode("utf-8"))
        buf.clear()

    buf.append("<?xml version='1.0' encoding='utf-8'?>\n")
    buf.append(f'<model xml:lang="en-US" xmlns="{core_ns}" unit="millimeter">')
    buf.append('<metadata name="Application">build123d-mcp</metadata>')
    buf.append(f'<metadata name="CreationDate">{datetime.now(timezone.utc).isoformat()}</metadata>')
    buf.append('<resources><object id="1" type="model"><mesh><vertices>')
    for v in verts:
        buf.append(f'<vertex x="{v.X}" y="{v.Y}" z="{v.Z}" />')
        if len(buf) >= _MESH_XML_FLUSH_EVERY:
            flush()
    buf.append("</vertices><triangles>")
    for t in tris:
        buf.append(f'<triangle v1="{t[0]}" v2="{t[1]}" v3="{t[2]}" />')
        if len(buf) >= _MESH_XML_FLUSH_EVERY:
            flush()
    buf.append("</triangles></mesh></object></resources>")
    buf.append('<build><item objectid="1" /></build></model>')
    flush()


def _set_export_mode(tmp_path: str, abs_path: str) -> None:
    """Give the temp file the mode the finished export should have.

    mkstemp creates 0600, but `os.replace` swaps in a new inode, so without this
    every export would silently change the file's permissions. Prefer the mode of
    the file being replaced — a user who ran `chmod 600 part.step` should not have
    it widened by the next export, which is what writing in place used to give
    them — and fall back to the umask default a plain open() would have produced.

    A target with no owner-read bit is the one case where the previous mode is
    not worth honouring: copying it produces an export the caller cannot open,
    and every later export re-copies it, with no way out through the tool.

    Best-effort: FAT/exFAT (the canonical 3MF destination) refuses chmod, and
    that must not fail an export whose bytes are already written."""
    mode = None
    try:
        mode = os.stat(abs_path).st_mode & 0o777
    except OSError:
        pass
    if not mode or not mode & 0o400:
        umask = os.umask(0)
        os.umask(umask)
        mode = 0o666 & ~umask
    try:
        os.chmod(tmp_path, mode)
    except OSError:  # refused on FAT/exFAT
        pass


def _fsync_file(path: str) -> None:
    """Flush the temp file to disk before it is renamed into place.

    Without this the rename can reach the disk before the data does, so a power
    loss leaves exactly the truncated file the temp-and-rename dance exists to
    prevent — the whole scheme would only ever have protected against SIGKILL.

    Reopens for writing, so it has to run before the export mode is applied —
    see the ordering note in `_atomic_output`."""
    fd = os.open(path, os.O_RDWR)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _fsync_dir(path: str) -> None:
    """Persist the rename itself. Best-effort: Windows cannot open a directory,
    and some filesystems refuse fsync on one. The file's own data is already
    durable by then, so failing the export over this would be wrong."""
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


@contextlib.contextmanager
def _atomic_output(abs_path: str) -> Iterator[str]:
    """Yield a temp path to write to; rename it onto `abs_path` on success.

    Every writer here can be interrupted mid-file — the op timeout SIGKILLs the
    worker, and the mesh formats stream — so writing in place leaves a truncated
    export where a previously good one was. The caller only learns the export
    failed; the file it destroyed was the one they still had.

    mkstemp rather than `abs_path + ".tmp"`: only `abs_path` has been through
    `safe_output_path()`, so a concatenated sibling is an unvalidated path that
    would follow a symlink planted at that name out of the allowed write roots,
    and clobber any real file already there. mkstemp opens O_CREAT|O_EXCL, which
    refuses both, and its random name keeps concurrent exports to the same target
    off each other's temp file. The prefix is not dot-hidden: a SIGKILL strands
    the temp file, and invisible litter is worse than visible litter.

    O_EXCL only covers the *create*, though. Three of the five writers are
    third-party and take a path, not a descriptor, so the fd is closed and the
    name is resolved again by someone else — and a name we do not hold open is a
    name another local user with write access to the output directory can swap
    for a symlink. That is checked for below, but only partially: see the note
    there. Exports belong in a directory only you can write.

    The mode is set only after the writer returns, so the file stays at mkstemp's
    0600 for the whole write and no one else can write into a half-built export.
    """
    out_dir = os.path.dirname(abs_path)
    _sweep_stale_temps(out_dir)
    try:
        fd, tmp_path = tempfile.mkstemp(dir=out_dir, prefix=_TMP_PREFIX, suffix=".tmp")
    except OSError as e:
        # Report the path the caller asked for, not a temp name they never saw.
        raise OSError(e.errno, e.strerror, abs_path) from None
    os.close(fd)  # writers open the path themselves; several are third-party
    try:
        yield tmp_path
        # The writer resolved the name itself, so check we still own what it
        # wrote. If a symlink was swapped in, the bytes have already gone to
        # whatever it pointed at and nothing here can recall them — but without
        # this we would go on to chmod that file and rename the *link* onto
        # abs_path, so every later export writes through it too. Refusing here
        # keeps someone else's mistake out of the caller's own tree. lstat, not
        # stat: the question is what the name is, not what it resolves to.
        if not stat.S_ISREG(os.lstat(tmp_path).st_mode):
            raise OSError(errno.EPERM, "export temp file was replaced mid-write", abs_path)
        # fsync before chmod, deliberately. The temp file is still mkstemp's 0600
        # here, so it can be reopened. Do it the other way round and a target mode
        # without owner-write — a read-only VCS checkout, a `chmod 444` the user
        # meant — gets copied onto the temp file first, and the export then dies
        # reopening it, after every byte had already been written.
        _fsync_file(tmp_path)
        _set_export_mode(tmp_path, abs_path)
        os.replace(tmp_path, abs_path)
        _fsync_dir(out_dir)
    except BaseException:
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        raise


def _sweep_stale_temps(out_dir: str) -> None:
    """Delete export temp files left behind by a killed worker.

    The op timeout SIGKILLs the process mid-write, so no cleanup handler runs and
    the temp file survives. Each attempt gets a fresh random name, so without a
    sweep they accumulate without bound in the user's output directory. An export
    cannot outlive the op budget by more than a couple of minutes, so anything an
    hour old is certainly dead. Only the prefix is matched, so this can still hit
    a file someone else named that way — it removes it, which is the same deal
    any scratch-file convention makes.

    lstat, not stat: the age that matters is the directory entry's own. Through
    stat, a symlink named like a temp file inherits its target's age, so a link
    made a second ago gets swept if it points at something old, and a dangling
    one can never be swept at all. os.remove unlinks the link either way, so this
    never touches the target."""
    cutoff = time.time() - 3600
    try:
        names = os.listdir(out_dir)
    except OSError:
        return
    for name in names:
        if not (name.startswith(_TMP_PREFIX) and name.endswith(".tmp")):
            continue
        path = os.path.join(out_dir, name)
        try:
            if os.lstat(path).st_mtime < cutoff:
                os.remove(path)
        except OSError:
            pass


def _write_3mf(shape, abs_path: str) -> None:
    """Write a minimal core-spec 3MF: single mesh, no color/material extensions.
    Slicers (Bambu Studio, PrusaSlicer, Orca) accept this fine. stdlib-only
    (zipfile + ElementTree) — same tessellate() call as _stl_write, so vertex
    positions match the STL export exactly."""
    import xml.etree.ElementTree as ET
    from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

    from build123d_mcp._ocp_compat import tessellate

    verts, tris = tessellate(shape, 0.001, 0.1)

    core_ns = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
    ct_ns = "http://schemas.openxmlformats.org/package/2006/content-types"
    rel_ns = "http://schemas.openxmlformats.org/package/2006/relationships"
    model_ct = "application/vnd.ms-package.3dmanufacturing-3dmodel+xml"
    model_rel_type = "http://schemas.microsoft.com/3dmanufacturing/2013/01/3dmodel"

    content_types = ET.Element("Types", xmlns=ct_ns)
    ET.SubElement(
        content_types,
        "Default",
        Extension="rels",
        ContentType="application/vnd.openxmlformats-package.relationships+xml",
    )
    ET.SubElement(content_types, "Override", PartName="/3D/3dmodel.model", ContentType=model_ct)
    content_types_xml = ET.tostring(content_types, xml_declaration=True, encoding="utf-8")

    rels = ET.Element("Relationships", xmlns=rel_ns)
    ET.SubElement(
        rels,
        "Relationship",
        Target="/3D/3dmodel.model",
        Id="rel-1",
        Type=model_rel_type,
    )
    rels_xml = ET.tostring(rels, xml_declaration=True, encoding="utf-8")

    # writestr() stamps entries with the current time, but zf.open(name, "w")
    # builds a bare ZipInfo that defaults to the 1980 zip epoch — so the model
    # part needs its own ZipInfo to stay consistent with the other two. Passing
    # a ZipInfo also skips the branch that applies the archive's compression,
    # hence compress_type here; without it the mesh would be stored uncompressed.
    model_info = ZipInfo("3D/3dmodel.model", date_time=time.localtime(time.time())[:6])
    model_info.compress_type = ZIP_DEFLATED

    with ZipFile(abs_path, "w", ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types_xml)
        zf.writestr("_rels/.rels", rels_xml)
        with zf.open(model_info, "w") as fh:
            _stream_model_part(fh, verts, tris, core_ns)


def _is_2d(shape) -> bool:
    """True if the shape has no solid content (Sketch, Compound of edges, etc.).
    Used to decide whether to write 2D formats (DXF/SVG) or fall through to
    3D formats (STEP/STL)."""
    try:
        return len(shape.solids()) == 0
    except Exception:
        return False


def _write_dxf(shape, abs_path: str) -> None:
    """Write a 2D shape (Sketch, Compound of edges/sketches) to DXF."""
    from build123d import ExportDXF

    label = getattr(shape, "label", "") or "drawing"
    exporter = ExportDXF()
    exporter.add_layer(label)
    exporter.add_shape(shape, layer=label)
    exporter.write(abs_path)


def _write_svg(shape, abs_path: str) -> None:
    """Write a 2D shape (Sketch, Compound of edges/sketches) to SVG."""
    from build123d import ExportSVG

    label = getattr(shape, "label", "") or "drawing"
    exporter = ExportSVG(margin=5)
    exporter.add_layer(label, line_weight=0.4)
    exporter.add_shape(shape, layer=label)
    exporter.write(abs_path)


def _n_solids(shape) -> int:
    try:
        return len(shape.solids())
    except Exception:  # noqa: BLE001 - no solid topology to reason about
        return 0


def _raw_step_write(shape, abs_path: str, *, single_solid: bool = False) -> bool:
    from build123d_mcp.occt.IFSelect import IFSelect_ReturnStatus
    from build123d_mcp.occt.STEPControl import STEPControl_AsIs, STEPControl_Writer

    transfer_shape = shape.solids()[0] if single_solid else shape
    writer = STEPControl_Writer()
    writer.Transfer(transfer_shape.wrapped, STEPControl_AsIs)
    return writer.Write(abs_path) == IFSelect_ReturnStatus.IFSelect_RetDone


def _single_solid_step_is_flat(abs_path: str, n_solids: int) -> bool:
    return n_solids != 1 or _nauo_count(abs_path) == 0


def _flat_single_solid_copy(shape):
    """Return one located solid as identity-location geometry for flat CAF STEP."""
    from build123d import Solid

    from build123d_mcp.occt.BRepBuilderAPI import BRepBuilderAPI_Transform
    from build123d_mcp.occt.TopLoc import TopLoc_Location

    solid = shape.solids()[0]
    wrapped = solid.wrapped
    loc = wrapped.Location()
    if not loc.IsIdentity():
        wrapped = BRepBuilderAPI_Transform(wrapped, loc.Transformation(), True, True).Shape()
        wrapped.Location(TopLoc_Location())

    recon = Solid(wrapped)
    recon.label = getattr(shape, "label", "") or ""
    color = getattr(shape, "color", None)
    if color is not None:
        recon.color = color
    return recon


def _write_step(shape, abs_path: str) -> None:
    """Write a STEP, working around build123d's high-level writer failing.

    ``export_step`` goes through ``STEPCAFControl_Writer`` (the CAF writer that
    carries names/colours). On build123d 0.11 that path raises
    ``RuntimeError: Failed to write STEP file`` on a solid that came straight from
    ``import_step`` (gumyr/build123d#1356) — hit ~38% of edits of imported parts,
    where the agent imports a STEP and re-exports the edited solid.

    The obvious retry — wrap the solid in a ``Compound`` — gets it through the CAF
    path, but a ``Compound`` with one child is written as an *assembly*
    (``PRODUCT('COMPOUND')`` -> child + ``NEXT_ASSEMBLY_USAGE_OCCURRENCE``). A CAD
    kernel (SolidWorks, Inventor) then opens the file as a one-component assembly,
    not a part: the body sits off the part origin under a nested component and can
    import blank in a stock document. Mesh viewers hide this because they flatten
    product structure, so it only bites in a real kernel.

    #1356 is about the build123d ``Solid`` wrapper, not the geometry. For one
    solid, accept the CAF writer only when the written file is actually flat
    (no ``NEXT_ASSEMBLY_USAGE_OCCURRENCE``); otherwise bake any location into the
    one solid and retry the CAF writer so names/colours survive. A genuine
    multi-solid keeps its ``Compound``, where the assembly structure is correct.
    Raw ``STEPControl_Writer`` is the last resort — single product, but drops CAF
    names/colours.
    """
    from build123d import export_step

    n_solids = _n_solids(shape)

    try:
        export_step(shape, abs_path)
        if _single_solid_step_is_flat(abs_path, n_solids):
            return
    except Exception:  # noqa: BLE001 - CAF writer failed; work around #1356 below
        pass

    if n_solids == 1:
        # Single part: reconstruct the ``Solid`` so the CAF writer takes
        # import-derived solids, and bake non-identity locations into the geometry
        # so fresh located wrappers do not become one-component assemblies.
        try:
            recon = _flat_single_solid_copy(shape)
            export_step(recon, abs_path)
            if _single_solid_step_is_flat(abs_path, n_solids):
                return
        except Exception:  # noqa: BLE001 - fall through to the raw writer
            pass

        if _raw_step_write(shape, abs_path, single_solid=True) and _single_solid_step_is_flat(
            abs_path, n_solids
        ):
            return
    else:
        # Genuine multi-solid: a ``Compound`` is the right structure, and wrapping
        # also gets it through #1356 with names intact. Constructing a ``Compound``
        # reparents its children, so save/restore ``shape.parent`` to leave the
        # caller's live session object untouched.
        try:
            from build123d import Compound

            saved_parent = shape.parent
            try:
                export_step(Compound(children=[shape]), abs_path)
                return
            finally:
                shape.parent = saved_parent
        except Exception:  # noqa: BLE001 - raw geometry-only fallback
            pass

        if _raw_step_write(shape, abs_path):
            return

    raise RuntimeError(
        "Failed to write STEP file (build123d export_step, the single-solid "
        "reconstruct retry / multi-solid Compound-wrap retry, and the raw "
        "STEPControl_Writer fallback all failed)"
    )


def _write_one(shape, abs_path: str, fmt: str) -> None:
    if fmt not in _VALID_FORMATS:
        raise ValueError(f"Unknown format '{fmt}'")
    # Every format goes through the temp-and-rename, so an interrupted export
    # can't destroy the file it was replacing. The writers below are handed the
    # temp path and never see the real one — including the STEP retries, which
    # read back what they just wrote.
    with _atomic_output(abs_path) as tmp_path:
        if fmt == "step":
            _write_step(shape, tmp_path)
        elif fmt == "stl":
            _stl_write(shape, tmp_path)
        elif fmt == "3mf":
            _write_3mf(shape, tmp_path)
        elif fmt == "dxf":
            _write_dxf(shape, tmp_path)
        elif fmt == "svg":
            _write_svg(shape, tmp_path)


def _nauo_count(step_path: str) -> int:
    """How many assembly component links (``NEXT_ASSEMBLY_USAGE_OCCURRENCE``) a
    STEP file declares. Zero means a flat, single-product part."""
    try:
        with open(step_path, encoding="utf-8", errors="ignore") as f:
            return f.read().count("NEXT_ASSEMBLY_USAGE_OCCURRENCE")
    except Exception:  # noqa: BLE001 - unreadable file is flagged by the gate already
        return 0


def export_file(session, filename: str, format: str = "step", object_name: str = "") -> str:
    _t0 = time.monotonic()  # op entry — used to bound the out-of-process gate
    shape = _resolve_shape(session, object_name)

    formats = [f.strip().lower() for f in format.split(",") if f.strip()]
    if not formats:
        raise ValueError("No format specified.")
    unknown = [f for f in formats if f not in _VALID_FORMATS]
    if unknown:
        raise ValueError(f"Unknown format(s) '{', '.join(unknown)}'. Use: step, stl, 3mf, dxf, svg")

    # Sanity: 2D shapes can only export 2D formats; 3D shapes can only export 3D.
    is_2d = _is_2d(shape)
    if is_2d:
        bad_2d = [f for f in formats if f in ("step", "stl", "3mf")]
        if bad_2d:
            raise ValueError(
                f"Cannot export 2D shape as {bad_2d}. Use 'dxf' or 'svg' for 2D drawings."
            )
    else:
        bad_3d = [f for f in formats if f in ("dxf", "svg")]
        if bad_3d:
            raise ValueError(
                f"Cannot export 3D shape as {bad_3d}. Use 'step', 'stl', or '3mf' for 3D solids; "
                f'use render_view(format="dxf") for the projected 2D outline.'
            )

    exported = []
    for fmt in formats:
        path = filename
        ext_for_fmt = {
            "step": ".step",
            "stl": ".stl",
            "3mf": ".3mf",
            "dxf": ".dxf",
            "svg": ".svg",
        }[fmt]
        existing_exts = (".step", ".stp") if fmt == "step" else (ext_for_fmt,)
        if not path.lower().endswith(existing_exts):
            path += ext_for_fmt
        abs_path = safe_output_path(path)
        _write_one(shape, abs_path, fmt)
        exported.append(abs_path)

    # Echo what was written so the (typically final) export step doubles as a
    # sanity check that the right, non-degenerate object landed in the file (#241).
    sanity = _sanity_line(shape)
    suffix = f"\n{sanity}" if sanity else ""
    # For 3D solids, run the validity gate: strict CAD/mesh consumers reject a non-watertight
    # / non-manifold / non-solid STEP or STL outright, so flag it at
    # the last possible moment rather than letting an invalid artifact ship.
    if not is_2d:
        from build123d_mcp.tools.validate import _gate_report

        # Gate the WRITTEN-AND-REIMPORTED STEP, not the in-memory shape. A CAD
        # consumer re-imports the file, and serialization can degrade a shape that
        # passed in memory (drop a solid, break BRep validity) — so validating the
        # in-memory object gives a false PASS while shipping an invalid file. Re-
        # import what we just wrote and gate that; it is the authoritative artifact
        # (export runs once, so the extra import + exact mesh check is fine).
        step_path = next((p for p in exported if p.lower().endswith((".step", ".stp"))), None)
        gate_shape = shape
        report: dict | None = None
        if step_path is not None:
            try:
                from build123d import import_step

                gate_shape = import_step(step_path)
            except Exception:
                gate_shape = None  # not even loadable — any consumer would reject it
        if gate_shape is None:
            suffix += (
                "\n⚠ VALIDITY GATE FAIL — the written STEP could not be re-imported; "
                "strict CAD/mesh consumers would reject this file. Fix the solid and re-export "
                "(the build123d://skill/repair resource has the defect-class repair ladder)."
            )
        elif step_path is not None:
            from build123d_mcp.tools.validate import (
                MeshGateResult,
                _run_mesh_gate_subprocess,
            )

            # Run the mesh check OUT OF PROCESS for STEP exports. The mesh stitch is
            # dominated by OCC BRepMesh — an un-interruptible native call no
            # in-process budget can stop — so running it in-process risks blocking
            # the worker past the op-timeout (which kills the session). Bound it by
            # the time LEFT in this op's budget (NOT the full budget — the re-import
            # and B-rep checks already spent some), so the subprocess is always
            # killed before the parent kills the worker. B-rep checks run in-process
            # (cheap). On timeout the mesh check is skipped (B-rep only) + a warning.
            # Margin covers the B-rep checks that still run in-process after this
            # (fast — BRepCheck, not meshing) + subprocess teardown + parent poll
            # granularity, so worker total stays under the parent op-budget.
            _remaining = op_budget(session) - (time.monotonic() - _t0) - _EXPORT_MESH_MARGIN_S
            _mesh = (
                _run_mesh_gate_subprocess(step_path, timeout=_remaining)
                if _remaining >= _EXPORT_MESH_MIN_S
                else None
            )
            report = _gate_report(
                gate_shape,
                exact=True,
                mesh_override=_mesh if _mesh is not None else MeshGateResult.unchecked(),
            )
            if not report["passes_gate"]:
                suffix += (
                    "\n⚠ VALIDITY GATE FAIL — strict CAD/mesh consumers would reject this file: "
                    + "; ".join(report["reasons"])
                    + ". Fix the solid and re-export (run validate() for detail; the "
                    "build123d://skill/repair resource has the defect-class repair ladder)."
                )
            elif report.get("mesh_check") == "skipped":
                suffix += (
                    "\n⚠ NOTE — the part was too large to mesh-check within the time "
                    "budget, so only B-rep checks ran; a mesh-level defect (open/"
                    "non-manifold/refined face-tessellation) would not be caught here."
                )
        else:
            # STL-only export (no STEP path to hand the subprocess): gate in-process.
            report = _gate_report(gate_shape, exact=True)
            if not report["passes_gate"]:
                suffix += (
                    "\n⚠ VALIDITY GATE FAIL — strict CAD/mesh consumers would reject this file: "
                    + "; ".join(report["reasons"])
                    + ". Fix the solid and re-export (run validate() for detail; the "
                    "build123d://skill/repair resource has the defect-class repair ladder)."
                )

        # Overlapping bodies do NOT fail the gate (a deliberate interference fit is
        # legitimate), so the advisory lives in report["warnings"] — which nothing
        # here reads. Surface it explicitly: this is the path #453 was actually
        # about, where the written STEP carries more material than the part has and
        # the sanity line above restates the summed volume as if it were the truth.
        if report is not None and report.get("overlapping_pairs"):
            suffix += (
                f"\n⚠ OVERLAPPING BODIES — {report['overlapping_pairs']} pair(s) of solids "
                f"share material (pairwise intersection total "
                f"{report['pairwise_overlap_volume']}). The volume reported above SUMS the "
                "bodies, so it counts the shared material more than once and this file "
                "carries more material than the part has. Fuse them and re-export unless "
                "the interference is deliberate; validate() names the pairs."
            )
        elif report is not None and report.get("overlap_check") == "undetermined":
            suffix += (
                "\n⚠ NOTE — whether the solid bodies overlap was not determined (too many "
                "bodies, or the intersection sweep ran out of budget), so the volume "
                "reported above cannot be assumed free of double-counted material."
            )

        # A single solid must land as a single STEP product. The #1356 ``Compound``
        # workaround (or any stray wrapper) writes it as ``PRODUCT('COMPOUND')`` ->
        # child + ``NEXT_ASSEMBLY_USAGE_OCCURRENCE``, which a CAD kernel opens as a
        # one-component assembly rather than a part. Cheap to check off the file we
        # re-imported.
        if step_path is not None and gate_shape is not None:
            try:
                if len(gate_shape.solids()) == 1 and _nauo_count(step_path) > 0:
                    suffix += (
                        "\n⚠ STRUCTURE — one solid written as a one-component assembly "
                        "(STEP carries NEXT_ASSEMBLY_USAGE_OCCURRENCE); a CAD kernel opens "
                        "this as an assembly, not a part. Re-export as a single solid."
                    )
            except Exception:  # noqa: BLE001 - structure hint is best-effort
                pass
    if len(exported) == 1:
        return f"Exported to {exported[0]}{suffix}"
    return "Exported to:\n" + "\n".join(exported) + suffix


def bank_candidate(
    session,
    filename: str,
    object_name: str = "",
    snapshot_name: str = "",
) -> str:
    """Gate a STEP candidate before atomically promoting it to ``filename``.

    ``export_file`` deliberately writes even a failing diagnostic artifact.  That
    is useful while repairing, but unsafe for a scored floor: an agent can batch
    export and snapshot calls, then overwrite its last known-good file before it
    has read the gate result.  This operation writes to a private sibling path,
    runs the normal written-and-reimported export gate, and replaces the requested
    file only when that gate is fully verified.  A failed or unchecked candidate
    is deleted and any existing destination is left byte-for-byte untouched.
    """
    requested = filename if filename.lower().endswith((".step", ".stp")) else filename + ".step"
    final_path = safe_output_path(requested)
    parent = os.path.dirname(final_path) or os.getcwd()
    os.makedirs(parent, exist_ok=True)
    suffix = ".stp" if final_path.lower().endswith(".stp") else ".step"
    fd, candidate_path = tempfile.mkstemp(prefix="bank-candidate-", suffix=suffix, dir=parent)
    os.close(fd)
    os.unlink(candidate_path)
    existed = os.path.exists(final_path)

    try:
        report = export_file(session, candidate_path, "step", object_name)
        failed = "VALIDITY GATE FAIL" in report
        unchecked = "too large to mesh-check" in report or "mesh-level defect" in report
        if failed or unchecked:
            payload = {
                "banked": False,
                "filename": final_path,
                "existing_output_preserved": existed,
                "snapshot_saved": False,
                "reason": "written STEP failed the validity gate"
                if failed
                else "mesh gate was not verified",
                "next_tool_calls": [
                    f"locate_gate_defects(object_name={object_name!r})",
                    "repair_advice(error_text=<the export failure>, goal=<requested edit>, context=<locator diagnosis>)",
                ],
                "export_report": report,
            }
            return json.dumps(payload, indent=2)

        os.replace(candidate_path, final_path)
        saved = False
        if snapshot_name:
            session.save_snapshot(snapshot_name)
            saved = True
        target = object_name or "<current shape>"
        payload = {
            "banked": True,
            "filename": final_path,
            "replaced_existing_output": existed,
            "snapshot_saved": saved,
            "snapshot_name": snapshot_name or None,
            "next_tool_call": f"inspect_features(target={target!r})",
            "note": (
                "The written STEP passed the gate and is now the safe floor. For an imported "
                "B-rep edit, run compact then targeted recognition before manual topology walking."
            ),
            "export_report": report,
        }
        return json.dumps(payload, indent=2)
    finally:
        try:
            os.unlink(candidate_path)
        except OSError:
            pass


def _sanity_line(shape) -> str:
    try:
        bb = shape.bounding_box()
        size = f"{bb.size.X:.4g}×{bb.size.Y:.4g}×{bb.size.Z:.4g} mm"
        if _is_2d(shape):
            return f"2D drawing: bbox {size}, {len(shape.edges())} edges"
        return f"volume {shape.volume:.4g} mm³, bbox {size}, {len(shape.faces())} faces"
    except Exception:
        return ""
