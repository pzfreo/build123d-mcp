"""One import path for the Open CASCADE bindings (#518).

build123d <= 0.14 ships ``OCP`` (pybind11); 0.15+ ships ``nanocct`` (nanobind).
``from build123d_mcp.occt.BRep import BRep_Tool`` resolves to whichever is
build123d uses, so server code never names a binding. Where the two APIs differ
(collection types, downcasts, output parameters) use ``_ocp_compat``.
"""

import importlib
import importlib.abc
import importlib.metadata
import importlib.util
import sys
from collections.abc import Sequence
from importlib.machinery import ModuleSpec
from types import ModuleType, SimpleNamespace


def _build123d_binding() -> str:
    """The binding the installed build123d depends on.

    Not simply whichever is importable: upgrading build123d leaves the old OCP
    wheel behind, and CadQuery installs OCP next to nanocct. Read from package
    metadata so choosing does not have to import build123d.
    """
    try:
        requires = importlib.metadata.requires("build123d") or []
    except importlib.metadata.PackageNotFoundError:  # not installed as a package
        return "OCP" if importlib.util.find_spec("OCP") else "nanocct"
    return "nanocct" if any(r.startswith("nanocct") for r in requires) else "OCP"


BINDING = _build123d_binding()


class _Alias(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """Make ``build123d_mcp.occt.X`` the very module object ``<binding>.X``."""

    _PREFIX = f"{__name__}."

    def find_spec(
        self, fullname: str, path: Sequence[str] | None, target: ModuleType | None = None
    ) -> ModuleSpec | None:
        if not fullname.startswith(self._PREFIX):
            return None
        return importlib.util.spec_from_loader(fullname, self)

    def create_module(self, spec: ModuleSpec) -> ModuleType:
        module = importlib.import_module(f"{BINDING}.{spec.name[len(self._PREFIX) :]}")
        if spec.name == f"{self._PREFIX}TopoDS" and not hasattr(module, "TopoDS"):
            # OCP groups the downcasts in a ``TopoDS`` object, also spelled ``Face_s``;
            # nanocct has them directly on the module as ``Face``.
            casts = {
                name: getattr(module, name)
                for name in (
                    "CompSolid",
                    "Compound",
                    "Edge",
                    "Face",
                    "Shell",
                    "Solid",
                    "Vertex",
                    "Wire",
                )
            }
            module.TopoDS = SimpleNamespace(  # type: ignore[attr-defined]
                **casts, **{f"{name}_s": cast for name, cast in casts.items()}
            )
        return module

    def exec_module(self, module: ModuleType) -> None:
        pass


sys.meta_path.insert(0, _Alias())
