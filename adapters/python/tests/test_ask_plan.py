"""`host ask --planner apifit` plans one declared read and never decides to run it."""
from __future__ import annotations

import json
import socket

import pytest

from urirun.host import ask_plan, node_cli
from urirun.host.ask_plan import AskPlanError, plan_declared_read
from urirun_runtime import cli

PATH_SCHEMA = {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]}


def _route(uri, title, kind="query", schema=None, node="lab", **extra):
    return {"uri": uri, "title": title, "kind": kind, "node": node, "safe": True,
            "inputSchema": schema or {"type": "object", "properties": {}}, **extra}


def _mesh():
    return {"nodes": [{"name": "lab", "url": "http://127.0.0.1:9", "reachable": True}], "routes": [
        _route("time://lab/clock/query/now", "Current time"),
        _route("proc://lab/process/query/list", "List processes"),
        _route("fs://lab/file/query/list", "List files in a folder", schema=PATH_SCHEMA),
        _route("proc://lab/process/command/kill", "Kill a process", kind="command"),
        _route("kvm://{host}/display/query/info", "Display info"),
    ]}


def _code(*args, **kwargs):
    with pytest.raises(AskPlanError) as refusal:
        plan_declared_read(*args, **kwargs)
    return refusal.value.code


def _never(*_):
    pytest.fail("unexpected model call")


@pytest.mark.parametrize("prompt", ["current time", "Current time?", "time://lab/clock/query/now"])
def test_a_declared_title_or_uri_needs_no_model(prompt):
    flow, generator = plan_declared_read(prompt, _mesh(), use_llm=False, choose=_never)
    assert [(s["uri"], s["payload"], s["depends_on"]) for s in flow["steps"]] == [("time://lab/clock/query/now", {}, [])]
    assert generator == {"provider": "declared", "fallback": False, "operation": "time://lab/clock/query/now", "admitted": 3}


def test_only_concrete_reads_reach_the_model():
    seen = {}

    def choose(prompt, labels):
        seen.update(labels)
        return "proc://lab/process/query/list"

    flow, generator = plan_declared_read("Co działa na komputerze", _mesh(), choose=choose)
    assert set(seen) == {"time://lab/clock/query/now", "proc://lab/process/query/list", "fs://lab/file/query/list"}
    assert flow["steps"][0]["uri"] == "proc://lab/process/query/list" and generator["provider"] == "apifit"


@pytest.mark.parametrize("answer", [
    "proc://lab/process/command/kill", "shell://lab/run", "", None, ["time://lab/clock/query/now"],
    {"operation": "time://lab/clock/query/now", "execute": True},
])
def test_an_answer_outside_the_list_is_refused(answer):
    assert _code("Która godzina", _mesh(), choose=lambda *_: answer) == "unknown_operation"


@pytest.mark.parametrize("prompt", ["Nie pokazuj listy procesów", "Do not list processes", "never list processes"])
def test_a_negated_request_is_refused_before_the_model(prompt):
    assert _code(prompt, _mesh(), choose=_never) == "unsupported_request"


def test_no_llm_refuses_what_is_not_declared():
    assert _code("Która godzina", _mesh(), use_llm=False, choose=_never) == "unknown_intent"


def test_allow_and_node_narrow_the_list():
    time_uri = "time://lab/clock/query/now"
    assert _code("list processes", _mesh(), allow=[time_uri], use_llm=False) == "unknown_intent"
    assert _code("current time", _mesh(), allow=["proc://lab/process/command/kill"]) == "unknown_operation"
    assert _code("current time", _mesh(), selected_nodes=["other"]) == "no_allowed_operation"
    mesh = _mesh()
    mesh["routes"] += [_route(f"log://lab/{i}/query/recent", f"Log {i}") for i in range(6)]
    assert _code("Która godzina", mesh, choose=_never) == "too_many_operations"
    assert plan_declared_read("Która godzina", mesh, allow=[time_uri], choose=lambda *_: time_uri)
    mesh["routes"].append(_route("time://lab/other/query/now", "Current time"))
    assert _code("current time", mesh, choose=_never) == "ambiguous_operation"


@pytest.mark.parametrize(("payload", "code"), [
    ({}, "missing_argument"), ({"path": 5}, "invalid_argument"), ({"path": "/tmp", "execute": True}, "invalid_argument"),
])
def test_arguments_follow_the_declared_schema(payload, code):
    assert _code("list files in a folder", _mesh(), payload=payload) == code


def test_arguments_come_from_the_operator():
    flow, _ = plan_declared_read("list files in a folder", _mesh(), payload={"path": "Downloads"})
    assert flow["steps"][0]["payload"] == {"path": "Downloads"}


def test_planning_opens_no_connection(monkeypatch):
    monkeypatch.setattr(socket, "socket", lambda *a, **k: pytest.fail("unexpected connection"))
    plan_declared_read("current time", _mesh(), use_llm=False)


@pytest.fixture
def ask(monkeypatch, capsys):
    runs = []
    monkeypatch.setattr(node_cli, "execute_flow",
                        lambda flow, mesh, registry, execute, **_: runs.append(execute) or {"ok": True, "results": {}})

    def call(*argv):
        args = cli._build_parser("urirun").parse_args(["host", "ask", *argv])
        code = node_cli._host_cmd_ask(args, {}, _mesh())
        return code, json.loads(capsys.readouterr().out), runs

    return call


def test_preview_is_the_default_and_execution_a_separate_flag(ask):
    code, doc, runs = ask("current", "time", "--planner", "apifit", "--no-llm")
    assert code == 0 and doc["generator"]["provider"] == "declared" and runs == [False]
    assert ask("current", "time", "--planner", "apifit", "--no-llm", "--execute")[2] == [False, True]


@pytest.mark.parametrize(("argv", "error"), [
    (["kill a process", "--no-llm"], "unknown_intent"),
    (["list files in a folder", "--payload", "{"], "invalid_argument"),
    (["list files in a folder", "--payload", "[]"], "invalid_argument"),
])
def test_a_refusal_reaches_the_operator_and_runs_nothing(ask, argv, error):
    code, doc, runs = ask(*argv, "--planner", "apifit", "--execute")
    assert code == 1 and doc["error"]["code"] == error and doc["executed"] is False and runs == []


@pytest.mark.parametrize("flag", ["execute", "dryRun", "dry_run"])
def test_the_existing_planner_refuses_an_execution_flag_from_the_model(ask, monkeypatch, flag):
    step = {"id": "a", "uri": "time://lab/clock/query/now", "payload": {flag: True}, "depends_on": []}
    monkeypatch.setattr(node_cli, "make_flow", lambda *a, **k: ({"task": {}, "steps": [step]}, {"provider": "litellm"}))
    code, doc, runs = ask("current time", "--execute")
    assert code == 1 and doc["error"]["code"] == "execution_flag_refused" and runs == []


def test_a_declared_argument_with_that_name_stays_usable():
    route = _route("x://lab/query/plan", "Plan", schema={"type": "object", "properties": {"dry_run": {"type": "boolean"}}})
    flow = {"steps": [{"uri": route["uri"], "payload": {"dry_run": True}}]}
    assert ask_plan.refuse_controls(flow, [route]) is flow


def test_the_default_planner_is_unchanged(ask):
    code, doc, runs = ask("List processes", "--no-llm")
    assert code == 0 and doc["generator"]["provider"] == "heuristic" and runs == [False]
    assert "proc://lab/process/query/list" in [s["uri"] for s in doc["flow"]["steps"]]
