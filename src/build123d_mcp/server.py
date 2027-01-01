import contextvars
import functools
import json
import sys

import anyio
import anyio.to_thread
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.shared.exceptions import MCPError
from mcp.types import PromptMessage, TextContent, ToolAnnotations

from build123d_mcp.session_registry import MAX_HANDLE_LENGTH
from build123d_mcp.tools._marshal import marshal_render_drawing, marshal_render_view
from build123d_mcp.worker import WorkerSession

_INSTRUCTIONS = """\
Persistent CAD modeling server for build123d. Use these tools for ANY task that
builds, modifies, measures, or renders 3D geometry or engineering drawings —
"model this part", "build this from the technical drawing", "does A fit inside
B", "make a drawing of X" — instead of writing standalone Python scripts run
via the shell. The server keeps a persistent build123d session, so you can
build incrementally with execute(), verify each step numerically with measure()
(volume, bounding box, face inventory), inspect visually with render_view(),
compare revisions with diff_step() and fits/snapshots with compare(), and undo experiments with
snapshots — a feedback loop a one-shot script cannot give.

Quick start: execute("from build123d import *"), build in small steps,
register parts with show(part, "name"), measure() after every boolean,
bank_candidate() when establishing a safe STEP floor or final output, and
export() for ordinary diagnostic/interchange writes. For edits to imported
B-reps, call inspect_features() for a compact inventory after the
baseline is gate-clean, before hand-walking topology; then expand only the
likely feature families and use their exact face evidence where available.
Read the build123d://quickref resource before writing build code. Step-by-step
workflows: build123d://skill/modeling (build 3D
parts, incl. from technical drawings), build123d://skill/edit (modify an
existing model), and build123d://skill/repair (repair a solid that fails the
validity gate); install any into the project with install_skill(). Engineering
drawings have moved to draftwright (https://github.com/pzfreo/draftwright),
a separate package that is not installed by default. Once added to this server's
environment (--with draftwright) it imports inside execute(); version() shows it.
"""

# --- MCP tool annotations (#368) --------------------------------------------- #
# Client-side UX hints, NOT enforcement — the security model is unchanged. They let
# clients auto-approve read-only queries so the tight execute()→measure()→execute()
# verify loop isn't gated by a prompt on every read. readOnlyHint reflects the tool's
# PURPOSE: a query tool that can write an OPTIONAL, caller-directed output file
# (render_view / render_drawing / script via save_to=) is still read-only — its default
# is a query and the file is a directed output, not a surprising mutation. idempotentHint
# is set only on mutating-but-idempotent ops (per the spec it's meaningful only when
# readOnlyHint is false). No wire/behaviour change for clients that ignore annotations.
_READ_ONLY = ToolAnnotations(read_only_hint=True)
_MUTATING = ToolAnnotations(read_only_hint=False, destructive_hint=False)
_IDEMPOTENT = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True)
_DESTRUCTIVE = ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=True)


def _server_version() -> str:
    """Version reported in ``serverInfo`` at initialize / server-discover.

    SDK v1 defaulted this to the *SDK's* version (clients saw "1.27.0"); v2
    defaults it to the empty string. Neither is useful, so report our own
    distribution version — the number a user would quote in a bug report.
    """
    from importlib.metadata import PackageNotFoundError
    from importlib.metadata import version as _dist_version

    try:
        return _dist_version("build123d-mcp")
    except PackageNotFoundError:  # running from a source tree without an install
        return "unknown"


def _report_failures(fn):
    """Re-raise a tool's exception as ``ToolError`` so the client sees its text.

    mcp 2.x treats any exception other than ``ToolError`` as a crash and sends the
    client only ``Error executing tool <name>``. Our tools' exceptions are written for
    the model — "No shape in session", the worker's timeout and restart reports, a
    closed session — so withholding them leaves it nothing to act on.
    """

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (ToolError, MCPError):
            raise
        except Exception as exc:
            raise ToolError(str(exc) or type(exc).__name__) from exc

    return wrapper


class _BuildServer(MCPServer):
    def add_tool(self, fn, *args, **kwargs):
        # Every registration path (@mcp.tool, register_experimental_tools) lands here.
        return super().add_tool(_report_failures(fn), *args, **kwargs)


mcp = _BuildServer("build123d-mcp", instructions=_INSTRUCTIONS, version=_server_version())
_session: WorkerSession
_session_var: contextvars.ContextVar[WorkerSession | None] = contextvars.ContextVar(
    "b123d_session", default=None
)


def _resolve_session() -> WorkerSession:
    """Return the per-request session (HTTP) or the module-level singleton (stdio)."""
    s = _session_var.get()
    return s if s is not None else _session


def configure(session: WorkerSession) -> None:
    """Set the module-level session singleton.

    Called by ``cli.main()`` at startup; kept here so the tool closures resolve
    ``_session`` at this module's scope. Whether a part library is configured is
    read from ``session.has_library`` rather than tracked separately.
    """
    global _session
    _session = session


# Per-handle CAD sessions for HTTP (#428). None until configure_registry() runs,
# which cli.main() does only for --transport http with --max-sessions > 1; stdio
# never touches any of this.
_registry = None
_handle_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "b123d_session_handle", default=None
)

# The header carrying the CAD session handle. Supplied by an auth gateway or a
# client's static config — never by the MCP client itself, which has no way to
# learn or adopt a custom header (nothing in the protocol lets a server ask for
# one). See docs/adr/0003-http-cad-session-handles.md.
CAD_SESSION_HEADER = "mcp-cad-session"


def configure_registry(registry) -> None:
    """Enable per-handle HTTP session isolation."""
    global _registry
    _registry = registry


# mcp.server.transport_security.TransportSecuritySettings | None. Set by
# configure_transport_security() for the HTTP transport (DNS-rebinding
# Host/Origin validation). None = the SDK's own default: streamable_http_app()
# auto-enables protection with a localhost-only allowlist.
_transport_security = None


def configure_transport_security(settings) -> None:
    """Set TransportSecuritySettings for the next http_app().

    ``settings`` is a ``mcp.server.transport_security.TransportSecuritySettings``
    (protection on with explicit allowlists, or protection disabled). The
    CLI never passes None — absence of a flag means "don't configure", which
    leaves the SDK default in place."""
    global _transport_security
    _transport_security = settings


# Live-session viewer publisher (build123d_mcp.viewer.ViewerPublisher), or None
# when --viewer-socket was not given. Set by start_viewer().
_viewer = None


def start_viewer(socket_path: str, max_client_bytes: int | None = None):
    """Bind the live-viewer UDS and start broadcasting mesh deltas.

    Called by ``cli.main()`` when ``--viewer-socket`` / ``BUILD123D_VIEWER_SOCKET``
    is set. ``max_client_bytes`` caps each viewer's retained output
    (``--viewer-max-client-bytes``); None keeps the publisher default. The publisher runs on its own daemon thread in this (server) process,
    never on the agent path. A worker restart triggers a viewer RESET so clients
    drop their now-stale scene.
    """
    global _viewer
    from build123d_mcp.viewer import ViewerPublisher

    if max_client_bytes is None:
        _viewer = ViewerPublisher(socket_path)
    else:
        _viewer = ViewerPublisher(socket_path, max_client_bytes=max_client_bytes)
    _viewer.start()
    try:
        _resolve_session().set_on_restart(_viewer.reset)
    except Exception:  # noqa: BLE001 - the viewer must never break startup
        pass
    return _viewer


def _publish_deltas() -> None:
    """Refresh the viewer's scene cache with changed shapes and broadcast them.

    Runs whenever the viewer socket is configured (``_viewer`` is set), even with
    no client attached, so the server-side cache stays current and a viewer that
    attaches at any time (early or late) gets a correct full-scene dump.
    Broadcasting to zero clients is a no-op. A pure agent run (no
    ``--viewer-socket``) does no work here. Failures are swallowed: a viewer
    problem must never turn a successful tool call into an error.
    """
    viewer = _viewer
    if viewer is None:
        return
    # The viewer is bound to the module-singleton session. In HTTP multi-session
    # mode a per-request tenant session is set on _session_var; do not publish its
    # geometry into the shared viewer stream, which would leak between tenants.
    if _session_var.get() is not None:
        return
    try:
        deltas = _resolve_session().pull_viewer_deltas()
    except Exception:  # noqa: BLE001 - viewer plumbing must not affect the tool result
        return
    if not isinstance(deltas, dict):
        return
    for name in deltas.get("remove", []):
        viewer.remove(name)
    for name, mesh in deltas.get("upsert", {}).items():
        try:
            verts, tris = mesh
            viewer.upsert(name, verts, tris)
        except Exception:  # noqa: BLE001 - skip a malformed mesh, keep the rest
            continue


def _publish_reset() -> None:
    """Tell viewer clients to clear their scene (the session was reset)."""
    viewer = _viewer
    if viewer is None or _session_var.get() is not None:
        return
    viewer.reset()


class CadSessionMiddleware:
    """Resolve the ``Mcp-Cad-Session`` header to a per-handle CAD session.

    Plain ASGI rather than Starlette's ``BaseHTTPMiddleware``: the latter
    reads the request through a task group, which both buffers streamed
    Streamable-HTTP bodies and breaks contextvar propagation into the endpoint —
    the exact mechanism this middleware depends on.

    No header (or no registry configured) leaves ``_session_var`` unset, so
    ``_resolve_session()`` falls back to the shared singleton and every existing
    HTTP deployment behaves exactly as before. This is opt-in.
    """

    def __init__(self, app, registry) -> None:
        self.app = app
        self.registry = registry
        # Registry work runs in threads, but NOT on anyio's default limiter:
        # a same-handle caller parks on the creation barrier for up to
        # _CREATE_WAIT_S, and a burst of those would occupy the whole shared
        # pool — the same one the MCP server dispatches sync tool calls on. That
        # would stall unrelated requests, including ones for sessions already
        # warm, which is the opposite of what offloading was for. A private
        # limiter bounds the damage to this feature.
        self._limit = max(4, getattr(registry, "max_sessions", 8) + 4)
        self._limiter = None

    def _thread_limiter(self):
        # Built lazily: a CapacityLimiter binds to the running async backend, so
        # it cannot be constructed when the app object is (outside any loop).
        if self._limiter is None:
            self._limiter = anyio.CapacityLimiter(self._limit)
        return self._limiter

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "lifespan":
            await self._lifespan(scope, receive, send)
            return
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        values = [
            value.decode("latin-1").strip()
            for key, value in scope.get("headers", ())
            if key.decode("latin-1").lower() == CAD_SESSION_HEADER
        ]

        # Duplicates are an identity-confusion hazard, not a curiosity: this
        # header is the gateway-to-session boundary, and a gateway appending its
        # canonical value (last-wins) while an attacker-supplied one survives
        # first would authorise one tenant and serve another. Refuse to guess.
        if len(values) > 1:
            await _send_json(send, 400, {"error": f"Duplicate {CAD_SESSION_HEADER} header."})
            return

        if not values:
            await self.app(scope, receive, send)
            return

        handle = values[0]
        if not handle:
            # Present but blank is a misconfigured gateway, not a request to use
            # the shared session — say so rather than silently downgrading.
            await _send_json(send, 400, {"error": f"Empty {CAD_SESSION_HEADER} header."})
            return
        if len(handle) > MAX_HANDLE_LENGTH:
            await _send_json(
                send,
                400,
                {"error": f"{CAD_SESSION_HEADER} header exceeds {MAX_HANDLE_LENGTH} characters."},
            )
            return

        from build123d_mcp.session_registry import SessionLimitExceeded, SessionUnavailable

        # Off the event loop: acquiring can spawn a worker subprocess (seconds),
        # and a same-handle caller can block on the creation barrier for far
        # longer. Called inline, either would stall every other in-flight HTTP
        # request on this process — including ones for sessions that are already
        # warm. Releasing can close a worker (kill + join), so it goes too.
        try:
            lease = await anyio.to_thread.run_sync(
                self.registry.acquire, handle, limiter=self._thread_limiter()
            )
        except SessionLimitExceeded as exc:
            await _send_json(send, 503, {"error": str(exc)})
            return
        except SessionUnavailable as exc:
            await _send_json(send, 503, {"error": str(exc)})
            return
        except Exception as exc:  # worker failed to spawn
            await _send_json(send, 500, {"error": f"Could not start a CAD session: {exc}"})
            return

        # Released only after the response completes: while a lease is held the
        # registry will not close this session, so eviction or a concurrent
        # destroy_session() cannot kill the worker mid-CAD-call.
        #
        # The contextvars are restored via tokens rather than just set. Under
        # Uvicorn each request runs in its own task, so a set would not leak —
        # but that is the server's behaviour, not a contract this middleware
        # should depend on. An embedder calling the app sequentially in one
        # context would otherwise leave the previous tenant's session visible to
        # a following request that sent no header, which is a cross-tenant leak
        # and, worse, one where destroy_session() would target the wrong handle.
        session_token = _session_var.set(lease.session)
        handle_token = _handle_var.set(handle)
        try:
            await self.app(scope, receive, send)
        finally:
            _session_var.reset(session_token)
            _handle_var.reset(handle_token)
            with anyio.CancelScope(shield=True):
                # Shielded: if the client disconnected, an unshielded await here
                # would be cancelled and the lease never returned, so the session
                # could never be evicted.
                await anyio.to_thread.run_sync(lease.release, limiter=self._thread_limiter())

    async def _lifespan(self, scope, receive, send) -> None:
        """Pass lifespan through to the wrapped app, reaping sessions on the way
        out. Without this, every worker subprocess outlives a graceful shutdown —
        which matters most to embedders that stop the ASGI app but keep the
        process alive."""
        try:
            await self.app(scope, receive, send)
        finally:
            # Off the loop: closing N workers is N kill+join round trips, which
            # would otherwise block the event loop through graceful shutdown.
            with anyio.CancelScope(shield=True):
                await anyio.to_thread.run_sync(
                    self.registry.close_all, limiter=self._thread_limiter()
                )


async def _send_json(send, status: int, payload: dict) -> None:
    body = json.dumps(payload).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


def http_app():
    """Return the MCPServer ASGI app for use with an ASGI server (e.g. uvicorn).

    **Single-session mode (default)**: all HTTP requests share the module-level
    WorkerSession set by ``configure()``.  This is correct for single-user
    deployments (one operator, one CAD namespace).  Concurrent clients will
    interleave operations in the same session.

    **Per-handle mode**: when ``configure_registry()`` has been called, a request
    carrying an ``Mcp-Cad-Session`` header gets that handle's own
    ``WorkerSession``, created on first sight.  The handle comes from an auth
    gateway or a client's static config, never from the MCP client itself.

    Embedders wanting a different policy can still set ``_session_var`` from
    their own middleware; ``_resolve_session()` honours whatever is set.

    ``stateless_http=True`` is set here rather than on the ``MCPServer``
    constructor: SDK v2 moved the flag off the server object onto the transport
    factory.  It stays on because CAD session identity is ours (the handle
    registry / ``_session_var``), never the protocol's — see ADR 0001 and 0003.
    """
    app = mcp.streamable_http_app(stateless_http=True, transport_security=_transport_security)
    if _registry is not None:
        return CadSessionMiddleware(app, _registry)
    return app


@mcp.tool(annotations=_MUTATING)
def execute(code: str) -> str:
    """Execute build123d Python code in the persistent session. Errors include automatic fix hints — read them before retrying. Use show(shape, name) to register named objects (name defaults to 'shape'); show(shape, name, color='steelblue') sets its render and STEP color; show() immediately prints volume and face count confirming the shape is non-empty. Imports and named registrations automatically bind safe names here without overwriting builtins, imports or unrelated user variables; responses show the access path. get_object(name) retrieves the exact registered object under any name and lists available names on an unknown name. Reassigning a bound variable warns that the registry is unchanged; call show(edited, 'name') to register the edit. select_faces(shape, faces=<descriptor or list>) returns live faces from inspect_features descriptors, requiring one distinct unique match per descriptor; keyword mode (kind/centroid/area/direction/radius) returns all matches. These helpers need no import; do not combine faces= with keyword filters. translate_faces(shape, faces, vector) rigidly moves an explicit face set and trims adjacent supported analytic faces; select tangent cap/fillet patches together. offset_faces(shape, faces, distance) offsets selected analytic faces along outward normals. split_face_chord(shape, face, p0, p1) splits one face along a straight interior boundary-to-boundary chord without volume drift. All three return a new gated Solid, leave the input untouched, and refuse unsupported neighbours, topology changes or self-intersections. They need no import and do not register/show/bank; inspect with diff_step and show the accepted result explicitly. After any boolean operation (-, +, &) call measure() to confirm it succeeded (check topology.faces). named_face(shape, name) is a built-in helper: named_face(box, 'top') returns the highest-Z face, 'bottom'/'front'/'back'/'left'/'right' work similarly. find_edges(shape, geom='circle', radius=4.25, at_z=10.2, length=None, tol=0.05) filters edges for fillet/chamfer selection and prints what matched. Analysis primitives are callable INSIDE this execute() code and return real Python objects so you compose (filter, do arithmetic) instead of copying numbers out of a tool result: measure(shape) -> dict (measure(part)['volume']), clearance(a, b) -> dict, cross_sections(shape) -> list of {position,area}, find_holes(shape) -> hole records with .location (an (x,y,z) tuple), .diameter, .depth, … ([h for h in find_holes(part) if h.location[0] < 5]); find_bosses(shape) / find_bored_bosses(shape) / find_countersinks(shape) / find_hole_patterns(shape) return recogniser records too; align_check(a, b, axis='Z', mode='flush') -> dict (align_check(a,b)['delta'] is a float). For standalone MCP comparison calls, use compare(a='axle', b='frame', kind='fit'), compare(a='a', b='b', kind='align'), diff_step(old='before', new='after'), or compare(a='before', kind='snapshot'). shape defaults to the current shape, and measure/clearance/cross_sections stay bounded on large shapes. save_json(name, obj) writes structured analysis data (face inventories, hole tables) to a server scratch file and returns its path — use it instead of printing large results. Direct open() calls and os imports are rejected; don't try to reach them indirectly."""
    from build123d_mcp.tools.execute import execute_code

    result = execute_code(_resolve_session(), code)
    _publish_deltas()
    return result


@mcp.tool(annotations=_MUTATING)
def execute_file(path: str, result_name: str = "", snapshot: str = "") -> str:
    """Execute a canonical build123d .py file in a clean namespace and atomically promote its result. The prior active model is restored if the source has a syntax/runtime error, times out, produces no shape, or does not produce result_name. Assign a Shape to `result` or call show(); optionally set result_name to require/register a specific Shape or BuildPart variable. snapshot saves the promoted geometry checkpoint. Returns source SHA-256 provenance plus captured output. The source must be UTF-8, under an allowed read root, and no larger than BUILD123D_MAX_SCRIPT_BYTES (default 2 MiB). Use this for substantial generation revisions: edit model.py, execute_file(), then validate/measure/render/export through MCP."""
    from build123d_mcp.tools.execute_file import read_source

    source_path, code, source_sha256 = read_source(path)
    result = _resolve_session().execute_file(
        code=code,
        source_path=source_path,
        source_sha256=source_sha256,
        result_name=result_name,
        snapshot=snapshot,
    )
    _publish_deltas()
    return result


@mcp.tool(annotations=_READ_ONLY)
def render_view(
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
) -> list:
    """Render model. Auto-detects 3D vs 2D: solids use VTK; flat drawings use the 2D pipeline. Renders confirm appearance, not geometry. format: png, svg, dxf, or both. direction (camera side): top +Z, bottom -Z, front -Y, rear or back +Y, side or right +X, left -X, iso +X+Y+Z from 35.26° above horizontal, or sheet (single-pass 2x2 3rd-angle contact sheet: TOP +Z | ISO / FRONT -Y | RIGHT +X in one PNG, tessellated once — ideal for chirality and multi-view verification). quality: preview, standard, or high; a timed-out standard/high PNG automatically retries once as a coarse preview. azimuth/elevation are degrees added to the preset: positive elevation raises the camera, positive azimuth orbits it counterclockwise seen from above; for top/bottom, azimuth turns about Y and positive elevation tilts the camera toward +Y (top) or -Y (bottom). So iso with elevation=-70.5 looks from below. objects selects comma-separated registered names. clip_plane: x/y/z cuts at the middle of everything drawn and removes the half nearest the camera (in a sheet, nearest each panel's camera); +x/-x/+y/-y/+z/-z keeps that side; xy/xz/yz removes only the quarter facing the camera. clip_at sets the cut coordinate instead (used for both axes of a quarter cut). save_to writes the result. mode: auto/2d/3d. label_objects and highlights add PNG labels; colors controls object/layer colours."""
    result = _resolve_session().render_view(
        direction=direction,
        objects=objects,
        quality=quality,
        clip_plane=clip_plane,
        clip_at=clip_at,
        azimuth=azimuth,
        elevation=elevation,
        save_to=save_to,
        format=format,
        label_objects=label_objects,
        highlights=highlights,
        colors=colors,
        mode=mode,
    )

    return marshal_render_view(result)


@mcp.tool(annotations=_READ_ONLY)
def measure(object_name: str = "", density: float = 0.0, material: str = "") -> str:
    """Measure a shape and return a complete geometric summary: volume (mm³), surface area (mm²), topology (face/edge/vertex counts, plus for solids: solids, through_openings = genus, the number of holes/slots/windows passing clean through, including the genus of any internal cavity, and voids = enclosed internal cavities; both null when a solid is invalid or open), bounding box with per-axis size and center, volumetric center of mass, 6-component inertia tensor (Ixx/Iyy/Izz/Ixy/Ixz/Iyz), and a face-type inventory classifying every face as Plane/Cylinder/Cone/Sphere/Torus/BSpline with area and type-specific params (e.g. cylinder diameter and axis); identical faces are collapsed with a count, non-analytic sliver faces folded into one summary line. Past 60 rows the rest are totalled per type as faces_folded, with cylinder counts by diameter; measure(shape) inside execute() lists every face. Prefer measure over render_view for verifying geometry — numbers are unambiguous. topology is the fastest confirmation that a boolean operation succeeded: a failed cut leaves face/edge/vertex counts unchanged. through_openings is the fastest check that blind holes stayed blind: compare it with the THRU features the drawing or spec calls for, and use find_holes() to see which holes are through. object_name: named object from show() (default: current shape). density (g/cm³) or material preset (steel, stainless, aluminum/6061, brass, copper, titanium, abs, pla, petg, nylon) adds mass_g and scales inertia to true mass moments in g·mm²."""
    return _resolve_session().measure(object_name, density, material)


@mcp.tool(annotations=_READ_ONLY)
def validate(object_name: str = "") -> str:
    """Check whether a shape would pass a CAD validity gate before exporting it. Returns a PASS/FAIL verdict plus JSON (passes_gate, n_solids, volume, is_manifold, brep_valid, reasons). The gate mirrors what strict CAD and mesh consumers require: a well-formed (BRepCheck), watertight, manifold solid with non-zero volume. A FAIL means a STEP/STL export would be rejected outright — common causes are a leftover 2D sketch or open shell as the current shape, an un-fused compound, or a degenerate boolean result. Run this immediately before export() on any part you intend to submit or hand off. object_name: named object from show() (default: current shape)."""
    return _resolve_session().validate(object_name)


@mcp.tool(annotations=_READ_ONLY)
def locate_gate_defects(object_name: str = "") -> str:
    """Report WHERE a solid fails the validity gate, with 3D coordinates — so you can fix the exact edge/face instead of guessing. validate()/export() tell you WHAT is wrong (e.g. "1 non-manifold edge", "BRepCheck failed") but not where; call this when validate() FAILs to get a per-defect list: brep_invalid_face (face index + center + BRepCheck status, e.g. an unorientable BSpline), open_edge / nonmanifold_edge (B-rep edge midpoint + faces_incident), the mesh self-touches strict CAD/mesh consumers reject — mesh_nonmanifold_edge (edge midpoint) and mesh_nonmanifold_vertex (corner-to-corner touch point), mesh_untriangulated_face (a face that cannot tessellate at the base tolerance), mesh_refined_untriangulated_face (a face that only fails at a finer tolerance) — and mesh_vertex_deflection_defect (a tessellated edge endpoint that misses its own BREP vertex by more than the mesh deflection — a patched/healed face whose boundary is topologically closed but geometrically off-vertex; BRepCheck and even the open-edge count can both read clean, but a strict mesh sanity check still rejects it). Each defect includes a generic repair hint plus diagnostic_class / repair_family / next_step metadata; the top-level diagnosis block counts defect kinds and recommends the next verification path. An empty list means the part passes the structural checks. Bounded out-of-process (it mesh-checks), so a huge part returns a clean budget error rather than hanging. object_name: named object from show() (default: current shape)."""
    return _resolve_session().locate_gate_defects(object_name)


# read-only despite the name: it perturbs parameters in a subprocess and never mutates
# the live session (don't "fix" this to _MUTATING).
@mcp.tool(annotations=_READ_ONLY)
def design_audit(epsilon: float = 0.1, max_params: int = 8) -> str:
    """Audit the current session program as a *design*, not just a shape: surface its named numeric parameters (Θ) and test how robust each is to editing. Parses the assembled program (see script()) for top-level numeric assignments (e.g. `plate_thickness = 5.0`), then rebuilds the program with each parameter nudged ±epsilon (default ±10%) in a hard-bounded subprocess (the live session is never mutated) and runs the validity gate on each result. Returns JSON: {parameters, baseline, audit:[{name, value, perturbations:[{delta_pct (realized), new_value, discrete_step?, rebuilt, passes_gate, volume_delta_pct, reasons?}], brittle}], summary:{robust, brittle, inconclusive, ...}, note}. A parameter is `brittle` if a small change fails to rebuild or drops below the validity gate — the thin-wall / coordinate-reasoning failure mode where a valid *shape* is not an editable *design* (Arko-T §6); a parameter reassigned at the top level is `inconclusive` (perturbation is overwritten), not counted as robust. If no named parameters are found, the program uses inline magic constants and the note advises hoisting them to a parameter block. Known limitation: only literal-valued top-level names are surfaced as Θ — a derived parameter (`radius = diameter / 2`) is not listed, though perturbing its upstream literal flows through. Bounded by a wall-clock budget and max_params (returns a partial report rather than risking a timeout). epsilon: relative nudge, 0<epsilon<1. max_params: cap on parameters audited."""
    return _resolve_session().design_audit(epsilon, max_params)


# --- Experimental tools (off by default) ------------------------------------ #
# verify_spec / suggest_spec are NOT registered at import — they are gated behind
# --experimental / BUILD123D_EXPERIMENTAL and only wired in by
# register_experimental_tools() below. Not production-ready: field data shows a
# `conforms: true` verdict can read to an autonomous agent as a stop signal, so we
# keep them out of the default tool set until that's addressed (#362).
def verify_spec(spec: str = "", spec_path: str = "", object_name: str = "") -> str:
    """Verify the built solid against a declared design-intent spec — did you build what was requested? Checks requested features/constraints against the actual geometry and returns an evidence-tiered conformance report; unlike validate() (is the solid valid?) this answers requested-vs-built. Provide the spec as inline JSON (spec=) or a .json file path (spec_path=). Supported spec keys: envelope_mm {x/y/z:[lo,hi]} (bbox size in range), solid {count, valid}, volume_mm3 {min,max}, features:[{kind:"hole_pattern",pattern:"bolt_circle"|"linear_array",holes,bcd_mm|pitch_mm,diameter_mm} | {kind:"hole",count,diameter_mm,depth_mm,through:bool,counterbore:{diameter_mm,depth_mm}|true|false,spotface:{...}} | {kind:"boss",diameter_mm,height_mm} | {kind:"countersink",count,major_diameter_mm,drill_diameter_mm,included_angle_deg,depth_mm} | {kind:"material_at_point",point:[x,y,z],expect:"solid"|"void"} | {kind:"wall_thickness_at",point:[x,y,z],direction:[dx,dy,dz],expect_mm:[lo,hi]}] (counterbore/spotface: true=present, false=absent; a depth_mm matches the recognizer-measured depth which may differ from a drawing callout; material_at_point asks is-this-point-inside-the-solid to disambiguate add-vs-remove features the recognizers can't see; wall_thickness_at measures the local wall thickness along a line through the point and range-checks it — the thin-wall blind spot; both are measured-tier but frame-DEPENDENT: absolute coordinates tied to the part's own frame, verifying a same-session build, not portable across a repositioned part; a point in no wall reads UNVERIFIED), parameters:[{name,min,max}] (top-level numeric assignment in range), min_wall_mm (global minimum wall ≥ value, measured tier via augura), targets:[{name,verifiable:false}] (→UNVERIFIED). Returns JSON: {conformance:[{requirement, status:PASS|FAIL|UNVERIFIED, tier:measured|structural|recognised|unverified, actual/found/hint}], summary:{pass,fail,unverified,conforms}, note}. conforms = no FAILs; UNVERIFIED requirements are NOT met (out of scope), never counted as passing. Dimensions match within max(0.1mm, 1%); counts exact; an unrecognised feature kind is UNVERIFIED, not a false FAIL. Not a certification. Re-run after edits as a regression/acceptance gate. object_name: named object from show() (default: current shape)."""
    return _resolve_session().verify_spec(spec, spec_path, object_name)


def suggest_spec(object_name: str = "") -> str:
    """Draft a starter design-intent spec from the current (or named) shape, so you can edit detected values instead of authoring a verify_spec spec from scratch. Introspects the shape with the same primitives verify_spec checks against — bounding box (→ envelope_mm), the validity gate (→ solid), volume, feature recognition (→ hole/hole_pattern/boss features), and top-level numeric parameters — and returns JSON {spec, note}. The `spec` describes what was BUILT (envelope/volume use a ±2% band, parameters ±10% — editable defaults); review and edit each value against your intended drawing, then pass the `spec` object to verify_spec(). NOT captured: absolute positions, and cosmetic/other features (fillets, chamfers, pockets, ribs) the recognizers don't cover — add those manually. object_name: named object from show() (default: current shape)."""
    return _resolve_session().suggest_spec(object_name)


# --- drawing deprecation (#465) ---------------------------------------------
#
# The drawing tools are moving to draftwright, which owns drawing generation and
# publishes its own skill. They are off by default since 0.4.0.
_DRAWING_MOVED = (
    "NOTE — this drawing tool is DEPRECATED and moves to draftwright "
    "(https://github.com/pzfreo/draftwright): off by default from 0.4.0, removed in 0.5.0 "
    "(#465). It is a separate AGPL-3.0 package and is not installed by default; version() shows "
    "whether it is present. To add it, start the server with `uv tool run --python 3.12 "
    "--with draftwright build123d-mcp@latest`. It then works on live session geometry:\n"
    '  execute("from draftwright import make_drawing; d = make_drawing(part)")\n'
)


def _notice_onto_text(text: str) -> str:
    """Attach the notice without destroying a machine-readable result.

    Three of the six drawing tools return pure JSON — inspect_drawing,
    lint_drawing and suggest_view_layout. Prefixing prose to those breaks
    json.loads() for every caller that parses them, and a deprecation must not
    cost correctness in the releases where the tool still works. A JSON object
    carries the notice as a leading field instead (a model reads it either way);
    anything else takes the prose prefix.
    """
    if text.lstrip().startswith("{"):
        try:
            payload = json.loads(text)
        except ValueError:
            return _DRAWING_MOVED + text
        if isinstance(payload, dict):
            return json.dumps({"_deprecated": _DRAWING_MOVED.strip(), **payload}, indent=2)
    return _DRAWING_MOVED + text


def _drawing_deprecation(fn):
    """Prefix a drawing tool's RESULT with the move notice.

    The description reaches a client once, at connect. An agent already mid-session
    holds the tool in its context and never re-reads it — and because these tools
    keep working, nothing else would tell it either. The result is the only channel
    that reaches that caller, which is why the notice goes here as well as in the
    description rather than instead of it.

    Applied UNDER @mcp.tool so the registered callable is the wrapper; functools.wraps
    carries the docstring and signature through, so the advertised description and
    input schema are unchanged.
    """

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        result = fn(*args, **kwargs)
        if isinstance(result, list):
            # render_drawing returns marshalled content blocks; lead with the notice.
            return [TextContent(type="text", text=_DRAWING_MOVED), *result]
        if isinstance(result, str):
            return _notice_onto_text(result)
        return result

    return wrapper


def register_experimental_tools() -> None:
    """Register the experimental, not-yet-production-ready tools (verify_spec,
    suggest_spec) into the served tool set. Called by ``cli.main()`` ONLY when
    ``--experimental`` / ``BUILD123D_EXPERIMENTAL`` is set — they are off by default
    (#362). Idempotent: MCPServer warns on duplicate registration, so guard on it."""
    existing = {t.name for t in mcp._tool_manager.list_tools()}
    for fn in (verify_spec, suggest_spec):
        if fn.__name__ not in existing:
            mcp.tool(annotations=_READ_ONLY)(fn)  # both are read-only conformance queries


# Optional tool groups that a context-sensitive deployment can drop to slim the tool
# surface (#367). The CLI drops "drawing" by default since 0.4.0 (#465); "none" keeps it.
_TOOL_GROUPS = {
    "drawing": (
        "inspect_drawing",
        "view_axes",
        "lint_drawing",
        "render_drawing",
        "save_drawing_annotations",
        "suggest_view_layout",
    ),
}
# The part-library tools are dead weight without a library — they only answer "No part
# library configured" — so they auto-hide when no --library is set (not a manual group).
_LIBRARY_TOOLS = ("search_library", "load_part")
# `--tools core` (#421): build, edit, check and export, without the specialist tools.
_CORE_TOOLS = (
    "execute",
    "execute_file",
    "import_cad_file",
    "render_view",
    "measure",
    "validate",
    "locate_gate_defects",
    "inspect_part",
    "inspect_features",
    "inspect_surfaces",
    "edit_feature",
    "diff_step",
    "compare",
    "export",
    "analyze_printability",
    "save_snapshot",
    "restore_snapshot",
    "session_state",
    "reset",
    "last_error",
)
_CORE_NOTE = """
This server is running a reduced tool set. Guidance and messages may name tools
that are not listed. Use a listed tool as described; when one is missing:
- bank_candidate(): export() to a trial filename. If the result has no VALIDITY GATE
  failure and no note that the mesh check was skipped, export() to the real filename
  and save_snapshot().
- find_holes(), cross_sections() and the other find_* helpers: call them inside
  execute() on the shape itself, e.g. print(find_holes(part)).
- repair_hints(), repair_advice(): read build123d://skill/repair and
  build123d://skill/edit.
Skip any other tool that is not listed.
"""


def apply_tool_visibility(
    disabled_groups: tuple[str, ...] = (),
    *,
    has_library: bool = True,
    enabled_tools: tuple[str, ...] = (),
) -> None:
    """Trim optional tools from the served surface to reduce per-request schema cost.

    All tools register at import; this removes (a) each group named in
    ``disabled_groups`` — an opt-out for fleets/automated pipelines that never touch it —
    and (b) the part-library tools when ``has_library`` is false. ``enabled_tools``
    keeps only the named tools; ``core`` stands for ``_CORE_TOOLS``. Called by
    ``cli.main()`` after ``configure()``. Unknown group names are reported and ignored.
    """
    remove: set[str] = set()
    for group in disabled_groups:
        if group == "none":
            continue
        if group not in _TOOL_GROUPS:
            print(
                f"WARNING: unknown --disable-tool-groups value '{group}'; "
                f"known groups: {', '.join(sorted(_TOOL_GROUPS))}, or none",
                file=sys.stderr,
            )
            continue
        remove.update(_TOOL_GROUPS[group])
    if not has_library:
        remove.update(_LIBRARY_TOOLS)
    existing = {tool.name for tool in mcp._tool_manager.list_tools()}
    if enabled_tools:
        requested = set(enabled_tools)
        if "core" in requested:
            requested = (requested - {"core"}) | set(_CORE_TOOLS)
            if has_library:
                requested.update(_LIBRARY_TOOLS)
            # The SDK exposes instructions read-only; clients read them on connect.
            mcp._lowlevel_server.instructions = _INSTRUCTIONS + _CORE_NOTE
        unknown = requested - existing
        if unknown:
            print(
                f"WARNING: unknown --tools value(s): {', '.join(sorted(unknown))}",
                file=sys.stderr,
            )
        remove.update(existing - requested)
        # A drawing tool asked for by name is served although its group is off.
        remove.difference_update(requested.intersection(_TOOL_GROUPS["drawing"]))
    for name in remove:
        try:
            mcp.remove_tool(name)
        except Exception:  # noqa: BLE001 - tolerate an already-absent tool
            pass


@mcp.tool(annotations=_READ_ONLY)
def analyze_printability(
    object_name: str = "",
    support_angle: float = 45.0,
    nozzle: float = 0.4,
    min_perimeters: int = 2,
    build_volume: str = "",
    bed_tol: float = 0.001,
    min_feature: float = 0.5,
) -> str:
    """Analyse a build123d shape for FDM printability using augura (BREP-exact analysis).

    Checks: overhangs, manifold/watertight, tip-over risk, brim/raft need,
    minimum vertical feature (→ max layer height), and thin walls. Optionally
    checks bed-fit against a declared build volume.

    Returns a plain-text summary followed by a JSON report with per-finding
    detail (kind, severity, message, area/location where applicable).

    object_name: named object from show() (default: current shape).
    support_angle: faces shallower than this many degrees from horizontal need
        support (default 45).
    nozzle: nozzle diameter in mm for wall-thickness check (default 0.4).
    min_perimeters: walls thinner than min_perimeters × nozzle are flagged
        (default 2).
    build_volume: optional build envelope as 'X Y Z' in mm, e.g. '256 256 256';
        omit to skip the bed-fit check.
    bed_tol: Z tolerance in mm for identifying bed-contact faces (default 0.001);
        raise it for parts whose bottom faces sit slightly off Z=0.
    min_feature: minimum vertical feature size in mm to flag (default 0.5).
    """
    return _resolve_session().analyze_printability(
        object_name,
        support_angle,
        nozzle,
        min_perimeters,
        build_volume,
        bed_tol,
        min_feature,
    )


@mcp.tool(annotations=_READ_ONLY)
def cross_sections(object_name: str = "", axis: str = "Z", num_slices: int = 10) -> str:
    """Compute cross-sectional areas at evenly spaced planes along an axis. Returns a list of {position, area} pairs. axis: X, Y, or Z (default Z). num_slices: number of planes (default 10, minimum 2). Useful for detecting internal voids, wall-thickness variation, or verifying that a shape's cross-section profile matches a reference. object_name: named object from show() (default: current shape)."""
    return _resolve_session().cross_sections(object_name, axis, num_slices)


@mcp.tool(annotations=_READ_ONLY)
def mesh_section(
    object_name: str = "",
    axis: str = "Z",
    position: float = 0.0,
    tolerance: float = 0.1,
    weld: float = 0.001,
) -> str:
    """Loops on one cross-section plane of a mesh, largest first. Returns JSON {axis, position, loop_count, enclosed_passages, loops:[{points, center, size, min, max, enclosed}]}, all in the two axes that are not `axis`. enclosed_passages counts loops at odd nesting depth, representing passages through material at this height. An open groove reads 0. Works on imported STL shells and solids. axis: X, Y or Z (the plane normal). position: absolute world coordinate. tolerance: tessellation tolerance. weld: point-merge distance when chaining segments. object_name: named object from show()/import_cad_file (default: current shape)."""
    return _resolve_session().mesh_section(object_name, axis, position, tolerance, weld)


@mcp.tool(annotations=_READ_ONLY)
def mesh_holes(
    object_name: str = "",
    min_diameter: float = 2.0,
    max_diameter: float = 12.0,
    slices: int = 48,
    min_depth: float = 1.0,
    tolerance: float = 0.1,
    weld: float = 0.001,
) -> str:
    """Find fastener holes in a MESH by slicing it on all three axes. Returns JSON {count, holes:[{axis, diameter, location, span, depth, through}]} where axis is the drilling direction and location is the hole centre in world coordinates. This is the mesh counterpart to find_holes(), which needs real topology and returns nothing for an imported STL - the usual case when remixing a downloaded model and you need its existing mounting features before designing a part that bolts on. Read `depth` and `through`: a blind pocket a few mm deep is a heat-set insert seat, not a screw hole, and coaxial pockets bored into opposite faces are reported separately rather than merged into one false through hole. min_diameter/max_diameter default to M2-M8 clearance, counterbores and insert pockets. min_depth drops chamfer rings and tessellation slivers. It reports what the cross-sections show and does not classify countersinks or thread forms. object_name: named object from show()/import_cad_file (default: current shape)."""
    return _resolve_session().mesh_holes(
        object_name, min_diameter, max_diameter, slices, min_depth, tolerance, weld
    )


@mcp.tool(annotations=_READ_ONLY)
def inspect_part(
    object_name: str = "",
    section_axis: str = "Z",
    section_slices: int = 7,
    expected: str = "",
) -> str:
    """Return one compact generation-checkpoint inventory: bbox, solid/topology counts, holes grouped by axis/diameter/depth/bottom, bosses grouped by axis/diameter/height, recognised patterns with member counts, and a cross-section area profile. expected is an optional JSON object derived from the drawing/spec; supported keys are bbox [x,y,z], solid_count, holes/bosses/patterns group lists, section_varying, and tolerance. Pattern groups can check type, diameter, pitch, direction, center, member_count, and member_diameter. A supplied feature category is an exact inventory: unexpected or ambiguously matched groups fail. With expectations, returns explicit PASS/FAIL plus mismatches. Without them, returns INVENTORY plus heuristic warnings for shallow partial cuts and nearly constant sections. Unsupported expectation keys are rejected; this tool contains no built-in fixture expectations."""
    return _resolve_session().inspect_part(
        object_name,
        section_axis=section_axis,
        section_slices=section_slices,
        expected=expected,
    )


@mcp.tool(annotations=_IDEMPOTENT)
def export(filename: str, format: str = "step", object_name: str = "") -> str:
    """Export model. format: step, stl, 3mf, dxf, svg, or comma-separated list e.g. 'step,stl' or 'dxf,svg'. 3D shapes (solids) export to step/stl/3mf; 2D shapes (Sketches and dimensioned drawings composed via build123d.drafting) export to dxf/svg. 3mf is a minimal core-spec mesh export (single object, no color/material) intended for slicers (Bambu Studio, PrusaSlicer, Orca) — use step for downstream CAD interop instead. Mixing 2D and 3D formats for the same shape errors with a clear message. object_name: named object from show(), '*' to export all named shapes as a combined assembly (default: current shape). STEP exports carry the session names as labels — single-object exports use the object_name, '*' exports produce a Compound labelled 'assembly' with each child labelled by its show() name. Downstream CAD tools (FreeCAD, Fusion) will see the structured assembly with named bodies. Use dxf for engineering-drawing handoff to other CAD tools; svg for embedding in docs/wikis. The result echoes the exported shape's volume/bbox/face count (or bbox/edge count for 2D) as a final sanity check that the right, non-degenerate object was written."""
    return _resolve_session().export_file(filename, format, object_name)


@mcp.tool(annotations=_IDEMPOTENT)
def bank_candidate(filename: str, object_name: str = "", snapshot_name: str = "") -> str:
    """Atomically promote a gate-clean STEP as the safe output/checkpoint. Writes the candidate to a private sibling file, runs the authoritative written-and-reimported STEP gate, and replaces filename only on a fully verified PASS; on FAIL or an unchecked mesh gate, the candidate is deleted and any existing output is preserved. If snapshot_name is supplied, the geometry snapshot is saved only after promotion. Returns JSON including banked, preservation/snapshot status, the export report, and the next recommended recognition or repair call. Use this instead of batching export() and save_snapshot() for scored floors and final candidates."""
    return _resolve_session().bank_candidate(filename, object_name, snapshot_name)


@mcp.tool(annotations=_READ_ONLY)
@_drawing_deprecation
def inspect_drawing(objects: str = "", svg_path: str = "") -> str:
    """DEPRECATED (#465) — moved to draftwright; off by default in 0.4.0, removed in 0.5.0. Calling it explains the replacement. Structured bbox and annotation report for a 2D drawing.

    Two modes:

    1. Session mode (default): inspects objects registered via annotate()/show().
       Returns per-object bounding boxes, face/edge counts, annotation metadata
       (label string, measured length, Leader tip/elbow), and structural lint.

    2. SVG mode (svg_path set): parses an SVG file from disk and reports page
       size, layer ids, text content + positions, and element counts. Decouples
       inspection from the build-and-register ceremony — works on SVGs from any
       source (CI artifacts, third-party exports, prior runs).

    Use annotate(result, name) instead of show(result.shape, name) when building
    with build123d_drafting so metadata is captured:

        from build123d_drafting import Dimension, Draft
        draft = Draft(font_size=2.5, decimal_precision=1)
        w = Dimension((-20, -10, 0), (20, -10, 0), "below", 8, draft, label="40")
        annotate(w, "width_dim")

    For vanilla build123d.ExtensionLine/DimensionLine, pass the label explicitly:

        w = ExtensionLine(border=[...], offset=6, draft=draft, label="40")
        annotate(w, "width_dim", label="40")

    Args:
        objects: comma-separated object names (default: all). Session mode only.
        svg_path: path to an SVG file on disk. Switches to SVG mode.
    """
    return _resolve_session().inspect_drawing(objects, svg_path)


@mcp.tool(annotations=_READ_ONLY)
def prepare_drawing(
    image_path: str,
    output_dir: str = "drawing_regions",
    max_regions: int = 12,
    padding: int = 24,
) -> str:
    """Prepare a raster engineering drawing for efficient inspection. Detects substantial spatial regions, saves one labelled overview plus readable PNG crops, and returns their pixel bounding boxes and paths. Region ids are layout evidence only: this tool does NOT label views, recognise CAD features, interpret lines, infer dimensions, or trace geometry. Use it once near the start instead of repeatedly writing shell/PIL crop scripts; inspect the returned overview and only the relevant crops. Printed dimensions remain authoritative. image_path: PNG/JPEG/TIFF drawing under an allowed read root. output_dir: crop directory under an allowed write root. max_regions: 1..30. padding: crop padding in pixels, 0..500."""
    from build123d_mcp.tools.prepare_drawing import prepare_drawing as _prepare

    return _prepare(image_path, output_dir, max_regions, padding)


@mcp.tool(annotations=_READ_ONLY)
def crop_drawing(
    image_path: str,
    bbox_px: list[int],
    output_path: str = "drawing_crop.png",
    scale: float = 2.0,
    autocontrast: bool = True,
) -> str:
    """Save one model-selected raster drawing region at readable scale. bbox_px is exact source-image [x0,y0,x1,y1]; scale is 0.25..12. Returns the saved PNG path and an exact crop-pixel→source-pixel transform, so coordinates read from the enlargement remain usable. This is a mechanical crop only: it performs no OCR, feature recognition, or geometry inference."""
    from build123d_mcp.tools.drawing_evidence import crop_drawing as _crop

    return _crop(image_path, bbox_px, output_path, scale, autocontrast)


@mcp.tool(annotations=_READ_ONLY)
@_drawing_deprecation
def view_axes(
    viewport_origin: list[float],
    viewport_up: list[float] | None = None,
    look_at: list[float] | None = None,
) -> str:
    """DEPRECATED (#465) — moved to draftwright; off by default in 0.4.0, removed in 0.5.0. Calling it explains the replacement. Return the world→page axis mapping for a project_to_viewport call,
    computed analytically (no projection performed). Use this BEFORE rendering
    a projected view to confirm which world axis ends up on which page axis
    and with what sign — catches bottom-view/side-view axis swaps before they
    show up in the render.

    Returns JSON like {"world_X": ["page_X", -1.0], "world_Y": ["page_Y", 1.0],
    "world_Z": ["depth", 0.0]} — for a bottom-view origin (0,0,-100), world-X
    flips to negative page-X.

    Args:
        viewport_origin: camera position, same arg as project_to_viewport.
        viewport_up: up vector. Defaults to (0,1,0).
        look_at: target point. Defaults to origin.
    """
    return _resolve_session().view_axes(
        tuple(viewport_origin),
        tuple(viewport_up) if viewport_up is not None else (0.0, 1.0, 0.0),
        tuple(look_at) if look_at is not None else (0.0, 0.0, 0.0),
    )


@mcp.tool(annotations=_READ_ONLY)
@_drawing_deprecation
def lint_drawing(
    svg_path: str = "",
    drawing_scale: float = 1.0,
    view_shape_names: list[str] | None = None,
) -> str:
    """DEPRECATED (#465) — moved to draftwright; off by default in 0.4.0, removed in 0.5.0. Calling it explains the replacement. Run structural drawing-quality checks and return JSON {violations: [...]}.

    Session mode (default): reconstructs the session's annotations and delegates
    to build123d-drafting-helpers (lint_drawing + find_interferences) — single
    source of truth. Surfaces label-vs-measured divergence (axis swap), Leader
    line through its own label, annotation/label overlap, a witness/extension
    line piercing a neighbour's label, redundant collinear lines, and page-bounds
    overshoot.

    SVG mode (svg_path set): scans an SVG file for export-only pathologies — most
    importantly native <text> elements (build123d renders glyph paths, so any
    <text> won't DXF-export and won't scale with the model).

    drawing_scale: when the geometry was scaled up before projecting — e.g. a
    7.5 mm feature drawn at 5:1 via part.scale(5) — pass the same factor (5.0)
    so the label-vs-measured check divides each measured path length by it
    before comparing to the label. This lets labels carry the *real* dimension
    while the geometry is drawn enlarged, instead of every dim tripping a false
    axis-swap warning. Session mode only; defaults to 1.0 (no scaling).

    view_shape_names: list of shape names (from show()) representing the placed
    view outlines. Used to detect view_annotation_overlap (annotation bbox
    overlaps a view outline) and view_overlap (two view outlines overlap).
    Pass the visible-side placed compounds from each projection, e.g.
    ["front_placed", "side_placed", "plan_placed", "iso"]. Session mode only.

    Each violation is {severity, check, object, message}. Run this after major
    drawing additions; running it BEFORE rendering catches the bug at the source.
    """
    return _resolve_session().lint_drawing(svg_path, drawing_scale, view_shape_names)


@mcp.tool(annotations=_READ_ONLY)
@_drawing_deprecation
def render_drawing(svg_path: str, width: int = 1200, save_to: str = "") -> list:
    """DEPRECATED (#465) — moved to draftwright; off by default in 0.4.0, removed in 0.5.0. Calling it explains the replacement. Rasterise an existing SVG file to PNG via resvg-py.

    Complements render_view (which takes build123d shapes from the live
    session) by accepting an SVG written outside the sandbox — typically by
    a short Python script that does the ExportSVG call directly. The PNG is
    returned inline so the LLM can see the drawing without you having to
    open the file in another tool.

    Args:
        svg_path: path to an SVG file on disk.
        width: output pixel width (default 1200); height set by SVG aspect ratio.
        save_to: optional path to write the PNG. If empty, PNG bytes are
            delivered inline only.
    """
    result = _resolve_session().render_drawing(svg_path, width, save_to)
    return marshal_render_drawing(result, svg_path, save_to)


@mcp.tool(annotations=_MUTATING)
@_drawing_deprecation
def save_drawing_annotations(svg_path: str) -> str:
    """DEPRECATED (#465) — moved to draftwright; off by default in 0.4.0, removed in 0.5.0. Calling it explains the replacement. Write a .dims.json sidecar file alongside an SVG with label metadata.

    build123d renders Text as filled glyph paths, not <text> SVG elements, so
    label strings are irrecoverable from a finished SVG. Call this tool after
    completing a drawing (annotate all dims/leaders with annotate()) and before
    or after exporting the SVG. The sidecar is read automatically by
    inspect_drawing(svg_path=...) to restore annotation content.

    Workflow:
        1. Build your drawing with Dimension / Leader / annotate()
        2. Export SVG:  execute("exporter.write('drawing.svg')")
        3. Save metadata: save_drawing_annotations("drawing.svg")
        4. Inspect later: inspect_drawing(svg_path="drawing.svg")
           → includes full annotations dict from the sidecar

    Args:
        svg_path: path to the SVG file (sidecar written as <svg_path>.dims.json).
    """
    return _resolve_session().save_drawing_annotations(svg_path)


@mcp.tool(annotations=_READ_ONLY)
def search_library(query: str = "") -> str:
    """Search the part library. query: keywords matched against name, description, tags, category (empty returns all). Returns name, category, description, tags, and full parameter specs including types, defaults, and descriptions."""
    if not _resolve_session().has_library:
        return "No part library configured. Start the server with --library PATH or set BUILD123D_PART_LIBRARY."
    return _resolve_session().search_library(query)


@mcp.tool(annotations=_MUTATING)
def load_part(name: str, params: str = "") -> str:
    """Load a named part from the library into the session. name: part name from search_library. params: optional JSON object of parameter overrides e.g. '{\"od\": 8.0, \"length\": 20.0}' — unspecified params use their defaults. The part is registered as a named object and becomes current_shape."""
    if not _resolve_session().has_library:
        return "No part library configured. Start the server with --library PATH or set BUILD123D_PART_LIBRARY."
    result = _resolve_session().load_part(name, params)
    _publish_deltas()
    return result


@mcp.tool(annotations=_IDEMPOTENT)
def save_snapshot(name: str) -> str:
    """Save a named checkpoint of the current geometric state (current_shape and the show() object registry).
    The Python variable namespace is NOT saved — only geometry. Call this before risky experiments so you can
    restore known-good geometry without re-running all prior execute() calls."""
    return _resolve_session().save_snapshot(name)


@mcp.tool(annotations=_IDEMPOTENT)
def restore_snapshot(name: str) -> str:
    """Restore geometric state from a previously saved snapshot (current_shape and the show() registry).
    Registered object variables are rebound to the restored objects, and departed object bindings are removed.
    Other Python variables/imports remain in scope; aliases to old shapes are not rewritten.
    Raises an error if the snapshot name does not exist."""
    result = _resolve_session().restore_snapshot(name)
    _publish_deltas()
    return result


@mcp.tool(annotations=_READ_ONLY)
def session_state() -> str:
    """Return a structured JSON snapshot of the current session: current_shape metrics, all named objects (replaces list_objects) with geometry stats, snapshot names, and a variables summary of the Python namespace (type + volume for shapes, type + length for collections, type + value for scalars). Use this to orient after a reset, restore, or multi-step build to confirm what geometry and variables are active."""
    return _resolve_session().session_state()


@mcp.tool(annotations=_READ_ONLY)
def health_check() -> str:
    """Verify that render and export dependencies are working. Tests PNG render (VTK), SVG render (build123d HLR), STEP export, and STL export with a trivial shape. Returns JSON with ok/error per capability. Run at session start if you suspect a missing dependency."""
    return _resolve_session().health_check()


@mcp.tool(annotations=_DESTRUCTIVE)
def reset() -> str:
    """Clear the current session back to empty state, including all snapshots."""
    result = _resolve_session().reset()
    _publish_reset()
    return result


# --- HTTP session-handle tools (#428) ---------------------------------------- #
# These act on the registry, not on a WorkerSession, so they have no worker op and
# no stub in worker.py — they never cross the process boundary. Both are no-ops
# over stdio, where there is exactly one session and nothing to manage.


@mcp.tool(annotations=_DESTRUCTIVE)
def destroy_session() -> str:
    """Close THIS client's CAD session, discarding its namespace, objects and snapshots, and release its worker subprocess. The next tool call transparently starts a fresh session under the same handle. Use when abandoning a model entirely; prefer reset() to clear geometry while keeping the session. Only meaningful over HTTP with a session handle configured."""
    if _registry is None:
        return "Per-handle sessions are not enabled; this server has a single CAD session. Use reset() instead."
    handle = _handle_var.get()
    if handle is None:
        return "This request carries no session handle, so it is using the shared session. Use reset() instead."
    existed = _registry.destroy(handle)
    return (
        "Session destroyed; the next call will start a fresh one."
        if existed
        else "No session to destroy; the next call will start a fresh one."
    )


@mcp.tool(annotations=_READ_ONLY)
def list_sessions() -> str:
    """Report how many CAD sessions this server process is holding, its configured limit, and how long each has been idle. Handles are secrets and are never returned. Operator/diagnostic tool for HTTP deployments — over stdio there is always exactly one session."""
    if _registry is None:
        return json.dumps({"sessions": 1, "mode": "single-session"}, indent=2)
    return json.dumps(_registry.stats(), indent=2)


@mcp.tool(annotations=_READ_ONLY)
def compare(
    a: str,
    b: str = "",
    kind: str = "shape",
    axis: str = "Z",
    mode: str = "flush",
    format: str = "text",
) -> str:
    """Unified comparison tool.

    For STEP revision comparisons use diff_step(old, new).

    kind='fit' reports the spatial relationship between two named shapes, a and b:
    clearance, apart/touching/containing/interpenetrating status, containment,
    and overlap volumes; b is required.

    kind='align' checks two named shapes, a and b, along one axis. axis: X, Y, or Z.
    mode: flush (bbox extreme offset), center (centroid offset), or clearance
    (nearest-face gap); b is required.

    kind='snapshot' compares snapshot a against the current session state
    or b as a second snapshot. format: 'text' or 'json'.
    """
    session = _resolve_session()
    compare_fn = getattr(session, "compare", None)
    if compare_fn is None:
        return json.dumps({"error": "Active session does not support compare()."}, indent=2)
    return compare_fn(
        a,
        b,
        kind=kind,
        axis=axis,
        mode=mode,
        format=format,
    )


@mcp.tool(annotations=_READ_ONLY)
def find_holes(object_name: str = "") -> str:
    """Recognise drilled holes on a session object (defaults to current shape). Coaxial internal cylinders are grouped into one record per hole: drill + counterbore + spotface stacks, keyway-split bores, and bores interrupted by crossing holes all count once. Returns JSON: {count, holes: [{axis (drilling direction, unit vector), location (opening point), diameter, depth (bore top to deep end; drill-point cone excluded), bottom: through|flat|drill_point|unknown, cbore: {diameter, depth}|null, spotface: {diameter, depth}|null}]}. Countersinks read as openings (not steps); threads and non-cylindrical features are not recognised."""
    return _resolve_session().find_holes(object_name)


@mcp.tool(annotations=_READ_ONLY)
def find_hole_patterns(object_name: str = "") -> str:
    """Recognise hole patterns on a session object (defaults to current shape): ≥3 identical-spec holes equally spaced on a circle → bolt_circle (center, diameter/BCD), collinear at constant pitch → linear_array (pitch, direction). Returns JSON: {count, patterns: [{type, holes: [HoleFeature records], center/diameter | pitch/direction}]}. Each hole belongs to at most one pattern; make_drawing already annotates these automatically."""
    return _resolve_session().find_hole_patterns(object_name)


@mcp.tool(annotations=_READ_ONLY)
def find_bosses(object_name: str = "") -> str:
    """Recognise external cylindrical bosses on a session object (defaults to current shape), including a turned part's OD — filter on diameter against the part envelope for local bosses only. Returns JSON: {count, bosses: [{axis (base toward free end), location (free-end point), diameter, height}]}."""
    return _resolve_session().find_bosses(object_name)


@mcp.tool(annotations=_READ_ONLY)
def find_bored_bosses(object_name: str = "") -> str:
    """Find candidate bored bosses and report target-selection/edit evidence: bore opening location, axis into the part, outward axis, bore diameter/depth, planar cap faces at the opening, whether the cap is split across multiple faces, and construction advice. Use this before lengthening any boss that carries a bore, whatever its outer profile; it is read-only and diagnostic, not proof of the requested target."""
    return _resolve_session().find_bored_bosses(object_name)


@mcp.tool(annotations=_READ_ONLY)
def find_countersinks(object_name: str = "") -> str:
    """Recognise countersinks (conical screw-head recesses) on a session object (defaults to current shape) — the feature find_holes reports only as a plain opening. A countersink is an internal cone flaring from a drilled bore out to a larger opening, coaxial with the drill; drill-point cones and external edge chamfers are excluded. Returns JSON: {count, countersinks: [{location (opening centre), axis (into the part), major_diameter (countersink Ø at the surface), drill_diameter, included_angle (deg, e.g. 82/90/100/120), depth}]}. object_name: named object from show() (default: current shape)."""
    return _resolve_session().find_countersinks(object_name)


@mcp.tool(annotations=_READ_ONLY)
def inspect_features(
    target: str = "",
    families: str = "",
    feature_ids: str = "",
    max_features: int = 50,
    offset: int = 0,
) -> str:
    """Inspect a STEP path or registered session object (default: current shape). No filters returns compact measures and family counts/dimension ranges. families is comma-separated (e.g. 'holes,bosses,fillets') and returns caller-frame feature records with ids, location, axis and dimensions, without raw face arrays. feature_ids selects caller-frame analytic face descriptors and an executable select_faces(shape, faces=...) example; the helper is injected inside execute() and requires a unique match per descriptor. max_features bounds expansion to 1..100 records; matched counts remain exact, and a truncated result (output is also capped at about 32 KB) gives next_offset to pass as offset for the next page of families or feature_ids. IDs include a content digest; stale or unbound ids are refused. A registered object name takes precedence over an identical path string."""
    return _resolve_session().inspect_features(target, families, feature_ids, max_features, offset)


@mcp.tool(annotations=_READ_ONLY)
def inspect_surfaces(
    target: str = "",
    kinds: str = "cylinder,cone,torus,plane",
    min_radius: float = 0.0,
    min_area: float = 0.0,
    sense: str = "",
    near: str = "",
    near_radius: float = 0.0,
    stacks: bool = False,
    limit: int = 50,
    offset: int = 0,
) -> str:
    """Inspect analytic/freeform faces of a STEP path or registered object (default: current shape), sorted largest primary radius first then largest area first. Complements inspect_features for partial-arc pocket walls, large stepped bores/counterbores, fillets, and non-standard features. kinds: comma-separated subset of cylinder,cone,torus,sphere,plane,bspline (or 'curved' / 'all'). min_radius / min_area filter out small fastener holes and sliver blends. sense filters 'concave' (internal bores/pockets/fillets), 'convex' (external bosses/shafts/rounds), or 'planar'. near ('x,y,z') + near_radius (mm) spatially isolates faces within near_radius of a 3D point. stacks=True groups coaxial cylinders and cones into ordered axial stacks (stepped bores / stepped shafts) with per-step diameters and axial_span. Replies stay near 32 KB: a truncated list gives next_offset for offset. Each returned surface includes a descriptor directly usable in select_faces(part, faces=row['descriptor']). Also callable inside execute() as inspect_surfaces(shape, ...)."""
    return _resolve_session().inspect_surfaces(
        target,
        kinds,
        min_radius,
        min_area,
        sense,
        near,
        near_radius,
        stacks,
        limit,
        offset,
    )


@mcp.tool(annotations=_READ_ONLY)
def diff_step(old: str, new: str, render: bool = False) -> str | list:
    """Compare STEP paths or registered objects using specify-pmi: adapted/orphaned/new features, measures, unchanged analytic faces and unclaimed planar offsets/tangential moves. Lists are bounded with exact counts. matching_tie warns that a symmetric part fits more than one way, so old/new pairs are a choice. Analytic descriptors do not compare trim contours. render=True also returns specify-pmi's before/after picture from the same comparison (before: red = changed, moved or gone; after: orange modified, green added, red removed, purple indistinguishable). Cached loaded parts reuse recognition after inspection. Recognition and the picture have no deadline of their own: a part whose recognition is very slow can exhaust the worker budget and lose the session. A registered object name takes precedence over an identical path string. Use this to verify revisions; PMI migration is not task acceptance."""
    result = _resolve_session().diff_step(old, new, render)
    if isinstance(result, dict):
        return [TextContent(type="text", text=result["report"]), *marshal_render_view(result)]
    return result


@mcp.tool(annotations=_MUTATING)
def edit_feature(
    feature_id: str,
    diameter: float,
    object_name: str = "",
    result_name: str = "",
    protected_refs: str = "[]",
) -> str:
    """Transactionally resize one plain cylindrical through hole identified by inspect_features, e.g. holes:12@<digest>, on object_name (default current shape). Re-analyse current STEP bytes; refuse unresolved ids or live-face descriptor mismatches. Reject dependent hole geometry. Verify predicted annular volume, all other holes and envelope before registering the result. protected_refs is a JSON list of feature ids on the current shape. Defaults to replacing the source; result_name can preserve it under a new name."""
    return _resolve_session().edit_feature(
        feature_id, diameter, object_name, result_name, protected_refs
    )


# not read-only: with the optional label= arg it stores the descriptor in
# session.geometry_refs (persistent, cleared by reset(), shown in session_state()).
# Idempotent — the same label overwrites.
@mcp.tool(annotations=_IDEMPOTENT)
def resolve(object_name: str, selector: str, label: str = "") -> str:
    """Evaluate a selector expression against a named object and return a geometry descriptor. selector is a Python expression suffix applied to the object, e.g. '.faces().filter_by(Axis.Z).last()'. If label is given, the descriptor is stored in session.geometry_refs[label] and appears in session_state(). Returns JSON: {label, ref, object, selector, type, geom_type, area/length, center}. center is the entity's true centre — the arc centre for a circular/elliptical edge, the area centroid otherwise — not the parametric midpoint, which for a circle or cylinder lies ON the entity a radius from its axis. A planar face also carries normal; a curved face carries axis {origin, direction} and radius instead, because a curved face has no single normal (a sphere carries neither — its centre and radius say everything). A list-valued selector carries count, an aggregate center averaged over every match, and per-entity descriptors in entities (first 50, with entities_truncated when there are more). The ref field uses @cad[object#label] format."""
    return _resolve_session().resolve(object_name, selector, label=label)


@mcp.tool(annotations=_READ_ONLY)
def script(save_to: str = "") -> str:
    """Return a single Python script assembled from all successfully executed code blocks in this session. Prepends 'from build123d import *' if not already present. If save_to is given, writes the script to that path and returns {script_path, blocks}; otherwise returns {script, blocks}. Useful for exporting a reproducible script after an interactive session."""
    return _resolve_session().script(save_to=save_to)


@mcp.tool(annotations=_MUTATING)
def import_cad_file(path: str, name: str = "") -> str:
    """Import a STEP (.step/.stp), STL (.stl), or 3MF (.3mf) file as a named object in the session. path: absolute or relative path to the file. name: name to register the shape under (defaults to the filename stem). The shape becomes both the named object and the current_shape. A multi-object 3MF registers an aggregate under name plus each member as name_1, name_2, etc.; the result includes per-member topology summaries. After importing, use render_view() to visualise the shape, measure() for geometry queries, or diff_step(old='imported', new='model') to diff against a show() object. Note: STL imports produce a shell (volume=0) rather than a solid. 3MF commonly yields editable solids when its meshes are closed, but callers must check the returned solids and volume fields rather than assuming every mesh is valid. Safe names are bound directly inside execute() (e.g. part after importing as name="part"); the response gives execute_name/execute_example. Keywords, builtins, helpers and user import names are not overwritten: use the injected get_object(name) to fetch any registered name. Replacements and snapshot restore rebind named objects. Render a specific registered name (objects="mypart") to avoid co-located geometry artifacts."""
    result = _resolve_session().import_cad_file(path, name)
    _publish_deltas()
    return result


@mcp.tool(annotations=_READ_ONLY)
def repair_hints(error_text: str) -> str:
    """Given an error message or validity-gate reason, return targeted fix suggestions for common build123d mistakes and gate failures: wrong Location syntax, missing .part, CadQuery idioms, blocked imports, degenerate boolean results, fillet edge selection, B-rep defects, mesh non-manifold/open-edge failures, and more. Pass the full error string from execute(), last_error(), validate(), or export()."""
    from build123d_mcp.tools.repair_hints import repair_hints as _repair_hints

    return _repair_hints(error_text)


@mcp.tool(annotations=_READ_ONLY)
def repair_advice(error_text: str = "", goal: str = "", context: str = "") -> str:
    """Return structured, field-proven repair/edit recipes for an agent to implement explicitly in execute(). Unlike repair_hints(), which gives short error-specific tips, this emits a sequenced plan with code-pattern names, acceptance checks, and stop conditions. Provide the full validate()/export()/last_error() text as error_text, the intended edit as goal, and any extra notes from locate_gate_defects()/diff_step(old='before', new='after') as context. The tool is read-only and does not mutate geometry."""
    from build123d_mcp.tools.repair_advice import repair_advice as _repair_advice

    return _repair_advice(error_text=error_text, goal=goal, context=context)


@mcp.tool(annotations=_READ_ONLY)
def last_error() -> str:
    """Return details of the last failed execute() call: exception type, message, and (for runtime and syntax errors) line number and a 5-line excerpt around the failing line. Security errors include a message but no line/excerpt. Returns {\"error\": null} if the last execute() succeeded or no execute() has failed yet. Call this immediately after an execute() error to get the exact failing line — much faster than re-reading the submitted code."""
    return _resolve_session().last_error()


@mcp.tool(annotations=_READ_ONLY)
def version() -> str:
    """Return the installed versions of the build123d-mcp server, its key dependencies (build123d, build123d-drafting-helpers), the companion packages importable inside execute() (bd_warehouse for threads/fasteners/gears/bearings, augura for printability analysis), whether the optional draftwright package is installed (not whether it imports), and the Python interpreter execute() runs on. Use this to confirm which server build is running — e.g. to check whether a feature or fix is present, or whether the client is talking to a stale install."""
    # Computed in-process (pure importlib.metadata, same venv as the worker), so
    # it still answers when the worker subprocess is down — exactly the stale /
    # broken-install case this tool exists to diagnose.
    from build123d_mcp.tools.version import version_info

    return "\n".join(f"{name}: {ver}" for name, ver in version_info().items())


@mcp.tool(annotations=_READ_ONLY)
def workflow_hints() -> str:
    """Return guidance on how to use these tools effectively. Call this at the start of a session or whenever unsure which tool to reach for."""
    return """\
BUILD123D-MCP WORKFLOW GUIDE

1. ORIENT FIRST
   At the start of a session, call session_state() to see what geometry, objects, and
   snapshots are already active. Call health_check() if you suspect a missing dependency
   (VTK, display, STEP export). Call version() to confirm the server version.

2. MEASURE BEFORE YOU LOOK
   After building or modifying geometry, verify with measure() before calling render_view.
   Numbers are unambiguous; renders can look correct even when the geometry is wrong.
   Recommended order: execute → measure → render_view (if you need to see it).
   Compose in code: measure/clearance/cross_sections/find_holes/find_bosses/
   find_bored_bosses/find_countersinks/find_hole_patterns/align_check are Python helpers callable INSIDE execute() and
   return real objects — measure(part)["volume"], [h for h in find_holes(part) if
   h.location[0] < 5] — so filter/compute in code instead of copying numbers out of a
   JSON tool result. For standalone MCP fit/alignment/shape/snapshot comparisons,
   use compare(a="part", b="mate", kind="fit"),
   compare(a="a", b="b", kind="align"), diff_step(old="before", new="after"),
   or compare(a="before", kind="snapshot").

3. VERIFY BOOLEAN OPERATIONS WITH TOPOLOGY
   After any cut, union, or intersection, call measure() and check topology.faces.
   A successful boolean changes face/edge/vertex counts; a failed one leaves them unchanged.
   measure().volume confirms the magnitude of the change.

4. MEASURE THE OBJECT IN QUESTION — NOT A PROXY
   When debugging, call measure() on the actual disputed object.
   Testing an isolated reconstruction and using that as proof of the full assembly is a
   common mistake — the two may differ in ways that matter.

5. NAME AND AUDIT YOUR SHAPES
   Use show(shape, "name") after creating important geometry — it also sets current_shape.
   The execute() output immediately confirms name, volume, and face count.
   Call session_state() for a full JSON view of all active shapes, objects, and snapshots.
   session_state() includes the named-object list — no separate list_objects() call needed.

6. CHECKPOINT BEFORE EXPERIMENTS — AND PROPOSALS
   Call save_snapshot("name") before any operation you might want to undo.
   Snapshots are instant. restore_snapshot("name") reverts geometry without re-running code.
   Use compare(a="name", kind="snapshot") to see what changed; pass format="json" for structured output.

   "What if?" proposals: when asked to evaluate a possible modification (add a hole here,
   widen this slot, swap this part), the right pattern is:
       save_snapshot("before")   # cheap; geometry-only
       <apply the proposed change via execute()>
       <run analyses: measure(), compare(a="part", b="mate", kind="fit"), cross_sections(), render_view()>
       restore_snapshot("before")  # canonical model untouched
   Use this instead of redrawing the geometry in matplotlib or editing the source file.
   The 3D mutation + 3D analysis loop is cheaper than re-deriving geometry by hand,
   and the restore guarantees the canonical model isn't accidentally touched.

7. CROSS-SECTIONS FOR INTERNAL GEOMETRY
   render_view with clip_plane + clip_at reveals interior features.
   Use clip_at to position the cut at a specific world coordinate, not just the midpoint.
   Combine with measure(topology) on the unclipped shape to confirm what you see.

8. PART LIBRARY
   search_library("keyword") returns full parameter specs.
   Call load_part("name", '{"param": value}') immediately — no second lookup needed.
   Unspecified parameters use the defaults shown in search results.

9. BD_WAREHOUSE FASTENERS, THREADS, GEARS, BEARINGS
   bd_warehouse ships with this server — import it directly in execute() instead of
   hand-rolling threads, fasteners, gears, or bearings (a 5-line Thread beats a fiddly
   helical sweep). version() lists installed companion packages.
   Read the build123d://bd_warehouse resource before scripting any fastener geometry.
   Always probe sizes before writing the script to get the correct string format:
     execute('from bd_warehouse.fastener import CounterSunkScrew; print(CounterSunkScrew.sizes("iso10642"))')
   Use CounterSinkHole/TapHole/ClearanceHole/CounterBoreHole with the fastener object —
   never compute head geometry or tap-drill diameters manually.

10. COMPLEX / HEAVY BUILDS
   The execute() timeout (default 120s) hard-limits a SINGLE call, not the session: if a
   call times out only that step is dropped and the session is rebuilt from your prior
   execute() history (variables, shapes, named objects come back). So the first move is to
   stay in-session and go smaller/longer, NOT to leave for Bash:
     a) Build incrementally in several smaller execute() calls (a timed-out step is dropped,
        the rest of the session survives), and/or
     b) Raise the ceiling: --exec-timeout N or BUILD123D_EXEC_TIMEOUT=N (also extends the
        import budget for heavy STEP files).
   Only if a single unavoidable op (IsoThread, a multi-body fillet, a very high-face-count
   boolean) still won't fit, drop out for that one op: write it as a Python script, run it
   with Bash, then import_cad_file("part.step", "part") and verify with measure()/render_view().

11.5. 2D DRAWINGS — TWO FLAVOURS
   For dimensioned 2D drawings, use build123d.drafting (Draft / ExtensionLine /
   DimensionLine / TechnicalDrawing) inside execute() to compose the drawing.
   The result is a Sketch or Compound — review it with render_view(objects="...")
   exactly like a 3D part (the server auto-detects 2D and pipes through the
   ezdxf+matplotlib path), and ship it with export(name, "dxf").

   Two cookbooks for two audiences:
   - build123d://drafting — DEPRECATED (#465). Engineering drawings have moved to
     draftwright (https://github.com/pzfreo/draftwright), which owns generation
     and publishes its own skill.
   - build123d://presentation — design-discussion diagrams: per-group colour
     via ExportSVG layers, filled feature highlights, legends, reference
     axes, Draft scaling for small parts. Multi-colour SVG, run from a
     small script outside the MCP sandbox (the sandbox blocks
     ExportSVG.write()). Use this for chat / doc / proposal output.

   The defining recipe in the presentation cookbook is "scale Draft to your
   part size" — Draft defaults are tuned for A4, and on a 25-mm-wide part the
   default line_width=0.5 and arrow_length=3.0 make witness lines render as
   thick filled rectangles. Override every parameter, not just font_size.

   For a multi-view engineering drawing, use draftwright
   (https://github.com/pzfreo/draftwright) — it owns drawing generation and
   publishes its own skill. It is a separate AGPL-3.0 package, not installed by
   default: version() shows whether it is present. To add it, start the server with
   `uv tool run --python 3.12 --with draftwright build123d-mcp@latest`. It then
   works inside execute() on live session geometry:
       execute("from draftwright import make_drawing; d = make_drawing(part)")
   This server's drawing tools are deprecated: off by default, removed in
   0.5.0 (#465). To serve them until then: --disable-tool-groups none.

11. IMPORTING EXTERNAL FILES
   After import_cad_file(), the shape is a named object — use render_view(objects="name")
   to visualise it. If the session also contains the original built shape at the same
   position, always render by name to avoid Z-fighting (striped colour artifacts).
   STL imports produce a shell (volume=0); render_view and measure work, but
   compare(a="stl", b="solid", kind="fit") and boolean operations require a solid.

12. ASSEMBLIES — USE JOINTS, NOT JUST .move()
   For assemblies of two or more parts that have a real mechanical relationship
   (mounted on, hinged to, slides along), reach for build123d Joints rather than
   positioning parts with .move() / Location(). RigidJoint expresses a fixed
   mount; RevoluteJoint a hinge; LinearJoint a slider; CylindricalJoint
   rotate-and-slide; BallJoint a 3-axis pivot.
   The benefit: move the parent later, the child follows. With raw .move() the
   relationship is lost.
   Pattern (rigid mount):
     RigidJoint("mount", to_part=plate, joint_location=Location((0, 0, 2.5)))
     RigidJoint("base",  to_part=pin,   joint_location=Location((0, 0, -5)))
     plate.joints["mount"].connect_to(pin.joints["base"])
   See build123d://quickref for joint type details and movable-joint examples.
"""


@mcp.resource(
    "build123d://quickref",
    mime_type="text/plain",
    description="build123d API quick reference: primitives, booleans, positioning, sketch-to-3D, selectors, fillets.",
)
def build123d_quickref() -> str:
    """build123d API quick reference."""
    from build123d_mcp.quickref import build_quickref_text

    return build_quickref_text()


@mcp.resource(
    "build123d://selectors",
    mime_type="text/plain",
    description="Task-indexed cookbook of selector patterns: get the top face, find circular edges, filter by area/length/radius, Select.LAST in builder context, fillet detection, and the operator shortcuts.",
)
def build123d_selectors_cookbook() -> str:
    """build123d selectors cookbook — task-indexed patterns."""
    from build123d_mcp.selectors_cookbook import build_selectors_cookbook_text

    return build_selectors_cookbook_text()


@mcp.resource(
    "build123d://drafting",
    mime_type="text/plain",
    description="DEPRECATED (#465) — moving to draftwright (https://github.com/pzfreo/draftwright), which owns drawing generation and publishes its own skill; a separate package, not installed by default. Code-first 2D engineering drawings cookbook: project a 3D part to a 2D view, dimension with ExtensionLine/DimensionLine, add tolerances, compose a TechnicalDrawing title block, multi-view sheet layout, hole-table pattern, export to DXF/SVG.",
)
def build123d_drafting_cookbook() -> str:
    """build123d 2D drafting cookbook — code-first engineering drawings."""
    from build123d_mcp.drafting_cookbook import build_drafting_cookbook_text

    return build_drafting_cookbook_text()


@mcp.resource(
    "build123d://drafting-api",
    mime_type="text/plain",
    description="DEPRECATED (#465) — moving to draftwright (https://github.com/pzfreo/draftwright), which owns drawing generation and publishes its own skill; a separate package, not installed by default. Auto-generated API reference for build123d-drafting-helpers: exact signatures and one-line descriptions for every public class (Dimension, Leader, TitleBlock, Drawing, ...) and function, generated from the installed library so it always matches what execute() imports.",
)
def build123d_drafting_api() -> str:
    """build123d-drafting-helpers API reference — generated from the installed library."""
    return _resolve_session().drafting_api()


@mcp.resource(
    "build123d://presentation",
    mime_type="text/plain",
    description="Code-first design-discussion diagrams: per-group colour via ExportSVG layers, filled feature highlights, legends with swatches, reference axes, titles, and Draft scaling for small parts. Presentation diagrams are NOT engineering drawings and are unaffected by the drawing deprecation (#465); this resource stays.",
)
def build123d_presentation_cookbook() -> str:
    """build123d presentation cookbook — discussion diagrams (vs drafting's fab drawings)."""
    from build123d_mcp.presentation_cookbook import build_presentation_cookbook_text

    return build_presentation_cookbook_text()


@mcp.resource(
    "build123d://session",
    mime_type="application/json",
    description="Live session state: current shape diagnostics, named objects, snapshots, and user-defined variables.",
)
def build123d_session_state() -> str:
    """Live session state as JSON."""
    return _resolve_session().session_state()


@mcp.resource(
    "build123d://bd_warehouse",
    mime_type="text/plain",
    description="Catalogue of pre-built parametric parts in bd_warehouse: bearings, fasteners, gears, pipes, threads, and more.",
)
def build123d_bd_warehouse() -> str:
    """bd_warehouse component catalogue."""
    from build123d_mcp.bd_warehouse_resource import build_bd_warehouse_text

    return build_bd_warehouse_text()


@mcp.tool(annotations=_READ_ONLY)
@_drawing_deprecation
def suggest_view_layout(
    object_name: str = "",
    page_w: float = 297.0,
    page_h: float = 210.0,
    scale: float = 1.0,
    views: list[str] | None = None,
    title_block_w: float = 150.0,
    title_block_h: float = 30.0,
    margin: float = 10.0,
    extents: list[float] | None = None,
    centroid: list[float] | None = None,
) -> str:
    """DEPRECATED (#465) — moved to draftwright; off by default in 0.4.0, removed in 0.5.0. Calling it explains the replacement. Auto-calculate safe VIEW_X / VIEW_Y positions for a multi-view engineering drawing.

    Measures the named shape's bounding box and returns per-view page positions
    (VIEW_X, VIEW_Y), look_at values, and camera/up vectors for a standard
    third-angle layout:

        [plan ]  [      ]
        [front]  [ side ] [ iso ]
                          [ title block (bottom-right) ]

    Returns JSON with:
      views: {name: {VIEW_X, VIEW_Y, half_w, half_h, look_at, camera, up}}
      free_space: {name: {above/below: {x, y, h}, left/right: {x, y, w}}} — the
        empty rectangle outside each view edge, bounded by neighbouring views,
        the title block, and the margins; budget dimension tiers (n × tier
        pitch must fit in h/w) before placing annotations
      warnings: list of layout problems (out-of-bounds, title-block overlap)
      suggestion: recommended page_w/page_h/scale if the layout does not fit

    object_name: name from show() — use "" to measure the current shape
    page_w/page_h: sheet size in mm (default A4 landscape 297×210)
    scale: drawing scale factor (default 1.0; use 2.0 for 2:1)
    views: subset of ["front","plan","side","iso"] to place
    title_block_w/h: reserved bottom-right area (default 150×30 mm)
    margin: page margin in mm (default 10)
    extents: [x, y, z] part sizes in mm — lays out from these numbers instead
        of a session object (use when the part isn't loaded, e.g. import failed)
    centroid: [x, y, z] look_at origin when using extents (default [0, 0, 0])

    Accuracy: front/plan/side positions are exact for orthographic projection.
    Iso position is approximate (75% of 3-D diagonal as half-extent) — verify
    with render_view() and adjust manually if the iso overlaps a neighbour.
    """
    return _resolve_session().suggest_view_layout(
        object_name,
        page_w,
        page_h,
        scale,
        views,
        title_block_w,
        title_block_h,
        margin,
        extents,
        centroid,
    )


@mcp.resource(
    "build123d://skill/drawing",
    mime_type="text/plain",
    description="DEPRECATED (#465) — moving to draftwright (https://github.com/pzfreo/draftwright), which owns drawing generation and publishes its own skill; a separate package, not installed by default. The b123d-drawing engineering workflow skill: step-by-step guide for creating multi-view engineering drawings from build123d geometry (views, scale, annotation, lint, SVG/DXF/PDF export).",
)
def build123d_drawing_skill() -> str:
    """b123d-drawing engineering workflow skill."""
    from build123d_mcp.tools.install_skill import _load_raw, _strip_frontmatter

    return _strip_frontmatter(_load_raw("drawing"))


@mcp.resource(
    "build123d://skill/modeling",
    mime_type="text/plain",
    description="The b123d-modeling workflow skill: step-by-step guide for building 3D parts and assemblies with build123d via this server — including extracting a spec from a technical drawing, the incremental build/measure/render loop, dominant-form correction after the first render, snapshots, and export.",
)
def build123d_modeling_skill() -> str:
    """b123d-modeling workflow skill."""
    from build123d_mcp.tools.install_skill import _load_raw, _strip_frontmatter

    return _strip_frontmatter(_load_raw("modeling"))


@mcp.resource(
    "build123d://skill/edit",
    mime_type="text/plain",
    description="The b123d-edit workflow skill: modify existing build123d source code explicitly, then verify geometry deltas, fit, validity, and export-gate results with build123d-mcp.",
)
def build123d_edit_skill() -> str:
    """b123d-edit workflow skill."""
    from build123d_mcp.tools.install_skill import _load_raw, _strip_frontmatter

    return _strip_frontmatter(_load_raw("edit"))


@mcp.resource(
    "build123d://skill/repair",
    mime_type="text/plain",
    description="The b123d-repair workflow skill: diagnose a validity-gate failure with validate()/export()/locate_gate_defects(), then write explicit build123d/OCP repair code in execute() using field-proven patterns, snapshots, and export-gate verification.",
)
def build123d_repair_skill() -> str:
    """b123d-repair workflow skill."""
    from build123d_mcp.tools.install_skill import _load_raw, _strip_frontmatter

    return _strip_frontmatter(_load_raw("repair"))


@mcp.tool(annotations=_MUTATING)
def install_skill(target: str = "claude", force: bool = False, skill: str = "modeling") -> str:
    """Copy a b123d workflow skill into the current project.

    Writes an Agent Skills spec-compliant SKILL.md (with YAML frontmatter)
    so the step-by-step workflow is discoverable in future sessions.

    skill: which workflow to install (default "modeling")
      - drawing   → DEPRECATED; still installs, but drawing generation has moved to
                    draftwright, which publishes its own skill (#465)
      - modeling  → build 3D parts/assemblies (incl. from technical drawings)
      - edit      → modify existing build123d code and verify geometry deltas
      - repair    → repair a solid that fails the validity gate
    target: one of "claude" (default), "dot-agents"
      - claude     → .claude/skills/<skill-dir>/SKILL.md  (Claude Code)
      - dot-agents → .agents/skills/<skill-dir>/SKILL.md
                     (Codex CLI, Antigravity, OpenCode, Cursor, GitHub Copilot, Cline)
    force: overwrite existing installation (default False)
    """
    from build123d_mcp.tools.install_skill import install_skill as _install

    return _install(target=target, force=force, skill=skill)


@mcp.prompt(
    name="start-cad-session",
    description="Prime a new CAD design session with the task description and workflow reminders.",
)
def start_cad_session(description: str) -> list[PromptMessage]:
    """Start a new CAD design session.

    Args:
        description: What you want to build.
    """
    text = f"""\
Design task: {description}

Workflow:
1. Call reset(), then read build123d://skill/modeling for the full workflow.
2. Build incrementally with execute() by default. Use a canonical model.py with
   execute_file() only when matching-view evidence shows that the valid checkpoint
   needs a body-family/global-form rebuild; a failed rebuild atomically preserves it.
3. After every execute(), call measure() to verify geometry (check volume and topology.faces).
4. After every boolean (-, +, &), confirm topology.faces changed — unchanged counts mean the boolean failed.
5. Use show(shape, "name") to register important intermediate shapes; it prints vol + face count immediately.
6. Call render_view() only after measure() confirms the geometry is correct.
   When working from a drawing, compare matching projections; printed dimensions
   remain authoritative, while calibrated silhouettes may resolve undimensioned form.
7. Call save_snapshot("name") before any experiment you might want to undo.
   For "what if?" proposals (add a hole, modify a feature) use the snapshot+restore loop:
   save_snapshot → mutate via execute → run analyses (measure/compare/render_view) → restore_snapshot.
   This is cheaper and more accurate than redrawing geometry in matplotlib to evaluate a change.
8. For assemblies of two or more parts with a mechanical relationship (mounted, hinged, sliding),
   use Joints (RigidJoint/RevoluteJoint/LinearJoint/CylindricalJoint/BallJoint) rather than raw
   .move() — the relationship survives later changes. See build123d://quickref for examples.
9. When complete: export("part", "step,stl").
10. For 2D drawings, two cookbooks for two audiences:
   - build123d://drafting   — DEPRECATED (#465); drawings moved to draftwright.
   - build123d://presentation — design-discussion diagrams (per-group colour,
     filled features, legends, axes, titles). Read this when the audience is
     a human reviewing a design rather than a fabricator.

Read the build123d://quickref resource before writing execute() code — it has accurate API syntax.
Read the build123d://bd_warehouse resource for fastener/bearing/thread catalogue and usage patterns.
Call workflow_hints() if unsure which tool to use next.
"""
    return [PromptMessage(role="user", content=TextContent(type="text", text=text))]
