"""Helper agents on paired machines are used by default: asked for with every request, handed over early, never forced twice."""
import asyncio
import json

import pytest

import agent_tools as at
import agentic
import machines
import web_backend as wb


class Host:
    free = ["alpha: qwen4-35b, 22.4 tok/s"]

    def machines(self): return ""
    def helpers(self): return self.free


@pytest.fixture
def eng(tmp_path, monkeypatch):
    monkeypatch.setattr(at, "_has_machines", lambda ctx: not ctx.is_subagent)

    def make(host=None, **cfg):
        e = agentic.AgentEngine({"backend": "llama", "model": "stub", "folders": [str(tmp_path)], "compact_prompt": True, **cfg},
                                lambda *a, **k: None, conv_id="helpertest", host=host or Host())
        e.reg = at.Registry(e.ctx, None, None, delegate=cfg.get("delegation", True))
        e.turn = {"steps": 1}
        e._find_helpers()
        return e
    return make


def test_every_request_is_asked_for_a_helper_part_when_one_is_free(eng):
    e = eng()
    p = e._triage_tool()["function"]["parameters"]
    assert {"helper", "only_this_pc"} <= set(p["required"]) and "alpha: qwen4-35b" in p["properties"]["helper"]["description"]
    assert "helper" not in agentic.GET_TOOLS["function"]["parameters"]["properties"]           # the shared one stays as it was
    busy = Host()
    busy.free = []
    assert eng(busy)._triage_tool() is agentic.GET_TOOLS
    assert eng(delegation=False)._triage_tool() is agentic.GET_TOOLS


@pytest.mark.parametrize("said", ["none", "None - one quick step", "", None, "N/A", "alpha: qwen4-35b, 22.4 tok/s", "alpha"])
def test_work_kept_to_itself_is_shared_anyway(eng, said):
    e = eng()
    assert e._helper_choice(said, "standard") == e._helper_choice(said, "deep", False) == agentic.HELPER_ANY
    assert e._helper_choice(said, "quick") == e._helper_choice(said, "standard", True) == e._helper_choice(said, "deep", "true") == ""


def test_the_part_the_agent_named(eng):
    e = eng()
    assert e._helper_choice("Normalize the data", "standard") == e._helper_choice("alpha: Normalize the data", "standard") == "Normalize the data"
    assert e._helper_choice("Check it", "quick") == ""
    assert e._helper_choice("List the pages to change", "standard", True) == "List the pages to change"       # a named part wins
    busy = Host()
    busy.free = []
    assert eng(busy)._helper_choice("Check it", "deep") == ""


def test_the_part_is_insisted_on_in_two_steps_after_a_look_around(eng):
    e = eng()
    e._helper_part = "check the totals"
    seen = []
    for step, names in enumerate([("list_dir", "read_file"), ("update_tracker", "powershell", "read_file"), ("web_search",), ("web_search",)]):
        e.turn["steps"] = step
        seen.append([e._helper_gate(n) for n in names])
    assert seen == [[False, False], [False, True, True], [True], [False]]
    e = eng()
    e._helper_part, e.turn["delegated"] = "check the totals", 1
    assert not e._helper_gate("powershell")
    assert not eng()._helper_gate("powershell")                                                  # no part, no insisting


class Far(Host):
    """A host whose helper ends after the draft with `status`; early=True: it already has."""
    def __init__(self, status="done", early=False): self.status, self.early, self.sent, self.waits = status, early, [], []
    def delegate(self, **k):
        self.sent.append(k)
        if self.status == "refused":
            raise at.ToolError("3 delegated tasks are already running")
        return {"id": "t1", "machine": "alpha", "conv_id": "c1"}
    def wait(self, tid, timeout, stop=None):
        self.waits.append(timeout)
        return {"id": tid, "status": self.status if timeout or self.early else "still running after 0s", "result": "PELICAN is the answer"}


def started(eng, host, text="compare heat pumps and furnaces", **cfg):
    e = eng(host, **cfg)
    e.emitted = []
    e.emit = lambda k, **d: e.emitted.append((k, d))
    e.history = [{"role": "user", "content": text}]
    e._turn_user_msg, e._helper_part, e._helper_goal, e._force_answer = e.history[0], "research the prices", "compare them", False
    e._start_helper(text)
    return e


def test_the_app_starts_the_helper_and_adds_its_report(eng):
    h = Far()
    e = started(eng, h, permissions="bypass")
    assert h.sent[0]["machine"] == "auto" and all(x in h.sent[0]["task"] for x in ("compare heat pumps and furnaces", "compare them", "research the prices"))
    assert "already working on" in e.history[0]["content"] and [k for k, _ in e.emitted] == ["tool_call", "tool_result"]
    assert not e._helper_gate("web_search")
    assert e._helper_report() and "PELICAN" in e.history[-1]["content"] and h.waits == [0, agentic.HELPER_WAIT]
    assert not e._helper_report()                                                                # once


@pytest.mark.parametrize("status", ["failed", "stopped", "still running after 180s"])
def test_a_helper_that_fails_or_is_slow_leaves_the_answer_as_it_is(eng, status):
    e = started(eng, Far(status), permissions="bypass")
    n = len(e.history)
    assert not e._helper_report() and len(e.history) == n and "answer_retract" not in [k for k, _ in e.emitted]


def test_a_report_that_came_during_the_run_is_not_waited_for(eng):
    h = Far(early=True)
    e = started(eng, h, permissions="bypass")
    assert not e._helper_report() and h.waits == [0]
    e = started(eng, Far(early=True), permissions="bypass")
    e.notify("the report")                                                                       # it came just now: read it first
    assert e._helper_report()


def test_no_free_slot_means_working_alone(eng):
    e = started(eng, Far("refused"), permissions="bypass")
    assert not e._helper_part and not e._helper_task and not e._helper_gate("web_search") and "system-reminder" not in e.history[0]["content"]


@pytest.mark.parametrize("text,local", [("fix the test in C:\\work\\shop", True), ("check report.pdf against public data", True), ("tidy up my documents", True),
                                        ("what does this project do", True), ("look in ~/notes/today for it", True), ("compare duckdb.org and sqlite.org", False),
                                        ("plan a 4 day trip to Denver", False), ("read https://example.com/a/b and sum it up", False), ("version 2.5 or 3.0?", False)])
def test_work_on_files_of_this_pc_is_briefed_by_the_agent(eng, text, local):
    h = Far()
    e = started(eng, h, text, permissions="bypass")
    assert bool(h.sent) is not local
    assert ("files=[" in e.history[0]["content"]) is local


def test_the_tools_are_there_on_both_paths_and_not_for_sub_agents(eng):
    e = eng()
    assert agentic.HELPER_TOOLS <= set(e._core_names()) and agentic.HELPER_TOOLS <= set(e._basic_tools())
    assert "machine='auto'" in e._basic_system_prompt()
    e.ctx.is_subagent = True
    assert not e._helper_tools()


def test_a_network_problem_never_stops_a_message(eng):
    class Broken(Host):
        def helpers(self): raise TimeoutError()
    assert eng(Broken())._helpers == []


def test_only_free_machines_count(monkeypatch):
    model = {"name": "qwen4-35b.gguf", "current": True, "vision": False, "speed": {"output_tok_s": 22.4}}
    say = {"a": {"models": [model]}, "b": {"models": [model], "busy": True}, "c": {"models": [model], "paused": True}, "d": {"models": []}, "e": None}

    async def call(child, *a, **k):
        if say[child["name"]] is None:
            raise machines.NetError("off")
        return say[child["name"]]
    net = object.__new__(machines.Net) if hasattr(machines, "Net") else machines.NET
    monkeypatch.setattr(machines, "load", lambda: {"role": "parent", "children": [{"name": n} for n in say]})
    monkeypatch.setattr(machines, "clean_report", lambda s: s)
    monkeypatch.setattr(net, "call", call, raising=False)
    assert asyncio.run(net.free()) == ["a: qwen4-35b.gguf, 22.4 tok/s"]


def test_on_once_for_existing_installs_and_a_later_choice_stays(tmp_path, monkeypatch):
    def load(agent):
        p = tmp_path / "settings.json"
        p.write_text(json.dumps({"agent": agent}))
        monkeypatch.setattr(wb, "SETTINGS_PATH", str(p))
        return wb.Store._load_settings(object.__new__(wb.Store))["agent"]
    old = load({"delegation": False})
    assert old["delegation"] is True
    assert load({**old, "delegation": False})["delegation"] is False
