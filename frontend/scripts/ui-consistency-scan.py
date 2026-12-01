#!/usr/bin/env python3
"""ui-consistency-scan.py

Static gate for TrustOffice frontend dark-mode consistency.
Scans frontend/src/**/*.{js,jsx,css}, flags hard-coded navy/paper text+bg
that bypass the theme's dark-mode remapping. New violations (not in the
baseline JSON) cause a non-zero exit. Baseline is created/updated with
--write-baseline.

Python 3 stdlib only.
"""

import argparse
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent  # .../frontend
SRC = ROOT / "src"
BASELINE_PATH = ROOT / "scripts" / "ui-consistency-baseline.json"

# Regexes for banned patterns
BANNED_JSX = [
    re.compile(r"text-\[#010079\]"),          # raw navy text utility
    re.compile(r"text-\[#000023\]|text-\[#000046\]"),  # navy-900/800
    re.compile(r"bg-\[#F5F5F7\]|bg-\[#F9FAFB\]"),        # raw paper/subtle bg
]

BANNED_CSS = [
    re.compile(r"(?<![-\w])color:\s*var\(--navy\)"),    # direct navy token as text color
    re.compile(r"(?<![-\w])color:\s*#010079"),             # direct navy hex as text color
]

# Files / dirs to skip
SKIP_DIRS = {"node_modules", "build", "dist", "coverage", "test-utils"}
SKIP_FILES = {"ui-consistency-scan.py"}


def should_skip(path: Path) -> bool:
    rel = path.relative_to(ROOT)
    for part in rel.parts:
        if part in SKIP_DIRS:
            return True
    if path.name in SKIP_FILES:
        return True
    return False


def strip_comments(line: str, ext: str) -> str:
    """Remove line/JSX comments so allowlist comments don't confuse matching."""
    if ext in ("js", "jsx"):
        # Strip // comments
        line = re.sub(r"//.*", "", line)
        # Simple JSX comment removal for single-line /* ... */
        line = re.sub(r"/\*.*?\*/", "", line)
    elif ext == "css":
        # Strip single-line /* ... */
        line = re.sub(r"/\*.*?\*/", "", line)
    return line


def strip_css_comments(css_text: str) -> str:
    """Remove /* ... */ comments from CSS for selector/block detection."""
    return re.sub(r"/\*.*?\*/", "", css_text, flags=re.DOTALL)


def extract_class_attr(line: str) -> str:
    """Return className/class string content, or empty if none."""
    for attr in ("className", "class"):
        m = re.search(rf'{attr}=(?:\"|\\\'|\\{{)([^\"\'\\}}]+)', line)
        if m:
            return m.group(1).replace("`", "").strip()
    return ""


def is_allowlisted(line: str, ext: str) -> bool:
    """Return True if the line matches an allowlist pattern."""
    if ext in ("js", "jsx"):
        cls = extract_class_attr(line)
        # dark: prefixed utilities
        if re.search(r"\bdark:", cls):
            return True
        # bg-gold + text-navy on same element
        if "bg-gold" in cls and "text-navy" in cls:
            return True
        # bg-navy or bg-white background with text-white/gold foreground
        if ("bg-navy" in cls or "bg-white" in cls) and ("text-white" in cls or "text-gold" in cls):
            return True
        # text-primary paired with bg-primary or text-primary-foreground
        if "text-primary" in cls and ("bg-primary" in cls or "text-primary-foreground" in cls):
            return True
    return False


def normalize(content: str) -> str:
    return re.sub(r"\s+", " ", content.strip())


def css_selectors(rule_text: str) -> list:
    """Return top-level selectors from a CSS rule block."""
    # Split on first {, then on commas
    head = rule_text.split("{", 1)[0]
    return [s.strip() for s in head.split(",") if s.strip()]


def css_has_dark_counterpart(css_text: str, selector: str) -> bool:
    """
    Check that a .dark <selector> rule exists somewhere in the same CSS file.
    We do a simple textual search for .dark <selector> { ... }.
    """
    pattern = f".dark {selector}"
    idx = css_text.find(pattern)
    if idx == -1:
        return False
    # make sure it is followed by { within reasonable distance
    tail = css_text[idx:idx + len(pattern) + 50]
    return "{" in tail


def scan_file(path: Path, css_cache: dict = None) -> list:
    """Return list of violation dicts for a single file."""
    ext = path.suffix.lstrip(".")
    if ext not in ("js", "jsx", "css"):
        return []

    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return []

    rel = str(path.relative_to(ROOT))
    violations = []

    if css_cache is not None:
        css_cache[rel] = text

    for i, raw in enumerate(text.splitlines(), start=1):
        line = strip_comments(raw, ext)

        if is_allowlisted(line, ext):
            continue

        # JSX / JS utilities
        if ext in ("js", "jsx"):
            for rx in BANNED_JSX:
                for m in rx.finditer(line):
                    violations.append({
                        "relative_path": rel,
                        "line": i,
                        "rule": rx.pattern,
                        "match": m.group(0),
                        "line_content": normalize(raw),
                    })

        # CSS direct navy colors
        if ext == "css":
            css_text_no_comments = strip_css_comments(text)
            for rx in BANNED_CSS:
                for m in rx.finditer(line):
                    # Determine whether this line is inside a .dark-scoped rule block
                    # or has a .dark counterpart elsewhere in the same file.
                    before = "\n".join(css_text_no_comments.splitlines()[:i])
                    rule_start = before.rfind("\n}")
                    if rule_start == -1:
                        rule_start = 0
                    else:
                        rule_start += 2
                    block = css_text_no_comments[rule_start:]
                    block_head = block.split("{", 1)[0]
                    selectors = css_selectors(block_head)

                    dark_block = any(s.startswith(".dark ") or s == ".dark" for s in selectors)
                    has_counterpart = False
                    if not dark_block and selectors:
                        has_counterpart = all(css_has_dark_counterpart(css_text_no_comments, s) for s in selectors)

                    if dark_block or has_counterpart:
                        continue

                    violations.append({
                        "relative_path": rel,
                        "line": i,
                        "rule": rx.pattern,
                        "match": m.group(0),
                        "line_content": normalize(raw),
                        "selectors": selectors,
                    })

    return violations


def key_for(v: dict) -> str:
    return "|".join([
        v["relative_path"],
        v["rule"],
        normalize(v["line_content"]),
    ])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--write-baseline", action="store_true")
    args = parser.parse_args()

    if not SRC.exists():
        print(f"ERROR: source directory not found: {SRC}", file=sys.stderr)
        sys.exit(2)

    all_violations = []
    css_cache = {}
    for path in SRC.rglob("*"):
        if path.is_file() and not should_skip(path):
            all_violations.extend(scan_file(path, css_cache=css_cache))

    baseline_keys = set()
    if BASELINE_PATH.exists():
        try:
            baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
            baseline_keys = {key_for(v) for v in baseline.get("violations", [])}
        except Exception as e:
            print(f"WARNING: could not read baseline: {e}", file=sys.stderr)

    if args.write_baseline:
        BASELINE_PATH.write_text(
            json.dumps({
                "generated": "",
                "note": "Baseline for ui-consistency-scan.py. New violations not in this list fail the gate.",
                "violations": all_violations,
            }, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        print(f"Baseline written: {len(all_violations)} violation(s) to {BASELINE_PATH}")
        sys.exit(0)

    new_violations = [v for v in all_violations if key_for(v) not in baseline_keys]

    if new_violations:
        print(f"UI consistency gate FAILED: {len(new_violations)} new violation(s) (baseline: {len(baseline_keys)})")
        for v in new_violations:
            print(f"  {v['relative_path']}:{v['line']}  {v['match']}  ({v['rule']})")
            print(f"    {v['line_content']}")
        sys.exit(1)
    else:
        print(f"UI consistency gate PASSED: {len(all_violations)} violation(s) matched baseline")
        sys.exit(0)


if __name__ == "__main__":
    main()
