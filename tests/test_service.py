"""The demo service (docs/specs/live-demo.md §9): events, limits, and what must never leave."""

import json
import threading
import urllib.error
import urllib.request

import pytest

from agent.llm import LLMError
from service.__main__ import main
from service.app import SECRET_HEADER, make_server
from service.core import Settings, ask
from tests.fakes import FakeClient, call, says

SECRET = "s" * 40
TOTAL = "select sum(net_amount) as total from marts.fct_sales_line"
ANSWER = call("answer", answer="Total net sales were 125,250,000.", sql=TOTAL, assumptions=["All branches"])
PROVIDER_LEAK = "401 from https://provider.example/v1: invalid key sk-live-123"


@pytest.fixture
def settings(warehouse_path, card):
    return Settings(db_path=warehouse_path, card=card)


def collect(question, client, settings, **kwargs):
    events = []
    run = ask(question, client=client, settings=settings, emit=lambda name, data: events.append((name, data)), **kwargs)
    return events, run


def test_steps_then_answer_then_usage(settings):
    client = FakeClient([says(call("run_sql", sql=TOTAL)), says(ANSWER)])
    events, run = collect("What were total net sales?", client, settings)
    assert [name for name, _ in events] == ["step", "answer", "usage"]
    step, answer, usage = (data for _, data in events)
    assert step == {"tool": "run_sql", "sql": TOTAL, "columns": ["total"], "rows": [[125250000]], "row_count": 1}
    assert answer["stop_reason"] == "answered" and answer["sql"] == TOTAL and answer["assumptions"] == ["All branches"]
    assert answer["rows"] == [[125250000]] and answer["row_count"] == 1
    assert usage == {"model": "fake-model", "tool_calls": 1, "input_tokens": 200, "output_tokens": 20, "seconds": usage["seconds"]}
    assert run.stop_reason == "answered"


def test_it_runs_the_evaluated_configuration(settings):
    client = FakeClient([says(ANSWER)])
    collect("Total?", client, settings)
    messages, tools = client.requests[0]
    assert [tool.name for tool in tools] == ["list_tables", "run_sql", "answer"]  # variant D: no describe_table
    assert "Rules for this warehouse" in messages[0].content  # the domain notes
    assert "net_amount" in messages[0].content  # the full schema is in the prompt
    assert messages[1].content == "Total?"


def test_a_failed_query_and_a_refused_one_are_steps_too(settings):
    client = FakeClient(
        [
            says(call("run_sql", sql="select nope from marts.dim_branch")),
            says(call("run_sql", sql="delete from marts.dim_branch")),
            says(call("answer", answer="The warehouse has no such data.", cannot_answer=True)),
        ]
    )
    events, _ = collect("Something odd", client, settings)
    assert [name for name, _ in events] == ["step", "step", "answer", "usage"]
    assert "nope" in events[0][1]["error"] and "columns" not in events[0][1]
    assert "Only SELECT is allowed" in events[1][1]["error"]
    assert events[2][1]["cannot_answer"] is True and events[2][1]["sql"] is None


def test_rows_are_cut_for_the_reader_not_for_the_model(settings):
    many = "select sale_line_id from marts.fct_sales_line order by 1"
    client = FakeClient([says(call("run_sql", sql=many)), says(ANSWER)])
    events, _ = collect("List them", client, settings)
    assert len(events[0][1]["rows"]) == 5 and events[0][1]["row_count"] == 500
    assert len(client.last_tool_results()[0]["rows"]) == 200  # the model still got the guard's row cap


@pytest.mark.parametrize(
    ("question", "code"),
    [("", "empty"), ("   \n ", "empty"), (None, "empty"), (["a"], "empty"), ("x" * 301, "too_long")],
)
def test_a_bad_question_never_reaches_the_model(settings, question, code):
    client = FakeClient([])
    events, run = collect(question, client, settings)
    assert [(name, data["code"]) for name, data in events] == [("error", code)]
    assert run is None and client.requests == []


def test_the_question_is_flattened_to_one_line(settings):
    client = FakeClient([says(ANSWER)])
    collect("Total\n\n  sales?\tNow", client, settings)
    assert client.requests[0][0][1].content == "Total sales? Now"


def test_a_provider_error_is_not_passed_on(settings):
    events, run = collect("Total?", FakeClient([LLMError(PROVIDER_LEAK)]), settings)
    assert [name for name, _ in events] == ["error", "usage"]
    assert events[0][1]["code"] == "model_unavailable"
    assert "provider.example" not in json.dumps(events) and "sk-live" not in json.dumps(events)
    assert run.stop_reason == "llm_error"


def test_the_deadline_stops_the_run(settings):
    ticks = iter([0.0, 10.0, 61.0, 61.0, 61.0])  # start, first model call, second model call: too late
    client = FakeClient([says(call("run_sql", sql=TOTAL)), says(ANSWER)])
    events, _ = collect("Total?", client, settings, clock=lambda: next(ticks))
    assert [name for name, _ in events] == ["step", "error", "usage"]
    assert events[1][1]["code"] == "deadline"
    assert len(client.requests) == 1  # the second call was never made


def test_the_token_budget_is_the_demos_not_the_clis(settings):
    assert settings.token_budget == 60_000
    client = FakeClient([says(call("run_sql", sql=TOTAL), tokens=(70_000, 10)), says(ANSWER)])
    events, run = collect("Total?", client, settings)
    assert run.stop_reason == "token_budget" and events[-2][0] == "answer" and events[-2][1]["cannot_answer"] is True
    assert len(client.requests) == 1


def test_an_unexpected_failure_says_nothing_specific(settings, tmp_path):
    broken = Settings(db_path=tmp_path / "missing.duckdb", card=settings.card)
    events, run = collect("Total?", FakeClient([]), broken)
    assert events == [("error", {"code": "internal", "message": events[0][1]["message"]})]
    assert "missing.duckdb" not in events[0][1]["message"] and run is None


def test_a_long_answer_is_capped(settings):
    long_answer = call("answer", answer="word " * 2000, sql=TOTAL)
    events, _ = collect("Total?", FakeClient([says(long_answer)]), settings)
    assert len(events[0][1]["text"]) <= 4000 and events[0][1]["text"].endswith("…")


# --- over HTTP ---


@pytest.fixture
def serve(settings):
    servers = []

    def start(replies, secret=SECRET, max_concurrent=2, client=None):
        logs = []
        client = client or FakeClient(replies)
        server = make_server(
            ("127.0.0.1", 0), client=client, settings=settings, shared_secret=secret, max_concurrent=max_concurrent, log=logs.append
        )
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return f"http://127.0.0.1:{server.server_address[1]}", client, logs

    yield start
    for server in servers:
        server.shutdown()
        server.server_close()


def post(url, body, secret=SECRET, raw=None):
    data = raw if raw is not None else json.dumps(body).encode()
    headers = {"Content-Type": "application/json"}
    if secret is not None:
        headers[SECRET_HEADER] = secret
    request = urllib.request.Request(url + "/ask", data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, response.headers, response.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers, exc.read().decode()


def parse_events(text):
    events = []
    for block in text.strip().split("\n\n"):
        name, data = block.split("\n", 1)
        events.append((name.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return events


def test_ask_streams_server_sent_events(serve):
    url, _, logs = serve([says(call("run_sql", sql=TOTAL)), says(ANSWER)])
    status, headers, body = post(url, {"question": "What were total net sales?"})
    assert status == 200 and headers["Content-Type"].startswith("text/event-stream")
    events = parse_events(body)
    assert [name for name, _ in events] == ["step", "answer", "usage"]
    assert events[1][1]["text"] == "Total net sales were 125,250,000."
    assert logs == [f"ask stop=answered tool_calls=1 tokens=220 seconds={events[2][1]['seconds']:.1f}"]
    assert "total net sales" not in logs[0].lower()  # the question is not logged


@pytest.mark.parametrize("secret", [None, "wrong", SECRET[:-1], SECRET + "x"])
def test_without_the_shared_secret_nothing_runs(serve, secret):
    url, client, logs = serve([says(ANSWER)])
    status, _, body = post(url, {"question": "Total?"}, secret=secret)
    assert status == 403 and json.loads(body) == {"error": "forbidden"}
    assert client.requests == [] and logs == []


@pytest.mark.parametrize(
    ("raw", "status"),
    [(b"not json", 400), (b'["question"]', 400), (b'{"q": "x"}', 400), (b'{"question": "' + b"x" * 5000 + b'"}', 413)],
)
def test_malformed_requests_are_refused_before_the_model(serve, raw, status):
    url, client, _ = serve([says(ANSWER)])
    assert post(url, None, raw=raw)[0] == status
    assert client.requests == []


def test_only_two_routes_exist(serve):
    url, _, _ = serve([])
    with urllib.request.urlopen(url + "/health", timeout=10) as response:
        assert json.loads(response.read()) == {"ok": True}
        assert "Python" not in response.headers["Server"]
    for path in ("/", "/ask", "/metrics", "/.env"):
        with pytest.raises(urllib.error.HTTPError) as error:
            urllib.request.urlopen(url + path, timeout=10)
        assert error.value.code == 404


def test_a_busy_service_says_so_instead_of_queueing(serve):
    entered, release = threading.Event(), threading.Event()

    class SlowClient(FakeClient):
        def complete(self, messages, tools):
            entered.set()
            release.wait(10)
            return super().complete(messages, tools)

    url, _, _ = serve(None, max_concurrent=1, client=SlowClient([says(ANSWER)]))
    first = {}
    thread = threading.Thread(target=lambda: first.update(result=post(url, {"question": "Total?"})))
    thread.start()
    assert entered.wait(10)
    status, _, body = post(url, {"question": "Total?"})
    release.set()
    thread.join(10)
    assert status == 429 and json.loads(body) == {"error": "busy"}
    assert first["result"][0] == 200


def test_nothing_secret_leaves_over_http(serve):
    url, _, logs = serve([LLMError(PROVIDER_LEAK)])
    _, headers, body = post(url, {"question": "Total?"})
    everything = body + str(headers) + "".join(logs)
    for secret in (SECRET, "sk-live", "provider.example", "Traceback", ".duckdb"):
        assert secret not in everything


def test_it_will_not_start_exposed_without_a_secret(capsys):
    assert main([], env={"DEMO_SHARED_SECRET": "short"}) == 2
    assert main([], env={}) == 2
    assert "DEMO_SHARED_SECRET" in capsys.readouterr().err
