"""Every reason code the backend can give has a text on the Analytics page (Story 36-5c)."""
import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "backend" / "app"
READINGS = APP / "db" / "repositories" / "post_metrics.py"
SERVICE = APP / "services" / "analytics.py"
SOURCES = [*sorted((APP / "integrations").glob("*metric*.py")), SERVICE]
INTERNAL = {"number_refused", "post_refused"}  # turned into MetricSet.refused_reason before it is stored


def _parse(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"))


def _constants(tree: ast.Module) -> dict[str, str]:
    return {
        target.id: node.value.value
        for node in tree.body if isinstance(node, (ast.Assign, ast.AnnAssign))
        for target in (node.targets if isinstance(node, ast.Assign) else [node.target])
        if isinstance(target, ast.Name) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)
    }


def _leaves(node: ast.AST, constants: dict[str, str]) -> set[str]:
    """The strings an expression can evaluate to."""
    if isinstance(node, ast.Constant):
        return {node.value} if isinstance(node.value, str) else set()
    if isinstance(node, ast.Name):
        return {constants[node.id]} if node.id in constants else set()
    if isinstance(node, ast.IfExp):
        return _leaves(node.body, constants) | _leaves(node.orelse, constants)
    if isinstance(node, (ast.BoolOp, ast.Tuple)):
        parts = node.values if isinstance(node, ast.BoolOp) else node.elts
        return set().union(*(_leaves(part, constants) for part in parts))
    return set()


def reason_codes(path: Path) -> set[str]:
    tree = _parse(path)
    # ``not_connected`` is a constant that the service imports.
    constants = _constants(_parse(READINGS)) | _constants(tree)
    found = {code for name, code in _constants(tree).items() if "REASON" in name}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any("reason" in ast.unparse(target).lower() for target in targets):
                found |= _leaves(node.value, constants)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and "reason" in node.name:
            for inner in ast.walk(node):
                if isinstance(inner, ast.Return) and inner.value is not None:
                    found |= _leaves(inner.value, constants)
        elif isinstance(node, ast.Call):
            for keyword in node.keywords:
                if keyword.arg and "reason" in keyword.arg:
                    found |= _leaves(keyword.value, constants)
            if getattr(node.func, "id", "") == "_unavailable":
                found |= _leaves(node.args[2], constants)
    return found - INTERNAL


def frontend_reasons() -> dict[str, str]:
    """Each code of REASONS in ``frontend/lib/postMetrics.ts``, with the source of its entry."""
    source = (ROOT / "frontend" / "lib" / "postMetrics.ts").read_text(encoding="utf-8").replace("\r\n", "\n")
    block = source.split("export const REASONS", 1)[1].split("\n};", 1)[0]
    parts = re.split(r"^  (\w+): ", block, flags=re.M)
    return dict(zip(parts[1::2], parts[2::2]))


@pytest.mark.parametrize(("path", "known"), [
    (APP / "integrations" / "meta_metrics.py", {"permission_missing", "not_enough_viewers", "page_under_100_likes"}),
    (APP / "integrations" / "linkedin_metrics.py", {"scope_missing", "consent_revoked", "org_total_only"}),
    (APP / "integrations" / "metric_table.py", {"metric_unsupported", "reel_stats_unsupported"}),
    (SERVICE, {"not_connected", "no_snapshot", "post_unknown", "too_old", "story_ended", "no_data_yet"}),
], ids=lambda value: value.stem if isinstance(value, Path) else "")
def test_the_codes_are_found_in_each_source(path, known):
    assert path in SOURCES
    assert known <= reason_codes(path), f"the reader above no longer fits {path.name}"


@pytest.mark.parametrize("path", SOURCES, ids=lambda path: path.stem)
def test_every_reason_code_has_a_text_in_the_frontend(path):
    codes = reason_codes(path)
    assert codes, f"no reason code found in {path.name}"
    missing = sorted(codes - frontend_reasons().keys())
    assert not missing, f"{path.name}: no text for {missing} in frontend/lib/postMetrics.ts"


def test_the_page_offers_a_reconnect_for_the_reasons_that_it_fixes():
    tree = _parse(READINGS)
    constants = _constants(tree)
    fixed = next(
        _leaves(node.value, constants) for node in tree.body
        if isinstance(node, ast.Assign) and ast.unparse(node.targets[0]) == "FIXED_BY_RECONNECT"
    )
    offered = {
        code for code, entry in frontend_reasons().items()
        if entry.startswith("fixedByReconnect(") or "reconnect: true" in entry
    }
    assert offered == fixed
