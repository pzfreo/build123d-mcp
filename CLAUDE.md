# build123d-mcp

## Running tests

Always use `uv run pytest` — it auto-installs all dependencies from `pyproject.toml` before running.

```
uv run pytest tests/
```

The target is 100% passing. There are no accepted pre-existing failures — if tests are failing, fix them.

## Running the server

```
uv tool run --python 3.12 build123d-mcp
```

Communicates over stdio (MCP SDK v2 `MCPServer`). When configuring an MCP client, set `cwd` to the project root.

## Project structure

```
server.py          — MCPServer entry point; registers all MCP tools; holds module-level _session singleton
session.py         — Persistent state: namespace, current_shape, objects dict, snapshots
security.py        — Three-layer defence: AST check → restricted builtins → exec timeout
session_registry.py — Per-handle CAD sessions for HTTP (cap + idle eviction)
tools/execute.py   — Thin wrapper delegating to session.execute()
tools/render.py    — pyvista-based PNG rendering; headless (xvfb) if no DISPLAY
tools/measure.py   — Geometry queries returning JSON (bounding_box, volume, area, wall thickness, clearance)
tools/export.py    — STEP/STL export; path traversal blocked
```

## Adding a new tool

1. Create `tools/<name>.py` with a function `def <name>(session, ...) -> str`.
   Optional parameters must carry their defaults on this function — the worker
   wire omits arguments the caller didn't supply.
2. Add a typed stub method on `WorkerSession` in `worker.py`:
   ```python
   @_op(_tool(f"{_T}.<name>:<name>"), _GEOMETRY_TIMEOUT)
   def <name>(self, arg1: str, arg2: float = 0.0) -> str:
       raise NotImplementedError
   ```
   The `@_op` decorator registers the op in `_OPS` and replaces the body with
   bind-and-send — the signature is the single typed wire interface, so keep
   its defaults equal to the tool function's. Ops that need more than
   `fn(session, **args)` in the worker get a small `_op_<name>` handler
   instead of `_tool(...)`.
3. Register in `server.py`:
   ```python
   @mcp.tool()
   def <name>(...) -> str:
       """Docstring shown to MCP clients."""
       return _session.<name>(...)
   ```
4. Classify the op in `tests/test_worker_boundary_coverage.py` (add it to the
   smoke inventory, `SESSION_STATEFUL_TOOLS`, or the reasoned allowlist) —
   `test_every_dispatch_op_is_classified` fails until you do.

## Open CASCADE bindings

build123d <= 0.14 uses `OCP`; 0.15+ uses `nanocct`, and both are supported.
Import through `build123d_mcp.occt` (`from build123d_mcp.occt.BRep import BRep_Tool`),
never a binding directly. Names or signatures that differ live in `_ocp_compat.py`.
`ci/build123d-next.txt` holds the overrides for testing 0.15 until a bd_warehouse
release allows it; until then normal installs resolve to 0.13.

## Session model

- **Namespace persists** across `execute()` calls — imports and variables accumulate.
- **`current_shape`** is auto-detected after each execute: an explicit `show()`/`annotate()` in the call wins, then a variable named `result`, then any new `BuildPart` or `Shape`.
- **`objects` dict** holds named shapes registered by import, `show(shape, name=None)`, drawing helpers, library loading, feature edits and `execute_file` result promotion. `show` defaults to `"shape"`. Registrations bind the exact object as a variable in the worker's execute namespace when the name is an identifier, not a keyword, builtin, helper, user import or unrelated user variable. A variable already holding the exact newly registered object may be adopted without overwriting it. Noncanonical Unicode identifier spellings use the accessor to avoid Python normalization changing the access path. Responses expose `execute_name` or a collision warning and `get_object(name)` fallback. Replacements rebind the variable; edits assigned to a variable warn until registered with `show` to update the registry.
- **`get_object(name)` / `select_faces(shape, ...)`** are injected like `show`, without imports. The accessor returns any registered name; selection matches caller-frame analytic geometry, never STEP face indices.
- **Snapshots** save `current_shape` + `objects` only. `restore_snapshot()` rebinds restored registered names and removes departed object bindings. Other Python variables/imports are NOT restored. User values that replaced an object variable are preserved; restore reports the `get_object(name)` fallback.
- **`reset()`** clears everything: namespace, shapes, objects, snapshots.

## Concurrency model

- **A `WorkerSession` is single-threaded over its pipe.** `_call()` holds
  `self._lock` across `send → poll → recv`, so concurrent callers serialise.
  This matters under HTTP transport, where one shared `WorkerSession` fields
  concurrent requests — without the lock, replies mispair. **Subclasses
  override `_do_call`, not `_call`**, so they inherit the guard (e.g.
  `InProcessSession`). See `docs/adr/0001-worker-ipc-concurrency.md` (#322).
- **HTTP mode shares one CAD session by default.** The lock makes the sharing
  *safe*, not *isolated* — concurrent clients still see one namespace. This is
  still the default (`--max-sessions 1`), so existing deployments are unchanged.
- **`--max-sessions N` (N > 1) isolates clients by handle.** A request carrying
  an `Mcp-Cad-Session` header gets that handle's own `WorkerSession` from
  `SessionRegistry` (`session_registry.py`), resolved by `CadSessionMiddleware`
  and created on first sight; requests without the header still share the
  default session. Sessions are capped and evicted after
  `--session-idle-timeout` seconds, because each one is a subprocess with the
  OCC kernel loaded.
- **The handle comes from outside the MCP client** — an auth gateway or a
  client's static config. It is deliberately *not* the MCP protocol session id,
  which dies on reconnect and would silently discard a half-built model. **We do
  not authenticate handles**: put an auth gateway in front, and a session-aware
  load balancer if running multiple processes. See
  `docs/adr/0003-http-cad-session-handles.md` (#428), which supersedes ADR
  0001's "isolation is the embedder's job" position.

## Security model

Three layers, all must pass before user code runs:

1. **AST check** — blocks imports of anything not in the allowlist (`IMPORT_ALLOWLIST` in `security.py`; some allowlisted modules still expose `os`/`open` as attributes, see security.md) and bare calls to `eval`, `exec`, `open`, etc.
2. **Restricted builtins** — exec namespace gets a filtered `__builtins__` dict; `open`, `eval`, `exec`, `compile` removed; `__import__` wrapped to enforce the same allowlist at runtime.
3. **Exec timeout** — default 120 s wall-clock, configurable via `--exec-timeout` CLI flag or `BUILD123D_EXEC_TIMEOUT` env var. The worker's SIGALRM rolls the step back; if the worker doesn't respond (or on Windows) it is killed and the `execute()` history replayed, which loses snapshots and tool-imported geometry.

Known limits: memory exhaustion is not bounded; Python introspection chains can escape the sandbox; part-library files (`--library`) are trusted input — the AST check on them is non-transitive.

## Gotchas

- After a timeout that killed the worker, the session is a replay of earlier `execute()` steps — read the recovery detail in the error before trusting state.
- `restore_snapshot()` restores geometry and registered object bindings; other Python variables set after the snapshot remain in scope. Aliases to old geometry remain aliases; fetch the restored object by its registered variable or `get_object(name)`.
- `show()` stores shapes by reference; mutating the shape object after calling `show()` will affect the stored object.
- Clip plane in `render_view` slices at the midpoint of everything drawn, not world origin, and removes the half nearest the camera unless signed (`+x`, `-x`).

## Releasing

**Cutting a release means one command:** `gh release create vX.Y.Z --generate-notes` (or use the GitHub Release UI). That triggers the `Publish` workflow which builds, uploads to PyPI, and auto-bumps `pyproject.toml` to the next `.dev0` version. The published version is the one in the tag, so `v0.4.0` publishes 0.4.0 whatever `pyproject.toml` says. Nothing else is needed.

**Never edit `pyproject.toml` manually. Never push tags manually.** Manual edits/tags don't trigger the publish workflow and create orphan tags + version drift. If you see `pyproject.toml` showing `0.3.14.dev0`, that means `0.3.13` is the current PyPI release and `0.3.14` is the next planned release; don't "fix" the version.

**Version convention:** between releases, `pyproject.toml` carries a `.dev0` suffix (PEP 440 dev release). `0.3.12 < 0.3.13.dev0 < 0.3.13.dev99 < 0.3.13` — TestPyPI builds (`.devN`) are always newer than the last published release but older than the eventual real release.

**Before cutting a release:** make sure `CHANGELOG.md`'s top entry matches the tag you're about to create. For a patch release that is `pyproject.toml` without `.dev0`; for a minor release choose the new number, e.g. `v0.4.0`.
