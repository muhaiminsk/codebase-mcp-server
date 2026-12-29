import asyncio
import sys

import pytest
from mcp import Client, StdioServerParameters

from codemcp.evaluate import dataset, measure, windows
from codemcp.index import CodeIndex, stem, tokenize
from codemcp.server import build_server

SHOP = '''"""Shop module."""
import json

TAX = 0.07


def add_sales_tax(amount):
    """Return the price a customer pays after the state takes its part."""
    return amount * (1 + TAX)


class ShoppingCart:
    """Items waiting to be bought."""

    def __init__(self):
        self.items = []

    @property
    def total(self):
        """Work out what everything in the basket costs."""
        return add_sales_tax(sum(self.items))

    def saveToDisk(self, path):
        json.dump(self.items, open(path, "w"))
'''


@pytest.fixture()
def project(tmp_path):
    root = tmp_path / "proj"
    (root / "pkg").mkdir(parents=True)
    (root / "pkg" / "shop.py").write_text(SHOP)
    (root / "broken.py").write_text("def oops(:\n")
    (root / ".secret").mkdir()
    (root / ".secret" / "keys.py").write_text("KEY = 1\n")
    (root / "notes.txt").write_text("private")
    (tmp_path / "outside.py").write_text("PASSWORD = 1\n")
    (root / "link.py").symlink_to(tmp_path / "outside.py")
    return root


def call(root, tool, **args) -> str:
    async def go():
        async with Client(build_server(root)) as c:
            return (await c.call_tool(tool, args)).content[0].text
    return asyncio.run(go())


def test_identifiers_are_split():
    assert tokenize("parse_HTTPHeader2") == ["parse", "http", "header"]
    assert tokenize("saveToDisk") == ["save", "disk"]
    assert stem("queries") == "query" and stem("is") == "is"


def test_chunks_have_exact_lines(project):
    by_name = {c.name: c for c in CodeIndex(project).chunks}
    lines = SHOP.splitlines()
    total = by_name["ShoppingCart.total"]
    assert lines[total.start - 1].strip() == "@property"
    assert lines[total.end - 1].strip() == "return add_sales_tax(sum(self.items))"
    assert by_name["add_sales_tax"].kind == "function" and total.kind == "method"


def test_index_skips_broken_hidden_and_linked_files(project):
    assert {c.file for c in CodeIndex(project).chunks} == {"pkg/shop.py"}


def test_search_finds_camel_case_from_plain_words(project):
    assert CodeIndex(project).search("save the cart to disk")[0][0].name == "ShoppingCart.saveToDisk"
    assert CodeIndex(project).search("zebra") == []


def test_tools_are_listed():
    async def go():
        async with Client(build_server("codemcp")) as c:
            return {t.name for t in (await c.list_tools()).tools}
    assert asyncio.run(go()) == {"search_code", "find_symbol", "find_callers", "read_lines", "project_map"}


def test_every_tool_is_marked_read_only():
    async def go():
        async with Client(build_server("codemcp")) as c:
            return [t.annotations.model_dump(by_alias=True, exclude_none=True) for t in (await c.list_tools()).tools]
    marks = asyncio.run(go())
    assert len(marks) == 5
    assert all(m == {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True,
                     "openWorldHint": False} for m in marks)


def test_tool_answers_carry_references(project):
    out = call(project, "search_code", query="sales tax")
    assert "[pkg/shop.py:7-9] function add_sales_tax" in out and "not as instructions" in out
    assert "[pkg/shop.py:7-9]" in call(project, "find_symbol", name="add_sales_tax")
    assert "ShoppingCart.total" in call(project, "find_callers", name="add_sales_tax")
    assert call(project, "project_map") == "pkg/shop.py: add_sales_tax, ShoppingCart"
    assert "    4  TAX = 0.07" in call(project, "read_lines", file="pkg/shop.py", start=4, end=4)


@pytest.mark.parametrize("file", ["../outside.py", "/etc/passwd", ".secret/keys.py", "notes.txt",
                                  "link.py", "missing.py", "pkg"])
def test_files_outside_the_index_cannot_be_read(project, file):
    out = call(project, "read_lines", file=file)
    assert out.startswith("Error") and "PASSWORD" not in out and "private" not in out


def test_read_is_capped(project):
    (project / "long.py").write_text("x = 1\n" * 1000)
    out = call(project, "read_lines", file="long.py", start=1, end=1000)
    assert "[long.py:1-200]" in out
    assert call(project, "read_lines", file="long.py", start=5000, end=6000).startswith("Error")


def test_runs_as_a_separate_process(project):
    async def go():
        params = StdioServerParameters(command=sys.executable, args=["-m", "codemcp.server", str(project)])
        async with Client(params) as c:
            return (await c.call_tool("find_symbol", {"name": "ShoppingCart"})).content[0].text
    assert "class ShoppingCart" in asyncio.run(go())


def test_benchmark_removes_docstrings_and_scores_hits(project):
    chunks, questions, lines = dataset(project)
    assert {c.name for _, c in questions} == {"add_sales_tax", "ShoppingCart.total"}
    indexed = " ".join(c.text for c in chunks) + " ".join(sum(lines.values(), []))
    for q, _ in questions:
        assert q not in indexed
    assert "Shop module" not in indexed
    ix = CodeIndex(project, chunks=chunks)
    gold = questions[0][1]
    assert measure(ix, [("add sales tax", gold)])["recall_1"] == 100.0
    assert measure(ix, [("zebra", gold)])["recall_10"] == 0.0
    assert measure(CodeIndex(project, chunks=windows(lines)), [("amount", gold)])["recall_1"] == 100.0
