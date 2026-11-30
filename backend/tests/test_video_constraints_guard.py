"""Story 29.1 guard: no backend module outside the constraint-map hardcodes a video limit.

AD-9 says the upload validator and every publish-time guard read one shared
constraint-map. This test fails when another module under ``app/``:

1. assigns a literal value (a number, a number expression such as
   ``300 * 1_000_000``, or a set, tuple or list of strings) to a name, in any
   case, that contains "video" plus a limit word (max, min, bytes, duration,
   seconds, fps, frame, bitrate, aspect, width, height, codec, container,
   size, length), or
2. writes one of the map's byte limits (as a number or a number expression) on
   a line that mentions video or reel, or one of its length limits on a line
   that mentions video or reel together with duration or length.

Timeouts and poll waits (300 seconds is common) are not limits and are not
flagged unless the line talks about a video's duration or length.
The map lives in ``app/services/video_constraints.py``; import from it instead.
"""

import ast
import sys
from pathlib import Path

from app.services.video_constraints import PLANNED_VIDEO_CONSTRAINTS, VIDEO_CONSTRAINTS

APP_DIR = Path(__file__).resolve().parents[1] / "app"
MAP_MODULE = Path(__file__).resolve().parents[1] / "app" / "services" / "video_constraints.py"
LIMIT_TOKENS = (
    "max", "min", "bytes", "duration", "seconds", "fps", "frame", "bitrate",
    "aspect", "width", "height", "codec", "container", "size", "length",
)


def _entries():
    return [*VIDEO_CONSTRAINTS.values(), *PLANNED_VIDEO_CONSTRAINTS.values()]


def _byte_limits() -> set[float]:
    return {
        float(v)
        for e in _entries()
        for v in (e.max_bytes, e.min_bytes)
        if v is not None and v >= 1_000_000
    }


def _duration_limits() -> set[float]:
    return {
        float(v)
        for e in _entries()
        for v in (e.max_duration_seconds, e.min_duration_seconds)
        if v is not None and v >= 60
    }


def _fold(node):
    """Evaluate a numeric literal or a +, -, *, / expression of literals; else None."""
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return float(node.value)
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Mult, ast.Add, ast.Sub, ast.Div, ast.Pow)):
        left, right = _fold(node.left), _fold(node.right)
        if left is None or right is None:
            return None
        try:
            if isinstance(node.op, ast.Mult):
                return left * right
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Pow):
                return left ** right
            return left / right
        except (ZeroDivisionError, OverflowError):
            return None
    return None


def _is_literal_value(node) -> bool:
    if node is None:
        return False
    if _fold(node) is not None:
        return True
    if isinstance(node, ast.Call) and getattr(node.func, "id", "") in {"frozenset", "set", "tuple"} and node.args:
        return _is_literal_value(node.args[0])
    if isinstance(node, (ast.Set, ast.Tuple, ast.List)) and node.elts:
        return all(isinstance(e, ast.Constant) and isinstance(e.value, str) for e in node.elts)
    return False


def _names(target) -> list[str]:
    if isinstance(target, ast.Name):
        return [target.id]
    if isinstance(target, ast.Attribute):
        return [target.attr]
    if isinstance(target, (ast.Tuple, ast.List)):
        return [n for elt in target.elts for n in _names(elt)]
    return []


def _looks_like_video_limit(name: str) -> bool:
    lowered = name.lower()
    return "video" in lowered and any(token in lowered for token in LIMIT_TOKENS)


def _mentions_video(text: str) -> bool:
    return "video" in text or "reel" in text


def _app_modules():
    for path in APP_DIR.rglob("*.py"):
        if path.resolve() == MAP_MODULE.resolve():
            continue
        yield path


def _violations() -> list[str]:
    byte_limits, duration_limits = _byte_limits(), _duration_limits()
    found: list[str] = []
    for path in _app_modules():
        source = path.read_text(encoding="utf-8-sig")
        tree = ast.parse(source)
        lines = source.splitlines()
        rel = path.relative_to(APP_DIR)
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                targets, value = node.targets, node.value
            elif isinstance(node, (ast.AnnAssign, ast.AugAssign)):
                targets, value = [node.target], node.value
            else:
                targets, value = [], None
            if _is_literal_value(value):
                for target in targets:
                    for name in _names(target):
                        if _looks_like_video_limit(name):
                            found.append(f"{rel}: assigns {name}")
        seen: set[tuple[int, float]] = set()
        # Only whole expressions count: in ``15 * 60`` the 60 is a factor, not a limit.
        operands = {
            id(child)
            for node in ast.walk(tree)
            if isinstance(node, ast.BinOp) and _fold(node) is not None
            for child in (node.left, node.right)
        }
        for node in ast.walk(tree):
            if not isinstance(node, (ast.Constant, ast.BinOp)) or id(node) in operands:
                continue
            value = _fold(node)
            if value is None:
                continue
            stmt_text = " ".join(lines[node.lineno - 1:(node.end_lineno or node.lineno)]).lower()
            if not _mentions_video(stmt_text):
                continue
            is_byte = value in byte_limits
            is_length = value in duration_limits and ("duration" in stmt_text or "length" in stmt_text)
            if (is_byte or is_length) and (node.lineno, value) not in seen:
                seen.add((node.lineno, value))
                shown = int(value) if value.is_integer() else value
                found.append(f"{rel}:{node.lineno}: literal {shown}")
    return sorted(set(found))


def test_no_module_outside_the_map_hardcodes_a_video_limit():
    assert _violations() == []


def _rogue(tmp_path, monkeypatch, text: str):
    rogue = tmp_path / "app"
    rogue.mkdir()
    (rogue / "rogue.py").write_text(text, encoding="utf-8")
    monkeypatch.setattr(sys.modules[__name__], "APP_DIR", rogue)
    return _violations()


def test_guard_catches_a_named_limit(tmp_path, monkeypatch):
    assert _rogue(tmp_path, monkeypatch, "REEL_VIDEO_MAX_BYTES = 1\n") == ["rogue.py: assigns REEL_VIDEO_MAX_BYTES"]


def test_guard_catches_a_lowercase_named_limit(tmp_path, monkeypatch):
    assert _rogue(tmp_path, monkeypatch, "max_video_seconds = 90\n") == ["rogue.py: assigns max_video_seconds"]


def test_guard_catches_a_codec_list(tmp_path, monkeypatch):
    assert _rogue(tmp_path, monkeypatch, 'VIDEO_CODECS = frozenset({"h264"})\n') == ["rogue.py: assigns VIDEO_CODECS"]


def test_guard_catches_a_literal_limit(tmp_path, monkeypatch):
    found = _rogue(tmp_path, monkeypatch, "if video_size > 300000000:\n    pass\n")
    assert found == ["rogue.py:1: literal 300000000"]


def test_guard_catches_an_expression_limit(tmp_path, monkeypatch):
    found = _rogue(tmp_path, monkeypatch, "if reel_bytes > 300 * 1_000_000:\n    pass\n")
    assert found == ["rogue.py:1: literal 300000000"]


def test_guard_catches_a_length_limit(tmp_path, monkeypatch):
    found = _rogue(tmp_path, monkeypatch, "if video_duration > 15 * 60:\n    pass\n")
    assert found == ["rogue.py:1: literal 900"]


def test_guard_ignores_timeouts_and_schema_fields(tmp_path, monkeypatch):
    text = (
        "claim_ttl_seconds = 300  # reel publish lease\n"
        "await wait_for_video(timeout=300)\n"
        "video_codecs: list[str]\n"
        "max_video_bytes = entry.max_bytes\n"
    )
    assert _rogue(tmp_path, monkeypatch, text) == []


def test_guard_reads_files_with_a_bom(tmp_path, monkeypatch):
    rogue = tmp_path / "app"
    rogue.mkdir()
    (rogue / "bom.py").write_bytes(b"\xef\xbb\xbfVALUE = 1\n")
    monkeypatch.setattr(sys.modules[__name__], "APP_DIR", rogue)
    assert _violations() == []
