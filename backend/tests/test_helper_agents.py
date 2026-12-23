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
    assert "helper" in p["required"] and "alpha: qwen4-35b" in p["properties"]["helper"]["description"]
    assert "helper" not in agentic.GET_TOOLS["function"]["parameters"]["properties"]           # the shared one stays as it was
    busy = Host()
    busy.free = []
    assert eng(busy)._triage_tool() is agentic.GET_TOOLS
    assert eng(delegation=False)._triage_tool() is agentic.GET_TOOLS


@pytest.mark.parametrize("said,part", [("Research the 2024 figures", "Research the 2024 figures"), ("none", ""), ("None - one quick step", ""),
                                       ("", ""), (None, ""), ("N/A", ""), ("not needed", ""), ("Normalize the data and check it", "Normalize the data and check it")])
def test_what_the_agent_chose(eng, said, part):
    assert eng()._helper_choice(said) == part


def test_a_big_job_is_shared_and_a_quick_one_is_not(eng):
    e = eng()
    assert e._helper_choice("none", "deep") == agentic.HELPER_ANY
    assert e._helper_choice("none", "standard") == "" and e._helper_choice("Check it", "quick") == ""
    assert e._helper_choice("alpha: research the prices", "standard") == "research the prices"
    assert e._helper_choice("alpha: qwen4-35b, 22.4 tok/s", "standard") == agentic.HELPER_ANY       # only the machine's name
    busy = Host()
    busy.free = []
    assert eng(busy)._helper_choice("none", "deep") == ""


def test_the_part_is_insisted_on_once_after_a_look_around(eng):
    e = eng()
    e._helper_part = "check the totals"
    assert [e._helper_gate(n) for n in ("list_dir", "read_file", "delegate_task", "update_tracker", "powershell", "powershell")] == [
        False, False, False, False, True, False]
    e = eng()
    e._helper_part, e.turn["delegated"] = "check the totals", 1
    assert not any(e._helper_gate("powershell") for _ in range(5))
    assert not any(eng()._helper_gate("powershell") for _ in range(5))                          # no part, no insisting


def test_the_tools_are_there_on_both_paths_and_not_for_sub_agents(eng):
    e = eng()
    assert agentic.HELPER_TOOLS <= set(e._core_names()) and agentic.HELPER_TOOLS <= set(e._basic_tools())
    assert "machine='auto'" in e._basic_system_prompt()
    e._turn_user_msg = {"role": "user", "content": "do it"}
    e._helper_part = "check the totals"
    e._note_helper()
    assert "check the totals" in e._turn_user_msg["content"] and "delegate_task" in e._turn_user_msg["content"]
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
