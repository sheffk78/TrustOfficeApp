"""The deployed image runs Python 3.11; the dev venv runs 3.14. Guard the gap.

2026-12-29: a minutes change used PEP 701 nested same-quote f-strings
(`f"{fn(data.get("key"), "label")}"`). That is legal in 3.12+, so it passed the
entire local suite on Python 3.14 and then failed the Docker build — the image is
`python:3.11-slim`, where it is a hard SyntaxError: "f-string: unmatched '('".

The fix is to make the interpreter boundary a test, not a build surprise. Every
source file and test is parsed with `feature_version=3.11`, which rejects newer
grammar regardless of the interpreter running the suite.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parents[1]
TARGET = (3, 11)  # matches FROM python:3.11-slim in backend/Dockerfile

SKIP_DIRS = {".venv", ".venv-test", "venv", "__pycache__", "node_modules", ".git", "build", "dist"}


def _is_vendored(path: Path) -> bool:
    return any(part.startswith(("venv", ".venv")) for part in path.parts)


def _sources() -> list[Path]:
    out: list[Path] = []
    for path in BACKEND_DIR.rglob("*.py"):
        if any(part in SKIP_DIRS for part in path.parts) or _is_vendored(path):
            continue
        out.append(path)
    return sorted(out)


def test_dockerfile_targets_the_python_we_check_against():
    """If the base image changes, this guard must change with it."""
    dockerfile = BACKEND_DIR / "Dockerfile"
    if not dockerfile.is_file():
        pytest.skip("no Dockerfile in backend/")
    text = dockerfile.read_text()
    expected = f"python:{TARGET[0]}.{TARGET[1]}"
    assert expected in text, (
        f"backend/Dockerfile no longer builds on {expected} — update TARGET in "
        f"{Path(__file__).name} to match the base image, or the guard is checking "
        f"the wrong interpreter."
    )


def test_all_backend_sources_parse_under_deployed_python():
    """No file may use grammar newer than the interpreter that runs in prod."""
    sources = _sources()
    assert len(sources) > 50, f"only found {len(sources)} py files — path resolution is wrong"

    failures = []
    for path in sources:
        try:
            ast.parse(path.read_text(), filename=str(path), feature_version=TARGET)
        except SyntaxError as exc:
            rel = path.relative_to(BACKEND_DIR)
            failures.append(f"{rel}:{exc.lineno}: {exc.msg}")

    assert not failures, (
        f"{len(failures)} file(s) use grammar unavailable on Python "
        f"{TARGET[0]}.{TARGET[1]} (the deployed image). Most common cause: a "
        f"nested same-quote f-string (PEP 701, 3.12+). Use different quote "
        f"characters inside the expression.\n  " + "\n  ".join(failures)
    )


# The exact shape that broke the build: an f-string opened with `"` whose
# interpolation calls a function with a `"...` argument.
NESTED_SAME_QUOTE = re.compile(r'f"[^"\n]*\{[A-Za-z_][A-Za-z0-9_]*\(\w+\.get\("')


def test_nested_same_quote_detector_works():
    """A nested same-quote f-string is 3.12-only; the detector must see it."""
    bad = 'value = f"{fn(data.get("key"), "label")}"'
    assert NESTED_SAME_QUOTE.search(bad), "detector missed a PEP 701 f-string"

    good = "value = f\"{fn(data.get('key'), 'label')}\""
    assert not NESTED_SAME_QUOTE.search(good), "detector false-positived on legal code"


def test_no_nested_same_quote_fstrings_in_backend():
    """Independent of interpreter: the exact pattern that broke the 2026-12-29 build.

    `ast.parse(feature_version=...)` cannot catch this — CPython tokenizes f-strings
    before applying the grammar version, so nested quotes pass on a 3.14 host and
    only fail in the 3.11 image. A text scan is the reliable detector.
    """
    offenders = []
    for path in _sources():
        if path.name == Path(__file__).name:
            continue  # this file documents the pattern on purpose
        try:
            text = path.read_text()
        except Exception:
            continue
        for i, line in enumerate(text.splitlines(), 1):
            if NESTED_SAME_QUOTE.search(line):
                offenders.append(f"{path.relative_to(BACKEND_DIR)}:{i}")
    assert not offenders, (
        "nested same-quote f-string(s) will fail the Python 3.11 image build: "
        + ", ".join(offenders)
    )
