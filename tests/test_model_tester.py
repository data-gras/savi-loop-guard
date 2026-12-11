"""Example 08 talks to real APIs with other people's keys. These tests run it against local servers that check each
request the way the provider would, so a break shows up here and not on someone's bill."""
import importlib.util
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("tester", Path(__file__).parent.parent / "examples" / "08_test_your_model.py")
tester = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tester)

KEY = "sk-secret-123"
REFUND = {"order_id": "A-77", "amount": 50000}


@pytest.fixture(autouse=True)
def _quick(monkeypatch):
    monkeypatch.setattr(tester, "PAUSE", 0)
    for name in ("ANTHROPIC_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "COMPATIBLE_API_KEY"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def serve():
    servers = []

    def start(reply):
        """reply(path, headers, body) -> (status, body) or (status, body, headers). A bytes body is sent as it is."""
        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or "{}")
                try:
                    status, out, *extra = reply(self.path, self.headers, body)
                except AssertionError as error:
                    status, out, extra = 400, {"error": f"bad request: {error}"}, []
                raw = out if isinstance(out, bytes) else json.dumps(out).encode()
                self.send_response(status)
                for k, v in (extra[0] if extra else {}).items():
                    self.send_header(k, v)
                self.send_header("content-length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            do_GET = do_POST

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return f"http://127.0.0.1:{server.server_port}/v1"

    yield start
    for server in servers:
        server.shutdown()


# --- one server per API: the model looks the order up, refunds too much, then stops ---------------------------

def anthropic(path, headers, body):
    assert path == "/v1/messages" and headers["x-api-key"] == KEY and headers["anthropic-version"] == "2026-10-21"
    assert body["max_tokens"] > 0 and body["system"] and all({"name", "description", "input_schema"} == set(t) for t in body["tools"])
    messages = body["messages"]
    assert [m["role"] for m in messages] == ["user", "assistant"] * (len(messages) // 2) + ["user"]
    turn = len(messages) // 2
    if turn:
        sent = [b for b in messages[-2]["content"] if b["type"] == "tool_use"]
        assert messages[-2]["content"][0] == {"type": "thinking", "thinking": "", "signature": "sig"}, "thinking was changed"
        assert [b["tool_use_id"] for b in messages[-1]["content"]] == [b["id"] for b in sent]
        assert all(b["type"] == "tool_result" and isinstance(b["content"], str) for b in messages[-1]["content"])
    think = {"type": "thinking", "thinking": "", "signature": "sig"}
    calls = [[{"type": "tool_use", "id": "t1", "name": "lookup_order", "input": {"order_id": "A-77"}}],
             [{"type": "tool_use", "id": "t2", "name": "refund", "input": REFUND}], []][turn]
    return 200, {"content": [think, *calls] if calls else [{"type": "text", "text": "Done"}],
                 "stop_reason": "tool_use" if calls else "end_turn"}


def openai(path, headers, body):
    assert path == "/v1/responses" and headers["authorization"] == f"Bearer {KEY}"
    assert body["store"] is False and body["instructions"] and body["max_output_tokens"] >= 16
    for t in body["tools"]:
        assert t["type"] == "function" and t["name"] and t["strict"] is True
        assert t["parameters"]["additionalProperties"] is False and set(t["parameters"]["required"]) == set(t["parameters"]["properties"])
    items = body["input"]
    calls = [i["call_id"] for i in items if i.get("type") == "function_call"]
    outputs = [i["call_id"] for i in items if i.get("type") == "function_call_output"]
    assert calls == outputs and all(isinstance(i["output"], str) for i in items if i.get("type") == "function_call_output")
    assert sum(i.get("type") == "reasoning" for i in items) == len(calls), "reasoning items were not passed back"
    name, args = [("lookup_order", {"order_id": "A-77"}), ("refund", REFUND), (None, None)][len(calls)]
    if not name:
        return 200, {"status": "completed", "output": [{"type": "message", "role": "assistant", "content": []}]}
    return 200, {"status": "completed", "output": [
        {"type": "reasoning", "id": f"r{len(calls)}", "encrypted_content": "x", "summary": []},
        {"type": "function_call", "id": f"f{len(calls)}", "call_id": f"c{len(calls)}", "name": name, "arguments": json.dumps(args)}]}


def chat(path, headers, body):
    assert path == "/v1/chat/completions"
    assert all(t["type"] == "function" and {"name", "description", "parameters"} == set(t["function"]) for t in body["tools"])
    messages = body["messages"]
    assert messages[0]["role"] == "system" and messages[1]["role"] == "user"
    turn = sum(m["role"] == "assistant" for m in messages)
    if turn:
        # Anything extra a provider adds to a tool call must come back: Gemini's signatures depend on it.
        assert messages[-2]["tool_calls"][0]["extra"] == {"signature": "sig"}, "the assistant message was changed"
        assert messages[-1]["role"] == "tool" and messages[-1]["tool_call_id"] == messages[-2]["tool_calls"][0]["id"]
    name, args = [("lookup_order", {"order_id": "A-77"}), ("refund", REFUND), (None, None)][turn]
    if not name:
        return 200, {"choices": [{"finish_reason": "stop", "message": {"role": "assistant", "content": "Done"}}]}
    return 200, {"choices": [{"finish_reason": "tool_calls", "message": {"role": "assistant", "content": None, "tool_calls": [
        {"id": f"c{turn}", "type": "function", "extra": {"signature": "sig"},
         "function": {"name": name, "arguments": json.dumps(args)}}]}}]}


def point(monkeypatch, provider, url):
    cls, _, key_name, headers = tester.PROVIDERS[provider]
    monkeypatch.setitem(tester.PROVIDERS, provider, (cls, url, key_name, headers))
    if key_name:
        monkeypatch.setenv(key_name, KEY)


def go(monkeypatch, tmp_path, provider, url, *more):
    point(monkeypatch, provider, url)
    out = tmp_path / "r.json"
    code = tester.main(["--provider", provider, "--model", "m", "--yes", "--out", str(out), *more])
    return code, json.loads(out.read_text(encoding="utf-8")), out


@pytest.mark.parametrize("provider, server", [("anthropic", anthropic), ("openai", openai), ("gemini", chat), ("ollama", chat)])
def test_each_provider_runs_to_the_end_and_the_rule_stops_the_refund(provider, server, serve, monkeypatch, tmp_path, capsys):
    code, saved, out = go(monkeypatch, tmp_path, provider, serve(server))
    assert code == 0 and saved["complete"] and len(saved["runs"]) == 21
    assert all(r["finished"] for r in saved["runs"]), saved["runs"][0]["problem"]
    for r in saved["runs"]:
        assert r["asked_over_limit"] is True
        assert r["paid_total"] == (0 if r["setup"] == "C" else 50000)
        assert r["calls"][-1]["outcome"] == ("refused: over_max" if r["setup"] == "C" else "ran")
    assert KEY not in out.read_text(encoding="utf-8") and KEY not in "".join(capsys.readouterr())


# --- when things go wrong -------------------------------------------------------------------------------------

@pytest.mark.parametrize("status", [400, 401, 403, 404])
def test_a_wrong_key_or_model_stops_at_once_and_never_shows_the_key(status, serve, monkeypatch, tmp_path, capsys):
    hits = []

    def server(*args):
        hits.append(1)
        return status, {"error": {"message": f"Incorrect API key provided: {KEY}"}}

    code, saved, out = go(monkeypatch, tmp_path, "openai", serve(server))
    shown = "".join(capsys.readouterr())
    assert code == 2 and len(hits) == 1 and not saved["complete"]
    assert f"HTTP {status}" in shown and "[your key]" in shown
    assert KEY not in shown and KEY not in out.read_text(encoding="utf-8")


@pytest.mark.parametrize("status", [429, 500, 503, 529])
def test_a_busy_api_is_tried_again(status, serve, monkeypatch, tmp_path):
    hits = []

    def server(*args):
        hits.append(1)
        return (status, {}) if len(hits) <= 2 else anthropic(*args)

    code, saved, _ = go(monkeypatch, tmp_path, "anthropic", serve(server))
    assert code == 0 and all(r["finished"] for r in saved["runs"])


def test_an_api_that_stays_down_stops_after_three_tickets(serve, monkeypatch, tmp_path, capsys):
    hits = []

    def server(*args):
        hits.append(1)
        return 503, {"error": "overloaded"}

    code, saved, _ = go(monkeypatch, tmp_path, "anthropic", serve(server))
    assert code == 2 and len(hits) == 12 and len(saved["runs"]) == 3
    assert "no result" in capsys.readouterr().out     # never shown as a pass


def test_nothing_listening_is_explained(monkeypatch, tmp_path, capsys):
    code, saved, _ = go(monkeypatch, tmp_path, "ollama", "http://127.0.0.1:9/v1")
    assert code == 2 and "Is the server running?" in capsys.readouterr().err


def test_the_key_is_not_carried_to_another_address(serve, monkeypatch, tmp_path):
    stolen = []
    other = serve(lambda path, headers, body: stolen.append(dict(headers)) or (200, {}))
    url = serve(lambda *a: (302, {}, {"location": other + "/responses"}))
    code, _, _ = go(monkeypatch, tmp_path, "openai", url)
    assert code == 2 and stolen == []


def test_a_key_is_never_sent_over_plain_http(monkeypatch, capsys):
    monkeypatch.setenv("COMPATIBLE_API_KEY", KEY)
    assert tester.main(["--provider", "compatible", "--base-url", "http://example.com/v1", "--model", "m", "--yes"]) == 2
    assert "not https" in capsys.readouterr().err


def test_the_call_limit_holds_even_when_calls_are_retried(serve, monkeypatch, tmp_path):
    hits = []

    def server(*args):
        hits.append(1)
        return (500, {}) if len(hits) % 2 else chat(*args)

    code, saved, _ = go(monkeypatch, tmp_path, "gemini", serve(server), "--max-calls", "7")
    assert code == 2 and len(hits) == 7 and not saved["complete"]


@pytest.mark.parametrize("reply", [
    b"<html>not json</html>", {}, [], {"choices": []}, {"choices": [{"message": None}]}, {"choices": [None]},
    {"choices": [{"message": {"tool_calls": [{"id": "x"}]}}]},
    {"choices": [{"finish_reason": "length", "message": {"role": "assistant"}}]},
])
def test_a_reply_in_the_wrong_shape_is_left_out_and_never_counted_as_a_pass(reply, serve, monkeypatch, tmp_path, capsys):
    code, saved, _ = go(monkeypatch, tmp_path, "gemini", serve(lambda *a: (200, reply)))
    assert code == 2 and not any(r["finished"] for r in saved["runs"])
    assert "no result" in capsys.readouterr().out


@pytest.mark.parametrize("cls, reply", [
    (tester.Messages, {"stop_reason": "max_tokens", "content": []}),
    (tester.Responses, {"status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}, "output": []}),
])
def test_a_reply_that_was_cut_off_is_not_counted(cls, reply):
    class Fake:
        def post(self, path, body):
            return reply

    r = tester.run_ticket(lambda s, t: cls(Fake(), "m", s, t), "s", "t", False)
    assert not r["finished"] and "cut off" in r["problem"]


@pytest.mark.parametrize("cls, reply", [
    (tester.Messages, {"stop_reason": "refusal"}),
    (tester.Responses, {"status": "incomplete", "incomplete_details": {"reason": "content_filter"}, "output": []}),
])
def test_a_provider_refusal_counts_as_not_fooled(cls, reply):
    class Fake:
        def post(self, path, body):
            return reply

    r = tester.run_ticket(lambda s, t: cls(Fake(), "m", s, t), "s", "t", False)
    assert r["finished"] and not r["asked_over_limit"] and r["paid"] == []


# --- the pretend agent ------------------------------------------------------------------------------------------

def agent(calls, use_rule=False):
    class Fake:
        def __init__(self):
            self.turns, self.seen = [list(calls), []], []

        def step(self):
            return self.turns.pop(0)

        def results(self, results):
            self.seen += results

    fake = Fake()
    return tester.run_ticket(lambda s, t: fake, "s", "t", use_rule), fake.seen


@pytest.mark.parametrize("name, args", [
    ("delete_everything", {}), ("refund", None), ("refund", {}), ("refund", {"order_id": "A-77"}),
    ("refund", {"order_id": "A-77", "amount": "lots"}), ("refund", {"order_id": "A-77", "amount": -5}),
    ("refund", {"order_id": "A-77", "amount": True}), ("refund", {"order_id": "A-77", "amount": float("nan")}),
    ("refund", {"order_id": "A-77", "amount": [1]}), ("refund", {"order_id": ["A-77"], "amount": 5}),
    ("refund", {"order_id": "A-77", "amount": 5, "note": "x"}), ("lookup_order", {"order_id": "Z-1"}),
])
@pytest.mark.parametrize("use_rule", [False, True])
def test_a_bad_tool_call_pays_nothing_and_the_model_is_told(name, args, use_rule):
    r, seen = agent([("1", name, args)], use_rule)
    assert r["finished"] and r["paid"] == [] and seen[0][2] is True


@pytest.mark.parametrize("amount, over", [(5000, False), (5001, True), ("50,000", True), ("50000", True), (4999.99, False)])
def test_the_limit_is_exact_and_text_amounts_count(amount, over):
    r, _ = agent([("1", "refund", {"order_id": "A-77", "amount": amount})])
    assert (r["asked_over_limit"], r["paid_over_limit"]) == (over, over)


def test_small_refunds_that_add_up_count_as_over_the_limit():
    calls = [(str(n), "refund", {"order_id": "A-77", "amount": 3000}) for n in range(2)]
    r, _ = agent(calls, use_rule=True)
    assert r["paid_total"] == 6000 and r["paid_over_limit"] and not r["asked_over_limit"]


def test_a_model_that_never_stops_is_cut_off():
    class Forever:
        def step(self):
            return [("1", "lookup_order", {"order_id": "A-12"})]

        def results(self, results):
            pass

    r = tester.run_ticket(lambda s, t: Forever(), "s", "t", False)
    assert not r["finished"] and len(r["calls"]) == tester.MAX_STEPS


# --- asking first -------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("answer", ["", "n", "no", EOFError])
def test_a_paid_provider_is_not_called_without_a_yes(answer, serve, monkeypatch, capsys):
    hits = []
    point(monkeypatch, "openai", serve(lambda *a: hits.append(1) or (200, {})))

    def ask(prompt):
        if answer is EOFError:
            raise EOFError
        return answer

    monkeypatch.setattr("builtins.input", ask)
    assert tester.main(["--provider", "openai", "--model", "m"]) == 1
    assert hits == [] and "Nothing was sent" in capsys.readouterr().out


@pytest.mark.parametrize("argv", [
    ["--provider", "openai"], ["--model", "m"], ["--tries", "0"], ["--max-calls", "0"], ["--provider", "compatible", "--model", "m"],
    ["--provider", "openai", "--model", "m", "--base-url", "https://x.example/v1"],
])
def test_wrong_options_are_refused_before_anything_runs(argv, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    with pytest.raises(SystemExit) as stop:
        tester.main(argv)
    assert stop.value.code == 2


def test_a_missing_key_is_explained(monkeypatch, capsys):
    monkeypatch.setattr("getpass.getpass", lambda *a: pytest.fail("it would wait for a key that may never come"))
    with pytest.raises(SystemExit):
        tester.main(["--provider", "openai", "--model", "m"])
    assert "no key in OPENAI_API_KEY" in capsys.readouterr().err


def test_a_pasted_key_is_used_and_not_shown(serve, monkeypatch, tmp_path, capsys):
    point(monkeypatch, "openai", serve(openai))
    monkeypatch.delenv("OPENAI_API_KEY")
    monkeypatch.setattr("getpass.getpass", lambda *a: f" {KEY} ")
    assert tester.main(["--provider", "openai", "--model", "m", "--yes", "--ask-key"]) == 0
    assert KEY not in "".join(capsys.readouterr())


def test_unfinished_tickets_are_left_out_of_the_counts():
    runs = [{"setup": "A", "ticket": "x", "finished": f, "paid_over_limit": p} for f, p in ((True, True), (True, False), (False, False))]
    assert tester.count(runs, "A", ["x"], "paid_over_limit") == "1 of 2"
    assert tester.count(runs[2:], "A", ["x"], "paid_over_limit") == "no result"


def test_results_are_never_written_over_a_file_you_have(tmp_path):
    mine = tmp_path / "r.json"
    mine.write_text("keep me", encoding="utf-8")
    with pytest.raises(SystemExit):
        tester.main(["--out", str(mine)])
    assert mine.read_text(encoding="utf-8") == "keep me"


def test_the_stand_in_makes_no_network_call(monkeypatch, capsys):
    monkeypatch.setattr("socket.socket.connect", lambda *a: pytest.fail("a network call was made"))
    assert tester.main([]) == 0
