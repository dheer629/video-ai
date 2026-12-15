import json

from videoai import economy
from videoai.core import Core
from videoai.desktop.sim import SimDesktop

MODELS = [
    {"id": "openai/gpt-oss-20b", "p_in": 8e-9, "p_out": 3e-8, "ctx": 131000},          # cheap but not in CAPABLE
    {"id": "google/gemini-3.5-flash-lite", "p_in": 1e-7, "p_out": 4e-7, "ctx": 1000000},
    {"id": "openai/gpt-oss-120b", "p_in": 5e-8, "p_out": 2.5e-7, "ctx": 131000},
    {"id": "deepseek/deepseek-chat:free", "p_in": 0, "p_out": 0, "ctx": 64000},
    {"id": "anthropic/claude-opus-5", "p_in": 1.5e-5, "p_out": 7.5e-5, "ctx": 200000},
    {"id": "google/gemini-3.7-flash (batch)", "p_in": 1e-8, "p_out": 1e-8, "ctx": 1000000},
]


def test_pick_cheapest_capable():
    assert economy.pick_cheap(MODELS)["id"] == "openai/gpt-oss-120b"


def test_budget_stops():
    b = economy.Budget(0.001, 1e-6, 1e-6)
    b.add({"prompt_tokens": 600, "completion_tokens": 500})
    try:
        b.check()
        raise AssertionError("should stop")
    except RuntimeError as e:
        assert "budget reached" in str(e)


def test_core_auto_cheap_and_env_key(mock_openai, tmp_path, monkeypatch):
    srv = mock_openai(['{"a":"done","answer":"ok"}'])
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-test")
    c = Core(str(tmp_path), desktop=SimDesktop())
    c.settings.update({"provider": "openrouter", "url": srv.url, "model": ""})
    c._models_cache, c._models_at = MODELS, 9e18
    p = c.provider()
    assert p["model"] == "openai/gpt-oss-120b" and p["token"] == "sk-test" and p["max_tokens"] == 1024
    res = c.wait(c.run("anything"), 20)
    assert res["status"] == "done" and res["model"] == "openai/gpt-oss-120b"
    assert 0 < res["cost_usd"] < 0.001
    assert srv.requests[0]["model"] == "openai/gpt-oss-120b"
