"""Parse Python files into functions, methods and classes, and rank them with BM25."""
from __future__ import annotations

import ast
import math
import os
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

SKIP = {".git", ".venv", "venv", "node_modules", "__pycache__", "build", "dist", ".tox", "site-packages"}
STOP = set("a an and are as at be by for from if in into is it its of on or that the this to with "
           "self def return none true false import".split())


@dataclass
class Chunk:
    file: str
    start: int
    end: int
    name: str        # qualified: Class.method
    kind: str        # function | method | class | module | window
    text: str
    doc: str = ""
    calls: set[str] = field(default_factory=set)

    @property
    def ref(self) -> str:
        return f"{self.file}:{self.start}-{self.end}"


def stem(w: str) -> str:
    for suffix, keep in (("ies", "y"), ("ing", ""), ("ed", ""), ("es", ""), ("s", "")):
        if w.endswith(suffix) and len(w) - len(suffix) >= 3:
            return w[: -len(suffix)] + keep
    return w


def tokenize(text: str, split: bool = True) -> list[str]:
    """Words, with identifiers split: parse_HTTPHeader -> parse, http, header."""
    out = []
    for word in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", text):
        if not split:
            out.append(word.lower())
            continue
        for part in re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+", word):
            part = part.lower()
            if part not in STOP and len(part) > 1:
                out.append(stem(part))
    return out


def python_files(root: Path):
    for base, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP and not d.startswith("."))
        for f in sorted(files):
            path = Path(base) / f
            if f.endswith(".py") and not path.is_symlink():
                yield path


def call_names(node: ast.AST) -> set[str]:
    out = set()
    for n in ast.walk(node):
        if isinstance(n, ast.Call):
            f = n.func
            out.add(f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else "")
    return out - {""}


def parse_file(path: Path, rel: str) -> list[Chunk]:
    source = path.read_text(encoding="utf-8", errors="replace")
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return []
    lines, chunks = source.splitlines(), []

    def visit(body, prefix: str, in_class: bool):
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                start = min([node.lineno] + [d.lineno for d in node.decorator_list])
                chunks.append(Chunk(rel, start, node.end_lineno, prefix + node.name,
                                    "method" if in_class else "function",
                                    "\n".join(lines[start - 1: node.end_lineno]),
                                    ast.get_docstring(node) or "", call_names(node)))
            elif isinstance(node, ast.ClassDef):
                first = next((n.lineno for n in node.body
                              if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))), node.end_lineno + 1)
                end = max(node.lineno, min(first - 1, node.end_lineno))
                chunks.append(Chunk(rel, node.lineno, end, prefix + node.name, "class",
                                    "\n".join(lines[node.lineno - 1: end]), ast.get_docstring(node) or ""))
                visit(node.body, prefix + node.name + ".", True)
            elif isinstance(node, (ast.If, ast.Try)):
                visit(node.body + node.orelse, prefix, in_class)

    visit(tree.body, "", False)
    top = [n for n in tree.body if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
    if top:
        text = "\n".join(ast.get_source_segment(source, n) or "" for n in top)[:4000]
        chunks.append(Chunk(rel, top[0].lineno, top[-1].end_lineno, rel, "module", text,
                            ast.get_docstring(tree) or ""))
    return chunks


class BM25:
    def __init__(self, docs: list[Counter], k1: float = 1.2, b: float = 0.75):
        self.k1, self.b = k1, b
        self.lengths = [sum(d.values()) for d in docs]
        self.avg = sum(self.lengths) / max(1, len(docs)) or 1.0
        self.postings: dict[str, list[tuple[int, float]]] = defaultdict(list)
        for i, d in enumerate(docs):
            for term, tf in d.items():
                self.postings[term].append((i, tf))
        self.n = len(docs)

    def scores(self, query: list[str]) -> dict[int, float]:
        out: dict[int, float] = defaultdict(float)
        for term in set(query):
            posting = self.postings.get(term, [])
            idf = math.log(1 + (self.n - len(posting) + 0.5) / (len(posting) + 0.5))
            for i, tf in posting:
                norm = self.k1 * (1 - self.b + self.b * self.lengths[i] / self.avg)
                out[i] += idf * tf * (self.k1 + 1) / (tf + norm)
        return out


class CodeIndex:
    def __init__(self, root: str | Path, name_weight: float = 3.0, path_weight: float = 1.0,
                 split: bool = True, chunks: list[Chunk] | None = None):
        self.root, self.split = Path(root).resolve(), split
        if chunks is None:
            chunks = [c for p in python_files(self.root)
                      for c in parse_file(p, p.relative_to(self.root).as_posix())]
        self.chunks = chunks
        docs = []
        for c in chunks:
            d = Counter(tokenize(c.text, split))
            for field_text, weight in ((c.name, name_weight), (c.file, path_weight)):
                if weight and c.kind != "window":
                    for t in tokenize(field_text, split):
                        d[t] += weight
            docs.append(d)
        self.bm25 = BM25(docs)

    def search(self, query: str, k: int = 5) -> list[tuple[Chunk, float]]:
        s = self.bm25.scores(tokenize(query, self.split))
        top = sorted(s.items(), key=lambda v: (-v[1], v[0]))[:k]
        return [(self.chunks[i], score) for i, score in top]

    def symbols(self, name: str) -> list[Chunk]:
        want = name.lower()
        return [c for c in self.chunks if c.kind not in ("module", "window")
                and (c.name.lower() == want or c.name.lower().split(".")[-1] == want)]

    def callers(self, name: str) -> list[Chunk]:
        last = name.split(".")[-1]
        return [c for c in self.chunks if last in c.calls]
