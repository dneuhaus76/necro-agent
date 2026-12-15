"""Import-boundary gate for the module layers (see modules/MANIFEST.md).

The layer rules used to live in documentation only, so a new top-level import
could silently re-couple core with io/ui. This test parses every module file
with ast and fails on any violation. Lazy imports inside functions are allowed:
they exist precisely to break the cycle (core.agent peer tool, core.turn _warn_sgr)."""
import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent / "modules"

# Documented exceptions from MANIFEST.md: module path -> set of allowed targets.
ALLOWED = {
    ("core", "agent"): {"io.tools"},        # agent loop calls outside-world tools
    ("core", "tool_dispatch"): {"io.tools"},  # extracted from agent.py, same rule
}


def _module_of(path):
    return ".".join(path.relative_to(ROOT).parts).removesuffix(".py")


def _top_level_imports(tree):
    """Yield imported module names from top-level import statements only."""
    for node in tree.body:  # .body = top level, functions/classes are skipped
        if isinstance(node, ast.Import):
            yield from (a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            yield node.module


def _layer(mod_name):
    parts = mod_name.split(".")
    return parts[1] if len(parts) > 1 else ""


@pytest.mark.parametrize("path", sorted(ROOT.glob("*/*.py")))
def test_layer_rules(path):
    tree = ast.parse(path.read_text())
    key = (_layer(_module_of(path)), Path(path).stem)
    allowed = ALLOWED.get(key, set())
    for imp in _top_level_imports(tree):
        if not imp.startswith("modules."):
            continue
        target = ".".join(imp.split(".")[1:])  # "io.tg" etc., without prefix
        layer = key[0]
        if layer == "ui":
            assert not target.startswith("io."), f"{path.name}: ui must never import io (found {target})"
        elif layer == "core":
            bad_io = target.startswith(("io.tg", "io.api")) and target not in allowed
            bad_ui = target.startswith("ui.")
            assert not bad_io, f"{path.name}: core imports {target} at top level (lazy only)"
            assert not bad_ui, f"{path.name}: core must not import ui at top level"


def test_no_eszett_in_code():
    """Global rule: never write the eszett character in code or comments."""
    offenders = []
    for path in list(ROOT.rglob("*.py")) + [ROOT.parent / "necro.py"]:
        if "__pycache__" in str(path):
            continue
        if "\u00df" in path.read_text():
            offenders.append(str(path))
    assert not offenders, f"eszett found in: {offenders}"
