"""The plugin and its tests import only public FabricGym API.

The plugin is a separate repository. Anything private it or its tests import
would break against a released fabricgym, so this scan keeps them on public
names: no ``fabricgym_results`` and no private ``fabricgym`` name at all (a
subpackage such as ``fabricgym._reporting`` or a module such as
``fabricgym._lazy``) -- whether imported absolutely, relatively, as a private
name from ``fabricgym``, or named in a string (as ``importlib`` or
``monkeypatch`` take it).

It also flags the names of core's own files (a run's manifest, a report's
sidecar, an experiment's record and journal) in a string: reaching them by
name is a guess at core's on-disk layout, so tests build fixtures with
``fabricgym.testing``. Docstrings may still mention them.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterable
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

SCANNED = [
    *sorted((REPO / "fabricgym_otg").rglob("*.py")),
    *sorted((REPO / "tests").rglob("*.py")),
]

# A private module named in a string. This file spells the patterns out, so
# only its imports are checked, not its strings.
PRIVATE_STRING = re.compile(r"\bfabricgym\._\w+(?:\.\w+)*|\bfabricgym_results(?:\.\w+)*")
# The name of one of core's files in a string: a layout guess.
CORE_FILE = re.compile(
    r"(?<![\w-])(manifest\.json|sidecar\.json|experiment\.yaml|experiment\.jsonl)(?![\w.])"
)
CORE_FILE_ALLOWED: set[tuple[Path, str]] = set()


def _docstrings(tree: ast.AST) -> set[int]:
    """The ids of the string constants that are docstrings."""
    out: set[int] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
            and node.body
        ):
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                out.add(id(first.value))
    return out


def _is_private(module: str) -> bool:
    if module == "fabricgym_results" or module.startswith("fabricgym_results."):
        return True
    return module.startswith("fabricgym._")


def _is_private_name(name: str) -> bool:
    """``_x`` is private; a dunder such as ``__version__`` is not."""
    return name.startswith("_") and not (name.startswith("__") and name.endswith("__"))


def _package(path: Path, root: Path) -> list[str]:
    """The dotted package ``path`` belongs to, as parts, relative to ``root``."""
    try:
        parts = list(path.resolve().relative_to(root.resolve()).with_suffix("").parts)
    except ValueError:
        return []
    # A package's __init__.py belongs to the package itself; a module, to its parent.
    return parts[:-1]


def _absolute(node: ast.ImportFrom, path: Path, root: Path) -> str | None:
    if node.level == 0:
        return node.module
    package = _package(path, root)
    if node.level - 1 > len(package):
        return None
    base = package[: len(package) - (node.level - 1)]
    return ".".join([*base, *([node.module] if node.module else [])]) or None


def private_imports(paths: Iterable[Path], *, root: Path = REPO) -> list[str]:
    """Return ``"<path>:<line>: <name>"`` for every private import, private
    module named in a string, or core file name in a non-docstring string.

    Relative imports are resolved against each file's package under ``root``."""
    found: list[tuple[str, int, str]] = []
    this = Path(__file__).resolve()
    for path in paths:
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        docstrings = _docstrings(tree)
        for node in ast.walk(tree):
            names: list[str] = []
            if not isinstance(node, (ast.Import, ast.ImportFrom, ast.Constant)):
                continue
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names if _is_private(alias.name)]
            elif isinstance(node, ast.ImportFrom):
                module = _absolute(node, path, root)
                if module is None:
                    continue
                if _is_private(module):
                    names = [module]
                elif module == "fabricgym":
                    names = [
                        f"fabricgym.{alias.name}"
                        for alias in node.names
                        if _is_private_name(alias.name) and _is_private(f"fabricgym.{alias.name}")
                    ]
            elif (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and path.resolve() != this
            ):
                names = PRIVATE_STRING.findall(node.value)
                if id(node) not in docstrings:
                    names += [
                        name
                        for name in CORE_FILE.findall(node.value)
                        if (path.resolve(), name) not in CORE_FILE_ALLOWED
                    ]
            found.extend((str(path), node.lineno, name) for name in names)
    return [f"{path}:{line}: {name}" for path, line, name in sorted(found)]


def test_plugin_imports_only_public_fabricgym() -> None:
    assert private_imports(SCANNED) == []


def test_scan_catches_a_private_import(tmp_path: Path) -> None:
    f = tmp_path / "m.py"
    f.write_text("def g():\n    from fabricgym._reporting.panels import eligible\n")
    assert private_imports([f]) == [f"{f}:2: fabricgym._reporting.panels"]


def test_scan_catches_a_private_name_from_fabricgym_but_not_a_dunder(tmp_path: Path) -> None:
    f = tmp_path / "m.py"
    f.write_text("from fabricgym import __version__, _reporting, runs\n")
    assert private_imports([f]) == [f"{f}:1: fabricgym._reporting"]


def test_scan_resolves_relative_imports_against_the_package(tmp_path: Path) -> None:
    pkg = tmp_path / "fabricgym_otg"
    pkg.mkdir()
    f = pkg / "m.py"
    f.write_text("from . import render\nfrom .._reporting import panels\nfrom .. import _lazy\n")
    # A relative import resolves against fabricgym_otg: the first stays inside it,
    # and the others climb out of it, so they are not fabricgym names at all.
    assert private_imports([f], root=tmp_path) == []
    g = pkg / "n.py"
    g.write_text("from fabricgym._lazy import x\nimport fabricgym._api_meta\n")
    assert private_imports([g], root=tmp_path) == [
        f"{g}:1: fabricgym._lazy",
        f"{g}:2: fabricgym._api_meta",
    ]


def test_scan_catches_a_private_module_named_in_a_string(tmp_path: Path) -> None:
    f = tmp_path / "m.py"
    f.write_text(
        "import importlib\n"
        'importlib.import_module("fabricgym._lazy")\n'
        'importlib.import_module("fabricgym._reporting.workspace")\n'
        'X = "fabricgym_results.store"\n'
    )
    assert private_imports([f]) == [
        f"{f}:2: fabricgym._lazy",
        f"{f}:3: fabricgym._reporting.workspace",
        f"{f}:4: fabricgym_results.store",
    ]


def test_scan_catches_a_core_file_name_in_a_string(tmp_path: Path) -> None:
    f = tmp_path / "m.py"
    f.write_text(
        '"""A docstring may mention manifest.json."""\n'
        'A = "manifest.json"\n'
        'B = f"{stem}.sidecar.json"\n'
        'C = "experiments/x/experiment.yaml"\n'
        'D = "experiment.jsonl"\n'
        'E = "my_manifest.json"\n'
    )
    assert private_imports([f]) == [
        f"{f}:2: manifest.json",
        f"{f}:3: sidecar.json",
        f"{f}:4: experiment.yaml",
        f"{f}:5: experiment.jsonl",
    ]
