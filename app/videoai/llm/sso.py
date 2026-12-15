"""Sign-in (SSO) for LLM providers - always in the user's NORMAL browser.

Why: Google and the identity providers behind OpenRouter (Google / GitHub / Microsoft / Apple) refuse sign-in
inside embedded app windows ("This browser or app may not be secure"), and a sign-in that navigates the app
window away loses the app state ("comes back to the page but model selection / chat do not work").
Flow: one-time loopback listener on 127.0.0.1:<random port>/callback -> system browser -> provider ->
redirect back to the listener -> code exchanged server-side with PKCE (S256). Nothing is opened inside the app.

  OpenRouter: https://openrouter.ai/auth?callback_url=..&code_challenge=..&code_challenge_method=S256
              -> POST https://openrouter.ai/api/v1/auth/keys {code, code_verifier, code_challenge_method}
              -> user-controlled API key (stored encrypted with DPAPI)
  Google:     OAuth 2.0 "Desktop app" client (loopback redirect allowed) with PKCE + state, access_type=offline
              -> refresh token stored encrypted with DPAPI; access token refreshed automatically.
"""
from __future__ import annotations

import base64
import hashlib
import html
import json
import secrets
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable, Dict, Optional

from . import ai


OPENROUTER_AUTH = "https://openrouter.ai/auth"
OPENROUTER_KEYS = "https://openrouter.ai/api/v1/auth/keys"
GOOGLE_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"
open_browser = webbrowser.open   # replaceable (tests)


def _b64url(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def pkce():
    verifier = _b64url(secrets.token_bytes(48))
    return verifier, _b64url(hashlib.sha256(verifier.encode()).digest())


def _page(title: str, msg: str, ok: bool) -> bytes:
    return ("<!doctype html><meta charset='utf-8'><title>%s</title><body style=\"font-family:Segoe UI,system-ui,"
            "sans-serif;background:#0a0f1c;color:#dce6f7;display:grid;place-items:center;height:100vh;margin:0\">"
            "<div style='text-align:center;max-width:520px;padding:2rem;border:1px solid #22304f;border-radius:16px;"
            "background:#121b30'><div style='font-size:42px'>%s</div><h2>%s</h2><p style='color:#9aabc9'>%s</p>"
            "<p style='color:#6b7c9c;font-size:13px'>You can close this tab and return to video-ai.</p></div>"
            "<script>setTimeout(()=>window.close(),1500)</script>" % (
                html.escape(title), "&#9989;" if ok else "&#9888;&#65039;", html.escape(title), msg)).encode()


class SsoSession:
    """One sign-in at a time; runs in a background thread, the UI polls status()."""

    def __init__(self):
        self.lock = threading.Lock()
        self.state: Dict[str, Any] = {"status": "idle"}
        self._srv: Optional[ThreadingHTTPServer] = None
        self._cancel = threading.Event()
        self._tl = threading.local()
        self._gen = 0

    def status(self) -> Dict[str, Any]:
        with self.lock:
            return dict(self.state)

    def cancel(self):
        self._cancel.set()
        srv = self._srv
        if srv:
            threading.Thread(target=srv.shutdown, daemon=True).start()

    def start(self, provider: str, work: Callable[["SsoSession"], Dict[str, Any]]):
        """Starts a sign-in; any previous one is cancelled and can no longer change the state."""
        self.cancel()
        ev = threading.Event()
        with self.lock:
            self._gen = getattr(self, "_gen", 0) + 1
            gen = self._gen
            self._cancel = ev
            self.state = {"status": "waiting", "provider": provider, "started": time.time(), "url": "", "gen": gen}
        def run():
            self._tl.ev, self._tl.gen = ev, gen
            try:
                res = work(self)
                with self.lock:
                    if self._gen == gen:
                        self.state.update({"status": "done", **res})
            except Exception as exc:  # noqa: BLE001
                with self.lock:
                    if self._gen == gen:
                        self.state.update({"status": "error", "error": str(exc)})
        threading.Thread(target=run, daemon=True).start()
        return self.status()

    def _set(self, **kw):
        """Update state only if this thread's sign-in is still the current one."""
        with self.lock:
            if getattr(self._tl, "gen", None) == self._gen:
                self.state.update(kw)

    def round_trip(self, build_url: Callable[[str], str], expect_state: Optional[str] = None,
                   timeout: float = 300.0) -> Dict[str, str]:
        result: Dict[str, Any] = {}
        done = threading.Event()

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):  # silence
                pass

            def do_GET(self):  # noqa: N802
                u = urllib.parse.urlparse(self.path)
                if u.path != "/callback":
                    self.send_response(404)
                    self.end_headers()
                    return
                q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
                if expect_state and q.get("state") != expect_state:
                    body = _page("Sign-in not accepted", "The response did not match the request from video-ai. "
                                 "Please start the sign-in again from the app.", False)
                    code = 400
                else:
                    err = q.get("error_description") or q.get("error")
                    body = _page("Sign-in cancelled" if err else "Signed in",
                                 html.escape(err) if err else "video-ai is finishing the sign-in.", not err)
                    code = 200
                    result.update(q)
                self.send_response(code)
                self.send_header("content-type", "text/html; charset=utf-8")
                self.send_header("content-length", str(len(body)))
                self.send_header("connection", "close")
                self.end_headers()
                self.wfile.write(body)
                self.wfile.flush()
                if code == 200:
                    done.set()

        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        srv.daemon_threads = True
        self._srv = srv
        port = srv.server_address[1]
        redirect = "http://127.0.0.1:%d/callback" % port
        t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True)
        t.start()
        url = build_url(redirect)
        self._set(url=url, redirect=redirect)  # UI offers "copy sign-in link" if the browser did not open
        my_cancel = getattr(self._tl, "ev", None) or self._cancel
        try:
            try:
                opened = open_browser(url)
            except Exception:  # noqa: BLE001
                opened = False
            if not opened:
                self._set(note="Could not open the browser automatically - copy the sign-in link shown in video-ai.")
            t0 = time.time()
            while not done.is_set():
                if my_cancel.is_set():
                    raise RuntimeError("Sign-in cancelled.")
                if time.time() - t0 > timeout:
                    raise RuntimeError("Sign-in timed out (no response from the browser within %d minutes)." % (timeout // 60))
                done.wait(0.25)
        finally:
            threading.Thread(target=srv.shutdown, daemon=True).start()
            self._srv = None
        err = result.get("error_description") or result.get("error")
        if err:
            raise RuntimeError("Sign-in was cancelled in the browser." if err == "access_denied" else err)
        result["_redirect"] = redirect
        return result


def openrouter_sign_in(sess: SsoSession, net: "ai.Net") -> Dict[str, Any]:
    verifier, challenge = pkce()

    def build(redirect):
        return OPENROUTER_AUTH + "?" + urllib.parse.urlencode(
            {"callback_url": redirect, "code_challenge": challenge, "code_challenge_method": "S256"})
    q = sess.round_trip(build)
    if not q.get("code"):
        raise RuntimeError("OpenRouter did not return a sign-in code. Please try again.")
    st, data = net.post_json(OPENROUTER_KEYS,
                             {"code": q["code"], "code_verifier": verifier, "code_challenge_method": "S256"})
    if st >= 400 or not data.get("key"):
        raise RuntimeError(ai.friendly_error("openrouter", st, json.dumps(data)))
    return {"key": data["key"]}


GOOGLE_SCOPES = "https://www.googleapis.com/auth/generative-language.retriever https://www.googleapis.com/auth/cloud-platform"


def google_sign_in(sess: SsoSession, net: "ai.Net", client_id: str, client_secret: str = "",
                   scopes: str = "") -> Dict[str, Any]:
    client_id = (client_id or "").strip()
    client_secret = (client_secret or "").strip()
    if not client_id:
        raise RuntimeError("Enter your Google OAuth Client ID first (Google Cloud -> Credentials -> "
                           "Create OAuth client ID -> type 'Desktop app').")
    verifier, challenge = pkce()
    state = _b64url(secrets.token_bytes(16))

    def build(redirect):
        return GOOGLE_AUTH + "?" + urllib.parse.urlencode({
            "client_id": client_id, "redirect_uri": redirect, "response_type": "code",
            "scope": scopes or GOOGLE_SCOPES, "code_challenge": challenge, "code_challenge_method": "S256",
            "access_type": "offline", "prompt": "consent", "state": state})
    q = sess.round_trip(build, expect_state=state)
    body = {"client_id": client_id, "code": q.get("code", ""), "code_verifier": verifier,
            "grant_type": "authorization_code", "redirect_uri": q["_redirect"]}
    if client_secret:
        body["client_secret"] = client_secret
    st, data = net.post_form(GOOGLE_TOKEN, body)
    if st >= 400 or not data.get("access_token"):
        msg = data.get("error_description") or data.get("error") or "Google sign-in failed (%s)" % st
        if "client_secret" in msg.lower():
            msg = ("Google needs the Client secret for this Client ID - paste it in the Client secret box "
                   "(Desktop app clients have one in Google Cloud -> Credentials).")
        elif "redirect_uri" in msg.lower():
            msg = "Use a Google OAuth client of type \"Desktop app\" (it accepts the local sign-in return address)."
        raise RuntimeError(msg)
    return {"access_token": data["access_token"], "expires_in": int(data.get("expires_in") or 3600),
            "refresh_token": data.get("refresh_token") or "", "client_id": client_id, "client_secret": client_secret}


def google_refresh(net: "ai.Net", rec: Dict[str, str]) -> Optional[Dict[str, Any]]:
    if not rec or not rec.get("refresh_token"):
        return None
    body = {"client_id": rec["client_id"], "refresh_token": rec["refresh_token"], "grant_type": "refresh_token"}
    if rec.get("client_secret"):
        body["client_secret"] = rec["client_secret"]
    st, data = net.post_form(GOOGLE_TOKEN, body)
    if st >= 400 or not data.get("access_token"):
        if data.get("error") == "invalid_grant":
            return {"invalid": True}
        return None
    return {"access_token": data["access_token"], "expires_in": int(data.get("expires_in") or 3600)}


# ---------------------------------------------------------------------------------------------- Microsoft Entra ID
# Azure OpenAI with Entra ID (no API key): OAuth 2.0 device-code flow - works behind corporate proxies and
# Conditional Access, nothing is opened inside the app. Default client = Microsoft's public Azure CLI client.
ENTRA_LOGIN = "https://login.microsoftonline.com"
AZURE_CLI_CLIENT = "04b07795-8ddb-461a-bbee-02f9e1bf7b46"
AZURE_OPENAI_SCOPE = "https://cognitiveservices.azure.com/.default offline_access"


def entra_sign_in(sess: SsoSession, net: "ai.Net", tenant: str = "", client_id: str = "") -> Dict[str, Any]:
    tenant = (tenant or "organizations").strip()
    client_id = (client_id or AZURE_CLI_CLIENT).strip()
    st, d = net.post_form("%s/%s/oauth2/v2.0/devicecode" % (ENTRA_LOGIN, tenant),
                          {"client_id": client_id, "scope": AZURE_OPENAI_SCOPE})
    if st >= 400 or not d.get("device_code"):
        raise RuntimeError("Microsoft sign-in could not start: %s" % (d.get("error_description") or d.get("error") or st))
    sess._set(user_code=d["user_code"], verify_url=d.get("verification_uri") or "https://microsoft.com/devicelogin",
              url=d.get("verification_uri") or "https://microsoft.com/devicelogin",
              note="Enter code %s on the Microsoft page that opened." % d["user_code"])
    try:
        open_browser(d.get("verification_uri") or "https://microsoft.com/devicelogin")
    except Exception:  # noqa: BLE001
        pass
    interval = max(1, int(d.get("interval") or 5))
    deadline = time.time() + int(d.get("expires_in") or 900)
    my_cancel = getattr(sess._tl, "ev", None) or sess._cancel
    while time.time() < deadline:
        if my_cancel.wait(interval):
            raise RuntimeError("Sign-in cancelled.")
        st, t = net.post_form("%s/%s/oauth2/v2.0/token" % (ENTRA_LOGIN, tenant),
                              {"grant_type": "urn:ietf:params:oauth:grant-type:device_code", "client_id": client_id,
                               "device_code": d["device_code"]})
        if t.get("access_token"):
            return {"access_token": t["access_token"], "expires_in": int(t.get("expires_in") or 3600),
                    "refresh_token": t.get("refresh_token") or "", "tenant": tenant, "client_id": client_id}
        err = t.get("error")
        if err == "slow_down":
            interval += 5
        elif err not in ("authorization_pending", None):
            raise RuntimeError(t.get("error_description") or err)
    raise RuntimeError("Microsoft sign-in timed out - the code was not entered in time.")


def entra_refresh(net: "ai.Net", rec: Dict[str, str]) -> Optional[Dict[str, Any]]:
    if not rec or not rec.get("refresh_token"):
        return None
    st, t = net.post_form("%s/%s/oauth2/v2.0/token" % (ENTRA_LOGIN, rec.get("tenant") or "organizations"),
                          {"grant_type": "refresh_token", "client_id": rec.get("client_id") or AZURE_CLI_CLIENT,
                           "refresh_token": rec["refresh_token"], "scope": AZURE_OPENAI_SCOPE})
    if not t.get("access_token"):
        return {"invalid": True} if t.get("error") in ("invalid_grant", "interaction_required") else None
    return {"access_token": t["access_token"], "expires_in": int(t.get("expires_in") or 3600),
            "refresh_token": t.get("refresh_token") or rec["refresh_token"]}
