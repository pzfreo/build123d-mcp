"""
Lightweight defence-in-depth for exec'd user code.

Two layers applied before exec() is called:
  1. AST inspection  — rejects dangerous imports and calls.
  2. Restricted builtins — namespace __builtins__ has open/eval/exec removed
     and __import__ filtered to the allowlist.

Timeout is enforced by the caller via SIGALRM (Session) or by killing the
worker process (WorkerSession).

This is not a security boundary. It catches accidental use of the filesystem,
network and shell, and turns it into a clear error. Code that sets out to escape
can (see "Known limitations" in security.md), so untrusted input needs a
container or VM around the server.
"""

import ast
import importlib.util
import types
from typing import Any

from build123d_mcp.occt import BINDING

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

EXEC_TIMEOUT_SECONDS = 120

# Modules user code may import. build123d's own internal imports are
# unaffected — they run through the real import system, not this namespace.
IMPORT_ALLOWLIST = frozenset(
    {
        # CAD libraries
        "build123d",
        "bd_warehouse",
        "build123d_drafting",
        "draftwright",
        # Numeric / math
        "math",
        "numpy",
        "decimal",
        "fractions",
        "statistics",
        "numbers",
        "random",
        # Data structures / utilities
        "collections",
        "itertools",
        "functools",
        "copy",
        "operator",
        "struct",
        # Type system
        "typing",
        "abc",
        "dataclasses",
        "enum",
        # String / text
        "re",
        "string",
        "textwrap",
        "pprint",
        # Serialisation (in-memory only — no I/O)
        "json",
        "base64",
        "hashlib",
        # Misc stdlib
        "io",
        "warnings",
        "contextlib",
        # Introspection — signature(), getdoc(), getmembers() are read-only and help
        # with API discovery without requiring docs. Note: getmembers() returns dunder
        # attributes by string key, sidestepping the AST dunder block, so introspection
        # chains through it can still escape the sandbox — accepted as a known limit
        # (see module docstring) in exchange for API discovery.
        "inspect",
    }
)

# Open CASCADE bindings: OCP (build123d <= 0.14) and nanocct (0.15+).
OCCT_ROOTS = frozenset({"OCP", "nanocct"})
# The version-independent spelling. Sandboxed code gets the same filtered view of the
# binding as for OCCT_ROOTS, never this package: that would lead to server internals.
_OCCT_ALIAS = "build123d_mcp.occt"

# Sub-modules of either binding that are safe to import. These are purely
# geometric — no filesystem, no OS, no network access.
# Blocked: STEPControl, IGESControl, OSD, Storage, PCDM, TDocStd, Interface,
#          IFSelect, XCAFDoc, Resource — all of which expose file I/O.
OCCT_ALLOWLIST = frozenset(
    {
        # Geometric primitives
        "gp",
        # Topology
        "TopAbs",
        "TopExp",
        "TopLoc",
        "TopTools",
        "TopoDS",
        # B-rep core
        "BRep",
        "BRepTools",
        "BRepLib",
        # B-rep analysis
        "BRepAdaptor",
        "BRepBndLib",
        "BRepCheck",
        "BRepClass",
        "BRepClass3d",
        "BRepExtrema",
        "BRepGProp",
        "BRepIntCurveSurface",
        # B-rep construction
        "BRepBuilderAPI",
        "BRepPrimAPI",
        "BRepFeat",
        "BRepFill",
        "BRepFilletAPI",
        "BRepOffsetAPI",
        "BRepSweep",
        "BRepProj",
        # B-rep operations
        "BRepAlgoAPI",
        "BRepMesh",
        # Geometry
        "Geom",
        "Geom2d",
        "GeomAbs",
        "GeomAPI",
        "GeomAdaptor",
        "GeomConvert",
        "GeomFill",
        "GeomLProp",
        "GeomProjLib",
        "GeomTools",
        # Adaptors
        "Adaptor2d",
        "Adaptor3d",
        # Properties and analysis
        "GProp",
        "GCPnts",
        "Bnd",
        "IntCurvesFace",
        "IntTools",
        "Extrema",
        # Mesh / polygon
        "Poly",
        # Shape analysis and repair
        "ShapeAnalysis",
        "ShapeCustom",
        "ShapeExtend",
        "ShapeFix",
        "ShapeUpgrade",
        # Collection types: OCP 8 moved the NCollection instantiations (e.g.
        # Array1_gp_Pnt) to OCP.collections; nanocct calls it NCollection.
        "collections",
        "NCollection",
        "TColgp",
        "TColGeom",
        "TColStd",
        "TCollection",
        # Misc safe
        "MAT",
        "Approx",
        "Convert",
        "BSpl",
        "ProjLib",
    }
)

# When True, import checks are skipped entirely.  Set via --allow-all-imports.
ALLOW_ALL_IMPORTS: bool = False

# When True, ALL sandbox layers are disabled: the AST check is skipped and the
# exec namespace gets unrestricted builtins (open/eval/exec/__import__).  Set via
# --no-sandbox / BUILD123D_NO_SANDBOX. For trusted environments only (e.g. an
# isolated batch pipeline); never expose to untrusted input.
DISABLE_SANDBOX: bool = False

# Extra root modules added to the allowlist by the user, on top of IMPORT_ALLOWLIST.
# Set via --allow-imports. Each entry is a top-level module name; submodules of an
# allowed root are permitted (e.g. allowing "scipy" lets "scipy.optimize" through).
EXTRA_ALLOWED_IMPORTS: set[str] = set()


def _is_root_allowed(root: str) -> bool:
    return root in IMPORT_ALLOWLIST or root in EXTRA_ALLOWED_IMPORTS


def _occt_allowed(dotted_name: str) -> bool:
    """Is this Open CASCADE module (or the bare binding root) importable?"""
    parts = dotted_name.split(".")
    return len(parts) == 1 or parts[1] in OCCT_ALLOWLIST


def _resolve_occt_alias(dotted_name: str) -> str:
    """``build123d_mcp.occt.X`` as ``<binding>.X``; any other name unchanged."""
    if dotted_name == _OCCT_ALIAS or dotted_name.startswith(f"{_OCCT_ALIAS}."):
        return BINDING + dotted_name[len(_OCCT_ALIAS) :]
    return dotted_name


def _occt_blocked_message(name: str) -> str:
    root = name.split(".")[0]
    return (
        f"Import of '{name}' is not allowed. "
        f"This {root} sub-module is blocked (potential file I/O or OS access). "
        f"Permitted {root} modules: {sorted(OCCT_ALLOWLIST)}"
    )


def _occt_view(module: types.ModuleType) -> types.ModuleType:
    """A copy of an Open CASCADE module that only leads to allowed modules.

    Checking import names alone is not enough: ``from OCP import OSD`` and
    ``import OCP.gp; OCP.OSD`` both reach a blocked module through attribute
    access, and ``nanocct.NCollection`` even carries the binding root itself.
    Classes and functions pass through; modules are filtered; private names are
    hidden.
    """
    # The name must not be importable: ``from x import y`` falls back to
    # ``sys.modules[x.__name__ + ".y"]`` when the attribute is missing.
    view = types.ModuleType(f"{module.__name__} (sandboxed)")

    def _get(name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        value = getattr(module, name)
        if not isinstance(value, types.ModuleType):
            return value
        # OCP's extension submodules call themselves "OCP.OCP.<name>".
        target = value.__name__.replace("OCP.OCP.", "OCP.")
        parts = target.split(".")
        if len(parts) < 2 or parts[0] not in OCCT_ROOTS or not _occt_allowed(target):
            raise AttributeError(f"'{target}' is not available in the sandbox")
        return _occt_view(value)

    for name, value in list(vars(module).items()):  # star-imports read __dict__
        if not name.startswith("_") and not isinstance(value, types.ModuleType):
            view.__dict__[name] = value
    view.__dict__["__getattr__"] = _get  # modules and lazy attributes
    return view


# ---------------------------------------------------------------------------
# Transitive-safe import check
# ---------------------------------------------------------------------------

# Cache: dotted module name → True (safe) / False (unsafe).
# Pure-Python packages whose full import closure lies within the allowlist
# are permitted without an explicit --allow-imports entry.
_transitive_safe_cache: dict[str, bool] = {}


def _clear_transitive_cache() -> None:
    """Clear the transitive-safety cache. Called in tests."""
    _transitive_safe_cache.clear()


def _source_path(dotted_name: str) -> str | None:
    """Return the .py source file for a module, or None if not pure-Python / not found."""
    try:
        spec = importlib.util.find_spec(dotted_name)
    except Exception:
        return None
    if spec is None or spec.origin is None:
        return None
    if not spec.origin.endswith(".py"):
        return None  # C extension or built-in — no AST to check
    return spec.origin


def _is_transitively_safe(dotted_name: str, _visiting: frozenset[str] = frozenset()) -> bool:
    """Return True if every transitive import of this module is from the allowlist.

    Pure-Python packages whose full import closure stays within
    IMPORT_ALLOWLIST / EXTRA_ALLOWED_IMPORTS are allowed automatically,
    without an explicit --allow-imports entry.  C extensions (no .py source)
    and modules not findable on sys.path are conservatively blocked.
    """
    root = dotted_name.split(".")[0]

    # Explicitly allowed — fast path, no I/O.
    if _is_root_allowed(root):
        return True
    # Server implementation modules are not user libraries. Only vetted helpers
    # injected by Session belong in execute(); do not infer trust from today's
    # imports (or allow an empty parent package to expose loaded internals).
    # Explicit trusted --allow-imports / --no-sandbox overrides still apply.
    if root == "build123d_mcp":
        return False
    if root in OCCT_ROOTS:
        # Mirror _check_module/_safe_import: only allowed sub-modules are safe.
        return _occt_allowed(dotted_name)

    # Cache hit.
    cached = _transitive_safe_cache.get(dotted_name)
    if cached is not None:
        return cached

    # Cycle guard: encountering the same module while already checking it
    # means we are in a circular import; return True optimistically — any
    # unsafe dep in the cycle will be caught on the non-cyclic entry path.
    if dotted_name in _visiting:
        return True

    # Must be pure-Python with a findable source file.
    path = _source_path(dotted_name)
    if path is None:
        # Could be a namespace package (directory on sys.path, no __init__.py).
        # Namespace packages have no code to execute — safe as a parent; submodules
        # are checked individually when they're actually imported.
        try:
            spec = importlib.util.find_spec(dotted_name)
            is_ns = (
                spec is not None
                and spec.origin is None
                and spec.submodule_search_locations is not None
            )
        except Exception:
            is_ns = False
        _transitive_safe_cache[dotted_name] = is_ns
        return is_ns

    # Determine package context so relative imports can be resolved to absolute names.
    # is_package=True  → dotted_name is a package (source file is __init__.py)
    # is_package=False → dotted_name is a module inside a package
    is_package = path.endswith("__init__.py")
    pkg_parts = dotted_name.split(".") if is_package else dotted_name.split(".")[:-1]

    # A submodule's parent package runs its __init__.py at import time with real
    # builtins (outside the restricted exec namespace). Check it before the submodule.
    if not is_package and "." in dotted_name:
        parent = dotted_name.rsplit(".", 1)[0]
        if parent not in _visiting and not _is_transitively_safe(parent, _visiting):
            _transitive_safe_cache[dotted_name] = False
            return False

    try:
        with open(
            path, encoding="utf-8", errors="replace"
        ) as f:  # server-side read; not user-sandbox open
            source = f.read()
        tree = ast.parse(source)
    except (OSError, SyntaxError):
        _transitive_safe_cache[dotted_name] = False
        return False

    visiting = _visiting | {dotted_name}
    for node in tree.body:  # top-level only — skips TYPE_CHECKING guards, try/except optional deps
        if isinstance(node, ast.Import):
            for alias in node.names:
                if not _is_transitively_safe(alias.name, visiting):
                    _transitive_safe_cache[dotted_name] = False
                    return False
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0:
                # Resolve relative import to an absolute name and check transitively.
                # `from .mod import X` → loads <pkg>.mod
                # `from . import X`    → loads <pkg>.X
                n_up = node.level - 1  # package levels to ascend above pkg_parts
                if n_up >= len(pkg_parts):
                    # Relative import escapes the root package — block.
                    _transitive_safe_cache[dotted_name] = False
                    return False
                base = pkg_parts[: len(pkg_parts) - n_up]
                if node.module:
                    if not _is_transitively_safe(".".join(base + node.module.split(".")), visiting):
                        _transitive_safe_cache[dotted_name] = False
                        return False
                else:
                    for alias in node.names:
                        if not _is_transitively_safe(".".join(base + [alias.name]), visiting):
                            _transitive_safe_cache[dotted_name] = False
                            return False
            elif node.module and not _is_transitively_safe(node.module, visiting):
                _transitive_safe_cache[dotted_name] = False
                return False

    _transitive_safe_cache[dotted_name] = True
    return True


# Builtins that are dangerous even without an import.
_BLOCKED_BUILTINS = frozenset(
    {
        "eval",
        "exec",
        "compile",
        "open",
        "breakpoint",
        "input",
        # getattr/vars can bypass the dunder-attribute AST block via string arguments
        # (e.g. getattr(obj, '__class__')). dir() is safe: it only enumerates names already
        # in scope; dunder attribute *access* is still blocked at the AST level.
        # hasattr is permitted: it returns only a bool and cannot *return* an object,
        # so it can't be used to reach __class__/__subclasses__ (issue #265).
        "getattr",
        "vars",
    }
)

# Dunder attributes that are safe to read (no traversal to __subclasses__ etc.
# because those are still blocked).  __class__ is safe: __subclasses__ is still
# blocked, and __init__.__globals__ is also blocked via __globals__ / __init__.
_ALLOWED_DUNDER_ATTRS = frozenset({"__name__", "__doc__", "__class__"})

# Bare-name calls that are caught at the AST level (before exec runs).
_BLOCKED_CALL_NAMES = frozenset(
    {
        "__import__",
        "eval",
        "exec",
        "compile",
        "open",
        "breakpoint",
        "input",
        # Same rationale as _BLOCKED_BUILTINS: getattr/vars bypass the dunder check
        # via string arguments. dir() and hasattr (bool-only, issue #265) allowed.
        "getattr",
        "vars",
    }
)


# ---------------------------------------------------------------------------
# Layer 1: AST inspection
# ---------------------------------------------------------------------------


def check_ast(code: str) -> None:
    """Raise ValueError if code contains disallowed imports or dangerous calls.

    Catches the most common injection patterns before exec() is ever called.
    Syntax errors are left for exec() to report with better messages.
    """
    if DISABLE_SANDBOX:
        return
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return

    # ALLOW_ALL_IMPORTS relaxes only the import allowlist; the blocked-call and
    # dunder-attribute layers still apply (as documented in the README) (issue #187).
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            if not ALLOW_ALL_IMPORTS:
                for alias in node.names:
                    _check_module(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if not ALLOW_ALL_IMPORTS and node.module:
                _check_module(node.module)
                module = _resolve_occt_alias(node.module)
                if module in OCCT_ROOTS:  # `from OCP import OSD`
                    for alias in node.names:
                        _check_module(f"{module}.{alias.name}")
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id in _BLOCKED_CALL_NAMES:
                raise ValueError(f"Call to '{node.func.id}' is not allowed.")
        elif isinstance(node, ast.Attribute):
            if node.attr.startswith("__") and node.attr.endswith("__"):
                if node.attr not in _ALLOWED_DUNDER_ATTRS:
                    raise ValueError(
                        f"Access to dunder attribute '{node.attr}' is not allowed. "
                        f"Use operators and language syntax instead of explicit dunder access. "
                        f"Read-only inspection dunders allowed: {sorted(_ALLOWED_DUNDER_ATTRS)}"
                    )


def _check_module(dotted_name: str) -> None:
    dotted_name = _resolve_occt_alias(dotted_name)
    parts = dotted_name.split(".")
    root = parts[0]
    if root in OCCT_ROOTS:
        if not _occt_allowed(dotted_name):
            raise ValueError(_occt_blocked_message(dotted_name))
        return
    if not _is_root_allowed(root):
        if _is_transitively_safe(dotted_name):
            return  # pure-Python package; full import closure is within the allowlist
        permitted = sorted(IMPORT_ALLOWLIST | EXTRA_ALLOWED_IMPORTS)
        raise ValueError(
            f"Import of '{dotted_name}' is not allowed. "
            f"This blocks filesystem (os, pathlib, shutil), network (socket, urllib, "
            f"requests), and shell access (subprocess). "
            f"Permitted: {permitted}. "
            f"Pure-Python packages on sys.path whose full import closure lies within "
            f"the permitted list above are allowed automatically — no config needed. "
            f"To allow a package with broader dependencies (e.g. one that imports os "
            f"for path handling), use --allow-imports or BUILD123D_ALLOW_IMPORTS env var. "
            f"For project geometry, export to STEP and use import_cad_file() instead."
        )


# ---------------------------------------------------------------------------
# Layer 2: Restricted builtins
# ---------------------------------------------------------------------------


def make_restricted_builtins() -> dict[str, Any]:
    """Return a __builtins__ dict with dangerous functions removed.

    open / eval / exec / compile are removed outright.
    __import__ is replaced with an allowlisted version so that
    'from build123d import *' works but 'import os' is blocked at the
    namespace level even if AST inspection is somehow bypassed.
    """
    import builtins

    safe = vars(builtins).copy()

    if DISABLE_SANDBOX:
        return safe  # unrestricted: open/eval/exec/__import__ all available

    for name in _BLOCKED_BUILTINS:
        safe.pop(name, None)

    _original_import = safe["__import__"]

    if ALLOW_ALL_IMPORTS:
        safe["__import__"] = _original_import
        return safe

    def _safe_import(name: str, *args: Any, **kwargs: Any) -> Any:
        binding_name = _resolve_occt_alias(name)
        if binding_name != name:
            _original_import(f"{_OCCT_ALIAS}.TopoDS")  # adds TopoDS.TopoDS on nanocct
            view = _safe_import(binding_name, *args, **kwargs)
            fromlist = args[2] if len(args) > 2 else kwargs.get("fromlist")
            if fromlist:
                return view
            # ``import build123d_mcp.occt.gp`` binds the top package: hand out a
            # stand-in that holds only ``occt``.
            package = types.ModuleType("build123d_mcp (sandboxed)")
            package.__dict__["occt"] = view
            return package
        parts = name.split(".")
        root = parts[0]
        if root in OCCT_ROOTS:
            if not _occt_allowed(name):
                raise ImportError(_occt_blocked_message(name))
            return _occt_view(_original_import(name, *args, **kwargs))
        elif not _is_root_allowed(root):
            if _is_transitively_safe(name):
                return _original_import(name, *args, **kwargs)
            permitted = sorted(IMPORT_ALLOWLIST | EXTRA_ALLOWED_IMPORTS)
            raise ImportError(
                f"Import of '{name}' is not allowed. "
                f"Permitted: {permitted}. "
                f"Pure-Python packages whose full import closure lies within the "
                f"permitted list are allowed automatically. "
                f"To allow a package with broader dependencies, use --allow-imports "
                f"or BUILD123D_ALLOW_IMPORTS env var. "
                f"For project geometry, export to STEP and use import_cad_file() instead."
            )
        return _original_import(name, *args, **kwargs)

    safe["__import__"] = _safe_import
    return safe


# ---------------------------------------------------------------------------
# Timeout exception (raised by SIGALRM in Session or propagated by WorkerSession)
# ---------------------------------------------------------------------------


class ExecutionTimeout(Exception):
    pass
