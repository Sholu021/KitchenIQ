"""Guard the narrow, temporarily accepted Pillow advisory exposure."""

import ast
from pathlib import Path


APP_ROOT = Path(__file__).resolve().parents[1] / "app"


def test_application_does_not_import_pillow_or_imagemath():
    """KitchenIQ's PDF reports use text/tables; Pillow is not used by app code.

    CVE-2026-137940 is limited to explicit ImageMath integer divide/modulo
    operations. Keep this guard so the temporary audit exception cannot become
    invalid through a future Pillow import.
    """
    violations = []

    for source_path in APP_ROOT.rglob("*.py"):
        try:
            tree = ast.parse(source_path.read_text(encoding="utf-8"))
        except (OSError, SyntaxError) as exc:
            raise AssertionError(f"Could not inspect {source_path}: {exc}") from exc

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == "PIL" or alias.name.startswith("PIL."):
                        violations.append(f"{source_path}: import {alias.name}")
            elif isinstance(node, ast.ImportFrom):
                if node.module == "PIL" or (node.module or "").startswith("PIL."):
                    imported = ", ".join(alias.name for alias in node.names)
                    violations.append(f"{source_path}: from {node.module} import {imported}")

    assert not violations, (
        "Pillow is temporarily accepted only while KitchenIQ does not use it. "
        "Remove the audit exception and review the new use before merging:\n"
        + "\n".join(violations)
    )
