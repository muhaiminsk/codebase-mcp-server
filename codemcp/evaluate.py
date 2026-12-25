"""Retrieval quality on real packages.

Each documented function gives one question: the first sentence of its docstring. All
docstrings are removed from the index first, so the answer has to be found from the code.
The ranking weights were fixed before any package was measured.

    pip install -e ".[eval]"
    python -m codemcp.evaluate
"""
from __future__ import annotations

import ast
import importlib.metadata
import importlib.util
import json
import re
import time
from collections import Counter
from pathlib import Path

from .index import Chunk, CodeIndex, python_files

PACKAGES = ["click", "jinja2", "flask", "requests", "networkx"]


def package_dir(name: str) -> Path:
    return Path(importlib.util.find_spec(name).origin).parent


def strip_docstrings(root: Path) -> dict[str, list[str]]:
    """File -> lines with every docstring blanked. Line numbers do not move."""
    out = {}
    for path in python_files(root):
        src = path.read_text(encoding="utf-8", errors="replace")
        lines = src.splitlines()
        try:
            tree = ast.parse(src)
        except (SyntaxError, ValueError):
            continue
        for node in ast.walk(tree):
            if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) \
                    and ast.get_docstring(node) is not None:
                d = node.body[0]
                if d.lineno == node.__dict__.get("lineno"):
                    continue
                for i in range(d.lineno - 1, d.end_lineno):
                    lines[i] = ""
        out[path.relative_to(root).as_posix()] = lines
    return out


def dataset(root: Path) -> tuple[list[Chunk], list[tuple[str, Chunk]], dict]:
    lines = strip_docstrings(root)
    chunks = CodeIndex(root).chunks
    questions = []
    for c in chunks:
        if c.kind == "module":
            if c.doc:      # drop the module docstring, keep the other top-level statements
                src = (root / c.file).read_text(encoding="utf-8", errors="replace")
                first = ast.get_source_segment(src, ast.parse(src).body[0]) or ""
                c.text = c.text.removeprefix(first[:4000])
            continue
        c.text = "\n".join(lines[c.file][c.start - 1:c.end])
        if c.kind == "class" or not c.doc or "/tests/" in "/" + c.file:
            continue
        q = re.split(r"(?<=[.!?])\s|\n\s*\n", c.doc.strip())[0].replace("\n", " ")
        if len(q.split()) >= 5:
            questions.append((q, c))
    seen = Counter(q for q, _ in questions)
    return chunks, [(q, c) for q, c in questions if seen[q] == 1], lines


def windows(lines: dict[str, list[str]], size: int = 40) -> list[Chunk]:
    return [Chunk(f, i + 1, min(i + size, len(ls)), f, "window", "\n".join(ls[i:i + size]))
            for f, ls in lines.items() for i in range(0, len(ls), size)]


def measure(index: CodeIndex, questions) -> dict:
    ranks, t = [], time.perf_counter()
    for q, gold in questions:
        rank = 0
        for i, (c, _) in enumerate(index.search(q, 10), 1):
            if c is gold or (c.kind == "window" and c.file == gold.file and c.start <= gold.start <= c.end):
                rank = i
                break
        ranks.append(rank)
    n = len(ranks)
    return {"recall_1": round(100 * sum(r == 1 for r in ranks) / n, 1),
            "recall_5": round(100 * sum(0 < r <= 5 for r in ranks) / n, 1),
            "recall_10": round(100 * sum(r > 0 for r in ranks) / n, 1),
            "mrr_10": round(sum(1 / r for r in ranks if r) / n, 3),
            "ms_per_query": round(1000 * (time.perf_counter() - t) / n, 2)}


def variants(root, chunks, lines):
    return {"40-line windows": CodeIndex(root, split=False, chunks=windows(lines)),
            "whole functions": CodeIndex(root, 0, 0, split=False, chunks=chunks),
            "+ split identifiers": CodeIndex(root, 0, 0, chunks=chunks),
            "+ name and path weight": CodeIndex(root, chunks=chunks)}


def main() -> None:
    out: dict = {}
    for name in PACKAGES:
        root = package_dir(name)
        chunks, questions, lines = dataset(root)
        out[name] = {"version": importlib.metadata.version(name), "chunks": len(chunks),
                     "questions": len(questions),
                     "results": {k: measure(ix, questions) for k, ix in variants(root, chunks, lines).items()}}
    Path("results").mkdir(exist_ok=True)
    Path("results/results.json").write_text(json.dumps(out, indent=2) + "\n")
    for name, r in out.items():
        print(f"{name} {r['version']}: {r['questions']} questions, {r['chunks']} chunks")
        for k, m in r["results"].items():
            print("  ", k.ljust(24), m)


if __name__ == "__main__":
    main()
