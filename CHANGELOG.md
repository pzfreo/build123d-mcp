# Changelog

## v0.4.3

### Added

- `build123d_mcp.occt` can be imported inside `execute()` with the sandbox on, so the same
  low-level Open CASCADE import works on every supported build123d. It reaches the same
  modules as `OCP` and `nanocct`; those that can read or write files stay blocked.

## v0.4.2

### Added

- Supports build123d 0.15, including its sheet-metal operations (`bend`, `flange`, `unfold`)
  inside `execute()`. Normal installs stay on 0.13 until bd_warehouse publishes a release
  that allows 0.15. To use 0.15 now, take bd_warehouse from source:
  `uv tool run --python 3.12 --with "bd_warehouse @ git+https://github.com/gumyr/bd_warehouse@27da3e2a1c9377f7731a4931f0e45a2f0751b9ed" build123d-mcp`

### Changed

- The oldest supported build123d is now 0.12. bd_warehouse releases that allow 0.11 set no
  upper limit, so they could be installed with 0.15, where they fail.
- augura 0.1.9: `analyze_printability` measures the overhanging area of curved faces, so
  larger horizontal holes and rounded bottom edges now get a warning.

### Fixed

- `from build123d_mcp.occt.TopoDS import TopoDS` works on build123d 0.15, with both the
  `TopoDS.Face` and `TopoDS.Face_s` spellings. Inside `execute()` this release allows the
  import only with `--no-sandbox`; otherwise import `nanocct.TopoDS` directly.

## v0.4.1

### Added

- `render_view(direction="sheet")` puts top, front, right and isometric views in one PNG.
- `render_view` cutaways: `xy`, `xz` and `yz` remove the quarter facing the camera, and a
  sign (`+x`, `-x`) chooses the side to keep.
- `inspect_surfaces` lists a part's faces, largest radius first, with filters for kind, size,
  position and concave or convex, and can group coaxial bores and bosses. It is also
  callable inside `execute()`. This makes 42 default tools, 20 with `--tools core`.
- `diff_step` returns `unchanged` and a `summary` of volume, size and topology changes.
- `show(shape, name, color="steelblue")` sets the color used in 3D renders and STEP files.
- `show()` warns about an inside-out solid, and `validate()` fails it.

### Changed

- `clip_plane` `x`, `y` and `z` now remove the half nearest the camera, so the cut is
  visible. Several objects are cut on one shared plane instead of each at its own middle.
- STEP assemblies name their unlabelled parts after the `show()` names. Exporting `*` leaves
  out an assembly whose parts are all registered separately in the same place, so they are
  not written twice.
- An exported assembly has the positions that `measure()` and renders show. Moving a child
  after building the assembly does not move it in the file; build the assembly again.
- `validate()` runs the exact mesh check in a separate process when a part is too dense to
  check inline, so touching parts are no longer failed by the quick check.

### Fixed

- SVG and DXF renders with a `clip_plane` crashed.

## v0.4.0

### Added

- A plugin for Claude Code and Codex that installs the server and its skills together. The
  modelling skill now asks to be used for any CAD request, and to look for tools a client
  has not loaded yet (#450).
- `--tools core` serves 19 general tools instead of the default 41, with 28 KB of tool
  definitions instead of 51 KB. Add others by name, e.g. `--tools core,design_audit` (#421).

### Changed

- `render_view`, `render_drawing` and `diff_step` no longer add `[SEND: <path>]` lines.
  PNGs are returned inline and written to disk only with `save_to`; SVG and DXF report
  `SVG saved: <path>` / `DXF saved: <path>`. Clients that rely on the markers can turn
  them back on with `--send-markers` or `BUILD123D_SEND_MARKERS=1` (#289).
- `render_view` accepts `back` as well as `rear`, and its description states where each
  view's camera sits and which way `azimuth` and `elevation` move it (#435).
- The deprecated drawing tools are off by default, as announced: `inspect_drawing`,
  `view_axes`, `lint_drawing`, `render_drawing`, `save_drawing_annotations` and
  `suggest_view_layout`. `--disable-tool-groups none`, or naming one in `--tools`, serves
  them until 0.5.0 removes them. Skills, `default_prompt.md` and messages now point to
  draftwright. Reading a supplied drawing (`prepare_drawing`, `crop_drawing`) is
  unaffected (#465).
- `inspect_features` and `diff_step` use `specify-pmi` 0.6, the new name of `specify-core`.
  Comparing plates with many holes is much faster (144 holes: about 70 s before, 9 s now);
  smaller parts can take a few seconds longer. More curved changes are matched to a feature
  instead of being listed as unclaimed faces.
- `diff_step(render=True)` returns before and after pictures side by side.
- `diff_step` reports `matching_tie` when a symmetric part fits more than one way. Such
  features used to be listed as `ambiguous`; they are now paired, and the pairing is a choice.
- `diff_step` no longer returns `problems`, or `pmi` fields other than `items`: specify
  removed them.
- `measure()` lists at most 60 rows in `face_inventory` and totals the remaining faces per
  type as `faces_folded`, with cylinder counts by diameter. `measure(shape)`
  inside `execute()` still returns every row (#437).
- `inspect_features` takes `offset`, and a truncated result gives `next_offset`, so features
  past the first page can be reached. Face descriptors are capped at about 32 KB including
  the generated example, unless a single feature is larger than that (#473).

### Fixed

- `session_state()` straight after importing a large file could time out after 10 seconds
  and lose the session. It now has 60 seconds, or `--exec-timeout` if longer, and measures
  each shape once instead of up to three times (#296).
- The server said draftwright was importable inside `execute()`, but it is a separate
  package that is not installed by default. The guidance now says so and gives the
  `--with draftwright` command, and `version()` reports whether it is installed and
  which Python interpreter is in use (#475).
- Importing a package that is allowed but not installed now returns
  `failure_class: module_missing` with the fix, instead of `unknown`. An installed
  package that fails to import returns `import_failed`, and no longer claims the sandbox
  blocked it.
- A blocked `OCP` import was reported as `fillet_fail`. It is now `import_blocked`.
- The drafting cookbook told users to install `build123d-drafting-helpers`, which is
  already bundled.
- `security.md` said the known sandbox escapes needed the blocked `getattr`. They do
  not: `operator.attrgetter` works (#314). It now states that the checks are not a
  security boundary and recommends a container for untrusted input.

### Removed

- Support for build123d 0.10. The minimum is now 0.11.

## v0.3.96

### Fixed

- The `execute` tool description said "open()/os stay blocked", but allowlisted modules
  expose both as plain attributes (`random._os`, `inspect.os`, `contextlib.os`,
  `io.open`). The description now says what is actually rejected, and `security.md`
  points to the current import allowlist and documents this limitation (#526).
- The live viewer docs no longer say sandboxed code cannot reach the viewer socket.
  `security.md` also described an old timeout design and listed `dir` and `hasattr`
  as blocked; both are corrected.

## v0.3.95

### Fixed

- `locate_gate_defects()` reported non-manifold mesh edges inside thin sheets that
  `validate()` passes. Its mesh weld tolerance grew with the part, so on a sheet
  thinner than about 1e-5 of the diagonal it merged the top face with the bottom.
  The same weld in `validate()`'s fast check failed a valid perforated foil with too
  many triangles for the exact check. Both now weld at OCC's coincidence tolerance,
  which also lets the locator find unsewn gaps the old weld closed (#462).

## v0.3.94

### Fixed

- `measure()` miscounted `through_openings` when two boundary loops of a face
  touch at a point, for example a slot tangent to a tube wall. It returned `null`
  for one such face and a wrong number for two (#521).
- An `execute()` call stopped by the parent-side timeout was reported as
  `fillet_fail` with advice to use a smaller fillet, whatever the code did. It is
  now `timeout`, and the "Execution timed out" hint is shown.

## v0.3.93

### Added

- Support for build123d 0.15 and its `nanocct` bindings, alongside `OCP` for 0.14
  and earlier (#518). The published requirement stays `build123d<0.14` until
  `bd_warehouse` releases a version that allows newer ones; CI tests 0.15 today.
  On 0.15, `execute()` code imports from `nanocct.` rather than `OCP.`.

### Fixed

- `render_view` returned a blank PNG for an imported STL, and its SVG and DXF
  output crashed the worker. PNG now renders the mesh; SVG and DXF report that
  mesh geometry cannot be projected.
- **Sandbox:** blocked OCP modules were reachable by attribute, for example
  `from OCP import OSD`. Imports now return a view holding only allowed modules.

## v0.3.92

### Added

- `measure()` topology now reports `solids`, `through_openings` (genus) and
  `voids` for solid shapes, from B-rep Euler-Poincare counts with degenerate
  cone/pole edges excluded. On 7 CADGenBench outputs it matches the scorer's
  topology tuple exactly. A blind hole cut through shows up as an extra opening.

- Explicit `translate_faces`, `offset_faces` and `split_face_chord` primitives
  inside `execute()` (#500 part 4). Local analytic face edits preserve selected
  rigid blends and unrelated cavity shells; chord splits preserve volume. Each
  returns a new Solid through the existing validity gate, refusing unsupported
  extensions, topology changes, tangent propagation and self-intersections.
  No new MCP tool or implicit registration; edit/repair skills include recipes.

- `select_faces` inside `execute()` matches inspection descriptors to live faces
  by caller-frame analytic geometry, with unique-match errors and configurable
  tolerances. Keyword filters return all matches; selected inspection responses
  include an executable example without expanding the compact inventory.
- Named geometry registrations bind safe identifiers in the worker's execute
  namespace. Responses report access paths and collisions; injected
  `get_object(name)` retrieves any registered name. Replacements and snapshot
  restore rebind objects, and reset clears bindings (#286, #500 part 3).

- **DNS-rebinding (Host/Origin) transport security via CLI.** HTTP mode now
  exposes the MCP SDK's `TransportSecuritySettings` (the 421 "Invalid Host /
  Origin header" validation) through three flags, each with a `BUILD123D_*`
  env var:
  - `--allowed-hosts` (`BUILD123D_ALLOWED_HOSTS`): comma-separated Host values
    added to the localhost defaults, e.g. `'cad.example.com,10.1.2.3:*'`.
  - `--allowed-origins` (`BUILD123D_ALLOWED_ORIGINS`): comma-separated Origin
    values added to the localhost defaults (browser clients only).
  - `--allow-all` (alias `--disable-dns-rebinding-protection`,
    `BUILD123D_ALLOW_ALL`): protection off. `--no-allow-all` overrides the env
    var. Conflicts with the allowlists on `--transport http`.

  With no flags the SDK default stays in force (protection on, localhost
  only). The flags have no effect on stdio. Pinned by
  `tests/test_transport_security_cli.py`; documented in `README.md`.

- `execute()` repair hints for two common agent mistakes (#509, #510, thanks
  @ksugahar). The "Shape is None" hint now covers `Solid & Solid` and
  `Solid.intersect(...)` on shapes that do not overlap, which return `None`
  where `Part & Part` returns an empty shape. A new hint explains that
  `is_valid` is a property when `shape.is_valid()` raises `'bool' object is
  not callable`.

### Fixed

- Warn when an execute variable diverges from its registered geometry; preserve
  unrelated user variables during registration and report clean access text.
- Reject mixed filters, empty descriptor lists and repeated live-face resolutions
  in `select_faces`. Length tolerances no longer relax direction checks; document
  cone/torus radius semantics and select every feature in inspection examples.
- Document object bindings, `get_object` and `select_faces` in execute discovery
  and the quick reference, with worker coverage for transformed face selection.

- **Tool errors reach the client again under mcp 2.3.** The SDK now treats any
  exception other than `ToolError` as a crash and sends only `Error executing
  tool <name>`, which hid messages such as "No shape in session" and the
  worker's timeout and restart reports. Every registered tool now re-raises its
  exception as a `ToolError` carrying the original text.

### Changed

- **`install_skill` adopts the Agent Skills spec (#507, #508).** Source
  `SKILL.md` files now carry YAML frontmatter (`name` matching the skill
  directory + `description`), and a new `dot-agents` target installs them into
  `.agents/skills/<skill-dir>/SKILL.md` for progressive disclosure across
  harnesses (Codex CLI, Antigravity, OpenCode, Cursor, GitHub Copilot, Cline).
  `claude` remains the default target (`.claude/skills/<skill-dir>/SKILL.md`),
  and the `agents-md`, `cursor`, and `windsurf` targets have been retired with
  a message pointing to `dot-agents` and reminding agents to clean up old
  `<!-- b123d-...:start/end -->` sections in `AGENTS.md` / `.windsurfrules`.
  The `build123d://skill/*` resources strip frontmatter from their output, and
  the CLI `install-skill` `--skill` default is aligned with `modeling`.

- Replace direct quiddity recognition with specify-core 0.1.16, supporting
  Python 3.11–3.14. STEP bytes load in memory; cached loaded parts recognise
  features once across inspection, comparisons and overlay rendering.
  `inspect_features` provides compact inventories, bounded caller-frame family
  records and selected analytic face descriptors from STEP paths or session
  objects. Loaded parts and analysis use an eight-entry content-addressed LRU.
- Add `diff_step` for feature revision changes and index-independent analytic
  face changes, including bare planar offsets and tangential moves. Strip PMI
  verdicts; optional overlays use the Python diff API's same comparison.
  Caller-frame signatures account for unchanged and unclaimed curved faces;
  upstream plane pairings supplement local motion and host-boundary checks.
  Multi-solid parts and nested single-instance assemblies retain every solid
  and their placements. Errors include exception types. Recognition and the
  native overlay have no cancellation hook, so a very slow recognition can
  exhaust the worker budget.
- Remove the previous recognition/candidate/interface tools and stateful feature
  handles. `edit_feature` accepts content-bound feature ids and verifies live face
  mapping before mutation. `compare(kind="shape")` now directs callers to
  `diff_step`; fit, align and snapshot comparisons remain.

- **Dependency refresh.** The lockfile moves to current releases (mcp 2.3.0,
  numpy 2.5, scipy 1.18, vtk 9.7, pillow 13, resvg-py 0.5,
  build123d-drafting-helpers 0.15.5, trimesh 5). The lock keeps build123d on
  0.11 (CI covers 0.10, 0.11 and 0.13). Recognition now uses specify-core and its bundled recogniser.
  Markdown is excluded from `ruff format`, which reflows code blocks in docs
  from ruff 0.17.

## v0.3.91

### Changed

- **Supports build123d 0.12 and 0.13 (#488).** The range is now
  `build123d>=0.10,<0.14`, and CI tests build123d 0.13 (OCP 8) on Linux,
  macOS and Windows. This needs quiddity 0.3.11 and augura 0.1.8, which add
  OCP 8 support, so those are the new minimums.
- **OCP 7/8 compatibility shim (#488).** OCP 8 (build123d 0.13+) removed the
  `TopoDS.*_s` downcasts and moved `TopTools_IndexedMapOfShape`,
  `TopTools_IndexedDataMapOfShapeListOfShape` and `TopTools_HSequenceOfShape` to
  `OCP.collections`. `measure`, `validate`, `edit_features` and the locate,
  tessellate and shape-compare subprocesses now import them through
  `build123d_mcp._ocp_compat`, which prefers the OCP 7 names. The packaged
  repair and modeling skill recipes use build123d-level casts instead, and a
  guard test keeps the removed names out of `src` (code and skill files).
- **`legacy recognition` copes with newer quiddity (#488).** quiddity 0.3.6+
  degrades locally on an invalid solid instead of raising, so an invalid shape
  now still gets the repair guidance: an error when nothing was proven, a
  `warning` alongside features proven on its sound regions. Any `*_patterns` /
  `*_refusals` result field (e.g. 0.3.8's `circular_face_patterns`) is treated
  as a read-only aggregate rather than offered as a targetable family, and the
  summary's `targetable` counts only families that can actually be targeted.
  Shape validity is checked once per recognition run instead of on every call.
- **Sandbox allows `OCP.collections`.** OCP 8 (build123d 0.13) moved the
  collection types user code builds (`Array1_gp_Pnt`, `IndexedMap_TopoDS_Shape`,
  ...) there from `OCP.TColgp` / `OCP.TopTools`, which stay allowed for OCP 7.
- **`build123d://drafting` lists public constants.** The API reference now has
  a Constants section (e.g. `DEFAULT_FONT_PATH` in drafting-helpers 0.15+)
  instead of silently dropping non-callables. Path constants show only the
  bundled file's name, never the server's install path.

## v0.3.90

### Changed

- **`legacy candidate selection` evaluates every proper axis orientation, not a Y/Z swap.**
  The single "Y/Z-swapped" reading singled out one axis convention and mapped it
  as a mirror (a request's +Z to the part's +Y), which is not a rotation and is
  wrong for genuinely Y-up sources. Candidates are now checked under all 24
  proper rotations of the request frame and reported once per distinct match set
  in `orientation_readings` (`matches`, `includes_literal`, `orientations`);
  `literal_matches` is unchanged. The `yz_swapped_*` fields are removed.

## v0.3.89

### Changed

- **Feature recognition uses quiddity 0.3.5.** The dependency minimum and lockfile
  now include its latest recognition fixes and feature metadata.

### Added

- **Generic edit targeting and a checked through-hole resize.** `legacy candidate selection`
  lists recognised instances with measured values under literal and Y/Z-swapped
  axis and side readings. `legacy interface inspection` suggests planar hole-bearing
  faces. `edit_feature()` resizes one plain through hole transactionally and
  checks an analytic volume prediction, exact material added/removed, the
  other recognised holes, and the outer envelope before committing. Complex
  hole stacks are refused for manual editing and verification.

## v0.3.88

### Changed

- **`legacy recognition` returns aggregate families read-only.** Agents often
  ask for `cylinders` or `hole_patterns` (also `slot_patterns`,
  `oriented_slot_patterns`, `section_recess_patterns`, `gusset_rib_patterns`);
  these used to fail as "unknown targetable families". They now come back under
  `read_only` with their records and counts but no `legacy feature references` handles, since
  they are aggregates rather than editable features. Targetable families work
  as before, and genuinely unknown names still error (now also listing
  `read_only_families`).

## v0.3.87

### Added

- **`bank_candidate()` preserves the last gate-clean STEP.** It writes a candidate
  privately, validates the written and re-imported STEP, then promotes the file
  and saves a matching session snapshot only on PASS. A failed gate leaves the
  previous output in place.

### Fixed

- **Windows MCP stdio workers no longer inherit the server's protocol pipes.**
  Worker startup gives the child `NUL` standard input and output handles while
  retaining its dedicated IPC pipe and stderr logging. This addresses the
  first-call `execute`, `render_view`, and `health_check` hangs reported in #452
  without requiring `BUILD123D_IN_PROCESS=1`.

## v0.3.86

### Changed

- **No benchmark-specific wording in the MCP.** Tool descriptions, gate messages,
  skills and `llms.md` no longer name a particular benchmark or talk about
  "scorers" and "score zero"; they describe what strict CAD and mesh consumers
  accept. Wording only — no behaviour or threshold changes. Benchmark-specific
  guidance belongs in the harness that drives the MCP.
- **`legacy recognition` explains invalid-solid failures.** When recognition
  fails because the shape is not a valid solid, the error now says so and points
  to `build123d://skill/repair` (repair, validate, then recognise again), keeping
  the recogniser's own message as `recogniser_detail`.

## v0.3.85

### Changed

- **Feature recognition now uses [quiddity](https://github.com/pzfreo/quiddity)
  0.3.4**, the renamed successor of the deprecated `b123d-recognisers` (0.4.14
  was locked before). `legacy recognition` family names change with it:
  - `pockets`, `channels`, `prismatic_pockets`, `rectangular_blind_slots`,
    `round_bottom_blind_slots` and `section_passages` are gone — all are now
    reported as **`section_recesses`**. A `SectionRecessRefusal` record in that
    family means a recess was detected but its geometry was not proved.
  - New targetable family: `gusset_ribs`.
  - Recogniser output changes inherited from quiddity: turned steps coalesce,
    coaxial hole stacks split into separate occurrences, bosses exactly matched
    by a turned step are suppressed, and some records gain fields (e.g.
    `Slot.end_radius`/`corner_radius`, `Fillet.side`).
- Pattern and refusal result fields (`*_patterns`, `section_recess_refusals`)
  are no longer offered as targetable families; requesting one used to return
  an empty match instead of an error. Singular `section_recess` is accepted.

## v0.3.83

### Changed

- **The engineering-drawing tools are deprecated.** Drawing generation has moved
  to [draftwright](https://github.com/pzfreo/draftwright), which owns it and
  publishes its own agent skill; this server will stop carrying a second
  implementation. `draftwright` is already in the `execute()` import allowlist,
  so a drawing is built from live session geometry without exporting first —
  `execute("from draftwright import make_drawing; d = make_drawing(part)")` — and
  the in-session feedback loop is preserved.

  This release only **announces** it: `inspect_drawing`, `view_axes`,
  `lint_drawing`, `render_drawing`, `save_drawing_annotations` and
  `suggest_view_layout` all still work and are still registered by default. The
  notice appears in each tool's description *and* in its returned text — the
  description reaches a client once at connect, while an agent already mid-session
  holds the tool in context and would otherwise never learn the tool had moved.
  `install_skill()`'s default changes from `drawing` to `modeling`; the drawing
  skill still installs, with the notice on its status line.

  **If you parse these tools' output:** `inspect_drawing`, `lint_drawing` and
  `suggest_view_layout` return JSON, and their notice is carried as a leading
  `_deprecated` field rather than as a text prefix, so `json.loads()` keeps
  working. The prose-returning tools take a text prefix, and `render_drawing`'s
  content blocks lead with a text block.

  Planned: off by default in 0.4.0 (opt back in by tool group), removed in 0.5.0.
  `render_view` is NOT affected in any format — it is model rendering, not drawing,
  and its 2D pipeline for Sketches stays (#465).

### Fixed

- **Repeated operation timeouts now point at `--in-process`.** An MCP host that
  prevents the worker from creating grandchild processes makes every op that
  shells out hang until its budget expires rather than failing — `render_view`
  and `health_check` always, plus the bounded geometry ops. The only places
  naming the `--in-process` escape hatch were the worker *start* failures, so a
  user hitting this burned the full budget per call (150 s for a render) with no
  pointer to the workaround that fixes it completely.

  The op-timeout message now names it, but only from the second consecutive
  timeout: one slow boolean is indistinguishable from a blocked spawn, and that
  mode costs crash containment and operation timeouts, so recommending it on a
  single timeout would be wrong. The counter resets on any successful call.
  `execute()` keeps its own guidance (smaller steps, `--exec-timeout`) and is not
  redirected. This does not diagnose the underlying spawn failure — see #452,
  which is still open (#452).

- **`render_view` DXF/SVG projections are anchored at the world origin, not the
  part centroid.** `project_to_viewport` returns 2D coordinates relative to its
  `look_at` point, and that point was an aggregate of `shape.center()` — so every
  written coordinate was displaced by the centre of mass. The shape was exact and
  every radius and span correct; only the origin moved. That made it silent
  (nothing in the output said the coordinates were relative), part-dependent (the
  offset scales with asymmetry, so it could not be corrected once and forgotten),
  and invisible to inspection until the file was placed against other geometry.
  For a format whose purpose is fabrication handoff, model-absolute coordinates
  are the contract. Safe to change because the HLR projection is parallel: moving
  the camera along the view direction changes only where the 2D origin sits,
  never the projected shape — verified with the part 1e6 mm off-origin and across
  a 10,000x range of camera distance. SVG shares the helper and gains the same
  fix; `ExportSVG` auto-fits with a margin, so its appearance is unchanged.

  Also corrects the tool description: DXF is emitted as true `CIRCLE` and `LINE`
  entities — arcs exact rather than tessellated — not the "parseable polylines"
  the docs claimed in three places (#455).

- **`resolve()` reports an entity's centre, not a point on it.** build123d's
  default `.center()` is `CenterOf.GEOMETRY`, the parametric midpoint — which on
  a closed curve or a cylindrical surface lies *on* the entity, a full radius
  from the axis. So `resolve()` located a Ø4.5 hole's wall at `(24.25, 12, 5)`
  instead of `(22, 12, 5)`, and its rim edge a radius off in the same way, while
  planar faces were correct, which is what made it easy to miss. `resolve()` is
  the natural tool for locating an entity in order to act on it — a hole callout,
  a mating axis, a joint position — so each of those was silently off by the
  radius. Circular edges now use the arc centre and everything else the area/mass
  centroid; the recogniser family (`find_holes()` et al.) already reported true
  axes, and a test now pins the two to agree.

  Three related fixes in the same output. A curved face no longer reports a
  `normal` — a cylinder has no single normal, and `normal_at()` answers for one
  surface point while reading as though it described the face; it now carries the
  surface `axis` and `radius` instead, which is what a mating axis or a callout
  actually needs. That also covers the partial-cylinder case the centre alone
  cannot: on a fillet the area centroid genuinely lies on the patch, so the axis
  field is the only thing that locates it. And a list-valued selector now reports
  its `count` and per-entity descriptors (capped at 50) rather than collapsing to
  a single aggregate centre with no way to tell how many entities matched — that
  aggregate was itself offset, because `ShapeList.center()` takes no `CenterOf`
  argument; it is now averaged from the corrected per-entity centres, so the list
  and its entities cannot disagree — and averaged over *every* match, not just
  the first 50 detailed, so a truncated list still reports a whole aggregate. A
  sphere carries neither axis nor normal, since every axis through its centre is
  an axis of rotation and naming one would be as arbitrary as a cylinder's
  normal; its centre and radius already say everything. New `geom_type` field on
  every descriptor (#456).

- **`validate()` distinguishes interpenetrating solids from disjoint ones.** The
  gate branched on the solid *count* alone, so two overlapping bodies and two
  genuinely separate ones produced byte-identical reports — same `passes_gate`,
  same `volume`, and an advisory asserting they were `disjoint`. Because
  `shape.volume` sums the solids, an interpenetrating pair reported *more*
  material than it had (two 20 mm cubes offset by 10 mm reported 16000 against a
  true fused 12000, a 33.3% overstatement) and `export()` wrote that to STEP
  without complaint. The gate now runs a pairwise intersection sweep and says
  which it found: the advisory names the overlapping pairs and their
  intersection volumes, and states that the reported volume counts overlapping
  material more than once. A pair where one body wholly contains the other is
  called `containing`, the same word `clearance()` uses, so the two tools do not
  name one relationship twice. New report fields `overlap_check`,
  `overlapping_pairs` and `pairwise_overlap_volume`.

  `export()` surfaces it too. Overlap does not fail the gate, and export only
  ever read `reasons` (the fail list), so the written STEP previously carried the
  extra material silently while export's own sanity line restated the summed
  volume as fact — the case the issue was actually about.

  Two deliberate limits. `passes_gate` is unchanged — an interference fit in an
  assembly export is legitimate geometry, so this is reported rather than failed.
  And `pairwise_overlap_volume` is a sum of *pairwise* intersections: a region
  shared by three or more bodies appears in several pairs, so it over-counts the
  excess and must not be subtracted from the summed volume. The advisory says so
  and tells you to fuse and re-measure instead; only with a single overlapping
  pair does it state the true fused volume outright.

  The sweep is bounded twice — a bounding-box reject skips pairs that cannot
  touch, and a wall-clock budget plus a 64-body ceiling cap the O(n²) worst case.
  Over either limit it reports `overlap_check: "undetermined"` and an advisory
  that the bodies cannot be assumed disjoint, rather than a partial answer. Cost
  on the ordinary single-solid path is negligible (#453).

- **`cross_sections()` subtracts internal voids instead of adding them.** A
  section area was computed as outer boundary *plus* every hole, bore and
  cavity the plane cut, so any slice with an internal void read too large by
  exactly twice the void area — a 60x40x10 plate with four Ø4.5 bores reported
  `2442.157` against a true `2314.923` (+5.5%), and a 676-hole part reported
  +10.4%. `BRepAlgoAPI_Section` returns each closed loop as a separate wire
  with no record of which contains which; each became its own face and the
  magnitudes were summed under `abs()`, which discarded the sign that should
  have subtracted the voids. Loops are now classified by nesting depth —
  enclosed by an odd number of other loops means void and subtracts, even
  (zero included) means solid and adds — so several disjoint solid regions in
  one slice, and an island standing inside a cavity, are all handled. This
  fired precisely on the advertised "detect internal voids" case: a part with
  a cavity read *larger* in section than solid stock, while the axis where the
  same holes cut open notches read correct, which is what kept it hidden. The
  same code path backs `inspect_part()`'s `sections` block, so its
  `variation_ratio` and `constant_section` are corrected too. A slice whose
  loop classification cannot be completed now carries `area_uncertain: true`
  rather than returning a plausible number, since guessing a loop's sign
  reproduces the same overstatement (#454).

## v0.3.82

### Added

- **Native 3MF export.** `export(format="3mf")` joins the existing
  `step`/`stl`/`dxf`/`svg` formats, complementing the 3MF *import* support
  added in #423. Writes a minimal core-spec package (single mesh, no
  color/material extensions) with the stdlib only (`zipfile` +
  `xml.etree.ElementTree`, no new dependency), reusing the same
  `shape.tessellate()` call the STL writer already uses so 3MF and STL
  vertex positions match exactly for the same shape. The mesh is streamed
  straight into the zip rather than built as an element tree, which makes
  serialisation ~3x faster and cuts its transient allocation, though
  `tessellate()` still dominates both time and memory on large models (#441).

- **`export()` no longer destroys the file it is replacing when a write
  fails.** Every format — `step`, `stl`, `3mf`, `dxf`, `svg` — now writes to a
  temp file in the target directory, fsyncs it, and renames it into place. A
  write interrupted partway through (the op timeout SIGKILLs the worker, and
  the mesh formats stream) used to leave a truncated file where the last good
  export had been: the caller learned the export failed, and the file it took
  with it was the one they still had. The fsync means this survives power loss
  and not just SIGKILL.

  Four consequences worth knowing. The *directory* now has to be writable,
  rather than the target file — so a read-only target (a `chmod 444`, a
  read-only VCS checkout) is now replaced where the export used to fail, and
  keeps its mode. A temp file stranded by a SIGKILL is swept on the next export
  to the same directory, once it is an hour old; that is comfortably past a
  default op budget, though not necessarily past an `--exec-timeout` set above
  an hour. The permission bits are carried over from the export being replaced
  instead of being reset by the rename — the nine mode bits only, and only if
  the target was readable by its owner, otherwise the umask default applies.

  And the export is now a *new file*, not the same file rewritten. Anything
  tied to the old inode is left behind: a hard link to the export stops
  tracking it, a process holding it open goes on reading the previous version,
  and owner, ACLs, xattrs and the setgid/sticky bits are not carried over.

- **HTTP deployments can isolate clients into separate CAD sessions.** Until now
  every HTTP request shared one build123d namespace — safe, since the worker
  pipe is lock-guarded, but not isolated: one client's `reset()` destroyed
  another's model. With `--max-sessions N` (N > 1), a request carrying an
  `Mcp-Cad-Session` header gets that handle's own worker subprocess, created on
  first sight of the handle. Requests without the header keep sharing the default
  session, so **existing deployments are unchanged** — this is opt-in.

  The handle is supplied from *outside* the MCP client, by an auth gateway
  mapping authenticated identity to a stable handle or by a handle in a client's
  static config. It is deliberately not the MCP protocol session id, which dies
  on every reconnect and would silently discard a half-built model. There is also
  no `create_session` call, because nothing in MCP lets a server ask a client to
  adopt a custom header — so create-on-first-use is the only workable contract.

  Each session costs a subprocess with the OCC kernel loaded, so the registry
  enforces a hard cap and evicts sessions idle beyond `--session-idle-timeout`
  (default 1 hour), closing their workers. **The server does not authenticate
  handles** — put an auth gateway in front of it, and a session-aware load
  balancer if you run more than one process, since handles are process-local by
  design. Rationale in `docs/adr/0003-http-cad-session-handles.md`; supersedes
  ADR 0001's position that isolation was the embedder's job (#428).

- **`destroy_session()` and `list_sessions()` tools.** `destroy_session()`
  discards the calling client's own session and releases its worker; the next
  call transparently starts a fresh one. `list_sessions()` reports how many
  sessions the process holds, the configured limit, and idle ages — never the
  handles, which are secrets.

- **The official MCP conformance suite runs in CI.** A new `conformance` job
  starts a real Streamable HTTP server and runs
  `@modelcontextprotocol/conformance` against it at both currently testable
  protocol eras (`2025-06-18` and `2025-11-25`). The suite's server mode targets
  the spec's reference "everything server", so scenarios needing its fixture
  primitives — and those probing capabilities this server does not declare
  (sampling, elicitation, logging, completion, progress, subscriptions) — are
  recorded in `tests/conformance-baseline.yml` with the reason for each. The
  gate fails in both directions: a newly failing scenario is a regression, and a
  baselined scenario that starts passing is a stale entry. `server-initialize`,
  `ping`, `tools-list`, `tools-call-simple-text`, `tools-call-error`,
  `resources-list`, `prompts-list` and `dns-rebinding-protection` are now
  enforced. The 2026-07-28 era is not yet gateable — the suite has no server
  scenarios for it (#428).

### Changed

- **Migrated to the MCP Python SDK v2, lifting the temporary `<2` cap.** SDK v2
  removed `mcp.server.fastmcp`, so the server is now built on
  `mcp.server.mcpserver.MCPServer`; the runtime dependency moves from
  `mcp>=1.9,<2` to `mcp>=2,<3`. All 38 tools, 12 resources and the prompt
  register unchanged — the decorator API is source-compatible for the way this
  server uses it. Two changes were not: `stateless_http` moved off the server
  constructor onto the transport factory, so `http_app()` now passes it to
  `streamable_http_app()`, and the `mcp.types` models became snake_case
  (`mime_type`, `read_only_hint`), which affects attribute reads but not the
  wire format — clients see byte-identical JSON. Protocol negotiation now spans
  `2024-11-05` through `2026-07-28`, so existing 2025-era clients are
  unaffected. Verified against the official conformance suite and by diffing
  the actual wire responses of a v1 and a v2 server side by side: `initialize`
  capabilities, all 36 listed tool schemas, `structuredContent` and the
  `ImageContent` shape returned by `render_view` are identical (#428).

### Fixed

- **`serverInfo.version` reports this package's version.** SDK v1 defaulted the
  field to the *SDK's* own version, so clients saw `1.27.0`; SDK v2 defaults it
  to the empty string. Neither identifies the server, so the version is now
  passed explicitly and clients see e.g. `0.3.82` — the number worth quoting in
  a bug report.

## v0.3.81

### Fixed

- **Fresh installs remain on the compatible MCP Python SDK v1 line.** MCP SDK
  v2 removes the `mcp.server.fastmcp` API used by this release, so the runtime
  dependency is now capped at `<2` instead of allowing a fresh installation to
  resolve an incompatible SDK and fail during server import. Migration to the
  MCP 2026-07-28 protocol and SDK v2 is tracked separately in #428.

## v0.3.80

### Added

- **`import_cad_file()` now accepts 3MF files.** Single-object files preserve the
  existing named-import contract; multi-object files register an aggregate plus
  deterministic member names and return per-member topology summaries. Automatic
  renders and viewer updates show the aggregate only, while members remain
  explicitly selectable. Re-import cleanup is ownership-aware, generated names
  cannot overwrite unrelated session objects, and ZIP expansion is bounded before
  Lib3MF parses the archive.

### Fixed

- **`render_view()` no longer dereferences an unusable face triangulation.** The
  bounded tessellation worker extracts OCC meshes per face, reports the indexes of
  faces whose triangulation is missing or empty, and renders the remaining healthy
  faces when possible. If every face is unmeshable, the existing skipped-shape
  path now returns an actionable triangulation diagnostic instead of a raw
  `None.NbNodes` error or a silent empty render.

- **`locate_gate_defects()` now returns coordinates for vertex-deflection defects
  found only on the gate's finer open-edge ladder rungs.** The exact gate carries
  each visited rung's vertex location, measured deviation, and active deflection
  through a locator-only evidence sink. The locator consumes that authoritative
  evidence instead of repeating a base-only approximation, so visited `/4`, `/16`,
  or `/32` rungs can expose the same tolerance-sensitive patched boundary in both
  the gate and locator. A vertex seen at several rungs reports the coarsest
  (base-authoritative) measurement. The locator's exact pass is bounded by the
  caller's own remaining subprocess budget and skips the unrelated refined-face
  probe that the existing face locator runs separately. Every native mesh stage
  checks the shared deadline before starting;
  when a host blocks the required killable child process, the tool returns bounded
  B-rep diagnostics plus an explicit mesh-location warning instead of risking an
  uninterruptible in-process tessellation.

- **`locate_gate_defects()` now identifies faces missing triangulation at the base
  gate tolerance.** It returns `mesh_untriangulated_face` with face index and center
  instead of collapsing the tessellation failure into a coordinate-free
  `locator_error`.

### Changed

- **`b123d-edit` documents verification for mesh-derived solids.** The workflow now
  covers inherited topology defects, coincident cutter boundaries, post-boolean
  solid-count checks, recognizer limitations on faceted faces, and control-based fit
  checks without presenting fixture-specific tolerances as universal rules.

## v0.3.78

### Changed

- **`b123d-modeling` skill: add body-family construction recipes for generation fidelity.** The dominant-form workflow now gives agents concrete construction patterns for axisymmetric shells, radial repeated-feature bodies, prismatic housings with pockets, sheet-metal/channel bodies, and mixed-family parts. It also makes the distinction between primary construction and finishing explicit, and reserves `find_hole_patterns()` for actual holes and bolt features rather than solid spokes or ribs.

## v0.3.77

### Changed

- **MCP comparison calls are now one `compare()` tool.** External prompt authors should replace standalone MCP tool calls to `clearance`, `align_check`, `legacy shape comparison`, and `diff_snapshot` with `compare(kind="fit")`, `compare(kind="align")`, `diff_step(old, new)`, and `compare(kind="snapshot")` respectively. The same computations remain available as composable Python helpers inside `execute()` code, so `clearance(a, b)` and `align_check(a, b)` still work there; the consolidation only changes the advertised standalone MCP surface.
- **`b123d-modeling` skill: add a dominant-form correction loop for generation fidelity.** The modeling workflow now tells agents to treat the first valid render as a diagnostic checkpoint: classify the dominant body family, name the largest semantic mismatch, and rebuild from the named dimension table when the model is a valid-but-wrong body class rather than patching it with cosmetic cuts. The guidance stays generic CAD workflow advice, with decision rules for axisymmetric shells, repeated radial features, blind pockets versus through voids, sheet-metal bodies, and preserving scored interfaces after fillets/chamfers.

### Fixed

- **The exact mesh gate no longer reports a timed-out refined probe as refined-clean.** `_mesh_defects_exact()` now returns a structured `MeshGateResult` instead of a growing positional tuple, so adding a defect class no longer requires mechanical unpacking edits across every caller. The report also gains `refined_untriangulated_faces_verified`; if the refined face-tessellation probe runs out of budget after another definite defect has already been found, the known defect is still reported but the refined count is explicitly marked unverified instead of reading as `0` confirmed defects.

## v0.3.73

### Fixed

- **The exact mesh gate now catches faces that only fail to tessellate at a finer tolerance.** `_mesh_defects_exact()` still performs its existing base-deflection topology stitch first, but now follows it with a budget-gated base/4 probe whose only job is checking that every face still has an OCC triangulation. This keeps the default validation generic — it is a tolerance-sensitivity check, not benchmark-specific logic — while catching fragile sliver/repair-patch faces that pass the coarse gate and fail in downstream consumers using a finer mesh. The report gains `refined_untriangulated_faces`, the isolated gate subprocess and export warning path carry the new count, and `locate_gate_defects()` can now return `mesh_refined_untriangulated_face` with the face center for targeted repair.

## v0.3.72

### Changed

- **`b123d-modeling` skill: prefer defeaturing over a broad boolean cut when removing a small feature.** Comparing per-fixture CADGenBench scores (not just validity) across several close-together mcp versions surfaced a fixture where every run agreed on the target fillet but split into two different construction techniques with very different outcomes: some runs cut it with a broad annular boolean and then had to fight `legacy shape comparison`-flagged "non-local surface changes" from unrelated topology merges; others used `BRepAlgoAPI_Defeaturing` directly on the fillet's own face and had no such fighting. Verified head-to-head on a synthetic boss with a root fillet: the boolean cut removed 13× the fillet's own volume (its cutter profile doesn't match the fillet's exact geometry, so it also shaves the adjacent straight wall) and grew the face count from 9 to 13; defeaturing the exact torus face removed only the fillet's volume (matching the real fixture's observed delta to the mm³) and *reduced* the face count to 8, since neighbouring faces extend and merge instead of new ones being added. Added as the subtractive mirror of the existing "extending a boss" guidance, with the same tell: if a cut's volume delta is much larger than the feature you meant to remove, that mismatch is the signal to switch technique, not to trim the cutter's dimensions.

### Fixed

- **The exact mesh gate silently welded a genuinely off-vertex tessellation node into place instead of reporting it.** Cross-validating our own gate's PASS verdict against CADGenBench's own official mesh sanity checker (run directly from its source, not the packager's known-broken `--official-sanity-check` path) turned up a submission the gate passed cleanly — `0 mesh non-manifold edges, exact-subprocess, 0 open edges` — that the official checker rejected with `"vertex #492: an edge endpoint node is 1.993e-01 mm from the vertex (> deflection 0.005717647362146476 mm); edge polygon orientation is inconsistent with FirstVertex/LastVertex"`. The gate's vertex-merge step (closing fillet/cone/pole apices where an edge's tessellated endpoint should coincide with its BREP vertex) unioned every candidate node into the vertex unconditionally, with no check that the node was actually anywhere near it — a patched/healed face (a sliver sew, a tolerance-fudged repair patch) whose polygon endpoint missed its vertex by a fraction of a millimetre got silently welded into "the same point" instead of flagged. Traced to the exact location: two ~1.5mm² and ~5mm² BSpline sliver faces at a healed junction — the geometric signature of a repair patch, not the original import or the edit itself. Added the same guard CADGenBench's own checker uses (confirmed by reading its source directly): before unioning a candidate node into a BREP vertex, verify it is within the mesh deflection of the vertex's analytic position; report each vertex that fails as a new `mesh_vertex_deflection_defects` count (`_mesh_defects_exact`'s return tuple gains a 6th element) rather than merging it silently. Wired into `_gate_report`'s pass/fail decision and `reasons`, threaded through the out-of-process mesh-gate subprocess (`_gate_subprocess.py`) so `export()` on a large part sees it too, and added to `locate_gate_defects()` as a new `mesh_vertex_deflection_defect` kind with the vertex's coordinates and the measured deviation. Verified against the real submission that exposed the bug: the fix reproduces CADGenBench's own verdict exactly (2 defective vertices located, one of them the reported vertex #492, `passes_gate` now correctly `False`) with no regressions across the existing exact-mesh-check test suite (clean solids, fillets, a sphere's poles/seams, disjoint touching bodies — all still pass with 0 false positives).
- **Follow-up fixes from an adversarial review of the above.** (1) `_mesh_defects_exact`'s return-type annotation was never updated from the old 5-tuple, breaking `mypy` in CI with 15 errors across every return site and caller — fixed. (2) The guard above was only applied to the base non-manifold pass; the open-edge deflection ladder's own, independent vertex-merge (`_open_pass`, escalated to finer deflections when a shape is genuinely open at the base rung) still unioned unconditionally, so a defect invisible at the base deflection but exposed only at a finer rung could still slip through silently — the same guard now runs there too, propagated back through `_open_ladder()`. (3) `locate_gate_defects()`'s new `mesh_vertex_deflection_defect` locator had no size/time budget (unlike its gate-side counterpart) and re-tessellated the shape from scratch with different parameters than the other locators' shared pass moments earlier — added a triangle-count ceiling (raising into the existing `locator_error` path rather than risking the whole subprocess's timeout) and confirmed the gate's own coarser tessellation parameters are the correct ones to keep, not a shared-tessellation optimization that turned out to make the common case worse (measured directly: matching the finer angular tolerance the other locators use balloons one real part's triangle count 14x). (4) That locator also used Euclidean distance where the gate (and CADGenBench's real algorithm, confirmed by reading its source) uses max-per-axis — fixed to match, since the mismatch meant `locate_gate_defects()` could point at a vertex the authoritative gate does not actually fail on. (5) It also rebuilt edge→face adjacency via the slow ancestor-list pattern `_edge_face_adjacency` was specifically written to avoid — switched to reuse that helper directly. (6) Added positive-case tests for both the gate-side and locator-side checks (previously only asserted 0 on clean shapes) — real malformed geometry that reproduces this defect class is a repair-patch artifact that resists synthetic construction (sewing a mismatched boundary heals it geometrically; hand-editing a triangulation node is discarded on the next mesh pass), so the tests drive the exact `BRep_Tool.Pnt_s` lookup the real bug hit via a targeted monkeypatch on an otherwise-clean `Box`, including one that isolates the ladder-specific guard from (2) by calibrating the deviation to be invisible to the base pass and visible only once the ladder escalates. (7) Added the new FAIL-reason text to the `b123d-repair` skill's Step 0 diagnose table and gave Rung 5 a matching recipe (re-patch/re-sew at a tighter tolerance, not the drop-the-face technique its existing unmeshable-face case uses) — the table's own contract is "the class picks the recipe," and this class had neither an entry nor a recipe.
- **A second, fresh adversarial review round on the fixes above found the ladder guard from (2) still undercounted, plus 3 smaller gaps — all fixed.** The merge `max(vertex_defl_defects, 1) if _ov_vdefl else vertex_defl_defects` laundered the ladder's own finding into a boolean before folding it in, so if the ladder caught defects the base pass didn't, the reported total silently capped at +1 regardless of how many *distinct* vertices were actually involved (proven empirically: two independently off-vertex vertices, both only visible via the ladder, reported `vdefl==1` instead of `2`). Replaced the boolean with a set of each defective vertex's own world-space position, unioned by identity between the base pass and every ladder rung that ran — an exact count now, with a new regression test for the multi-vertex undercount and another confirming the same vertex found by both passes still dedupes to 1, not 2. Also: the new `_open_pass` vertex guard had no `_open_deadline` check, unlike the edge-adjacency loop right above it in the same function — added, matching that established pattern. `server.py`'s MCP-exposed `locate_gate_defects` docstring (the actual schema text served to LLM clients) was never updated with the new `mesh_vertex_deflection_defect` kind even though the internal `tools/locate.py` copy was — synced. And the SKILL.md addition from the first follow-up round contradicted itself — "Do not drop this face" followed two sentences later by "re-sew (option 4/5)," where option 4 is literally "Drop + tolerant sew" — narrowed to option 5 only. Two deeper points from this same review round (a possible gate/locator count mismatch when the base pass finds nothing but the ladder does; whether the ladder's sticky-OR-across-rungs semantics can diverge from CADGenBench's own discard-on-success retry logic) are real but require more careful, dedicated design than a quick fix — tracked as follow-up issues rather than rushed here.

## v0.3.71

### Fixed

- **`locate_gate_defects()` can now localize mesh-open-edge defects — it never could before.** The tool's docstring and the `b123d-repair` skill both describe it as returning 3D coordinates for any gate defect class, but the implementation only ever checked for mesh non-manifold edges and non-manifold vertices — there was no open-edge check at all, despite `mesh_open_edges` being one of the gate's most common failure reasons and the exact welded-triangle data needed for it already being computed for the other two checks. Field evidence: a CADGenBench editing fixture hit a mesh-only gate failure (6 open edges, B-rep otherwise valid) with no co-located BRepCheck defect; `locate_gate_defects()` came back empty ("no structural defects"), so the agent spent roughly a dozen `execute()` calls trying generic fixes (wider sew tolerance, triangulation-cache cleaning, `ShapeFix_Solid`, `ShapeUpgrade_UnifySameDomain`) at the wrong location before hand-rolling a full `BRepMesh_IncrementalMesh` triangulation pass from scratch to find the real defect elsewhere in the part. Added `_mesh_open_edges()` — the same coordinate-weld mesh already built for the non-manifold checks, now also counting edges shared by exactly 1 triangle (an unclosed tessellated boundary) instead of only >2 (a self-touch) — wired into `collect_defects()` alongside the existing checks. Like the non-manifold checks it sits next to, this uses a coordinate weld rather than the gate's own exact topology-stitched algorithm, so it's a starting point to inspect, not a guaranteed 1:1 match to the gate's count — the docstrings for both `locate_gate_defects()` and the new function say so explicitly. Verified against a genuinely open 5-faced box shell (the same construction the existing exact-mesh-check test suite already uses for this defect class): correctly locates all 4 rim edges of the missing face, and reports zero on a valid closed box (no false positives).

### Changed

- **`b123d-modeling` skill: a better fix for extending a boss or relocating a planar/annular face.** The skill already warned that additive edits with exactly-coincident faces often fail to fuse; extending a boss, or moving a bore's counterbore opening or a shoulder along its own axis — all a constant cross-section at the join — are the most common real instances of that trap, and "interpenetrate slightly" is not the best available fix for any of them. Field evidence from two independent CADGenBench editing fixtures: (1) a hollow boss needing to reach a target height, where an agent burned five different bridging/overlap fuse variants — all failing with the same non-manifold or two-disjoint-solids error — before abandoning that boss for an easier target elsewhere in the part; (2) raising an annular bore opening by 10mm, where the same class of construction failed three times in a row (an overlap version, a no-overlap version, and a version with the exported defect patched directly) — every attempt passing `validate()` in memory but failing the stricter `export()` round-trip check — before the agent switched technique and succeeded immediately. The actual fix, already validated in independent past sessions but never written into the shipped skill: extrude the feature's *own* face instead of adding a separately-built primitive. A face extruded from the part's own boundary shares the exact underlying geometry with what it's fused against, so the boolean dissolves the shared boundary cleanly — a coincidentally-matching new primitive does not, even when perfectly positioned. Added both the one-sided technique (`BRepFeat_MakePrism` on the face to move, for "extend/relocate toward a target on one end," the more common case) and the symmetric technique (`extrude()` each end-cap face by half the growth, then fuse, no raw OCCT needed, for a boss growing equally on both ends). An xhigh-effort adversarial review of this same change (before merge) caught that the first draft only tested a single Z-aligned, single-end case and had three real bugs a broader test would have needed to catch: the one-sided snippet hardcoded the extrusion direction to global +Z instead of deriving it from the seat face's own normal, silently collapsing any off-axis boss (tilted, horizontal, on a cast body) to zero volume with `IsDone()` still `True`; the symmetric snippet's "repeat for the other end" instruction fused the second extension onto the original, un-extended `part` instead of the already-extended result, silently discarding the first end's growth; and it extruded each end by the *full* requested growth instead of half despite the prose saying otherwise, doubling the final length. All three fixed and re-verified: the one-sided technique against both a Z-aligned and an X-aligned boss, and the symmetric technique against a boss extended on both ends in one worked example (not a "repeat this line" instruction) — exact volume and total-growth match in every case, `BRepCheck_Analyzer` valid, hole preserved. The one-sided snippet also gained an explicit `IsDone()` guard before touching `.Shape()`, matching the defensive-OCCT convention `b123d-repair` established for raw-OCCT builders one release earlier.
- **`b123d-repair` skill: Rung 4 gains a triangulated micro-face-patch escalation, and Rung 3 gains explicit "kill it, don't wait it out" guidance.** Deep-diving the full run history of the hardest recurring CADGenBench fixture found two independent past sessions that succeeded on a defect this skill's shipped ladder currently fails on (option 1 rebuild-from-wire, then option 2 `BRepFill_Filling`, both genuinely uncooperative on this specific BSpline face) — both escalated to a technique not yet in the skill: tessellate the malformed face and rebuild it as many small *planar* triangular faces instead of one surface, then sew at increasing tolerance until it closes. Flat triangles can't be non-planar or unorientable, so this sidesteps the underlying pathology entirely, at the cost of a small, tessellation-tolerance-bounded shape error — the first Rung 4 option that isn't geometry-exact, positioned after the exact options and before the destructive drop+sew/cutout ones. Verified on a synthetic curved face via a real STEP round-trip: valid B-rep, 0.03% volume delta. Separately, both successful sessions also killed a hung `BRepAlgoAPI_Defeaturing` call within seconds and moved on, while a same-defect failure let a standalone defeature script run well past its own timeout window before giving up — Rung 3 now says explicitly not to wait out a stuck defeature, in-session or standalone.

## v0.3.70

### Changed

- **`b123d-repair` skill refined with field evidence from three fixtures' full run histories.** A deep-dive across every logged attempt at three persistently-hard fixtures (spanning many mcp versions) surfaced three generalizable corrections, not fixture-specific overfitting: (1) **`Part(raw_shape)` on a freshly-healed shape can silently report `volume=0`** even when `IsDone()` is true and the geometry is genuinely fine — confirmed against the raw transcript. Every rung now wraps its result with a single shared `as_solid()` helper that both recovers the correct volume and, unlike a bare `Solid(TopoDS.Solid_s(...))`, doesn't crash with `Standard_TypeMismatch` when the raw OCCT result is a `Compound` or `Shell` rather than a bare `Solid` — the normal case for anything built with build123d's own operators, not just imported STEP files. The helper also raises explicitly, rather than silently keeping just one, when a `Compound` contains more than one solid or shell — or a solid alongside a stray shell/face — instead of ignoring the rest (a boolean that didn't fully merge, or a sew that split the part) — the exact silent-partial-volume failure mode it was written to eliminate in the first place. (2) **Defeaturing is not merely slow on a complex/non-planar face — it can be flatly wrong** (a targeted single-face removal produced a degenerate near-zero-volume result on one fixture, confirmed by running it to completion without a timeout); the skill now names "healed volume comes back zero/wildly different despite `IsDone()` success" as its own failure signal, distinct from "ran out of time," so an agent doesn't waste turns retrying with longer timeouts or different tolerances. (3) **Rung 4 gains a same-wire-first, general-N-edge-second escalation**: rebuilding a face directly from its own (planar) boundary wire via `BRepBuilderAPI_MakeFace` is the cheapest fix and worked cleanly on edit-introduced slivers in the field — now rebuilding from the outer wire plus any inner wires explicitly, since a face with a hole has more than one wire and grabbing only one silently plugs the others — while a genuinely non-planar sliver needs `BRepFill_Filling` across its full N-edge boundary (the existing "ruled face" text only ever covered the narrower 2-edge case) plus the small-tolerance re-sew that closes its residual gap, both now with explicit `IsDone()` guards — checked *before* any further calls on the builder, since calling `.Add()` on an already-failed `BRepBuilderAPI_MakeFace` segfaults the process rather than raising a catchable error — that raise a clear error instead of leaving `healed` unbound. Step 2 also now calls out the session's own existing "shape was rebound but volume/topology/bbox unchanged" warning as a signal that an attempt changed nothing (a stealth non-fix, not a repair) — with an explicit exception for rung 4's same-wire rebuild, which is *designed* to leave those numbers unchanged. Step 4 gains a construction-level lever: prefer a subtractive (cut) reformulation over an additive (union) one whenever a spec is ambiguous between them, since additive unions must fuse flush against an existing boundary — the classic non-manifold/open-edge trap the same section already documents — while cuts merely remove material.

### Fixed

- **`export()` now rewrites one-component assembly STEP output even when build123d's high-level writer reports success.** The v0.3.65 fix covered the import-derived solid path where `export_step()` raises, but fresh one-solid wrappers such as located primitives can return success while still writing `NEXT_ASSEMBLY_USAGE_OCCURRENCE`. `export()` now checks the written STEP structure for every single-solid export, bakes any non-identity location into the one solid, and retries the CAF writer so the output stays flat while preserving names and colours. Genuine multi-solid compounds still export as assemblies. Thanks @faisal-shah.

## v0.3.69

### Added

- **`b123d-repair` skill: a validity-gate repair cookbook (`build123d://skill/repair`, `install_skill(skill="repair")`).** Until now the server could *diagnose* an invalid solid (`validate()` reasons, `locate_gate_defects()` coordinates) but offered no guidance on *fixing* one — and field runs show agents burning entire sessions failing to heal a BRepCheck-broken import that a known recipe repairs in minutes. The skill distills field-proven repairs from real defective parts into a defect-class-keyed escalation ladder: diagnose from the gate output first, then `ShapeFix_Shape` → clean-boolean re-computation → `BRepAlgoAPI_Defeaturing` → four-stage sliver-face surgery (ruled-face replace → drop+tolerant-sew → patch+small-sew → thin-box cut), plus the mesh-gate-only variant for unmeshable ~zero-area faces. Every rung states when it applies, when it fails, and what to try next, with the two observed silent-failure traps as mandatory checks (defeaturing filling an internal bore at +14% volume; booleans dropping the invalid solid). Includes the heal-FIRST workflow for editing an invalid import (a valid baseline exists on disk before the edit starts) and an avoidance section for the constructions that create these defects (exactly-coincident faces, tangencies). The `export()` gate-fail message now points at the skill — discovery at the moment of need.

### Fixed

- **`validate()` no longer reports a silent false PASS for open edges on a large shape (#381).** After #360/#364 stopped `validate()` from *crashing* the worker on a big solid, an accuracy gap remained: when the exact topology-stitch mesh check overran its in-loop budget it fell back to the fast coordinate-weld, which only counts non-manifold edges and **pins `mesh_open_edges` to 0** — so any shape big enough to punt reported `PASS` even with real open edges (an unclosed tessellated boundary), the single most common defect the gate exists to catch. Not probabilistic — guaranteed, and unwarned, for one whole defect class. A CADGenBench sweep (`gpt55-v0368-xhigh-full`) caught it live: fixture 240's 15 `validate()` PASSes all carried `mesh_check: "fast"`, while every `export()` failed with the same "4 mesh open edge(s)" the agent's own verify loop never saw. The fix adopts `export()`'s architecture exactly: `validate()` keeps its cheap B-rep checks in the worker and isolates **only** the expensive mesh stitch, running it in the same hard-bounded subprocess `export()` uses (the exact check) — so a large shape's open edges are caught *in-loop*, and because the verdict was never inside the killable child, a subprocess timeout degrades to `mesh_check: "skipped"` with an explicit **"mesh not verified" warning** (test-export before trusting) while the B-rep verdict stands — never a lost verdict, never a blind `fast` PASS. The isolated path also gets its own, much higher triangle ceiling (`_EXACT_ISOLATED_MAX_TRIS`, 300k vs. the in-worker 80k/10k) — the old shared ceiling, sized for a stale `~0.3ms/triangle` estimate, was skipping shapes that a direct measurement showed complete in single-digit seconds (a 90,840-triangle part: 5.8s uncapped vs. previously skipped at 80k). The remaining in-worker fast fallback (small dense parts that stay in-process, where a STEP round-trip would dominate) now carries the same open-edge-unverified warning.
- **`design_audit` per-perturbation cap no longer inflated by the one-time `build123d` import (#343).** The baseline rebuild is now timed after a warm-up import, so the `K × baseline` per-perturbation budget reflects true rebuild time instead of `import + build`. Thanks @ahfoysal.

### Changed

- **Docs: clarified the `validate()` (fast screen) vs `export()` (authoritative exact gate) asymmetry and added field-tested modeling gotchas (#320).** Thanks @ahfoysal. (The `validate()`/`export()` wording is further refined by #381 above.)

## v0.3.68

### Added

- **Composable analysis primitives in the `execute()` namespace (#366).** The analysis capability — `measure`, `clearance`, `cross_sections`, `find_holes`, `find_bosses`, `find_countersinks`, `find_hole_patterns`, `align_check` — is now callable *in code* and returns real Python objects (dicts / recogniser records), so an agent computes over results — `measure(part)["volume"]`, `[h for h in find_holes(bracket) if h.location[0] < 5]`, `align_check(a, b)["delta"]` — instead of reading numbers out of one JSON tool result and re-typing them into the next call (every hand-copied number is a transcription-error opportunity; [SpatialClaw](https://arxiv.org/abs/2606.13673) traced ~half of code-vs-tool-call wins to exactly this composition). The MCP tools are unchanged. `measure`/`clearance`/`cross_sections` route through the same bounded-subprocess path as the tools, so a large shape can't SIGKILL the session (#360); the recognizers/`align_check` run in-process like their tools. Primitives take a shape *variable* (by registered name awaits #286).
- **Slim the tool surface for context-sensitive deployments (#367).** The server exposes ~35–40 tools, and a heavy tool list makes clients (e.g. Claude Code) defer them behind a search step, hurting the discoverability they were meant to buy. Two non-breaking levers: the **part-library tools (`search_library`/`load_part`) now auto-hide when no `--library` is configured** (they only answered "No part library configured" otherwise), and **`--disable-tool-groups drawing`** (`BUILD123D_DISABLE_TOOL_GROUPS`) drops the six-tool 2D drawing-authoring suite for sessions that never touch it (fleets, benchmark harnesses). Everything stays on by default — no existing workflow changes.
- **MCP tool annotations on every tool (#368).** All tools now declare `readOnlyHint` / `destructiveHint` / `idempotentHint`, so clients can auto-approve read-only queries instead of prompting for every one — which is what the tight `execute() → measure() → execute()` verify loop needs (a human confirming each `measure()` actively discourages the verify-every-step discipline the server is built around). The read-only set is the queries (`measure`, `validate`, `clearance`, `find_*`, `cross_sections`, `session_state`, `render_view`, `design_audit` — read-only despite the name, it perturbs in a subprocess — etc.); `reset` is the sole destructive tool; `export`/`save_snapshot`/`restore_snapshot` are mutating-but-idempotent. A query that can write an optional caller-directed file (`render_view`/`render_drawing`/`script` via `save_to=`) is treated as read-only — its default is a query and the file is a directed output. These are hints only: the security model is unchanged, and clients that ignore annotations are unaffected.

## v0.3.67

### Added

- **`--experimental` flag; `verify_spec`/`suggest_spec` are now off by default (#362).** Field data from two full CADGenBench sweeps showed fixtures that called `verify_spec`/`suggest_spec` scored *worse* on average than those that didn't: a `conforms: true` verdict appears to read to an autonomous agent as a stop signal, and the agent finalizes-and-exports even when its own prose has just named an unfixed fidelity gap — overriding both the tool's own "this is not a certification" note and explicit prompt instructions. Until that's addressed at the tool level, these two are no longer registered by default; pass `--experimental` (or `BUILD123D_EXPERIMENTAL=1`) to enable them. A default deployment never exposes them, regardless of whether the MCP client supports a per-tool allowlist.

### Fixed

- **`measure`/`validate`/`cross_sections`/`clearance` no longer kill the session on a large solid (#360).** These read-only geometry tools shared the same session-destroying timeout as pre-#358 `render_view`: a native OCC analysis (`BRepCheck` validity, `BRepMesh`, booleans) on a big B-rep is un-interruptible and can outrun the op budget, and the parent then SIGKILLs the whole worker — field runs saw `validate()` on a 1234-face imported solid do this three times in one fixture. Following the `render`/`locate`/`legacy shape comparison` template, a large shape's native work now runs in a **hard-bounded `subprocess.run`**: on overrun the child is killed and a clean, actionable error returned, and the worker (and, post-#359, the session) survives. It's **size-gated** — small shapes keep the fast in-worker path, since a STEP round-trip would dominate and only complex shapes actually risk the timeout — and the six copy-pasted bounded-subprocess call sites now have a shared helper (`tools/_bounded.py`) to build on. The four ops' budgets now scale with `--exec-timeout` (like `import_cad_file`/`legacy shape comparison`), so a genuinely heavy analysis can be given more time instead of only failing — as do `verify_spec`/`suggest_spec`, which compose `measure()` and so route large shapes through the same subprocess. On a host that blocks child processes (`--in-process`/#143) they fall back to in-process, unchanged. The isolation is result-identical: `clearance()` now measures wall thickness wrapper-independently (a STEP round-trip flips a shape's Solid/Compound wrapper, which `distance_to()` is sensitive to), so it matches the in-worker path — and, as a side effect, reports the true wall thickness for an imported/extracted bare-Solid container instead of a spurious `0`.
- **A slow `execute()` no longer wipes the session (#359).** The primary geometry tool had the same session-destroying timeout as pre-#358 `render_view`: an uninterruptible OCC call (heavy boolean, multi-body fillet, high-face-count mesh) that outran `_exec_timeout` got stopped by SIGKILL-ing the whole worker — taking every variable, named object and snapshot with it (the worker owns the `Session`, so it all dies with the child). Models had learned to route heavy work around `execute()` entirely by dropping to raw `python3` scripts via Bash — *outside* the sandbox's AST/import checks — and the timeout message itself was coaching that escape. `WorkerSession` now keeps a **parent-side log of every completed `execute()` call** (which survives the worker SIGKILL) and, on any timeout/crash restart, **replays it into the fresh worker to rebuild the session** — variables, shapes and named objects come back; only the one op that died is dropped. Each replayed step gets its own budget (a rolled-back SIGALRM timeout is never logged, so replay can't re-hit it), and on a long session the **rebuilt prefix is kept** if replay runs out of budget rather than all-or-nothing wiping. The timeout message reports how many steps were replayed (`N of M`), and points at smaller steps / a bigger `--exec-timeout` first — the standalone-script route is demoted to a genuine last resort in the message and across the guidance surfaces (`SKILL.md`, the server instructions, and the README), which had been training models toward the Bash escape. Honest about its limits, stated in the recovery message itself: snapshots and geometry imported via other tools (`import_cad_file`/`load_part`) are not in the log and don't come back, and because replay re-runs your code a step may re-run to a different result (a non-deterministic value, or a dependency on non-replayed state).

## v0.3.66

### Fixed

- **`render_view` no longer destroys the session on a slow macOS VTK render (#357).** The VTK isolation subprocess never actually engaged in production: `_vtk_render_subprocess` short-circuited to an unbounded in-process render whenever `multiprocessing.current_process().daemon` was true — which is *always*, since the worker runs `daemon=True`, and a daemon can't spawn `multiprocessing` children. So every macOS `render_view` ran VTK in-process with no per-call timeout; the only backstop was the 120 s op-watchdog, which SIGKILLs the whole worker and wipes session state (variables, snapshots, named objects) when it fires. VTK now runs in a real `subprocess.run` (a `_vtk_render_subprocess_worker` entry point, mirroring the `_tessellate_subprocess` fix from #308) bounded by its own **`_VTK_BUDGET_S = 60`**; on overrun it raises a clean `RuntimeError` with the session intact. The in-process path is kept only for the genuine degraded-host case (`OSError` on subprocess creation, e.g. InProcessSession), not the daemon check. The op-watchdog `_RENDER_TIMEOUT` is raised 120 → 150 s so tessellation (75 s) + VTK (60 s) + a named 15 s margin stay under it and each stage's own guard always fires first. A budget timeout in either stage now surfaces directly instead of triggering `render_view`'s unbounded SVG (HLR) auto-fallback — after both stages are near their limits, running that fallback in the same op could itself blow the watchdog and defeat the guarantee. This also removes an intermittent `render_view` flake in the test suite (VTK state leaking across in-process renders).

## v0.3.65

### Fixed

- **`export()` writes a single STEP part as one product, not a one-component assembly.** The build123d 0.11 `export_step` regression (gumyr/build123d#1356) raises on an import-derived solid, and the previous fallback wrapped it in a `Compound` to get through the CAF writer. But a `Compound` with one child is written as an assembly — `PRODUCT('COMPOUND')` -> child + `NEXT_ASSEMBLY_USAGE_OCCURRENCE` — so a CAD kernel (SolidWorks, Inventor) opens the file as a one-component assembly, with the body off the part origin under a nested component, importing blank in a stock document. Mesh viewers hid it by flattening product structure, and the validity gate only checked geometry, so it shipped green. `_write_step` now reconstructs a single solid (`Solid(shape.wrapped)`) and retries the CAF path — which #1356 accepts — keeping the file a single product with the body name/colour intact; the `Compound` wrap is reserved for genuine multi-solid exports, where the assembly structure is correct. The gate also warns when a single-solid export still carries `NEXT_ASSEMBLY_USAGE_OCCURRENCE`, catching a regression before it ships.

## v0.3.64

### Added

- **`suggest_spec()` — draft a `verify_spec` spec from the current shape.** Authoring a design-intent spec from scratch is the main friction in adopting `verify_spec`; `suggest_spec` removes it. It introspects the current (or named) shape with the same primitives `verify_spec` checks against — bounding box (→ `envelope_mm`), the validity gate (→ `solid`), volume, feature recognition (→ `hole` / `hole_pattern` / `boss`, de-duped so a pattern's member holes aren't also counted as standalone holes), and top-level numeric parameters — and returns `{spec, note}` where `spec` **describes what was built** (envelope/volume ±2%, parameters ±10% editable-default bands). The agent reviews/edits the detected values against the intended drawing, then passes `spec` straight to `verify_spec`. The **round-trip is guaranteed**: a drafted spec conforms on the unchanged part — hardened over two independent adversarial-review rounds against negative/near-zero/reassigned parameters, near-diameter and pattern-overlapping holes, sub-millimetre band rounding, and non-finite literals. Honestly scoped (`note`): absolute positions, countersinks (drafted as plain holes), wall thickness, and features beyond the recognizers (fillets, chamfers, pockets, ribs) are not captured. (#339)

## v0.3.63

### Added

- **`verify_spec` thin-wall checks (#352), backed by augura 0.1.6.** Wall thickness is the dominant blind spot on thin-walled parts: a rib/pocket/shell wall can be well off the drawing callout while every hole/envelope/volume check passes. Two additions close it, both at the `measured` tier via augura's BREP-exact ray query:
  - **`{kind:"wall_thickness_at", point, direction, expect_mm:[lo,hi]}`** — measures the local wall thickness along a line through the point and range-checks it (sign-invariant; a point in no wall reads UNVERIFIED, not a false FAIL). Frame-dependent like `material_at_point`.
  - **`min_wall_mm` is now a real check** — the global minimum wall thickness ≥ the value (was deferred → UNVERIFIED). Approximate on curved/large faces (sampled probe).
- Pinned away from the broken `cadquery-ocp-novtk 7.9.3.1.1` macOS wheel (no `OCP.GccEnt`) via a `[tool.uv]` constraint; `augura>=0.1.6`.

### Added

- **`verify_spec` gains a `{kind:"material_at_point", point:[x,y,z], expect:"solid"|"void"}` feature** (#351). Some features are invisible to the recognizers: a cylinder or profile **trimmed by an intersecting curved surface** (a pocket cut into a curved rim, a lobe blended onto one) leaves a *partial* cylindrical face, and `find_holes`/`find_bosses` only accept full 360° cylinders — deliberately, since loosening that gate would misread ordinary fillets as holes/bosses. Instead of extending face recognition, this check asks the kernel one declarative question — *is this point inside the solid?* (`shape.is_inside`, `measured` tier) — which is exactly enough to disambiguate an **add-vs-remove** feature (boss vs pocket): pick a point solid under one reading and void under the other. Guards: a 2D sketch → UNVERIFIED (not a misleading FAIL); a `void` assertion at a point outside the bounding box is flagged vacuous. **Frame-dependent** (unlike every other feature check, which is frame-independent): the point is an absolute coordinate in the part's own frame — reliable for same-session self-verification, not portable across a repositioned part.

## v0.3.62

### Added

- **`find_countersinks()` — recognise conical countersinks**, the feature `find_holes` reports only as a plain opening. A countersink is detected as an internal `CONE` face that flares from a drilled bore (minor circular edge) out to a larger opening (major circle) and is **coaxial with a `CYLINDER` of the drill radius** — which excludes drill-point cones (a single circle + apex) and external edge chamfers (no coaxial bore). Returns `{count, countersinks: [{location, axis (into the part), major_diameter, drill_diameter, included_angle (e.g. 82/90/100/120°; near-flat cones above 160° are rejected as drafts), depth}]}`. First **in-house, Apache-licensed** recognizer (build123d/OCP only, in `tools/recognizers/`) — kept self-contained so it can be repatriated into a shared permissive recognition package later; build123d ships `CounterSinkHole` to build them but no recognizer for them. (#349-adjacent)
- **`verify_spec` gains a `{kind:"countersink", count, major_diameter_mm, drill_diameter_mm, included_angle_deg, depth_mm}` feature** (any subset), wiring the new recognizer into the conformance gate so countersinks are checkable requested-vs-built, not just discoverable.

## v0.3.61

### Changed

- **`design_audit()` now classifies *why* a perturbation failed instead of calling everything `brittle`.** A field report from a real CADGenBench run (gpt-5.5, 30–70-parameter programs) found that `brittle := any perturbation fails to rebuild OR fails the gate` conflated four very different outcomes — and **0 of 14** `brittle` flags were genuine fragility; the rest were slow rebuilds, coupled features, and measured selector anchors. Each parameter now carries a **`verdict`** and a one-line **`reason`**: only `rebuilt=true & gate=FAIL` (or a clear can't-form rebuild error) is **`brittle`**; an `ExecutionTimeout` (or a gate crash) is **`inconclusive`** (not decidable, not fragile); a failure inside a dependent feature (fillet/chamfer/shell/offset) is **`coupling`**; and a failure that breaks a geometry selection ("found 0" / "expected exactly one") is **`not_a_design_parameter`**. `coupling` and `not_a_design_parameter` are **ambiguous** (a coupling error can also be a genuinely fragile feature-dimension parameter; a selector failure can be real degeneracy), so `summary` also reports **`needs_review` = brittle + coupling + not_a_design_parameter** — read that, not `brittle` alone; `brittle == 0` is not "all good". `summary` reports the five verdict buckets + `needs_review`; the per-parameter `brittle` boolean is retained for compatibility. This turns a report that was mostly false positives on real programs into an honest, actionable one. (#341, from the cadgenbench-build123d field report)

### Added

- **`verify_spec()` — "did I build what was requested?" conformance gate.** `validate()` proves a solid is *valid*; `verify_spec()` proves it matches a declared **design-intent spec** — the loop nothing else closes (a part can pass every existing check and still be missing a hole or have the bolt circle at the wrong PCD; geometric-agreement scores mask exactly this, Arko-T §5.5). Given a spec (inline JSON or a `.json` path) with `envelope_mm`, `solid {count, valid}`, `volume_mm3`, `features` (`hole` — incl. `depth_mm`/`through`/`counterbore`/`spotface`; `hole_pattern` — `bolt_circle` or `linear_array`; `boss`), and `parameters` (top-level numeric ranges), it checks each requirement against the actual geometry using the existing validity gate / `measure` / feature recognition / parameter extraction, and returns a report where **every line carries its evidence tier** (`measured` > `structural` > `recognised`) and a `PASS`/`FAIL`/`UNVERIFIED` status. `conforms` = no FAILs **and at least one requirement was actually checked** (a spec that verifies nothing — every key unrecognised, deferred, or unverifiable — reports `conforms:false` with a warning, never a vacuous true); the summary carries a `checked` count. **UNVERIFIED requirements are never counted as met** — a requested feature type we don't recognise, a deferred check (`min_wall_mm`), or a declared-unverifiable `target` (e.g. fatigue, needing a solver) is surfaced honestly rather than silently passed or falsely failed. A malformed spec (e.g. an envelope axis as a scalar, `features` as an object) returns a clean structured error naming the bad field rather than crashing. Dimensions match within `max(0.1 mm, 1%)`; counts exact. Because a spec is a reusable contract, re-running `verify_spec()` after any edit is a **regression/acceptance gate** that catches collateral breakage (a boolean that dropped a hole, an edit that pierced a wall). The tool structurally cannot report "the design is correct" — it hands back tiered, bounded evidence and states it is not a certification. Composes existing checkers only (no new geometry code, no subprocess, no new dependency). Synthesises Arko-T's design-state (feature-realization, rec #3) with an evidence-honesty discipline, on build123d-mcp's B-rep validity depth. (#335, see `docs/design-conformance-proposal.md`)

## v0.3.60

### Added

- **`design_audit()` — audit the session program as a *design*, not just a shape.** Every other tool inspects the executed geometry `g` (`validate` proves it's a valid shape, `legacy shape comparison` measures a change); none inspects the *design* `z` — the named parameters — that produced it. Following Arko-T (arXiv:2606.30429, "a design to edit, not a shape to render"), this surfaces the program's top-level numeric parameters (Θ) and, for each, rebuilds the whole program with the value nudged ±ε (default ±10%) and re-runs the existing validity gate. A parameter is flagged **brittle** if a small change fails to rebuild or drops the solid below the gate — the thin-wall / coordinate-reasoning failure mode where a valid *shape* is not a robust *design* (Arko-T §5.5/§6), caught structurally rather than by luck. Returns per-parameter perturbation results (`delta_pct`, `passes_gate`, `volume_delta_pct`, failure `reasons`) plus a baseline and summary; a program with no named parameters gets an advisory to hoist its inline magic constants into a parameter block (§4.3), and a parameter reassigned at the top level is flagged inconclusive rather than falsely passed. Brittleness is judged purely by the validity gate, so a large but still-valid change (e.g. a *count* parameter that adds holes) is not flagged — its volume delta is reported as information; the live session is read-only throughout. Because a rebuild — or the gate's mesh tessellation — can enter an un-interruptible native OCC call that no in-worker SIGALRM can stop, the whole rebuild+gate loop runs **out of process, hard-bounded by the op budget** (matching `export`/`legacy shape comparison`/`render_view`, so it can never SIGKILL the worker), persisting results incrementally so a kill still yields a salvaged partial report; on hosts that block child processes it degrades to an in-process (SIGALRM-bounded) run, and a `max_params` cap bounds the parameter count. Shipped with companion **design-state authoring guidance** (Arko-T §4.3): an "Author for editability" section in the b123d-modeling skill and `default_prompt.md`, and a runnable **design-state authoring** exemplar in the `build123d://quickref` resource (named parameter block with units, base → secondary → finishing construction order) — previously the quickref taught only inline-literal snippets. (#330)
- **Live session viewer over a Unix domain socket (`--viewer-socket PATH`).** Optionally stream the session's geometry to an interactive 3D viewer so a human can watch and rotate the model while an agent drives the MCP, instead of only seeing fixed-viewpoint `render_view` PNGs. When the flag (or `BUILD123D_VIEWER_SOCKET`) is set, the server binds a UDS and, after each geometry-mutating tool (`execute`, `reset`, `restore_snapshot`, `import_cad_file`, `load_part`), broadcasts the **changed** shapes as glTF-binary (glb) to connected viewer clients. The publisher runs on a background daemon thread in the server process and never blocks the agent path: it pays nothing while no viewer is attached (no tessellation, no worker round-trip), tessellates only identity-changed shapes via the existing hard-bounded out-of-process path, and a slow client is throttled (bounded per-client buffers, drop-oldest) rather than the producer. A viewer attaching mid-session gets `HELLO` + a full-scene dump; a worker restart emits `RESET`. The glb encoder is a small self-contained glTF 2.0 writer, so there is **no new dependency** and no OCC/VTK in the encode step. The socket is created mode 0600 and lives outside the sandboxed `execute()` worker. Wire protocol, usage, and a dependency-free reference consumer (`examples/live_viewer_client.py`) are documented in `docs/live-viewer.md`. POSIX only.

## v0.3.59

### Added

- **`legacy shape comparison` now localizes WHERE the geometry changed, with an exact magnitude.** It kept volume/bbox/topology/center deltas — useful totals, but they never said *where* an edit landed or by how much the surface actually moved, so verifying "raise this block 10 mm" or "chamfer→fillet r3" against an imported reference was guesswork. `legacy shape comparison` now adds a bounded surface diff: a mesh nearest-neighbour pass (both shapes tessellated at a **shared deflection**, with an auto-scaled noise floor so a same-geometry re-export reads ~0 instead of a fabricated multi-mm "change") **locates** the changed region(s), then an **exact B-rep boolean clipped to that region** reports the true surface displacement and exact added/removed **volume** — no flat-face vertex-NN inflation. Output gains `max_deviation` (largest real change), `changed`/`regions` (per-region centroid/bbox + `added_volume`/`removed_volume`), `magnitude_method` (`exact_boolean` = exact displacement *and* volumes; `exact_volume_mesh_displacement` = exact volumes with a mesh-estimated displacement, e.g. a cut/flush-fill whose surface barely moves; `mesh_estimate` = boolean skipped/failed), `unchanged_elsewhere`, and `warnings`. For editing this is **model↔input verification, not a score**. (#313)
- The exact boolean is **hard-bounded**: it tessellates and runs out of process under a budget derived from the exec timeout (matching the worker op budget, so it can't outlive — and SIGKILL — the worker), with an in-process mesh-only fallback on hosts that block child processes. Clipping to the located region keeps it in budget even on a 13 MB part (full boolean >2 min → located+clipped ≈ 88 s); a large/spread edit (clip box >150 mm) skips straight to the flagged mesh estimate, and a mid-run timeout **salvages** the already-computed mesh result rather than discarding everything. A genuinely blind case — a **tangential** move (sliding a hole) or a sub-resolution edit on a very large part — detects no region and emits a warning, so `unchanged_elsewhere` is never mistaken for a guarantee.
- Adds `scipy` as an explicit runtime dependency (`cKDTree` for the nearest-neighbour surface pass).

## v0.3.58

### Added

- **`locate_gate_defects()` — report WHERE a solid fails the validity gate, with 3D coordinates.** `validate()`/`export()` say *what* is wrong ("1 non-manifold edge", "BRepCheck failed") but never *where*, so an agent repairs blind — chamfer here, sew there — burning 50-70 `execute()` calls per fixture (it hit ~29/81 benchmark runs). This returns a per-defect list with real model coordinates and B-rep identity: `brep_invalid_face` (face index + center + BRepCheck status, e.g. an unorientable BSpline), `open_edge` / `nonmanifold_edge` (B-rep edge midpoint + incident-face count), and the mesh self-touches a CAD scorer rejects — `mesh_nonmanifold_edge` (edge midpoint) and `mesh_nonmanifold_vertex` (corner-to-corner touch point, #298) — each with a generic repair hint. An empty list means the part passes the structural checks. The B-rep checks cover every solid of a multi-solid compound (not just the first), matching the gate, so a defect on a later body is never reported as a false "clean". The mesh check tessellates (un-interruptible `BRepMesh`), so — like the export gate and `render_view` — it runs **out of process, hard-bounded by the op budget** (with an in-process fallback on hosts that block child-process creation), and a part too large to mesh-check in budget returns a clean error rather than SIGKILLing the session.
- **Quick reference now advertises build123d 0.11 features (version-gated).** The `build123d://quickref` resource gains a "New in 0.11" section — `ConvexPolyhedron` (solid convex hull), `BSpline` (exact spline edge from control points + knots), and `ConstrainedArcs`/`ConstrainedLines` (constraint-solved sketch geometry), plus pointers to single-line engraving fonts, conic-section arcs, and broader intersection support. The section (and its runnable examples) is shown and tested **only when the installed build123d is ≥ 0.11**, so 0.10 sessions never see APIs they can't call. Gating keys off the version already reported in the resource banner.

### Fixed

- **`export()` no longer fails to write STEP on build123d 0.11.0.** build123d 0.11.0's high-level `export_step` (the `STEPCAFControl_Writer` path) raises `RuntimeError: Failed to write STEP file` on many imported-STEP-derived solids that 0.10.0 wrote fine — `uvx build123d-mcp@latest` picked up 0.11.0 and the failure hit ~38% of editing-fixture benchmark runs (where the agent imports a STEP and exports the valid edited solid), wasting large amounts of the refinement budget and sometimes leaving no output on disk. `export()` now falls back to the basic `STEPControl_Writer`, which writes the same geometry (it only drops CAF labels/colours, which don't affect validity, downstream booleans, or CAD scoring); the geometry round-trips identically. A clear combined error is raised only if both writers fail.
- **`find_hole_patterns()` no longer crashes on unrecognised pattern types.** The wrapper special-cased `BoltCircle` and assumed every other pattern was a `LinearArray`, reaching for `.pitch`/`.direction`. A `build123d_drafting` that returns a `RectGrid` (rectangular hole grid) tripped `AttributeError: 'RectGrid' object has no attribute 'pitch'`, so the agent got no bolt-pattern confirmation at all (seen across benchmark runs). `LinearArray` is now matched explicitly and any other pattern type is tagged by its (snake-cased) class name and serialised generically via its dataclass fields (with `default=str` so a non-JSON field can't crash it) — forward-compatible with new pattern types.
- **`render_view()` can no longer SIGKILL the session by timing out in tessellation.** `render_view` tessellated the shape in-worker via OCC `BRepMesh` — an un-interruptible native call that on a complex part (e.g. a 243 mm / 879-face benchmark solid took >90 s) blows the 120 s op-timeout, so the parent kills the worker and destroys all session state (variables, named objects, snapshots). It hit ~17/81 benchmark runs, wiping the agent's in-progress work. Tessellation now runs **out of process** (`build123d_mcp._tessellate_subprocess` via `subprocess.run` — the worker is a daemon, so `multiprocessing` isolation is unavailable), hard-bounded by a 75 s budget safely under the op-timeout: on overrun the child is killed and a clean error is returned (*"too complex at this quality; try standard / fewer objects"*) with the worker and session intact. Normal renders are unchanged.

## v0.3.57

### Changed

- **Support build123d 0.11 (in addition to 0.10).** The dependency range is now `build123d>=0.10,<0.12`, and CI runs the full test suite against both 0.10 and 0.11 on Linux/macOS/Windows. 0.11 switched build123d's OCP backend to `cadquery-ocp-novtk`, which no longer pulls VTK transitively; since `render_view` drives VTK directly, `vtk` is now declared as an explicit dependency (harmless on 0.10, where `cadquery-ocp` already provides it). Also bumps the floor of the bundled `augura` printability analyzer to `>=0.1.5`, the first release that allows build123d 0.11.
- **Support Python 3.13 and 3.14.** `requires-python` is now `>=3.11,<3.15`. The previous 3.12 cap was a stale assumption that VTK shipped no cp313 wheels — current `vtk` (9.6.2) ships cp313 and cp314 wheels, so the lock now uses it. CI exercises the full suite (incl. the VTK render path) on 3.12/3.13/3.14 for build123d 0.11; build123d 0.10 stays tested at 3.12 (it caps at <3.14). `--python 3.12` remains the recommended default in the README launch examples.

### Fixed

- **Export validity gate now detects non-manifold *vertices*.** The mesh gate checked non-manifold *edges* (shared by >2 faces) and open edges, but missed non-manifold *vertices* — a point where ≥2 surface sheets meet (e.g. two bodies touching corner-to-corner). Such a part is edge-manifold and watertight yet not a 2-manifold surface, which a CAD scorer rejects, so the gate gave a false PASS. The exact check now reports `mesh_nonmanifold_vertices`, computed on a coordinate-welded mesh (seam-safe — so poles/seams of curved solids don't false-positive) by verifying each vertex's incident triangles form a single connected fan. Runs both in-process and in the export subprocess. Caught a real defect (a benchmark cover scored zero by the official gate for exactly this) that previously shipped. (#298)

## v0.3.56

### Fixed

- **Export gate now mesh-checks large/complex parts instead of skipping them.** v0.3.55's mesh check is wall-clock-bounded and returns `mesh_check="skipped"` (B-rep checks only) when a part is too large to tessellate-and-stitch in-process within the worker timeout — so a big invalid part could ship its mesh defect undetected. The dominant cost is OCC `BRepMesh`, an un-interruptible native call an in-process budget can't stop. `export()` now, *only when the in-process check skips*, retries the mesh check in a **separate process bounded by a hard `subprocess` timeout** (sized from `--exec-timeout`): a large part gets a generous budget and is actually checked, an over-budget part is killed cleanly (the worker is never blocked), and small exports pay no subprocess cost. Catches real defects on parts the in-process gate had skipped. (#294)
- **Conformal-stitch mesh check is now fast enough for the largest parts.** The stitch's dominant cost was not the union-find (as expected) but the Python-side iteration of OCC's edge→face ancestor lists (`TopTools_ListOfShape`), which is pathologically slow — ~23 s per rung for a few thousand edges on an 18 MB part, and roughly constant across deflection-ladder rungs. The edge→face adjacency is now built by walking faces' edges with `TopExp_Explorer` (identical adjacency, C-speed), cutting the full exact check on that part from ~150 s to ~18 s. With the stitch fast, the open-edge ladder's triangle ceiling is lifted in the no-time-deadline (export subprocess) path so the finest (`/32`, 500k+ triangle) rung actually runs — letting very large parts that previously timed out be mesh-checked and their open-boundary defects caught out-of-process. Speed-only, behavior-preserving: byte-identical verdicts on the corpus and clean solids; zero false positives across the 76 valid v0352 outputs. (#294)

## v0.3.55

### Fixed

- **Export validity gate now detects mesh non-closure (open edges) and faces that fail tessellation.** The gate previously verified well-formedness, the B-rep edge-face map, and mesh non-manifold edges, but a solid can be a valid B-rep with a matched edge map yet still tessellate to a boundary that is not watertight — a non-conformal face junction the edge map does not see, or a face OCC cannot mesh at all — which a CAD scorer rejects. The exact (export) mesh check now also reports `mesh_open_edges` (tessellated-boundary open edges) and `untriangulated_faces` (faces that failed to mesh), computed by a seam-aware conformal stitch — per-face triangulations merged by topology across shared edges, periodic seams, and B-rep vertices — run over a deflection ladder (a valid periodic/curved seam that reads open at one tessellation density closes at a finer one, while a genuine gap stays open at every density). The ladder is triangle-count-budgeted with the same fast-check fallback as the non-manifold check. The exact check and the fast fallback share one wall-clock budget (kept under the minimum export op timeout), and `export()` now sizes its worker op-budget from `--exec-timeout`, so the strengthened gate can never run past the timeout and kill the session — a part too large to analyse in budget degrades to the cheaper fast / B-rep checks (reported via `mesh_check` and a warning), never to a false FAIL of a valid part.

## v0.3.54 — 2026-06-22

### Features

- **`--no-sandbox` flag (`BUILD123D_NO_SANDBOX`).** Disables all `execute()` sandbox layers — the AST check is skipped and user code runs with unrestricted builtins (`open`/`eval`/`exec`/`__import__`). For trusted, isolated environments only (e.g. a benchmark harness); never expose to untrusted input. The exec timeout is unaffected (use `--exec-timeout`).

### Fixed

- **`hasattr()` is no longer blocked in `execute()`.** It returns only a `bool` and cannot *return* an object, so — unlike `getattr`/`vars` — it can't reach `__class__`/`__subclasses__` to escape the sandbox. Blocking it forced agents into try/except rewrites for ordinary build123d introspection (e.g. `hasattr(part, 'solids')`). `getattr`/`vars` stay blocked (they remain genuine dunder-bypass vectors; use `--no-sandbox` if you need them). (#265)
- **Blocked-call errors no longer emit a misleading "Import blocked" hint.** A `Call to 'x' is not allowed` / dunder-access rejection matched the import-error hint rule, telling the agent to fix a nonexistent import. Call/attribute blocks now get a call-specific hint and a distinct `call_blocked` classification. (#265)

## v0.3.53 — 2026-06-22

### Fixed

- **Export gate validates the written-and-reimported STEP, not the in-memory shape.** `export()`'s validity gate ran on the in-memory shape, but a CAD scorer re-imports the written file — and serialization can degrade a shape that passed in memory (drop a solid, break BRep validity), giving a false PASS while shipping an invalid file. Verified on the sweep corpus: a shape with a solid that passed the gate re-imported as zero solids; another valid-in-memory BRep was invalid in the file — both shipped with a clean gate. The gate now re-imports the just-written STEP and validates that artifact, warning if it can't be re-imported. (#284)

## v0.3.52 — 2026-06-21

### Fixed

- **Validity gate ignores free wire edges (PMI annotation curves).** Edges with no incident face — leader/dimension curves carried by an imported STEP, or stray construction geometry — were counted as open boundaries, false-FAILing clean watertight solids imported from PMI-annotated CAD. Only one-face edges are genuine open boundaries now. (#279)
- **Accurate topology-stitch mesh non-manifold check at export.** The mesh check welded per-face tessellation samples by rounded coordinate; at that tolerance's rounding boundary it could both miss real non-manifold defects and false-flag valid solids (verified against a CAD-scorer corpus: 2 missed, 1 false-flagged). `export()` now uses a tolerance-free check that stitches the per-face triangulations into one conformal mesh by topology (globally consistent winding, shared-edge node-index union-find, degenerate-edge BREP-vertex merge, opposite-winding flap cancellation), matching the scorer's gate exactly. It is triangle-count-budgeted with fallback to the fast check, so interactive `validate()` stays fast; a `mesh_check` field records which ran. (#281, #282)

## v0.3.51 — 2026-06-19

### Features

- **New `validate()` tool — pre-export validity gate.** Reports a `PASS`/`FAIL` verdict plus JSON (`passes_gate`, `n_solids`, `volume`, `watertight_manifold`, `open_edges`, `nonmanifold_edges`, `mesh_nonmanifold_edges`, `brep_valid`, `reasons`, `warnings`) for whether a shape would pass a CAD validity gate. CAD scorers (e.g. CADGenBench) zero any submission that isn't a well-formed, watertight, manifold solid regardless of how close the geometry is, and `measure()` only reports counts/volume — so an agent could build a non-manifold or open solid, "verify" it with `measure()`, and ship a zero with full confidence. `validate()` closes that gap with actionable `reasons` (leftover 2D sketch, open shell, un-fused compound, self-touching faces). The modeling skill now mandates it before export, and `export()` re-runs the gate on 3D output and warns when the written STEP/STL would be rejected. (#276)

### Fixed

- **Validity gate no longer relies on build123d's `is_manifold`**, which false-negates on closed solids imported from STEP (verified on NIST CAD models — a single closed shell with zero open edges still reported `is_manifold=False`). Watertightness/manifoldness is now judged by the edge→face map (every non-degenerate edge shared by exactly two faces) — a gate that false-FAILed valid imported solids would train agents to ignore it. (#277)
- **Mesh-level non-manifold detection** catches self-touching / coincident-face solids that are watertight and BRepCheck-valid but whose tessellated mesh has an edge shared by more than two triangles — the dominant invalid-but-watertight failure mode. Welds per-face tessellation samples first; verified zero false positives on curved and real CAD geometry. (#278)

## v0.3.50 — 2026-06-14

### Features

- **HTTP / ASGI streamable-http transport.** `--transport http` (with `--host` / `--port`, and `BUILD123D_TRANSPORT` / `BUILD123D_HOST` / `BUILD123D_PORT` env overrides) serves the MCP server over HTTP; `http_app()` exposes the FastMCP ASGI app for embedding in an external ASGI application. Per-request session isolation via a `contextvars`-based resolver lets a host run a separate `WorkerSession` per `(user, project)`. Default stdio behaviour is unchanged. (#268, #272)
- **Per-worker resource limits.** `--memory-limit-mb` (`RLIMIT_DATA`) and `--cpu-limit-s` (`RLIMIT_CPU`) bound a worker's memory and CPU (POSIX; no-op with a warning on macOS/Windows). Plus a configurable per-tenant filesystem root for multi-tenant hosting. (#268, #273)

### Dependencies

- `mcp>=1.9` (for `streamable_http_app()`); `uvicorn` added as the `[http]` optional extra. `build123d-drafting-helpers>=0.10.0`. `draftwright` added to the sandbox import allowlist (bring-your-own AGPL drawing engine). (#270, #271)

## v0.3.49 — 2026-06-12

### Features

- **Guidance refresh for build123d-drafting-helpers v0.7.0** (#264 follow-up):
  the `b123d-drawing` skill and drafting cookbook no longer tell the agent to
  clear prismatic auto-annotations and hand-place dimensions — `make_drawing`
  now emits grouped hole callouts, bolt-circle/array patterns, centre marks,
  baseline location dims, and automatic sections itself; the hole-table recipe
  demonstrates `find_holes` instead of hand-rolled face scans. Dependency
  floor raised to `build123d-drafting-helpers>=0.7.0`.
- **`find_hole_patterns` tool** — bolt-circle / linear-array recognition over
  the hole records (`{type, holes, center/diameter | pitch/direction}`).
- **`find_holes` / `find_bosses` tools** — feature recognition on session objects via build123d-drafting-helpers ≥ 0.6.0 (#264). Coaxial internal cylinders are grouped into one record per drilled hole (drill + counterbore + spotface; keyway-split and crossing-hole-interrupted bores count once) with axis, opening location, diameter, depth, and bottom classification (`through` / `flat` / `drill_point` / `unknown`); `find_bosses` reports external segments with height. Replaces the hand-rolled `BRepAdaptor_Surface` hole detection that dominated the NIST CTC-02 benchmark session.

## v0.3.48 — 2026-06-11

### Features

- **`save_json(name, obj)` sandbox helper** — the sanctioned structured-output channel for `execute()` (#259). JSON-serializes analysis data (face inventories, hole tables, section data) to a per-process server scratch dir with a validated stem and 10 MB cap, returning the path for the caller to read back. `open()`/`os` remain blocked.
- **`build123d://drafting-api` MCP resource** — API reference for build123d-drafting-helpers generated from the installed library with `inspect`, so signatures never drift across releases (#260). Pointed to from the drawing skill.
- **`suggest_view_layout` now reports per-view `free_space` bands** — the empty rectangle outside each view edge, clipped against neighbouring views, the title block, and the page margins, so agents can budget dimension tiers before placing annotations (#261).

### Fixed

- **`save_drawing_annotations` no longer writes an empty sidecar** when the session has no registered annotations (e.g. the drawing was built by a standalone regeneration script) — it returns a warning explaining where the annotations live instead (#258). Path validation still runs first, so invalid destinations fail loudly regardless.

### Documentation

- Drawing skill: sidecar limitation for script-built drawings, prismatic-part caveat on `make_drawing`'s automatic annotations, and a pointer to `build123d://drafting-api`.

---

## v0.3.47 — 2026-06-11

### Fixed

- **`render_view` azimuth/elevation now respect the view's up vector.** The camera-orbit math previously assumed Z-up for every direction preset, so `azimuth`/`elevation` produced wrong rotations on the top view. Both rotations now use Rodrigues' formula about the correct axes (up for azimuth, camera-right for elevation, mirroring VTK's `Azimuth()`/`Elevation()`), with the up vector carried along. Z-up views (front/side/iso) are bit-for-bit unchanged. (#222, #249)

### Changed

- **Removed the deprecated `interference` tool.** `clearance()` is the replacement and reports strictly more (status, containment, overlap volumes). Breaking only for clients still calling `interference`. (#217, #251, #253)
- **`render_view`'s docstring trimmed ~220 words** to cut per-request token cost; all parameter documentation retained. (#217, #251)

### Internal

- **Worker ops are now a single table.** The dispatch if-chain and ~28 hand-written `WorkerSession` proxy methods collapsed into one `_OPS` table populated by `@_op`-decorated typed stub methods — one definition site per op (signature, timeout, worker handler together) with full mypy/IDE signatures preserved. New tests pin that every op is reachable and that stub defaults match the tool-function defaults. (#220, #252)
- Deduplicated the syntax-excerpt and clip-plane-split logic. (#221, #250)

### Documentation

- README's Tools section now lists all 31 registered tools (the drawing-tooling and printability families were missing); the drawing skill's Verify step covers `save_drawing_annotations` + `inspect_drawing`. (#255)

---

## v0.3.46 — 2026-06-10

### Features

- **`--in-process` mode for MCP hosts that block subprocess creation.** Under some sandboxed hosts (reported with Codex desktop on Windows, #143) the worker subprocess never starts and every `execute()` fails. `--in-process` / `BUILD123D_IN_PROCESS=1` runs the CAD session inside the server process with the full tool surface. Trade-offs, stated plainly: no crash containment and no execution timeouts on Windows. The worker-startup failure message now reports the worker's exit code and points at this flag. (#143, #248)

---

## v0.3.45 — 2026-06-10

### Features

- **New `b123d-modeling` skill** — the full build-from-drawing/spec workflow (spec extraction, incremental build, numeric-then-visual verification, snapshots, heavy-build escape hatch, finish/export). Installable via `install_skill(skill="modeling")` for Claude Code, Cursor, Windsurf, or AGENTS.md, and readable as the `build123d://skill/modeling` resource. (#233)
- **Server now ships MCP `instructions`** telling clients to use these tools for any task that builds, modifies, measures, or renders 3D geometry — fixes agents ignoring the server when tool schemas are deferred and only the name + instructions are visible. (#233)
- **`measure()` reports mass and physical inertia.** Pass `density` (g/cm³) or a `material` preset (steel, stainless, aluminum/6061, brass, copper, titanium, abs, pla, petg, nylon) to get `mass_g` and the inertia tensor scaled to true mass moments; the new `inertia_units` field disambiguates g·mm² vs the volume-inertia default. (#237, #243)
- **`find_edges()` session helper** — `find_edges(shape, geom="circle", radius=4.25, at_z=10.2)` selects fillet/chamfer edges on turned parts without hand-rolled filtering, returns a ShapeList that feeds straight into `fillet()`, and prints the match count, radii, and Z levels. (#239, #245)
- **`export()` echoes a final sanity line** — volume/bbox/face count of the written solid (bbox/edge count for 2D), so the usually-last tool call confirms the right, non-degenerate object landed in the file. (#241, #244)
- **Companion packages are discoverable**: `version()` lists `bd_warehouse` and `augura`, and `workflow_hints()` states bd_warehouse ships with the server — agents stop hand-rolling threads, fasteners, and gears. (#240, #244)

### Fixed

- **False "volume ≈ 0 — degenerate" warning when a sketch was left over.** An explicit `show()`/`annotate()` registration now wins `current_shape` over the post-exec variable scan (which iterated an unordered set and could land on the revolve's leftover sketch), and also over a stale `result` variable from an earlier call. Live 2D/1D geometry gets a "no solid volume" note instead of the failed-boolean warning, and the remaining scan is deterministic. (#236, #242)
- **`measure()` face inventory cut to signal.** Identical faces collapse into one entry with a `count` (`4× Ø6.6 THRU` → one cylinder entry, count 4) and non-analytic sliver faces (thread fades) fold into a single summary line; analytic faces keep diameters/axes verbatim. An 82-face thread part drops from ~40 noise lines to a handful. (#238, #243)
- **Modeling skill no longer uses maintainer-specific `[SEND:]`/`[ASK:]` markers** — instructions are spelled out in plain English so the skill works on any client; a regression test keeps shipped skills marker-free. (#246)

### Documentation

- Modeling skill Step 6 hands off to estampo when the project slices with it (`estampo.toml` present): update the `[[parts]]` entry, seed overrides from the printability report, run `estampo run`. (#234)

### Dependencies

- augura floor raised to 0.1.3. (#235, #247)

---

## v0.3.44 — 2026-06-10

### Fixed

- **Heavy imports no longer hit a fixed 60 s session-fatal timeout.** `import_cad_file` and `load_part` now run under `max(default, exec_timeout)`, so the default budget rises to 120 s and the existing `--exec-timeout` / `BUILD123D_EXEC_TIMEOUT` knob covers threaded STEP files and heavy library parts (threads, gears). Previously one slow import SIGKILLed the worker and destroyed every shape, named object, and snapshot. (#229, #231)
- **`suggest_view_layout` works without a session object.** New optional `extents=[x, y, z]` (+ `centroid`) computes the layout from raw bounding-box sizes — the page math never needed live geometry, so a failed import no longer takes the layout tool down with it. The drawing skill's manual pipeline documents the fallback. (#229, #231)
- **Drawing skill no longer collides with an existing `scripts/drawings.py`.** Step 4 now tells the agent to pick a non-colliding path such as `scripts/<part>_drawing.py` when a conflicting name exists, and the Cursor rules glob covers the alternative. (#230, #231)

---

## v0.3.43 — 2026-06-10

### Dependencies

- **build123d-drafting-helpers floor raised to 0.4.2.** The drawing skill relies on `choose_scale()` for page/scale selection and on `view_annotation_overlap` lint results; 0.4.2 adds ISO 5455 enlargement scales (10:1, 5:1) so small precision parts get legible drawings, and stops the overlap lint false-positiving on centrelines and witness lines. (#232)

---

## v0.3.42 — 2026-06-09

### Documentation

- **MCP client config examples fixed for recent uv.** `uv tool run --upgrade` is ignored by recent uv (≥ ~0.9) and warns on every launch, leaving clients silently pinned to uv's cached version. All five client examples now use the `@latest` specifier (`uv tool run --python 3.12 build123d-mcp@latest`), which re-resolves to the latest release per launch. If your MCP JSON still passes `--upgrade`, swap it for `@latest`. This release also refreshes the PyPI project page, which carried the old advice. (#228)

---

## v0.3.41 — 2026-06-09

### Features

- **New `analyze_printability` tool** — FDM printability analysis via augura (BREP-exact): overhangs, manifold/watertight, tip-over risk, brim/raft need, minimum vertical feature (→ max layer height), thin walls, and optional bed-fit against a declared build volume. Returns a plain-text summary plus a JSON report with per-finding detail. (#213)

### Fixes

- **Slow geometry queries no longer destroy the session.** `measure`, `clearance`, `cross_sections`, `legacy shape comparison`, `align_check`, `analyze_printability`, `save_snapshot`, `diff_snapshot`, `resolve`, `suggest_view_layout`, and `load_part` now get a 60 s budget (previously 10 s — a timeout SIGKILLs the worker and loses all session state). (#214, #226)
- **Worker restart errors now say that session state was lost** — every restart path (op timeout, dead-worker detection, mid-call crash) tells the client to re-run setup code instead of leaving it referencing dead object names. (#215, #226)
- **macOS VTK render subprocess guard lowered to 100 s** so it fires before the parent's 120 s poll where it applies (partial fix; #216 remains open for the in-worker path). (#226)
- **`session_state` filters the injected helpers (`annotate`, `named_face`, `set_page`, `register_centerline`) via the canonical `_INJECTED` set** instead of an accidental module-prefix match. (#219, #227)

### Documentation

- Security docs corrected: the `inspect` allowlist no longer claims it "cannot execute code" (introspection chains through `getmembers()` are an accepted known limit), and the README/CLAUDE.md now state explicitly that `--library` part files are trusted input. (#224, #225, #227)

---

## v0.3.40 — 2026-06-09

### Features

- **`execute()` now appends a session objects summary** to every successful result, e.g. `Session objects: part (Solid, 14 faces), sketch (Sketch)`. LLM agents no longer need a separate `session_state()` call to know what named shapes exist. (#206)

### Fixes

- **Suppress VTK Cocoa warning spam on macOS** — `GlobalWarningDisplayOff()` is now called before the first VTK object is created, silencing "Failed to get alpha color buffer size" noise that escaped stderr redirection. Scoped to macOS only; Linux retains full VTK diagnostic output. (#208)

### Refactoring

- **`server.py` split into focused modules** (#183):
  - CLI/startup logic (`main()`, `install-skill` subcommand) extracted into `build123d_mcp/cli.py`
  - Render result-marshalling (tempfile, `ImageContent`, `[SEND:]` markers) extracted into `tools/_marshal.py`
  - `server.py` is now registration-only (~650 lines, down from ~890)

---

## v0.3.39 — 2026-06-08

### Security

- **Hardening pass over the execution sandbox and file I/O (audit issues #179–#189).**
  - `resolve()` routes its selector through the `execute()` sandbox (AST allowlist +
    restricted builtins), closing an `eval` escape. (#186)
  - The dunder-attribute block stays active under `--allow-all-imports`. (#187)
  - State-dependent tools (`align_check`, `resolve`, `script`, `session_state`,
    `suggest_view_layout`) route through the worker so they see real session state,
    with a production-boundary coverage guard. (#179, #182)
  - File writes and reads — including `.dims.json` sidecars — are constrained to the
    allowed roots. (#180, #188)
  - Oversized SVG/CAD inputs and extreme raster widths are rejected before the
    expensive work; SVG parsing is hardened against XML entity-expansion
    ("billion laughs") via `defusedxml`. (#189)

### Changed

- **Adopted Ruff** for formatting and linting (`F`/`I`/`UP`/`C4`), enforced in CI;
  the codebase was reformatted to match. (#185)
- `server.json` registry version is kept in sync with the package version. (#181)

### Fixed

- **macOS:** `render_view` isolates VTK rendering in a subprocess to avoid a
  window-server freeze. (#198)

### Packaging

- Added per-version Python trove classifiers (3.10–3.12). (#178)
- Use the canonical Apache-2.0 LICENSE text for reliable license detection. (#177)

## v0.3.38 — 2026-06-07

### Changed

- **`b123d-drawing` skill now defaults to saving a standalone regeneration
  script.** After generating a drawing, the agent writes a clean, committable
  `scripts/drawings/<part>.py` (via `generate_script()` for STEP inputs, or a
  hand-written rebuild + `make_drawing` for in-session objects) so drawings live
  in version control as reproducible code, not only as output artifacts — unless
  the user opts out. Restores the `scripts/drawings/` convention dropped in the
  v0.3.37 rewrite. Closes #175.

## v0.3.37 — 2026-06-07

### Changed

- **`b123d-drawing` skill now leads with `make_drawing()` / `build_drawing()`.**
  The default path is the automatic one-call pipeline; the `build_drawing()`
  builder is documented for in-place customisation (add/remove dimensions, add
  section views); the hand-built projection pipeline is retained as a clearly
  labelled fallback for cases the builder cannot express. Requires
  `build123d-drafting-helpers >= 0.4.1`.

### Build

- Bumped `build123d-drafting-helpers` floor to `>=0.4.1` (adds `make_drawing`
  object input, `build_drawing` / `Drawing` builder, and the UTF-8 script fix).

## v0.3.36 — 2026-06-05

### Added

- **Transitive-safe import checking** — pure-Python packages installed on `sys.path`
  whose full import closure lies within the security allowlist are now importable without
  `--allow-imports`. The checker walks every `.py` source file in the transitive closure
  and blocks anything that reaches `os`, `subprocess`, `socket`, etc. Closes #170.

### Fixed

- **Relative import bypass closed** — `from . import X` inside a transitively-checked
  package was previously skipped, allowing a submodule that imports `os` to slip through.
  Relative imports are now resolved to absolute names and checked recursively.
- **Parent `__init__.py` now checked** — `from mypkg.utils import X` previously only
  verified `utils.py`, not `mypkg/__init__.py`. Since `__init__.py` runs at import time
  with real builtins, a malicious parent package could bypass the sandbox. Parent packages
  are now checked before their submodules.

## v0.3.35 — 2026-06-04

### Added

- **`suggest_view_layout`** — new MCP tool that auto-calculates `VIEW_X`/`VIEW_Y`
  positions for a standard four-view third-angle engineering drawing. Returns per-view
  page positions, `look_at`, camera/up vectors, fit warnings, and a scale/page
  suggestion if the layout doesn't fit. Front/plan/side positions are exact;
  iso is an approximation (caveat documented). Closes #162.
- **`view_axes`** now returns `look_at_offset` and `helper_snippet` — the look_at
  world component per page axis and ready-to-paste coordinate helpers that incorporate
  the centroid offset. Eliminates the systematic annotation shift caused by omitting
  the look_at term. Closes #158.

### Fixed

- **`execute`** now appends `# vars: key=val, ...` to each successful execution's
  output, listing new/changed scalar variables. Makes repeated similar calls produce
  distinct output, preventing Claude Code's context compression from collapsing
  stale results into indistinguishable `<<ccr:...>>` references. Closes #161.

## v0.3.34 — 2026-06-04

### Added

- **`install_skill` MCP tool** — any MCP-capable agent (Claude Code, Codex CLI,
  Antigravity, Cursor, Windsurf) can call `install_skill(target, force=False)` to
  write the b123d-drawing workflow into the current project. Supported targets:
  `claude` (`.claude/skills/`), `agents-md` (`AGENTS.md`), `cursor`
  (`.cursor/rules/b123d-drawing.mdc`), `windsurf` (`.windsurfrules`).
- **`build123d://skill/drawing` MCP resource** — exposes the full drawing workflow
  for agents to read without installing.
- **`build123d-mcp install-skill --target <agent>`** — CLI gains `--target` flag;
  defaults to `claude` (backward-compatible).
- **`workflow_hints()`** now mentions `install_skill` and the skill resource in the
  2D drawings section.

### Fixed

- Cursor `.mdc` `globs` field was emitting an invalid YAML block list; corrected to
  a quoted comma-separated string so path scoping actually works.
- CLI `install-skill` exit logic replaced fragile `"already" in message` string-match
  with a `_dest_exists()` pre-check.
- Claude Code-specific markers (`[SEND:]`, `[ASK:]`) are stripped when writing
  `agents-md`, `cursor`, and `windsurf` targets.

## v0.3.33 — 2026-06-03

### Added

- **`build123d-mcp install-skill`** — new CLI subcommand that copies the bundled
  `b123d-drawing` Claude Code skill into `.claude/skills/b123d-drawing/` of the
  user's current project. The skill ships inside the PyPI wheel via
  `importlib.resources`; use `--force` to overwrite an existing installation.
- **`b123d-drawing` Claude Code skill** — step-by-step workflow for creating
  engineering drawings from build123d geometry (views, scale/page-size heuristic,
  annotation, lint gate, SVG/DXF/PDF export).

### Fixed

- Skill: added adaptive scale and page-size heuristic (A4 2:1 → A3 1:2 based on
  bounding box); parameterised `PAGE_W`/`PAGE_H` throughout including the PDF
  `pdf_y` formula which was previously hardcoded to A4.
- Skill: added `ExportDXF` code example, clarified `lint_drawing` is a Python
  library call not an MCP tool, added empty-compound guard after
  `project_to_viewport`, and resolved isometric camera position ambiguity.

## v0.3.32 — 2026-06-02

### Added

- **`lint_drawing(drawing_scale=...)`** (#147) — the lint tool now accepts a
  drawing scale so N:1 drawings of small parts lint cleanly. When the geometry
  was scaled up before projecting (e.g. `part.scale(5)` for a 7.5 mm feature
  drawn at 5:1), pass the same factor and the label-vs-measured check divides
  each measured length by it, so labels carry the *real* dimension instead of
  every dim tripping a false axis-swap warning. Threaded through the tool, the
  worker IPC, and both the session and SVG-sidecar lint paths; defaults to 1.0.

### Changed

- **Bumped `build123d-drafting-helpers` pin to `>=0.3.0`**, which ships the
  `drawing_scale` support above plus `set_page`/`annotate` package exports and a
  page-bounds check (#148), the stacked-dimension `annotation_overlap` fix
  (#149), and title-block page-overflow detection (#151).

### Documentation

- Cookbook (`build123d://drafting`) documents `drawing_scale` for scaled
  drawings and the matching `TitleBlock(drawing_scale=...)` printed indicator.

## v0.3.31 — 2026-06-02

### Documentation

- **Drafting guidance hardened for first-pass correctness.** `default_prompt.md`'s 2D
  section and the `build123d://drafting` cookbook now lead with the v0.2.0 helper *classes*
  (`Dimension`, `Leader`, `Centerline`, GD&T frames, `TitleBlock`) instead of the removed
  0.1.x functions / raw `ExtensionLine`, and the canonical examples were converted to match.
- **Added an engineering-drawing *conventions* section** (which views, projection angle,
  dimensioning scheme — locate each feature once, baseline vs chain, dimension to functional
  faces, hole callouts, basic dims for position tolerances) — the judgement rules the cookbook
  previously lacked.
- **Codified the gate**: build → `view_axes` → project → dimension → `annotate` → `set_page`
  → `lint_drawing()` **== 0 violations** → render → export.
- Fixed stale advice: the GD&T recipe no longer references the removed `.lines`/`.text` split;
  the hole example uses a proper `⌀` Leader callout (read from the face) instead of a
  repurposed `DimensionLine`; `set_page` margin comment and `ø`→`⌀` corrected.

## v0.3.30 — 2026-06-01

### Added

- **`version` MCP tool** now reports the server *and* its render-path dependencies
  (`build123d`, `build123d-drafting-helpers`), not just the server — "is this current?"
  usually needs all three. Computed **in-process** (pure `importlib.metadata`, same venv
  as the worker), so it answers even when the build123d worker subprocess is down — the
  stale / broken-install case the tool exists to diagnose.

### Dependencies

- **`build123d-drafting-helpers` pin bumped `>=0.1.13` → `>=0.2.0`** — the helpers are now
  native build123d `BaseSketchObject`s (the builders are classes: `Dimension`, `Leader`,
  `FeatureControlFrame`, `DatumFeature`, `DatumTarget`, `SurfaceFinish`, `HoleCallout`,
  `CompositeFeatureControlFrame`, `TitleBlock`, `Centerline`, `SafeDimension`). The drafting
  cookbook and `inspect_drawing`/`lint_drawing` examples are updated to the class API; a
  drawing now exports on a single ink layer (no `.lines`/`.text` split).
- **`lint_drawing` session-mode rewired for helpers 0.2.0.** The `*Result` dataclasses are
  gone, so it now feeds the helpers' duck-typed linter lightweight stand-ins built from the
  stored annotation metadata (`label` / `label_bbox` / `segments` / `elbow` /
  `measured_length`), borrowing the live geometry's `bounding_box`. `annotate()` captures the
  objects' `.label` (renamed from `.label_str` upstream) and precomputed `.segments`, so the
  geometry-precise interference check stays fast (no live edge re-extraction).

## v0.3.29 — 2026-06-01

### Dependencies

- **`build123d-drafting-helpers` pin bumped `>=0.1.11` → `>=0.1.13`**, picking up the
  GD&T completions: basic (theoretically-exact) dimensions (`dim_linear(basic=True)`),
  datum targets (`datum_target`), composite feature control frames
  (`composite_feature_control_frame`), hole callouts (`hole_callout` — ⌀ ⌴ ⌵ ↧),
  all-around / all-over leaders (`leader(all_around=…)`), and the
  `find_interferences(obstacles=…)` label-over-geometry check with the vertical-dim
  `label_bbox` fix. Drawing scripts run via `execute` can now use these directly.

## v0.3.28 — 2026-06-01

### Changed

- **`lint_drawing` (session mode) now delegates to the helpers** instead of
  reimplementing the geometry checks. It reconstructs `DimResult`/`CenterlineResult`
  from the session and calls `build123d_drafting.lint_drawing()` +
  `find_interferences()`, mapping each `LintIssue.code` to the violation `check`.
  Single source of truth — the duplicated label-vs-measured / overlap / centerline
  logic is gone. New geometry-precise checks (`line_pierces_label`, `redundant_lines`,
  `labels_overlap`) are now surfaced through the MCP tool for the first time. The
  **leader check is also delegated** — reconstructed from the stored `label_bbox`
  (which fixes a latent bug: the old whole-leader-bbox check always contained the
  elbow, so it could false-fire on every leader). Only the per-edge page-bounds check
  stays MCP-native.
- **SVG-mode check re-purposed** `text_no_fill` → **`native_svg_text`**: build123d
  renders text as glyph *paths*, never `<text>`, so any `<text>` in an exported SVG
  means it won't survive a DXF export / won't scale — flagged regardless of fill.

### Dependencies

- **`build123d-drafting-helpers` pin bumped `>=0.1.7` → `>=0.1.11`**, picking up the
  `surface_finish_mark` ISO-1302 fix, `add_to_layers()` SVG routing, `find_interferences()`
  geometry-precise collision detection, `draft_preset()`, `LintIssue.code`, and
  `LeaderResult.label_bbox`.

## v0.3.27 — 2026-05-31

### Documentation

- **GD&T drafting recipe**: the drafting cookbook now documents `feature_control_frame()`, `datum_feature()`, and `surface_finish_mark()` (a runnable `gdt_symbols` example), and the "no GD&T symbols" limitation note is removed. The presentation cookbook's "use the heavier path for GD&T" wording is corrected — the drafting helpers cover feature control frames, datum features, and surface-finish marks.

### Dependencies

- **`build123d-drafting-helpers` pin bumped `>=0.1.5` → `>=0.1.7`**, which is the release that adds the GD&T symbol helpers (ISO 1101 feature control frames, ISO 5459 datum features).

## v0.3.26 — 2026-05-21

### Features

- **`align_check(object_a, object_b, axis, mode)`**: deterministic alignment verification along X/Y/Z — `flush` (signed bbox-face delta), `center` (centroid offset), `clearance` (gap). Returns structured JSON with an `interpretation` field.
- **`resolve(object_name, selector, label)`**: evaluates a build123d selector against a named object and returns structured JSON including an `@cad[object#label]` reference. Named refs stored in `session.geometry_refs`.
- **`script(save_to="")`**: exports the session's `execute_history` (all successful `execute()` calls) as a standalone runnable Python file.
- **`failure_class` in execute() errors**: every error response now includes a stable `failure_class` key (`boolean_fail`, `syntax_error`, `selector_empty`, `fillet_fail`, `timeout`, `import_blocked`, `unknown`) plus a `suggested_fix` hint.
- **Validation protocol docs**: `default_prompt.md` and `llms.md` updated to codify measure-before-render order, post-assembly clearance check, and source-vs-derived rule.

---

## v0.3.25

### Features

- **Annotation overlap detection** (`annotation_overlap` lint check): `lint_drawing()` now flags annotation pairs whose bounding boxes overlap by >0.5 mm in both axes at the same Y level. Uses `dim_level_y` metadata (Y coordinate of the actual dim line, stored by `annotate()`) to skip stacked dims whose extension lines legitimately share an X range — eliminates false positives from witness lines.
- **Page-bounds detection** (`annotation_out_of_bounds` lint check): `set_page(width, height, margin=5)` registers the drawable area; `lint_drawing()` flags any annotation whose bbox extends past the margin. `session.reset()` clears the page.
- **Centreline-label overlap detection** (`label_centerline_overlap` lint check): `register_centerline(shape, name)` tags a shape as a centreline; `lint_drawing()` checks whether any dim's label bbox crosses it, using the precise text extent rather than the full annotation bbox. Suggests `label_offset_x` or a leader as fixes.
- **`label_offset_x` propagated to session**: `annotate()` now extracts `label_bbox` and `dim_level_y` from `DimResult` (set by `build123d-drafting-helpers` ≥ 0.1.3).

### Documentation

- **`build123d://drafting` resource** updated with `place_dims`, `place_labels`, `centerline`, `register_centerline` workflow; centreline-label collision avoidance section.
- **`default_prompt.md`** adds unmissable `pip install build123d-drafting-helpers` block with `ModuleNotFoundError` guidance; step 3 names placement helpers first.

---

## v0.3.24

### Bug fixes

- **`view_axes` no longer times out on `look_at=[0,0,0]`** (#114, #122): `tools/view_axes.py` was importing `build123d_drafting`, which loads OCC symbols at module level. On a fresh worker subprocess (before any `execute()` call), the cold-start exceeded the 10 s `SHORT_TIMEOUT`. Fixed by inlining the pure Python math directly — no OCC import, no timeout.
- **`annotate()` no longer produces false-negative lint results** (#119, #121): calling `annotate(vanilla_el, "name")` without `label=` was setting `label_str = str(round(measured_length, 1))`, making lint always see label == measured regardless of what label the `ExtensionLine` was built with. `label_str` is now left absent when we can't extract it, so lint skips the check rather than falsely approving a drawing with an axis-swap bug. Pass `label=` explicitly or use `dim_linear()` for full lint coverage.
- **`leader()` line no longer strikes through label text** (#120): the horizontal shelf was extended by `gap + text_w + gap`, making it run through the full width of the label. Fixed in `build123d-drafting-helpers` 0.1.2: shelf length is now `gap` (a short stub ending where the text starts).

### Documentation

- **Default system prompt steers AIs toward `build123d.drafting`**: added an explicit 2D drawings section prohibiting `reportlab`/`matplotlib` and directing AIs to read `build123d://drafting` first; added an MCP resources table so AIs know all five resources exist without being pushed.

---

## v0.3.23

- **`lint_drawing(svg_path=…)` now uses the sidecar** (#118): when a `.dims.json` sidecar exists alongside the SVG (written by `save_drawing_annotations()`), the label-vs-measured and leader checks run against the sidecar annotations — the same axis-swap detection as session mode. Makes `save_drawing_annotations` + `lint_drawing(svg_path=…)` a complete out-of-band lint flow usable from CI without a live session.

---

## v0.3.22

Bug fixes and tooling improvements for the drawing workflow.

### Bug fixes

- **`view_axes` no longer times out** (#114): `view_axes` was forwarding to the worker subprocess which cold-imported the OCC kernel, blowing the 10 s `SHORT_TIMEOUT`. Fixed in `build123d-drafting-helpers` 0.1.1: `view_axes` is now pure Python arithmetic with no OCC dependency.
- **`annotate()` auto-derives label from measured length** (#115): vanilla `build123d.ExtensionLine` does not expose the constructor label string after construction (`.label` is always `''`). `annotate()` now auto-derives `label_str` from `round(measured_length, 1)` when no explicit `label=` kwarg is passed. Pass `label="40"` explicitly or use `dim_linear()` from `build123d_drafting` when a custom label differs from the measured length.

### Features

- **`save_drawing_annotations(svg_path)` tool** (#116): writes `<svg_path>.dims.json` alongside an SVG with the session's `drawing_annotations` metadata. `inspect_drawing(svg_path=…)` reads the sidecar automatically and includes `annotations` + `annotations_note` in the response, restoring label content that is otherwise irrecoverable from build123d SVG output (text is rendered as glyph paths, not `<text>` elements).

---

## v0.3.21

Drawing-side fixes and feature landing. The four issues raised against 0.3.20 are all addressed, plus the helper library is now a proper PyPI dependency rather than a git-URL dev pin.

### Bug fixes

- **`inspect_drawing` no longer crashes with `'WorkerSession' object has no attribute 'objects'`** (#105 → #109). The tool was being called with the parent-side IPC proxy as if it were the in-process `Session`. Routed it through `worker._dispatch` like every other tool. Regression test goes through `WorkerSession`, not bare `Session`, so this class of routing bug can't recur silently.
- **`from build123d_drafting import …` works out of the box** (#106 → #110). The helper library was on the import allowlist but not actually installed at runtime — its `inspect_drawing` docstring and the drafting cookbook both promised a workflow users couldn't run. Now bundled as a runtime dependency (`build123d-drafting-helpers>=0.1.0`, published to PyPI). Install name and import name deliberately differ; existing call sites keep working unchanged. Regression test reads installed-package metadata so a future move back to dev-only fails the suite.
- **`annotate()` accepts vanilla `build123d.ExtensionLine` / `DimensionLine`** (#107 → #111). The previous attribute-lookup list (`label_str`, `measured_length`, `tip`, `elbow`) matched the helper-library result types only, so existing drafting codebases using upstream primitives got empty metadata blocks. Now reads `.dimension` (set by build123d itself) for measured_length, and accepts an explicit `label="…"` kwarg — build123d does **not** store the constructor label anywhere on the shape after `__init__`, so this is the honest mechanism. Helper-library flows are unchanged.

### Features

- **Drawing-side MCP tooling** (#108 → #112). Four new tools closing the build → review → fix loop for 2D drawings the same way 3D parts already work:
  - **`render_drawing(svg_path, width=1200, save_to=…)`** — rasterise an SVG file written outside the sandbox (e.g. by a short script that did the `ExportSVG` call directly). The PNG is returned inline so the LLM can see the drawing without you opening it in another tool. Uses the existing `resvg-py` runtime dep.
  - **`inspect_drawing(svg_path=…)` mode** — parse an SVG and report page size, layer ids, text content + positions, and element counts. Decouples inspection from the build-and-register ceremony; works on SVGs from any source.
  - **`lint_drawing(svg_path="")`** — standalone tool extracting the inline lint from `inspect_drawing` and adding an SVG-mode check for `<text>` elements without `fill` (the single most common SVG drafting bug — glyphs render as illegible thick outlines).
  - **`view_axes(viewport_origin, viewport_up, look_at)`** — analytic world→page axis mapping for a `project_to_viewport` call. Use BEFORE rendering to catch bottom-view / side-view axis swaps before they show up in the output. Wraps the helper library's existing `view_axes` function.
- **`build123d://drafting` cookbook gains a Drafting conventions section** (#108 → #112). Five recurring failure modes (offset-sign convention, label-too-long crash, text-without-fill, leader-needs-gap, view-axis swap) each paired with the helper or lint tool that catches them.

### Dependency change

- **`build123d-drafting-helpers>=0.1.0`** added as a runtime dependency (was a dev-only git-URL pin previously). Package install name is `build123d-drafting-helpers`; import name stays `build123d_drafting`. The dev-only pin and the `[tool.uv.sources]` git pointer are removed — the helper resolves from PyPI normally now.

---

## v0.3.20

Drawing annotation tooling: a companion helper library, an inspection tool, and sandbox access for drawing scripts.

### Features

- **`build123d-drafting` helper library** ([pzfreo/build123d-drafting-helpers](https://github.com/pzfreo/build123d-drafting-helpers)): pure-build123d helpers that address the rough edges in `build123d.drafting` — named-side `dim_linear`, crash-safe `safe_dim_line`, from-scratch `leader`, analytic `view_axes`, drawing linter `lint_drawing`, `iso_title_block`, and `surface_finish_mark`. Install with `pip install git+https://github.com/pzfreo/build123d-drafting-helpers.git`. Documented in the `build123d://drafting` cookbook.
- **`inspect_drawing` tool**: reports bounding boxes, edge/face counts, and annotation metadata (label string, measured length, tip/elbow for leaders) for every object in the session. Includes an inline linter that flags label-vs-measured-length divergence > 0.5% and leader lines passing through their label text. Returns structured JSON so the LLM can verify a drawing before exporting.
- **`annotate()` session builtin**: companion to `show()` for drawing objects. `annotate(dim_result, "width")` registers the shape in `session.objects` AND stores its `DimResult`/`LeaderResult` metadata in `session.drawing_annotations`, which `inspect_drawing` then reads back.
- **`build123d_drafting` allowed in sandboxed code**: the security allowlist now includes `build123d_drafting` so LLM-generated drawing scripts can `from build123d_drafting import dim_linear, leader, …` without hitting the import block.
- **`build123d://drafting` cookbook updated**: prominent section at the top covering the GitHub install line, all six helpers, and a worked pipeline example (view_axes → dim_linear → annotate → inspect_drawing).

---

## v0.3.19

Two bug fixes.

### Bug fixes

- **SVG renders no longer break the Claude API session** (#101): SVG output was returned as `ImageContent(mimeType="image/svg+xml")`, which the Claude API rejects with `400 Could not process image`. Once this content landed in conversation history every subsequent message — including simple greetings — failed with the same error, making the session unusable. SVGs are now delivered only via the `[SEND: path]` file marker, matching how DXF output was already handled.
- **Library index rescans correctly after partial indexing** (#100): `_LibraryIndex._last_scan` now tracks the maximum mtime of actually-indexed files rather than `time.time()` at scan completion. Previously, any file written between scan-start and scan-end could be missed on the next incremental scan.

---

## v0.3.18

This release lands the **`build123d://presentation` cookbook** for design-discussion diagrams plus four follow-up improvements driven by feedback from a real LLM-driven drafting session (#92). The 2D drawing workflow is now substantially more usable for presentation-quality output.

### Features

- **`build123d://presentation` cookbook** (#93): a sister resource to `build123d://drafting`, focused on design-discussion diagrams (vs fabrication handoff). Seven runnable recipes covering Draft auto-scaling for small parts, layered SVG export, filled feature highlights, legends with colour swatches, reference axes, and proportional title blocks.
- **2D auto-detection honours per-object colour** (#95, #92 F3): multi-object 2D drawings rendered with `objects="plate_a:red,plate_b:blue"` now route through the 2D pipeline AND apply each object's colour. Was previously rendering everything in flat black with no part/dim distinction.
- **`render_view` `colors=` dict for per-layer control** (#96, #92 F4): optional dict mapping object names and special `_dims`/`_labels` keys to colours. Resolution priority: `colors[name]` > inline `name:color` > shared palette. Use this when presentation diagrams want a specific dim colour (e.g. `darkgreen` against a light part) or fine-grained per-layer hues without restating the whole `objects=` string.
- **`render_view` explicit `mode=` parameter** (#97, #92 F8): `'auto'` (default) keeps the heuristic; `'2d'` and `'3d'` force a path and error clearly on mismatched shapes. Every render now also reports `render_mode` (`"2d"` or `"3d"`) in the response so the LLM can verify which path actually ran. Closes the silent-routing failure mode where a Compound containing both 2D Sketches and 3D solids ended up in the wrong pipeline.

### Bug fixes

- **`render_view(save_to=…)` now honoured for DXF in the MCP wrapper response** (#94): the function-level `render_view` always wrote to the user's path correctly, but the MCP server wrapper unconditionally wrote a tempfile copy and reported THAT path in the `[SEND:]` marker. The LLM saw `/tmp/build123d_<random>.dxf` even when it asked for a specific location. Same anti-pattern existed for PNG/SVG. Fix: `render_view` now records `result["<fmt>_path"]` for save_to'd files; the wrapper prefers those paths over creating tempfiles.

---

## v0.3.17

This release closes the loop on **LLM-driven 2D engineering drawings**. The workflow for 2D mirrors what was already there for 3D — write Python, render to review, export to ship — and the underlying drafting library is build123d's own (no MCP-specific dialect).

### Features

- **`build123d://drafting` cookbook** (#89): a new task-indexed MCP resource with 11 runnable examples covering the full code-first 2D drafting pipeline — Draft config, basic + tolerance dimensions, diameter dim, 3D-to-2D projection, multi-view sheet layout, hole-table pattern, title block via `TechnicalDrawing`, and the build → review → ship loop. Plus a "clean SVG export" recipe that explicitly teaches the `fill_color = line_color` trick on the dimensions layer so the LLM can produce the same clean output in scripts that run outside the MCP.
- **`render_view` auto-detects 2D inputs** (#89): when a named object has no solid content and lies flat in Z (a Sketch or Compound built via `build123d.drafting`), `render_view` routes through an `ExportSVG` → `resvg-py` raster pipeline instead of VTK tessellation. Output is a clean engineering drawing — black part lines, blue dimensions, real filled text, no doubled-line artefacts. `label_objects=True` works for 2D too, adding a label below each named object's bbox so the LLM can identify what it's looking at.
- **`export` auto-detects 2D inputs** (#89): Sketches and dimensioned drawings can now be exported to DXF or SVG via the same `export()` tool. Mixing 2D and 3D formats for the same shape errors with a clear pointer at the right tool (`use render_view(format="dxf") for the projected outline of a 3D solid`).

### Workflow guidance

- **`workflow_hints` item 11.5** (#89): explicit nudge toward `build123d.drafting` for 2D drawing work and the build → render_view → export loop.
- **`start-cad-session` step 10** (#89): same nudge in the session prompt.

### Dependency

- **`resvg-py`** added as a dependency for the SVG → PNG rasterisation step. Pure Rust wheels ship pre-built for Linux / macOS / Windows — no native cairo dependency, no system package needed.

---

## v0.3.16

### Release process

- **Hot-fix the MCP registry auto-publish workflow** (#83): the v0.3.15 publish workflow's first registry-publish run failed because the `mcp-publisher` install step downloaded the asset name as a raw binary, but upstream actually ships a tarball. The hot-fix downloads the `.tar.gz`, extracts it, smoke-tests with `--help`, and adds `-f` to every `curl` so any 4xx/5xx fails the step loudly instead of silently producing a broken binary. It also resolves the latest release tag via the GitHub API rather than the `/releases/latest/download/` shortcut, which had been returning intermittent 502s.

No user-visible code changes — this release exists to validate the registry auto-publish path end-to-end so v0.3.16 lands on `registry.modelcontextprotocol.io` automatically via GitHub OIDC, with no human authentication step.

---

## v0.3.15

### Improvements

- **`execute()` output gains shape deltas and silent-failure warnings** (#81): the diagnostic appended after every `execute()` now shows volume/topology deltas relative to the previous shape (e.g. `volume: 437.2 (-62.8, -12.6%) mm³  |  ... 7f (+1) 15e (+3) 10v (+2)`) and flags two silent failure modes the LLM otherwise sailed past unnoticed — boolean no-ops (cuts that didn't intersect, leaving topology bit-identical) and degenerate results (volume collapsed to ≈ 0). No new MCP tool, no LLM behaviour change required; warnings arrive in the response text the LLM already reads.

### Release process

- **Auto-publish to MCP registry on release** (#82): a new `publish-mcp-registry` job in `publish.yml` mirrors the PyPI publish path. On every `gh release create vX.Y.Z`, after PyPI succeeds, the job authenticates via GitHub OIDC (no stored secret), rewrites `server.json`'s version fields from the release tag, and pushes to `registry.modelcontextprotocol.io`. From this release onward the registry stays in sync with PyPI automatically.

---

## v0.3.14

This release is "more build123d native" — every change closes a gap where the server was a generic Python sandbox rather than a build123d-aware tool. Five merged PRs:

### Features

- **`render_view` labels** (#73): two new optional parameters. `label_objects=True` labels each named object from `show()` at its centroid in the PNG. `highlights=[{"object", "type", "index", "label"}, ...]` labels specific faces, edges, or vertices by index — useful for confirming "edge 5 is the one I want to fillet" before committing to an operation. Labels render on a depth-cleared overlay layer so they stay legible even at a solid's interior centroid. SVG output is unlabelled (a `label_warnings` entry surfaces this).
- **`build123d://selectors` MCP resource** (#76): a task-indexed selector cookbook, separate from `quickref`'s API-shaped reference. 15 runnable examples covering the drill-down idiom (parent → child topology), cardinal selection, geom-type filters, parallel/perpendicular orientation, numeric properties, `Select.LAST` in builder context, fillet detection (`is_circular_convex`/`is_circular_concave`), and more — plus an operator translation card (`>`, `<`, `|`, `>>`, `<<`, `@`) and a pitfalls section.
- **Compound-aware STEP export** (#77): single-object exports carry `object_name` as the body label; `*` exports produce a `Compound` labelled `assembly` with each child labelled by its `show()` name. Downstream CAD tools (FreeCAD, Fusion) now see structured assemblies with named bodies instead of "Body 1, Body 2, …".

### Documentation (LLM behaviour-shaping)

- **Joints guidance** (#75): `quickref` gains a runnable `RigidJoint` example plus a reference card listing all joint types (`RigidJoint`, `RevoluteJoint`, `LinearJoint`, `CylindricalJoint`, `BallJoint`). `workflow_hints()`, `start-cad-session`, and `llms.md` all nudge toward joints for assemblies with mechanical relationships, instead of raw `.move()`/`Location()`. Docs-only — no new MCP tool — keeps LLM-generated code idiomatic and portable outside the MCP.
- **Five more native idioms in `quickref`** (#78): pattern-placement utilities (`GridLocations`, `PolarLocations`, `Locations` with task-indexed naming), the `@` and `%` operators on edges for chaining curves without coordinate duplication, the broader operations set (`sweep`, `loft`, `mirror`, `offset`, `thicken`), and `Mode.PRIVATE` for helper geometry that doesn't join the part. The two top-level patterns are renamed using build123d's own terminology — algebra mode and builder mode. Each example was verified end-to-end before being added to the `Section` dataclass.

### Release process

- **build123d version is now explicit** (#79): `pyproject.toml` soft-pins build123d as `>=0.10,<0.11` (build123d is pre-1.0, so minor bumps may break the API). The `build123d://quickref` and `build123d://selectors` resources prepend a runtime banner showing the actually-installed version via `importlib.metadata.version`, so the docs are self-describing about their compatibility window — if a user overrides the pin, the banner reflects what they really have.

---

## v0.3.13

### Features

- **`build123d://quickref` MCP resource**: exposes a plain-text quick reference for the build123d API so LLM clients can read accurate syntax before calling `execute()`. Every runnable example is tested automatically to ensure the quickref stays accurate as the codebase evolves.
- **`start-cad-session` prompt**: primes a design session with the task description plus step-by-step workflow reminders.
- **`build123d://session` MCP resource**: read-only JSON resource exposing live session state — `current_shape` diagnostics, named objects, snapshots, and user-defined variables. Clients can read session state without spending a tool-call round-trip on `session_state()`.
- **`build123d://bd_warehouse` MCP resource**: introspects the installed `bd_warehouse` package and returns a plain-text catalogue of all available parametric components (bearings, fasteners, flanges, gears, OpenBuilds parts, pipes, sprockets, threads). Each entry shows the class name, description, constructor signature, and for size-standardised classes the available types and sizes.
- **`render_view` labels**: two new optional parameters. `label_objects=True` labels each named object from `show()` at its centroid in the PNG. `highlights=[{"object", "type", "index", "label"}, ...]` labels specific faces, edges, or vertices by index — useful for confirming "edge 5 is the one I want to fillet" before committing to an operation. Labels render on a depth-cleared overlay layer so they stay legible even when sitting at a solid's interior centroid. SVG output is unlabelled (a `label_warnings` entry surfaces this).

### Improvements

- **Default exec timeout raised to 120 s** (was 60 s) — allows more complex boolean operations to complete inside the MCP without needing to fall back to a plain Python script.
- **`dir()` restored** — available again as a builtin inside `execute()`. Dunder attribute access remains blocked at the AST level, so the sandbox is unaffected.
- **`inspect` allowlisted** — `import inspect` now works inside `execute()`. `inspect.signature()`, `inspect.getdoc()`, and `inspect.getmembers()` enable API discovery without trial-and-error round trips.
- **STL render quality improved** — `vtkPolyDataNormals` (with `ConsistencyOn` and `AutoOrientNormalsOn`) is now applied before the VTK mapper. Imported STL shells shade correctly instead of rendering with incorrect face orientation.
- **`import_cad_file` docstring clarified** — documents that `render_view` works after import, that STL imports produce a shell (volume = 0), and that rendering by object name avoids Z-fighting when the original built shape is also in session.
- **Timeout error improved** — when `execute()` times out the error message now explains that all session state has been lost (worker restarted) and recommends the probe-in-MCP / build-in-script / import-and-verify workflow.
- **`bd_warehouse` resource expanded** — new preamble documents the correct size string format (`"M6-1"` not `"M6-1.0"`), a probe pattern (`ClassName.sizes("type")`), and working code examples for `CounterSinkHole`, `TapHole`, `ClearanceHole`, and `CounterBoreHole`.
- **`workflow_hints()` expanded** — new items cover bd_warehouse fastener probing, the complex-build workflow (probe → script → import → verify), import→render pattern, and Z-fighting guidance.
- **README expanded** — "Recommended workflow" and "bd_warehouse fasteners" sections added.

### Release process

- **`.dev0` version convention**: between releases, `pyproject.toml` carries a `.dev0` suffix (e.g. `0.3.14.dev0`) so it self-documents that the working version has not yet been published. The publish workflow strips the suffix on real release and TestPyPI builds replace `.dev0` with `.dev<run_number>`. Anyone — human or AI — reading `pyproject.toml` can immediately tell which version is published vs in development.
- **`CLAUDE.md` documents release process**: only `gh release create vX.Y.Z` cuts a release; never edit `pyproject.toml` or push tags manually.

---

## v0.3.12

### Features

- **`measure()` unified response**: returns a single comprehensive JSON — volume, area, topology (face/edge/vertex counts), bounding box with center, volumetric center of mass, 6-component inertia tensor (Ixx/Iyy/Izz/Ixy/Ixz/Iyz), and face-type inventory classifying every face as Plane/Cylinder/Cone/Sphere/Torus/BSpline with type-specific params (cylinder diameter/axis, cone semi-angle, sphere radius, torus radii). Replaces the old query-dispatch API.
- **`clearance(object_a, object_b)` tool**: returns the minimum distance (mm) between two named shapes.
- **`cross_sections(object_name, axis, num_slices)` tool**: cross-sectional area at evenly spaced planes along X/Y/Z — useful for detecting internal voids, wall-thickness variation, and verifying profile against a reference.
- **`import_cad_file(path, name)` tool**: loads a STEP (.step/.stp) or STL (.stl) file as a named object in the session. Supports multi-body STEP files. Use `diff_step(old, new)` to verify a procedural build against a reference.
- **`named_face(shape, name)` session built-in**: returns a face by semantic name (`top`, `bottom`, `front`, `back`, `left`, `right`) based on axis sorting. Available in every `execute()` call without import.
- **OCP sub-module imports in user code**: geometric OCP modules (`OCP.gp`, `OCP.BRepGProp`, `OCP.TopExp`, `OCP.BRepAlgoAPI`, etc.) are now allowed via an explicit allowlist. File I/O modules (`OCP.STEPControl`, `OCP.IGESControl`, `OCP.OSD`) remain blocked.
- **`execute()` inline repair hints**: on error, matched hints from the repair library are appended directly to the error response — no separate `repair_hints()` call needed.

### Removed

- **`fingerprint` tool**: data is now part of the `measure()` response; `cross_sections` is a separate tool.
- **`list_objects` tool**: `session_state()` is a strict superset.
- **`validate_code` tool**: `execute()` already returns syntax and security errors inline; the standalone pre-check added friction without benefit.

---

## v0.3.7

### Features

- **`last_error()` tool**: returns structured JSON for the most recent failed `execute()` call — error type, message, line number, and a 5-line code excerpt with an arrow marker at the failing line. Cleared automatically on success.
- **`validate_code()` tool**: static analysis of code before execution — catches syntax errors, blocked imports, missing build123d import, and code that produces no output (no `result` assignment or `show()` call). No execution required.
- **`legacy shape comparison` tool**: compares two named objects side-by-side — volume, area, topology counts, bounding-box dimensions, and center-point offset delta. Returns structured JSON.
- **`repair_hints()` tool**: takes an error message and returns a targeted hint from an 11-entry pattern library (NoneType, CadQuery syntax, face selection, interference check, missing show(), etc.). Falls back to a generic hint if nothing matches.
- **`measure(query="summary")` mode**: single call returning volume, area, topology, bounding-box dimensions, and center — covers the most common post-execute sanity check in one round trip.
- **`session_state()` namespace variables**: the response now includes a `variables` map summarising all non-shape Python variables in the session namespace (type + value/length).
- **Assembly export via `object_name='*'`**: `export()` with `object_name='*'` bundles all named objects into a single `Compound` and exports it as one STEP or STL file.
- **Dual `render_view` response**: returns both an `ImageContent` (base64 PNG for standard MCP clients) and a `TextContent("[SEND: path]")` marker (for Telegram/file-path consumers) so both client types work without configuration.

### Bug fixes

- **Issue #54 — PNG render fails for complex assemblies**: replaced `Mesher`/Lib3MF pipeline with `shape.tessellate()` + direct VTK PolyData construction. Lib3MF's `IsValid()` check was rejecting valid OCCT boolean shapes; `tessellate()` bypasses the Lib3MF layer entirely. Per-shape try/except means partial renders succeed rather than failing the whole call.
- **Transactional `execute()`**: on any error (exception, timeout, assertion) the session now rolls back `current_shape` and `objects` to their pre-exec state. Failed code can no longer silently advance session geometry.
- **STL export via `tessellate()`**: `export()` for STL now uses `shape.tessellate()` + a binary STL writer instead of `Mesher`, matching the render fix and avoiding the same Lib3MF failures.
- **CLI `--python` version**: `--help` epilog now correctly shows `3.12` instead of `3.13` (no Python 3.13 wheels for vtk/cadquery-ocp).

---

## v0.3.5

### Features

- **`session_state` tool**: returns a structured JSON snapshot of the full session — `current_shape` metrics, all named objects with geometry stats, and snapshot names. Useful for orienting at session start or after a restore.
- **`health_check` tool**: verifies PNG render (VTK), SVG render (HLR), STEP export, and STL export with a trivial shape. Returns per-capability `ok`/`error` status. Run at session start if you suspect a missing dependency.
- **`version` MCP tool**: returns the server version string from inside the session, complementing the existing `--version` CLI flag.
- **`diff_snapshot` JSON mode**: passing `format="json"` returns structured diff output (`{"a": {...}, "b": {...}}`) for programmatic consumption by agents.
- **Outcome test suite**: added 21 usage-focused outcome tests covering the full API surface (all MCP tools exercised end-to-end).
- **README badges**: added PyPI version, Python version, CI status, and MIT license badges.
- **Updated `llms.md`**: full rewrite covering all tools with inputs, outputs, and examples; updated recommended 12-step workflow.

### Bug fixes

- **`show()` now sets `current_shape`**: calling `show(shape, "name")` now also updates `current_shape`, so subsequent `measure()`/`render_view()`/`export()` calls work immediately without an explicit `result` assignment.
- **Failed `execute()` no longer mutates `current_shape`**: if code raises an exception, the previous `current_shape` is preserved. Failed code cannot silently advance session state.
- **`exec_timeout` wired through to worker**: `WorkerSession(exec_timeout=N)` now correctly passes the timeout to the child process (previously silently used the default 30 s).
- **`requires-python` capped at `<3.13`**: `vtk` and `cadquery-ocp` have no wheels for Python 3.13+; the cap now prevents confusing resolver errors.

---

## v0.3.4

### Features

- **Auto-diagnostics after `execute()`**: when `current_shape` changes on a successful run, the response now includes a compact diagnostics line (volume, bounding-box dimensions, face/edge/vertex counts). Agents no longer need a separate `measure()` call just to confirm a new shape was created.
- **Assertion / constraint support**: `AssertionError` raised inside executed code is now surfaced as `"Constraint failed: <message>"` rather than `"Error: AssertionError: ..."`. Scripts can use `assert shape.volume > X, "too small"` as explicit geometry constraints, distinct from accidental bugs.
- **`diff_snapshot` tool**: new tool comparing two named snapshots (or a snapshot vs current session state). Reports volume delta, topology changes (face/edge/vertex counts), bounding-box changes, and added/removed/changed objects — useful for confirming that a fillet, cut, or other operation changed geometry as expected.

---

## v0.3.3

### Bug fixes

- Fix `render_view` crashing with `AttributeError: module 'pyvista' has no attribute 'start_xvfb'` under `uvx build123d-mcp` (#43). pyvista 0.48 removed the helper that the server relied on for headless Linux rendering. Replaced pyvista with direct VTK calls (already pulled in transitively via cadquery-ocp/cadquery-vtk, no install bloat); `_ensure_display()` spawns Xvfb on Linux when needed, mirroring what pyvista's helper used to do.
- Fix `export` and `render_view(save_to=...)` rejecting `/tmp/` paths as path-traversal (#44). Writes are now allowed under the cwd, `tempfile.gettempdir()`, and `/tmp`. Validation runs against the resolved real path, so symlink escapes (e.g. `/tmp/foo` → `/etc/passwd`) are now caught — the previous textual `..` check missed them.

### Features

- Add `format` parameter to `render_view`: `"png"` (default), `"svg"`, or `"both"`. SVG uses build123d's HLR projection — works without a display backend at all. When `format="png"` is requested but the VTK pipeline fails (no DISPLAY, no OSMesa/EGL), the call automatically falls back to SVG so the AI still gets a visual.

### CI

- Add cross-platform matrix: Ubuntu, macOS, and Windows. Linux gets xvfb, Windows gets Mesa3D for offscreen rendering (via `pyvista/setup-headless-display-action`, CI-tooling only — no pyvista runtime dep). Pin Python to 3.12 in CI because vtk 9.3 has no cp313 wheel.

---

## v0.3.2

### Packaging

- Cap `requires-python` at `<3.14` so `uvx build123d-mcp` selects a compatible interpreter instead of trying to build `cadquery-ocp` from source on Python versions where it has no wheels.

---

## v0.3.1

### Features

- Add `--version` flag to the CLI (`uvx build123d-mcp --version`).

### CI

- Fix TestPyPI publish failures: dev builds now use a unique `.devNNN` version suffix, and the patch version is auto-bumped in `pyproject.toml` after each release.

---

## v0.3.0

### Security

- Block subclass-traversal sandbox escapes at AST level: dunder attribute access (`__class__`, `__bases__`, `__subclasses__`, etc.) is now rejected by the AST check, and `getattr`/`vars`/`dir`/`hasattr` are removed from both the AST-level blocklist and the restricted builtins. Closes the most common prompt-injection escape paths without affecting normal build123d usage (operator overloading uses bytecode ops, not explicit dunder access).
- Add AST check to `load_part` for consistency with `execute` — library part code now goes through the same security validation as user-submitted code.

### Architecture

- Replace fork-per-call worker with a persistent subprocess. The worker process now stays alive across calls; the session (namespace, shapes, snapshots) persists in the worker. On timeout the worker is killed and restarted with a fresh session. This eliminates per-call fork overhead and makes timeout behaviour deterministic.
- Use `spawn` context `Pipe()` instead of the default `multiprocessing.Pipe()` for cross-platform reliability.

### Bug fixes

- Fix worker crash paths that returned `str` where `bytes` were expected, causing cascading errors after a crash.
- Fix library name collision when two parts in different subdirectories share the same filename.
- Fix `save_snapshot` / `restore_snapshot` incorrectly listing `current_shape` in the captured geometry when it was `None`.

### Performance

- Reduce `_needs_rescan` syscall overhead with a directory mtime fast path — the library index skips a full directory walk when the mtime is unchanged.

---

## v0.2.0

### Features

- Add part library: `search_library` and `load_part` tools for parametric part reuse.
- Add topology queries to `measure` (`face_count`, `edge_count`, `vertex_count`, `shell_count`, `solid_count`, `compound_count`).
- Add arbitrary camera angles to `render_view` (`azimuth`, `elevation` parameters).
- Add positional clip plane to `render_view` (`clip_at` parameter to specify cut position rather than always bisecting at the mesh centre).

### Fixes

- Update docs for `src` layout, `uvx` invocation, and corrected `show()` argument order.

---

## v0.1.0

Initial release.

- MCP server with `execute`, `render_view`, `export_file`, `measure`, `interference`, `save_snapshot`, `restore_snapshot`, `reset`, `list_objects` tools.
- Persistent session: namespace, `current_shape`, and named objects survive across `execute()` calls.
- Three-layer security model: AST inspection, restricted builtins, execution timeout.
- Multi-object support via `show(shape, name)`.
- Security fixes: path traversal in `export_file`, temp-file race in `render_view`.
