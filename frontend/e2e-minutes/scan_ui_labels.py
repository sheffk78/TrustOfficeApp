#!/usr/bin/env python3
"""Static scanner: derive the visible-label -> control map for every minutes
template from the form JSX (read-only; parses source, never imports React).

Why: the backend registry (`template_registry.py`) is the truth about *fields*,
but the UI is hand-written per template (`MinutesTemplateFormPage.js` +
`minutesTemplateForm/FormSections*.js`). The only stable anchor a browser
harness has is the visible <Label> text and the control that follows it. This
scanner reads the JSX and emits, per template section component, the list of
(label, control_kind, input_type, placeholder, option_texts).

Output: e2e-minutes/ui_scan.json (review input for fixturegen.py — NOT a fixture).
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
FRONTEND = HERE.parent
SRC = FRONTEND / "src" / "pages"
OUT = HERE / "ui_scan.json"

# Which template uses which section component. Source of truth is the
# `templateType === '...' && (<XxxFields` render blocks in the page file.
PAGE = SRC / "MinutesTemplateFormPage.js"
SECTIONS = [SRC / "minutesTemplateForm" / "FormSections1.js",
            SRC / "minutesTemplateForm" / "FormSections2.js"]
MEETING = SRC / "minutesTemplateForm" / "MeetingInfoFields.js"


def read(p: Path) -> str:
    return p.read_text(encoding="utf-8")


def strip_comments(src: str) -> str:
    src = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    src = re.sub(r"^\s*//.*$", "", src, flags=re.M)
    return src


def template_to_component_map(page_src: str) -> dict[str, list[str]]:
    """Return {template_type: [ComponentName, ...]} from the render blocks."""
    out: dict[str, list[str]] = {}
    flat = page_src.replace("\n", " ")
    # Each render block: {templateType === 'x' (|| templateType === 'y') && ( <Comp
    # Match each `templateType === 'x'` then walk forward through `||` terms only.
    for m in re.finditer(r"templateType\s*===?\s*['\"]([a-z_]+)['\"]", flat):
        t = m.group(1)
        rest = flat[m.end():]
        mm = re.match(r"(?:\s*\|\|\s*templateType\s*===?\s*['\"][a-z_]+['\"])*\s*\)?\s*&&\s*\(\s*<([A-Za-z][A-Za-z]*)\b", rest)
        if mm:
            comp = mm.group(1)
            out.setdefault(t, [])
            if comp not in out[t]:
                out[t].append(comp)
    return out


def inline_block_bodies(page_src: str) -> dict[str, str]:
    """For render blocks that are inline JSX (``<div className=\"card-trust\">``
    rather than a component), return {template_type: block_source}.

    A block runs from its render condition to the next ``templateType ===`` or
    ``templateType !==`` render condition in the same JSX level.
    """
    out: dict[str, str] = {}
    for m in re.finditer(
        r"\(\s*templateType\s*===?\s*['\"]([a-z_]+)['\"](?:\s*\|\|\s*templateType\s*===?\s*['\"][a-z_]+['\"])*\s*\)\s*&&\s*\("
        r"|templateType\s*===?\s*['\"]([a-z_]+)['\"]\s*&&\s*\(",
        page_src,
    ):
        t = m.group(1) or m.group(2)
        nxt = re.search(r"\{\(?\s*templateType\s*[!=]==?\s*['\"]", page_src[m.end():])
        end = m.end() + (nxt.start() if nxt else min(len(page_src) - m.end(), 60000))
        block = page_src[m.end():end]
        # Only inline blocks: they begin with whitespace then <div / <section
        if re.match(r"\s*<(div|section|form)\b", block):
            out[t] = block
    return out


def component_bodies(src: str) -> dict[str, str]:
    """Return {ComponentName: body_source} for `export const X = (...) => (` blocks."""
    bodies: dict[str, str] = {}
    for m in re.finditer(r"export const ([A-Z][A-Za-z]+)\s*=\s*\(", src):
        name = m.group(1)
        start = m.start()
        # component ends at next `export const` or EOF
        nxt = re.search(r"\nexport const [A-Z]", src[m.end():])
        end = m.end() + nxt.start() if nxt else len(src)
        bodies[name] = src[start:end]
    return bodies


LABEL_RE = re.compile(r"<Label[^>]*>(?P<text>[^<{]+)</Label>")
FIELDLABEL_RE = re.compile(r"<FieldLabel[^>]*label=[\"'](?P<text>[^\"']+)[\"']")


def controls_after(body: str, pos: int) -> list[dict]:
    """Look at the JSX following a label for the first control."""
    window = body[pos: pos + 2500]
    kinds: list[dict] = []
    # Radix Select -> option texts
    sel = re.search(r"<Select\b", window)
    ta = re.search(r"<Textarea\b", window)
    inp = re.search(r"<Input\b(?P<attrs>[^>]*)>", window, flags=re.S)
    chk = re.search(r"<Checkbox\b", window)
    cand = []
    if sel:
        cand.append((sel.start(), "select"))
    if ta:
        cand.append((ta.start(), "textarea"))
    if inp:
        cand.append((inp.start(), "input"))
    if chk:
        cand.append((chk.start(), "checkbox"))
    if not cand:
        return kinds
    pos0, kind = min(cand, key=lambda c: c[0])
    info = {"kind": kind}
    if kind == "input" and inp:
        attrs = inp.group("attrs")
        t = re.search(r"\btype=[\"']([a-z]+)[\"']", attrs)
        info["type"] = t.group(1) if t else "text"
        ph = re.search(r"placeholder=[\"']([^\"']*)[\"']", attrs)
        if ph:
            info["placeholder"] = ph.group(1)
        aria = re.search(r"aria-label=[\"']([^\"']*)[\"']", attrs)
        if aria:
            info["aria"] = aria.group(1)
    if kind == "select" and sel:
        seg = window[sel.start(): sel.start() + 2500]
        info["options"] = re.findall(r"<SelectItem[^>]*value=[\"'][^\"']+[\"'][^>]*>([^<]+)</SelectItem>", seg)
    return [info]


def scan_component(name: str, body: str) -> list[dict]:
    rows: list[dict] = []
    for m in LABEL_RE.finditer(body):
        text = m.group("text").strip()
        if not text or text.endswith(":"):
            pass
        rows.append({"label": text, **({"controls": controls_after(body, m.end())} or {})})
    for m in FIELDLABEL_RE.finditer(body):
        text = m.group("text").strip()
        rows.append({"label": text, "fieldlabel": True,
                     "controls": controls_after(body, m.end())})
    return rows


def main() -> int:
    page = strip_comments(read(PAGE))
    t2c = template_to_component_map(page)
    all_sections: dict[str, str] = {}
    for p in SECTIONS:
        all_sections.update(component_bodies(strip_comments(read(p))))
    result: dict[str, Any] = {}
    inline = inline_block_bodies(page)
    for t, comps in t2c.items():
        result[t] = {"components": comps, "labels": []}
        for c in comps:
            body = all_sections.get(c)
            if body is None:
                # Inline block in the page (not a named component)
                body = inline.get(t)
            if body is None:
                continue
            for row in scan_component(c, body):
                row["component"] = c
                result[t]["labels"].append(row)
    for t, block in inline.items():
        if t in result:
            continue
        result[t] = {"components": ["(inline)"], "labels": [
            {**row, "component": "(inline)"} for row in scan_component("(inline)", block)
        ]}
    # Common header applies to every template
    meeting_rows = scan_component("MeetingInfoFields", strip_comments(read(MEETING)))
    result["_common_header"] = {"components": ["MeetingInfoFields"], "labels": meeting_rows}
    # Templates with no template-specific section (pure common header or special page)
    all_ids = template_ids()
    result["_templates_without_section"] = sorted(t for t in all_ids if t not in t2c)
    result["_all_template_ids"] = all_ids
    OUT.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"wrote {OUT} ({len(result)} templates + common header)")
    return 0


def template_ids() -> list[str]:
    sys.path.insert(0, str(FRONTEND.parent / "backend"))
    try:
        import contextlib, io
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            from routers.template_registry import TEMPLATE_REGISTRY  # type: ignore
        return sorted(TEMPLATE_REGISTRY)
    except Exception as e:  # pragma: no cover
        print(f"WARN: could not import registry: {e}", file=sys.stderr)
        return []


if __name__ == "__main__":
    sys.exit(main())
