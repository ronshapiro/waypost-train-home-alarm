"""Verify the standalone plugin obeys Waypost's public plugin API boundary."""

from __future__ import annotations

import ast
from pathlib import Path

SOURCE_ROOT = Path(__file__).parent.parent / "src" / "waypost_train_home_alarm"


def _imports(path: Path) -> list[str]:
  names: list[str] = []
  for node in ast.walk(ast.parse(path.read_text())):
    if isinstance(node, ast.Import):
      names.extend(alias.name for alias in node.names)
    elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
      names.append(node.module)
  return names


def test_plugin_imports_only_waypost_api_and_no_restricted_modules():
  for path in sorted(SOURCE_ROOT.rglob("*.py")):
    for module_name in _imports(path):
      top_level = module_name.split(".")[0]
      assert top_level not in {"subprocess", "neonize"}, (
        f"{path.name} imports forbidden module {module_name}"
      )
      if top_level == "waypost":
        assert module_name in {"waypost.api", "waypost.parsing"}, (
          f"{path.name} imports internal waypost module {module_name}"
        )
