import json
import urllib.request

from videoai.agent import safety
from videoai.core import Core
from videoai.desktop.model import Elem
from videoai.desktop.sim import SimDesktop
from videoai.server import Server


def _post(srv, name, body, token):
    req = urllib.request.Request(srv.url.split("/index")[0] + "/api/" + name, data=json.dumps(body).encode(),
                                 headers={"x-token": token, "content-type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, {}


def test_server_requires_token_and_serves_ui(tmp_path):
    srv = Server(Core(str(tmp_path), desktop=SimDesktop())).start()
    try:
        assert b"video-ai" in urllib.request.urlopen(srv.url, timeout=5).read()
        code, _ = _post(srv, "state", {}, "wrong")
        assert code == 403
        code, j = _post(srv, "state", {}, srv.token)
        assert code == 200 and j["ok"] and j["data"]["desktop"] == "sim" and "key" not in j["data"]
        _, j = _post(srv, "settings", {"provider": "groq", "key": "gsk_secret"}, srv.token)
        assert j["data"]["has_key"] and "gsk_secret" not in json.dumps(j)
    finally:
        srv.close()


def test_safety_rules():
    s = {"confirm": "risky", "shell_auto_readonly": True}
    assert safety.check({"a": "shell", "cmd": "Get-Process | Sort-Object WS"}, None, s) is not None  # pipe: not plain read
    assert safety.check({"a": "shell", "cmd": "Get-ChildItem C:\\"}, None, s) is None
    assert safety.check({"a": "shell", "cmd": "Remove-Item x"}, None, s)
    assert safety.check({"a": "invoke"}, Elem(1, "Button", "Delete"), s)
    assert safety.check({"a": "invoke"}, Elem(1, "Button", "Bold"), s) is None
    assert safety.check({"a": "key", "keys": "shift+delete"}, None, s)
    assert safety.check({"a": "invoke"}, Elem(1, "Button", "Send"), {"confirm": "never"}) is None
    assert safety.check({"a": "type", "text": "x"}, None, {"confirm": "all"})
