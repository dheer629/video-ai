import os
import threading
import time

from videoai.agent.jsonstream import JsonStream
from videoai.agent.loop import Agent
from videoai.agent.skills import Skills
from videoai.core import Core
from videoai.desktop.sim import SimDesktop


def ids(snap, role, name):
    for i, e in snap.by_id.items():
        if e.role == role and e.name == name:
            return i
    raise AssertionError("no %s %s in\n%s" % (role, name, snap.text))


def test_jsonstream_split_glued_fenced():
    js = JsonStream()
    out = []
    for piece in ['```json\n{"a":"key","ke', 'ys":"ctrl+s"}{"a":"type","text":"a } b \\" {"}\n', '{"a":"done",',
                  '"answer":"ok"}\n```']:
        out += js.feed(piece)
    assert [o["a"] for o in out] == ["key", "type", "done"]
    assert out[1]["text"] == 'a } b " {'


def test_notepad_save_with_batch_and_stream(scripted, tmp_path):
    d = SimDesktop()

    def turn2(msgs):
        snap = d.snapshot()
        return ('{"a":"set_value","id":%d,"text":"hello video-ai"}\n{"a":"key","keys":"ctrl+s"}\n{"a":"observe"}'
                % ids(snap, "Document", "Text editor"))

    def turn3(msgs):
        snap = d.snapshot()
        return ('{"a":"set_value","id":%d,"text":"C:\\\\x\\\\hello.txt"}\n{"a":"invoke","id":%d}\n{"a":"observe"}'
                % (ids(snap, "Edit", "File name:"), ids(snap, "Button", "Save")))
    llm = scripted(['{"a":"launch","app":"notepad"}', turn2, turn3,
                    '{"a":"done","answer":"Saved hello.txt"}'])
    res = Agent(d, llm, {"skills": False}).run("write hello video-ai in notepad and save it as C:\\x\\hello.txt")
    assert res["status"] == "done", res
    assert d.fs["c:\\x\\hello.txt"] == "hello video-ai"
    assert res["turns"] == 4 and res["first_action_ms"] is not None


def test_actions_run_while_model_still_streams(scripted):
    """The first action must execute before the model finishes writing the rest of its reply."""
    d = SimDesktop()
    d.launch("notepad")
    seen = {}

    def reply(msgs):
        doc = ids(d.snapshot(), "Document", "Text editor")
        return '{"a":"set_value","id":%d,"text":"x"}\n' % doc + " " * 400 + '\n{"a":"done","answer":"ok"}'
    llm = scripted([reply], chunk=10, delay=0.01)
    t0 = time.perf_counter()
    events = []
    a = Agent(d, llm, {"skills": False}, emit=events.append)
    res = a.run("type x")
    total = res["ms"]
    assert res["status"] == "done"
    assert d.fg.text == "x"
    # first action happened long before the ~0.4 s stream ended
    assert res["first_action_ms"] < total * 0.5, (res["first_action_ms"], total)


def test_risky_action_needs_confirmation_and_decline_stops(scripted):
    d = SimDesktop()
    d.launch("mail")
    snap = d.snapshot()
    send = ids(snap, "Button", "Send")
    to = ids(snap, "Edit", "To")
    asked = []
    llm = scripted(['{"a":"set_value","id":%d,"text":"boss@example.com"}\n{"a":"invoke","id":%d}' % (to, send)])
    res = Agent(d, llm, {"skills": False}, confirm=lambda q: asked.append(q) or False).run("email my boss")
    assert asked and "Send" in asked[0]
    assert res["status"] == "declined" and d.outbox == []


def test_risky_action_allowed(scripted):
    d = SimDesktop()
    d.launch("mail")
    snap = d.snapshot()
    llm = scripted(['{"a":"set_value","id":%d,"text":"a@b.c"}\n{"a":"invoke","id":%d}\n{"a":"observe"}'
                    % (ids(snap, "Edit", "To"), ids(snap, "Button", "Send")), '{"a":"done","answer":"sent"}'])
    res = Agent(d, llm, {"skills": False}, confirm=lambda q: True).run("send it")
    assert res["status"] == "done" and d.outbox[0]["to"] == "a@b.c"


def test_bad_id_reported_and_recovered(scripted):
    d = SimDesktop()
    d.launch("notepad")
    llm = scripted(['{"a":"invoke","id":999}', lambda m: ("✗" in m[-1]["content"] and "no control [999]" in m[-1]["content"])
                    and '{"a":"done","answer":"recovered"}' or '{"a":"fail","reason":"error not reported"}'])
    res = Agent(d, llm, {"skills": False}).run("x")
    assert res["status"] == "done" and res["answer"] == "recovered"


def test_calculator_and_clipboard(scripted):
    d = SimDesktop()
    llm = scripted(['{"a":"launch","app":"calc"}', '{"a":"type","text":"1234*5678="}\n{"a":"key","keys":"ctrl+c"}\n{"a":"read"}',
                    lambda m: '{"a":"done","answer":"%s"}' % ("7006652" if "7006652" in m[-1]["content"] else "wrong")])
    res = Agent(d, llm, {"skills": False}).run("multiply 1234 by 5678 and copy the result")
    assert res["answer"] == "7006652" and d.clip[0] == "7006652"


def test_skill_cache_replays_without_model(scripted, tmp_path):
    sk = Skills(str(tmp_path / "skills.json"))

    def make():
        d = SimDesktop()

        def t2(m):
            return ('{"a":"set_value","id":%d,"text":"standup notes"}\n{"a":"done","answer":"written"}'
                    % ids(d.snapshot(), "Document", "Text editor"))
        return d, scripted(['{"a":"launch","app":"notepad"}', t2])
    d1, l1 = make()
    r1 = Agent(d1, l1, {}, skills=sk).run("Open notepad and write standup notes")
    assert r1["status"] == "done" and len(l1.calls) == 2
    d2, l2 = make()
    r2 = Agent(d2, l2, {}, skills=sk).run("open Notepad and write standup notes.")
    assert r2["status"] == "done" and r2["replayed"] and l2.calls == []
    assert d2.fg.text == "standup notes"
    assert r2["ms"] < 1000


def test_skill_mismatch_falls_back_to_model(scripted, tmp_path):
    sk = Skills(str(tmp_path / "skills.json"))
    sk.put("press send", "*", [{"a": "launch", "app": "notepad"},
                               {"a": "invoke", "el": {"role": "Button", "name": "Nope", "aid": ""}}], "x", 10)
    d = SimDesktop()
    llm = scripted(['{"a":"done","answer":"model did it"}'])
    r = Agent(d, llm, {}, skills=sk).run("press send")
    assert r["answer"] == "model did it" and len(llm.calls) == 1


def test_stop_interrupts(scripted):
    d = SimDesktop()
    d.launch("notepad")
    stop = threading.Event()
    llm = scripted(['{"a":"wait","ms":3000}'] * 5)
    threading.Timer(0.3, stop.set).start()
    t = time.time()
    r = Agent(d, llm, {"skills": False}).run("wait", stop)
    assert r["status"] == "stopped" and time.time() - t < 4


def test_find_lists_hidden_controls(scripted):
    d = SimDesktop()
    d.launch("calc")
    llm = scripted(['{"a":"find","query":"Multiply"}',
                    lambda m: '{"a":"done","answer":"%s"}' % ("ok" if 'Button "Multiply by"' in m[-1]["content"] else "missing")])
    assert Agent(d, llm, {"skills": False}).run("find multiply")["answer"] == "ok"


def test_real_ai_client_through_mock_server(mock_openai, tmp_path):
    """Core + the copied DataDeco AI engine + streaming JSON actions, against an OpenAI-compatible SSE server."""
    srv = mock_openai(['{"a":"launch","app":"notepad"}', '{"a":"type","text":"via api"}\n{"a":"done","answer":"ok"}'])
    d = SimDesktop()
    core = Core(str(tmp_path), desktop=d)
    core.save_settings({"provider": "custom", "url": srv.url, "model": "mock/fast", "key": "k", "skills": False})
    assert [m["id"] for m in core.models()] == ["mock/fast", "mock/vision"]
    jid = core.run("type via api")
    res = core.wait(jid, 20)
    assert res["status"] == "done", res
    assert d.fg.text == "via api"
    assert srv.requests[0]["model"] == "mock/fast" and srv.requests[0]["stream"] is True
    assert "Current screen" in str(srv.requests[1]["messages"])
    p = core.poll(jid, 0, 0.1)
    assert any(e["type"] == "step" for e in p["events"]) and p["status"] == "done"


def test_core_confirm_flow(scripted, tmp_path):
    d = SimDesktop()
    d.launch("mail")
    snap = d.snapshot()
    llm = scripted(['{"a":"invoke","id":%d}\n{"a":"observe"}' % ids(snap, "Button", "Send"), '{"a":"done","answer":"sent"}'])
    core = Core(str(tmp_path), desktop=d)
    jid = core.run("send", llm=llm)
    for _ in range(100):
        j = core.jobs[jid]
        if j.get("ask"):
            break
        time.sleep(0.02)
    assert core.answer(jid, j["ask"]["id"], "yes")
    assert core.wait(jid, 10)["status"] == "done" and len(d.outbox) == 1
