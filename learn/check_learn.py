#!/usr/bin/env python3
"""Sanity checks for the learn/ section: relative links, chapter map, lab/chapter counts, glossary.

Usage:  python3 check_learn.py          (exit 0 = OK, 1 = problems)
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main() -> int:
    problems: list[str] = []
    md = sorted(HERE.glob("*.md"))

    # 1) every relative markdown link resolves to a file
    for f in md:
        s = f.read_text(encoding="utf-8")
        for m in re.finditer(r"\]\(([^)#]+)(#[^)]*)?\)", s):
            t = m.group(1)
            if t.startswith(("http", "mailto")):
                continue
            if not (f.parent / t).resolve().exists():
                problems.append(f"{f.name}: broken link {t}")

    # 2) chapters + README chapter map
    chapters = sorted(p.name for p in HERE.glob("[0-9][0-9]-*.md"))
    readme = (HERE / "README.md").read_text(encoding="utf-8")
    for c in chapters:
        if f"]({c})" not in readme:
            problems.append(f"README chapter map misses {c}")

    # 3) lab numbering and the counts claimed in README
    labs = re.findall(r"(?m)^## Lab (\d+) ", (HERE / "09-动手实验.md").read_text(encoding="utf-8"))
    if [int(x) for x in labs] != list(range(1, len(labs) + 1)):
        problems.append(f"Lab numbering is not 1..N: {labs}")
    for pat, actual, what in ((r"(\d+) 个 Lab", len(labs), "labs"),
                              (r"全部 (\d+) 章", len(chapters), "chapters")):
        claimed = {int(x) for x in re.findall(pat, readme)}
        if claimed and claimed != {actual}:
            problems.append(f"README claims {claimed} {what}, found {actual}")

    # 4) glossary size
    gl = (HERE / "术语表.md").read_text(encoding="utf-8")
    rows = [l for l in gl.splitlines()
            if l.startswith("| ") and "---" not in l and not l.startswith("| 中文 ")]
    print(f"chapters={len(chapters)} labs={len(labs)} glossary_terms={len(rows)} md_files={len(md)}")

    if problems:
        print("PROBLEMS:")
        for p in problems:
            print("  -", p)
        return 1
    print("learn/ check OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
