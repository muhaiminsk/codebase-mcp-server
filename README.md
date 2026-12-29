# codebase-mcp-server

An [MCP](https://modelcontextprotocol.io) server that lets an AI assistant search a Python project and
get answers with file and line references. It comes with a benchmark that measures whether the search
finds the right function.

**At a glance**

- Five read-only tools: search, find a definition, find callers, read lines, project map.
- On 1,967 questions over five real packages, the right function is in the top 5 for 53% to 74% of
  questions, against 11% to 35% for fixed 40-line chunks.
- No model, embeddings, API key or network. A search takes 0.1 ms on small packages and about 2.5 ms on
  NetworkX (7,606 chunks).

## Results

`python -m codemcp.evaluate`, saved in `results/results.json`. Each question is the first sentence of a
function's documentation, such as "Determine if unicode string only contains ASCII characters". **All documentation
is removed from the index first**, so the answer has to be found from the code itself.

Share of questions with the right function in the top 5:

| Package | Questions | 40-line chunks | Whole functions | + split identifiers | + name and path weight |
| --- | --- | --- | --- | --- | --- |
| click 8.1.8 | 156 | 26.3% | 23.7% | 61.5% | **64.1%** |
| jinja2 3.1.6 | 292 | 15.1% | 19.5% | 49.3% | **59.2%** |
| flask 3.1.0 | 179 | 19.0% | 19.6% | 62.0% | **65.9%** |
| requests 2.32.3 | 121 | 34.7% | 37.2% | 63.6% | **74.4%** |
| networkx 3.4.2 | 1,219 | 10.9% | 22.6% | 39.1% | **53.0%** |

The biggest gain comes from splitting identifiers, so that "save to disk" matches `saveToDisk`. Chunking
by function alone helps little on four of the five packages. The top result alone is right 25% to 41% of
the time, which is why the tool returns several.

The ranking weights were fixed before any package was measured.

## Tools

| Tool | What it returns |
| --- | --- |
| `search_code` | Best-matching functions, methods and classes for a question or keywords |
| `find_symbol` | Where `name` or `Class.name` is defined |
| `find_callers` | Functions that call something with that name |
| `read_lines` | Up to 200 numbered lines of a file |
| `project_map` | Files and the names each one defines |

Every match is labeled like `[src/shop.py:12-30]`, so an answer can be checked.

## Use it

```bash
git clone https://github.com/muhaiminsk/codebase-mcp-server.git
cd codebase-mcp-server
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest -q                    # 17 tests
```

Add it to Claude Code:

```bash
claude mcp add codebase -- "$(pwd)/.venv/bin/codebase-mcp" /path/to/your/project
```

Any other MCP client that starts local servers can use the same command and argument.

Run the benchmark:

```bash
pip install -e ".[eval]"
python -m codemcp.evaluate
```

## Safety

- Tools only read. Nothing is written or executed. Each tool carries MCP's read-only label, so clients know it.
- `read_lines` refuses paths outside the project, symbolic links that lead outside, hidden files and
  anything that is not Python. The tests cover each case.
- File content is labeled as data, because code comments can contain text aimed at an AI assistant. A
  label lowers that risk but does not remove it.

## Limits

- **Python only.**
- **Word matching, not meaning.** A question that shares no word with the code finds nothing. Embeddings
  would help there, and have not been compared.
- **Documentation sentences are a stand-in for real questions.** People ask vaguer things. On the other
  hand, the live server does index documentation, which this benchmark removes.
- **Callers are matched by name only**, so two methods with the same name are not told apart.
- The index is built at startup. Restart the server after large changes.

## License

MIT
