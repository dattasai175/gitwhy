import json
import subprocess

import pytest

from gitwhy import gitio
from gitwhy.agent import ask, terms_of
from gitwhy.cli import main, parse_target
from gitwhy.evalkit import evaluate
from gitwhy.index import Index
from gitwhy.llm import build_prompt, check_citations, synthesize
from gitwhy.mcp import handle
from gitwhy.render import render


def run(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


def commit(repo, path, content, message):
    (repo / path).write_text(content)
    run(repo, "add", path)
    run(repo, "commit", "-q", "-m", message)


@pytest.fixture
def repo(tmp_path):
    run(tmp_path, "init", "-q")
    for key, value in (("user.name", "Tester"), ("user.email", "t@example.com"), ("commit.gpgsign", "false")):
        run(tmp_path, "config", key, value)
    commit(tmp_path, "client.py", "def fetch():\n    return get(url)\n", "Add HTTP client")
    commit(tmp_path, "client.py", "def fetch():\n    return get(url, timeoutSeconds=90)\n",
           "Raise timeout to 90s\n\nThe billing provider takes up to 80 seconds on month end.")
    commit(tmp_path, "cache.py", "CACHE = {}\n", "Add in-memory cache")
    run(tmp_path, "revert", "--no-edit", "HEAD")
    commit(tmp_path, "readme.txt", "hello\n", "Write readme")
    return tmp_path


@pytest.fixture
def index(repo):
    idx = Index(repo)
    idx.update()
    return idx


def test_terms_split_identifiers():
    assert terms_of("why is timeoutSeconds so_big in HTTPServer?") == ["timeout", "seconds", "big", "http", "server"]


def test_index_is_incremental(repo, index):
    assert index.count() == 5
    assert index.update() == 0
    commit(repo, "new.py", "x = 1\n", "Add x")
    assert index.update() == 1


def test_index_drops_rewritten_commits(repo, index):
    run(repo, "reset", "-q", "--hard", "HEAD~1")
    index.update()
    assert index.count() == 4


def test_answers_with_the_commit_that_explains(index):
    result = ask(index, "why is the fetch timeout so long?")
    top = result.evidence[0]
    assert top.subject == "Raise timeout to 90s"
    assert "timeout" in top.quote.lower() or "billing" in top.quote
    assert top.files == ["client.py"]


def test_flags_reverted_commits(index):
    result = ask(index, "in-memory cache")
    added = next(e for e in result.evidence if e.subject == "Add in-memory cache")
    assert added.reverted_by
    assert "later reverted" in render(result)


@pytest.mark.parametrize("question", ["how do I bake sourdough bread", "why?", '"; DROP TABLE commits --'])
def test_guardrail(index, question):
    assert ask(index, question).confidence == "none"


def test_line_history(repo):
    subjects = [c.subject for c in gitio.line_history(repo, "client.py", 2, 2)]
    assert subjects == ["Raise timeout to 90s", "Add HTTP client"]


def test_cli(repo, capsys):
    assert main(["-C", str(repo), "ask", "timeout", "--trace", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["evidence"]
    assert main(["-C", str(repo), "line", "client.py:2"]) == 0
    assert "billing provider" in capsys.readouterr().out
    assert main(["-C", str(repo), "line", "nope.py:1"]) == 1


@pytest.mark.parametrize("bad", ["client.py", ":3", "client.py:x", "client.py:1-"  "y"])
def test_parse_target_rejects(bad):
    with pytest.raises(ValueError):
        parse_target(bad)


def test_invented_citations_are_marked(index):
    result = ask(index, "timeout")
    real = result.evidence[0].hash[:7]
    text, invented = check_citations(f"Because [{real}] and [deadbee].", result)
    assert invented == ["deadbee"]
    assert f"[{real}]" in text and "[UNVERIFIED deadbee]" in text
    assert real in build_prompt(index, result)


def test_terminal_escapes_are_stripped(repo, index):
    commit(repo, "evil.py", "evil = 1\n", "Evil \x1b]0;pwned\x07 marker")
    index.update()
    assert "\x1b" not in render(ask(index, "evil marker"))


def test_eval_runs(index):
    report = evaluate(index)
    assert report["queries"] > 0 and 0 <= report["recall@1"] <= report["recall@10"] <= 1


def test_mcp(index):
    assert handle(index, {"method": "notifications/initialized"}) is None
    init = handle(index, {"id": 1, "method": "initialize", "params": {}})
    assert init["result"]["serverInfo"]["name"] == "gitwhy"
    ok = handle(index, {"id": 2, "method": "tools/call",
                        "params": {"name": "why", "arguments": {"question": "timeout"}}})
    assert not ok["result"]["isError"]
    bad = handle(index, {"id": 3, "method": "tools/call",
                         "params": {"name": "line_history", "arguments": {"path": "nope", "start": 1}}})
    assert bad["result"]["isError"]
    assert handle(index, {"id": 4, "method": "nope"})["error"]["code"] == -32601


@pytest.mark.parametrize("stop_reason", ["end_turn", "refusal"])
def test_synthesize_against_mock_api(index, monkeypatch, stop_reason):
    """Real SDK, fake transport: checks the request we send and how we read the reply."""
    anthropic = pytest.importorskip("anthropic")
    import httpx2

    result = ask(index, "timeout")
    seen = {}

    def reply(request):
        seen.update(json.loads(request.content))
        return httpx2.Response(200, json={
            "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-6",
            "content": [{"type": "text", "text": f"Slow billing [{result.evidence[0].hash[:7]}]."}],
            "stop_reason": stop_reason, "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 1}})

    client = anthropic.Anthropic(api_key="test", http_client=anthropic.DefaultHttpxClient(
        transport=httpx2.MockTransport(reply)))
    monkeypatch.setattr(anthropic, "Anthropic", lambda: client)
    if stop_reason == "refusal":
        with pytest.raises(RuntimeError, match="declined"):
            synthesize(index, result)
    else:
        assert synthesize(index, result).startswith("Slow billing [")
    assert seen["model"] == "claude-opus-5-6"
    assert seen["fallbacks"] == "default"
