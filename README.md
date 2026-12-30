# gitwhy

**`git blame` tells you who. `gitwhy` helps you find out why.**

Ask a repository a question in plain English and get back the commits that bear on it, each with a quoted line as a receipt. It runs locally, needs no API key, and the core has no dependencies beyond Python and git.

```bash
pip install git+https://github.com/dattasai175/gitwhy
cd your-repo
gitwhy ask "why is trust_env used for netrc authentication"
```

Real output on [psf/requests](https://github.com/psf/requests):

```
1. 59f8aa2  2025-06-08  Piotr Szlazak
   Add netrc file search information to authentication documentation (#6876)
   > +Usage of netrc file can be disabled by setting `trust_env` to `False` in the
   files: docs/user/authentication.rst, docs/user/quickstart.rst
2. d9f34c6  2014-01-31  Cory Benfield
   Respect trust_env on redirect.
   > +            new_auth = get_netrc_auth(url) if self.trust_env else None
   files: requests/sessions.py
```

## The story of one line

The most reliable command. No search involved: it follows the line through history.

```bash
gitwhy line src/requests/utils.py:819
```

```
src/requests/utils.py:819 was shaped by 5 commit(s), newest first:
...
85400d8  2016-09-06  John L. Villalovos
   Allow use of 'no_proxy' in the proxies argument
   | Add the ability to add 'no_proxy' and a value to the 'proxies'
   | dictionary argument.
     -def should_bypass_proxies(url):
     +def should_bypass_proxies(url, no_proxy):
```

## Give it to your coding agent

Agents like to "clean up" code that looks odd. `gitwhy` is also an [MCP](https://modelcontextprotocol.io) server, so they can check why it is odd first. It exposes two tools, `why` and `line_history`.

```bash
claude mcp add gitwhy -- gitwhy -C /path/to/repo mcp
```

## Optional: a written answer

```bash
pip install anthropic     # then set ANTHROPIC_API_KEY
gitwhy ask --llm "why was the timeout raised"
```

Claude writes a short answer from the retrieved commits. Every `[hash]` it cites is checked against what was actually retrieved, and invented ones are marked `UNVERIFIED`. The check proves the commit was retrieved, not that it supports the sentence. **This mode sends commit messages and diffs to the Anthropic API.** Set `GITWHY_MODEL` to use a different model.

## How it works

```
git log -p ─► SQLite FTS5 (message, files, diff, split identifiers)
question ─► guardrail ─► retrieve (weighted BM25) ─► grade ─► receipts ─► (optional) cited answer
```

- **Guardrail:** an off-topic question gets "no answer", not five random commits.
- **Grade:** results that cover too little of the question are labelled weak. This measures term coverage, not correctness.
- **Reverts:** a commit that was later reverted is flagged, so you don't repeat it.
- The index lives in `.git/gitwhy.db` and updates itself. Add `--trace` to see each step.

## How good is it, really?

`gitwhy eval` benchmarks retrieval on any repo with no labelling: it uses a commit's subject as the question, **hides all commit messages**, and checks whether that commit is found from file names and changed lines alone. This is a deliberately hard test. 200 queries each:

| repo | commits | recall@1 | recall@5 | recall@10 | MRR |
|---|---|---|---|---|---|
| psf/requests | 4,889 | 0.105 | 0.310 | 0.365 | 0.188 |
| pallets/flask | 3,832 | 0.165 | 0.375 | 0.445 | 0.257 |
| pallets/click | 2,226 | 0.190 | 0.370 | 0.405 | 0.260 |

Indexing each of these took about two seconds.

### What I tried and removed

The first version had an agentic query-rewrite step: when results graded weak, it borrowed terms from the top hits and searched again. On this benchmark it made no meaningful difference (MRR 0.188→0.190, 0.257→0.256, 0.260→0.260), so it is gone. Other reranking ideas did not beat plain BM25 consistently either.

## Limits

- Search is lexical. If your words appear nowhere in the history, it will not find it.
- The right commit is not always first. Asking flask why the app and request contexts were merged puts `merge app and request context` at #5.
- It can only be as informative as the commit messages. `fix stuff` stays `fix stuff`.
- Merge commits are not indexed, so pull request descriptions stored only there are missed.

## Develop

```bash
pip install -e '.[dev,llm]'
pytest
```

## Credits

The guardrail → retrieve → grade loop was inspired by [jamwithai/production-agentic-rag-course](https://github.com/jamwithai/production-agentic-rag-course). The code here is written from scratch. MIT licensed.
