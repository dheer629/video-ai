"""AI assistant engine (optional; nothing is sent anywhere until a provider is configured).

* 16 provider presets (OpenAI, Anthropic, Google Gemini, OpenRouter, Azure OpenAI, Mistral, Groq, xAI, DeepSeek,
  Together, Perplexity, Fireworks, Cerebras, Ollama, LM Studio, any OpenAI-compatible gateway).
* Sign-in: OpenRouter (PKCE) and Google (OAuth Desktop + PKCE) through the system browser (sso.py).
* All calls are made by the local Python engine, never by the web page: no browser CORS limits, works with
  corporate gateways, honours the Windows / environment proxy, uses the Windows certificate store and an optional
  extra CA file (TLS-inspecting corporate proxies), streams tokens back to the UI.
* Context: current record, or ALL records of a decode (field statistics over every record + as many full
  records as fit), or "deep" map-reduce that sends every record in chunks and merges the answers.
"""
from __future__ import annotations

import json
import os
import re
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

SYSTEM = "You are video-ai, a fast and precise assistant that operates the user's Windows desktop."

PROVIDERS: Dict[str, Dict[str, Any]] = {
    "openai": {"label": "OpenAI", "kind": "openai", "base": "https://api.openai.com/v1", "auth": "bearer",
               "keyurl": "https://platform.openai.com/api-keys", "model": "gpt-4o-mini"},
    "anthropic": {"label": "Anthropic (Claude)", "kind": "anthropic", "base": "https://api.anthropic.com",
                  "auth": "x-api-key", "keyurl": "https://console.anthropic.com/settings/keys", "model": "claude-sonnet-4-5"},
    "gemini": {"label": "Google Gemini", "kind": "gemini", "base": "https://generativelanguage.googleapis.com",
               "auth": "x-goog-api-key", "keyurl": "https://aistudio.google.com/apikey", "model": "gemini-2.5-flash",
               "sso": "google"},
    "openrouter": {"label": "OpenRouter (300+ models, sign in with browser)", "kind": "openai",
                   "base": "https://openrouter.ai/api/v1", "auth": "bearer", "keyurl": "https://openrouter.ai/keys",
                   "model": "openrouter/auto", "sso": "openrouter"},
    "azure": {"label": "Azure OpenAI (API key or Microsoft Entra ID sign-in)", "kind": "azure",
              "base": "https://<resource>.openai.azure.com", "auth": "api-key",
              "keyurl": "https://portal.azure.com", "model": "<deployment-name>", "api_version": "2024-10-21", "sso": "entra"},
    "mistral": {"label": "Mistral", "kind": "openai", "base": "https://api.mistral.ai/v1", "auth": "bearer",
                "keyurl": "https://console.mistral.ai/api-keys", "model": "mistral-small-latest"},
    "groq": {"label": "Groq", "kind": "openai", "base": "https://api.groq.com/openai/v1", "auth": "bearer",
             "keyurl": "https://console.groq.com/keys", "model": "llama-3.3-70b-versatile"},
    "xai": {"label": "xAI (Grok)", "kind": "openai", "base": "https://api.x.ai/v1", "auth": "bearer",
            "keyurl": "https://console.x.ai", "model": "grok-3-mini"},
    "deepseek": {"label": "DeepSeek", "kind": "openai", "base": "https://api.deepseek.com/v1", "auth": "bearer",
                 "keyurl": "https://platform.deepseek.com/api_keys", "model": "deepseek-chat"},
    "together": {"label": "Together AI", "kind": "openai", "base": "https://api.together.xyz/v1", "auth": "bearer",
                 "keyurl": "https://api.together.ai/settings/api-keys", "model": "meta-llama/Llama-3.3-70B-Instruct-Turbo"},
    "perplexity": {"label": "Perplexity", "kind": "openai", "base": "https://api.perplexity.ai", "auth": "bearer",
                   "keyurl": "https://www.perplexity.ai/settings/api", "model": "sonar", "no_models": True},
    "fireworks": {"label": "Fireworks AI", "kind": "openai", "base": "https://api.fireworks.ai/inference/v1",
                  "auth": "bearer", "keyurl": "https://fireworks.ai/account/api-keys",
                  "model": "accounts/fireworks/models/llama-v3p3-70b-instruct"},
    "cerebras": {"label": "Cerebras", "kind": "openai", "base": "https://api.cerebras.ai/v1", "auth": "bearer",
                 "keyurl": "https://cloud.cerebras.ai", "model": "llama-3.3-70b"},
    "ollama": {"label": "Ollama (local, private)", "kind": "openai", "base": "http://localhost:11434/v1",
               "auth": "none", "model": "llama3.1"},
    "lmstudio": {"label": "LM Studio (local, private)", "kind": "openai", "base": "http://localhost:1234/v1",
                 "auth": "none", "model": ""},
    "custom": {"label": "Custom OpenAI-compatible (LiteLLM, vLLM, corporate gateway ...)", "kind": "openai",
               "base": "", "auth": "bearer", "model": ""},
}


def presets() -> List[Dict[str, Any]]:
    return [{"id": k, **{x: v for x, v in p.items()}} for k, p in PROVIDERS.items()]


# ----------------------------------------------------------------------------------------------- network
class Net:
    """urllib with proxy + TLS settings. proxy: 'system' (Windows registry / env), 'none', or URL."""

    def __init__(self, net: Optional[Dict[str, Any]] = None):
        net = net or {}
        self.timeout = float(net.get("timeout") or 120)
        ctx = ssl.create_default_context()
        try:
            ctx.load_default_certs()  # Windows certificate store (corporate roots pushed by GPO)
        except Exception:  # noqa: BLE001
            pass
        ca = (net.get("ca_file") or "").strip()
        if ca and os.path.exists(ca):
            ctx.load_verify_locations(cafile=ca)
        if net.get("insecure"):
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        proxy = (net.get("proxy") or "system").strip()
        handlers: List[Any] = [urllib.request.HTTPSHandler(context=ctx)]
        if proxy == "none":
            handlers.append(urllib.request.ProxyHandler({}))
        elif proxy != "system":
            handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
        else:
            handlers.append(urllib.request.ProxyHandler(urllib.request.getproxies()))
        self.opener = urllib.request.build_opener(*handlers)

    def request(self, method: str, url: str, headers: Optional[Dict[str, str]] = None, body: Optional[bytes] = None,
                timeout: Optional[float] = None):
        req = urllib.request.Request(url, data=body, method=method, headers=headers or {})
        req.add_header("User-Agent", "video-ai/0.1 (+desktop)")
        return self.opener.open(req, timeout=timeout or self.timeout)

    def _json(self, method, url, headers=None, body=None) -> Tuple[int, Dict[str, Any]]:
        try:
            with self.request(method, url, headers, body) as r:
                return r.status, json.loads(r.read().decode("utf-8") or "{}")
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", "replace")
            try:
                return e.code, json.loads(raw)
            except ValueError:
                return e.code, {"error": {"message": raw[:500]}}

    def get_json(self, url, headers=None):
        return self._json("GET", url, headers)

    def post_json(self, url, body, headers=None):
        h = {"content-type": "application/json", "accept": "application/json", **(headers or {})}
        return self._json("POST", url, h, json.dumps(body).encode())

    def post_form(self, url, body):
        return self._json("POST", url, {"content-type": "application/x-www-form-urlencoded", "accept": "application/json"},
                          urllib.parse.urlencode(body).encode())


class AiError(RuntimeError):
    """A provider call failed. kind: rate | server | overflow | param | auth | quota | denied | model | net | stall |
    cut | empty | length | policy | other. retry_after: seconds the provider asked us to wait. partial: characters of
    answer already streamed before the failure (the robust driver continues from there instead of starting over)."""

    def __init__(self, msg: str, kind: str = "other", status: int = 0, retry_after: Optional[float] = None,
                 partial: int = 0, raw: str = ""):
        super().__init__(msg)
        self.kind, self.status, self.retry_after, self.partial, self.raw = kind, status, retry_after, partial, raw

    @property
    def retryable(self) -> bool:
        return self.kind in ("rate", "server", "net", "stall", "cut", "empty")


_OVERFLOW = re.compile(r"context.{0,20}(length|window|limit)|maximum context|too (long|large|many tokens)|prompt is too long|"
                       r"reduce the length|input.{0,30}(exceed|too long)|request entity too large|token limit|"
                       r"exceeds? the (maximum|model)|string too long", re.I)
_RATE = re.compile(r"rate.?limit|too many requests|quota exceeded for (requests|tokens) per|tokens per min|requests per min|"
                   r"overloaded|capacity|resource.?exhausted|try again in", re.I)


_PARAM = re.compile(r"(max_tokens|max_completion_tokens|maxOutputTokens|max_output_tokens|temperature)\W.{0,60}"
                    r"(too large|at most|must be|less than or equal|out of range|not supported|unsupported|only the default|"
                    r"does not support|invalid)|unsupported (parameter|value)|stream_options|modalit", re.I)


def _retry_after(headers, raw: str = "") -> Optional[float]:
    """Seconds to wait: Retry-After (seconds or HTTP date), retry-after-ms, x-ratelimit-reset-*, or 'try again in 2.5s'."""
    try:
        if headers is not None:
            v = headers.get("retry-after-ms")
            if v:
                return max(0.0, float(v) / 1000.0)
            v = headers.get("retry-after")
            if v:
                try:
                    return max(0.0, float(v))
                except ValueError:
                    import email.utils
                    t = email.utils.parsedate_to_datetime(v)
                    return max(0.0, t.timestamp() - time.time())
            for h in ("x-ratelimit-reset-requests", "x-ratelimit-reset-tokens", "x-ratelimit-reset"):
                v = headers.get(h)
                if v:
                    m = re.match(r"(?:(\d+)m)?(\d+(?:\.\d+)?)(ms|s)?$", v.strip())
                    if m:
                        sec = float(m.group(2)) / (1000.0 if m.group(3) == "ms" else 1.0) + 60 * int(m.group(1) or 0)
                        if sec > 1e9:              # epoch timestamp
                            sec = sec - time.time()
                        return max(0.0, sec)
    except Exception:  # noqa: BLE001
        pass
    m = re.search(r"try again in (\d+(?:\.\d+)?)\s*(ms|s|sec|seconds?)", raw or "", re.I)
    if m:
        return float(m.group(1)) / (1000.0 if m.group(2) == "ms" else 1.0)
    m = re.search(r'"retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"', raw or "")
    return float(m.group(1)) if m else None


def classify(provider: str, status: int, raw: str, headers=None) -> AiError:
    """HTTP status + body -> AiError with a plain-language message and a kind the driver can act on."""
    msg = friendly_error(provider, status, raw)
    low = (raw or "").lower()
    if status in (401,) or "invalid api key" in low or "incorrect api key" in low:
        kind = "auth"
    elif "data policy" in low or "no endpoints found matching your data policy" in low:
        kind = "policy"
    elif status == 402 or ("insufficient" in low and any(w in low for w in ("credit", "quota", "balance"))):
        kind = "quota"
    elif status in (400, 422) and _PARAM.search(raw or "") and not re.search(r"context", raw or "", re.I):
        kind = "param"               # a parameter this model rejects (adapted automatically), not a long prompt
    elif status == 413 or _OVERFLOW.search(raw or ""):
        kind = "overflow"
    elif status == 429 or (status in (503, 529) and _RATE.search(raw or "")):
        kind = "rate"
    elif status >= 500 or status == 408 or status == 409:
        kind = "server"
    elif status == 403:
        kind = "denied"
    elif status == 404:
        kind = "model"
    elif status in (400, 422):
        kind = "param"
    else:
        kind = "other"
    return AiError(msg, kind, status, _retry_after(headers, raw), raw=raw)


# Per provider/endpoint/model request adjustments learned from 400 errors ("use max_completion_tokens",
# "temperature not supported", ...), so every later call goes right the first time.
ADAPT: Dict[str, set] = {}
_ADAPT_RULES = [
    ("max_completion_tokens", re.compile(r"max_tokens.{0,80}(not supported|unsupported|use .?max_completion_tokens)|"
                                         r"max_completion_tokens", re.I)),
    ("no_max_tokens", re.compile(r"(max_tokens|max_output_tokens|maxOutputTokens).{0,60}(must be|less than|exceed|too large|"
                                 r"invalid|out of range|maximum)", re.I)),
    ("no_temperature", re.compile(r"temperature.{0,80}(not supported|unsupported|only the default|does not support|invalid)|"
                                  r"unsupported (value|parameter).{0,40}temperature", re.I)),
    ("no_stream_options", re.compile(r"stream_options", re.I)),
    ("no_modalities", re.compile(r"modalit", re.I)),
    ("no_images", re.compile(r"image.{0,60}(not supported|unsupported|does not support|invalid)|"
                             r"(does not|doesn't) support (image|vision)|\bvision\b", re.I)),
    ("no_stream", re.compile(r"stream(ing)?.{0,40}(not supported|unsupported|disabled)", re.I)),
]


def _adapt_key(p: Dict[str, Any]) -> str:
    return "%s|%s|%s" % (p.get("id"), p.get("base") or p.get("url"), p.get("model"))


def friendly_error(provider: str, status: int, raw: str) -> str:
    try:
        d = json.loads(raw)
        msg = (d.get("error") or {}).get("message") if isinstance(d.get("error"), dict) else d.get("error")
        msg = msg or d.get("message") or raw
    except Exception:  # noqa: BLE001
        msg = raw
    msg = str(msg)[:400]
    low = msg.lower()
    if "data policy" in low or "no endpoints found matching your data policy" in low or "terms" in low and "accept" in low \
            or "agreement" in low:
        return ("%s: the selected model needs a data-policy / terms agreement on your OpenRouter account. Open "
                "https://openrouter.ai/settings/privacy , allow the model's data policy (or pick a model whose policy "
                "you accept, e.g. a paid model), then send again. [%s]" % (provider, msg))
    if status == 401 or "invalid api key" in low or "unauthorized" in low or "incorrect api key" in low:
        return "%s: not signed in or the key is invalid/expired - sign in again or paste a new API key. [%s]" % (provider, msg)
    if status == 402 or "insufficient" in low and ("credit" in low or "quota" in low or "balance" in low):
        return "%s: no credits / quota left on this account. [%s]" % (provider, msg)
    if status == 403:
        return "%s: access denied (model not enabled for this key/region, or blocked by a corporate gateway). [%s]" % (provider, msg)
    if status == 404 or "model" in low and ("not found" in low or "does not exist" in low):
        return "%s: model not found - click 'Load models' and pick one from the list. [%s]" % (provider, msg)
    if status == 429:
        return "%s: rate limited - wait a few seconds or choose another model. [%s]" % (provider, msg)
    if status == 413 or "context length" in low or "too long" in low or "maximum context" in low:
        return "%s: too much context for this model - lower 'Context budget' or use Deep mode. [%s]" % (provider, msg)
    return "%s error %s: %s" % (provider, status, msg)


def _net_error(provider: str, exc: Exception) -> str:
    s = str(exc)
    if "CERTIFICATE_VERIFY_FAILED" in s:
        return ("%s: TLS certificate not trusted - a corporate proxy is inspecting HTTPS. Add your company root CA "
                "file under Network (CA file) or install it in Windows. [%s]" % (provider, s))
    if "timed out" in s or "Timeout" in s:
        return "%s: timed out - check the proxy setting under Network. [%s]" % (provider, s)
    if "Name or service not known" in s or "getaddrinfo" in s or "No address" in s:
        return "%s: host not reachable (DNS) - offline, wrong URL or proxy needed. [%s]" % (provider, s)
    if "Connection refused" in s or "10061" in s:
        return "%s: connection refused - is the local server (Ollama / LM Studio) running? [%s]" % (provider, s)
    return "%s: %s" % (provider, s)


# ----------------------------------------------------------------------------------------------- provider calls
def _resolved(p: Dict[str, Any]) -> Dict[str, Any]:
    base = PROVIDERS.get(p.get("id") or "custom", PROVIDERS["custom"])
    out = {**base, **{k: v for k, v in p.items() if v not in (None, "")}}
    out["base"] = (out.get("url") or out.get("base") or "").rstrip("/")
    return out


def _headers(p: Dict[str, Any]) -> Dict[str, str]:
    h = {"content-type": "application/json"}
    tok = p.get("token") or ""
    auth = p.get("auth")
    if p.get("oauth_token"):
        h["authorization"] = "Bearer " + p["oauth_token"]
        if p.get("google_project"):
            h["x-goog-user-project"] = p["google_project"]
    elif tok:
        if auth == "x-api-key":
            h["x-api-key"] = tok
        elif auth == "x-goog-api-key":
            h["x-goog-api-key"] = tok
        elif auth == "api-key":
            h["api-key"] = tok
        elif auth != "none" or tok:
            h["authorization"] = "Bearer " + tok
    if p.get("kind") == "anthropic":
        h["anthropic-version"] = "2023-06-01"
    if p.get("id") == "openrouter" or "openrouter.ai" in p.get("base", ""):
        h["HTTP-Referer"] = "https://github.com/dheer629/video-ai"
        h["X-Title"] = "video-ai"
    for k, v in (p.get("extra_headers") or {}).items():
        h[k] = v
    return h


def list_models(p: Dict[str, Any], net: Net) -> List[Dict[str, Any]]:
    p = _resolved(p)
    kind, base = p["kind"], p["base"]
    if p.get("no_models"):
        return [{"id": p.get("model")}]
    if kind == "azure":
        return [{"id": p.get("model") or "", "note": "Azure: enter your deployment name"}]
    if kind == "gemini":
        url = base + "/v1beta/models?pageSize=1000"
    elif kind == "anthropic":
        url = base + "/v1/models?limit=1000"
    else:
        url = base + "/models"
    try:
        st, d = net.get_json(url, _headers(p))
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(_net_error(p["label"], exc))
    if st >= 400:
        raise RuntimeError(friendly_error(p["label"], st, json.dumps(d)))
    out = []
    if kind == "gemini":
        for m in d.get("models", []):
            if "generateContent" in (m.get("supportedGenerationMethods") or []):
                out.append({"id": m["name"].split("/", 1)[-1], "name": m.get("displayName"),
                            "ctx": m.get("inputTokenLimit"), "max_out": m.get("outputTokenLimit")})
    else:
        for m in d.get("data", d.get("models", [])):
            mid = m.get("id") or m.get("name") or m.get("model")
            if not mid:
                continue
            e = {"id": mid, "name": m.get("name") or m.get("display_name") or mid,
                 "ctx": m.get("context_length") or m.get("context_window") or m.get("max_context_length")}
            mo = (m.get("top_provider") or {}).get("max_completion_tokens") or m.get("max_output_tokens") or m.get("max_tokens")
            if isinstance(mo, int) and mo > 0:
                e["max_out"] = mo
            arch = m.get("architecture") or {}
            if arch.get("input_modalities"):
                e["in"] = arch["input_modalities"]
            if arch.get("output_modalities"):
                e["out"] = arch["output_modalities"]
            pr = m.get("pricing") or {}
            if pr:
                try:
                    e["p_in"], e["p_out"] = float(pr.get("prompt") or 0), float(pr.get("completion") or 0)
                    e["free"] = e["p_in"] == 0 and e["p_out"] == 0
                except ValueError:
                    pass
            out.append(e)
    out.sort(key=lambda x: x["id"])
    return out


# ---- multimodal content -------------------------------------------------------------------------
# neutral parts: {"type":"text","text"} | {"type":"image","mime","data"(base64)} | {"type":"file","mime","name","data"}
def _parts(m: Dict[str, Any]) -> List[Dict[str, Any]]:
    c = m.get("content")
    parts = [{"type": "text", "text": c}] if isinstance(c, str) and c else list(c or [])
    return parts + list(m.get("parts") or [])


def _to_openai(m, p) -> Dict[str, Any]:
    parts = _parts(m)
    if all(x["type"] == "text" for x in parts):
        return {"role": m["role"], "content": "\n\n".join(x["text"] for x in parts)}
    out = []
    for x in parts:
        if x["type"] == "text":
            out.append({"type": "text", "text": x["text"]})
        elif x["type"] == "image":
            out.append({"type": "image_url", "image_url": {"url": "data:%s;base64,%s" % (x["mime"], x["data"])}})
        elif x["type"] == "file":
            out.append({"type": "file", "file": {"filename": x.get("name") or "file.pdf",
                                                  "file_data": "data:%s;base64,%s" % (x["mime"], x["data"])}})
    return {"role": m["role"], "content": out}


def _to_anthropic(m) -> Dict[str, Any]:
    out = []
    for x in _parts(m):
        if x["type"] == "text":
            out.append({"type": "text", "text": x["text"]})
        elif x["type"] == "image":
            out.append({"type": "image", "source": {"type": "base64", "media_type": x["mime"], "data": x["data"]}})
        elif x["type"] == "file":
            out.append({"type": "document", "source": {"type": "base64", "media_type": x["mime"], "data": x["data"]},
                        "title": x.get("name") or "document"})
    return {"role": m["role"], "content": out if len(out) != 1 or out[0]["type"] != "text" else out[0]["text"]}


def _to_gemini(m) -> Dict[str, Any]:
    out = []
    for x in _parts(m):
        if x["type"] == "text":
            out.append({"text": x["text"]})
        else:
            out.append({"inline_data": {"mime_type": x["mime"], "data": x["data"]}})
    return {"role": "model" if m["role"] == "assistant" else "user", "parts": out}


def _sse(resp) -> Iterator[Dict[str, Any]]:
    buf = b""
    while True:
        chunk = resp.read1(65536) if hasattr(resp, "read1") else resp.read(4096)
        if not chunk:
            break
        buf += chunk
        while b"\n" in buf:
            line, buf = buf.split(b"\n", 1)
            line = line.strip()
            if not line.startswith(b"data:"):
                continue
            data = line[5:].strip()
            if data == b"[DONE]":
                yield {"__done__": True}
                return
            try:
                yield json.loads(data)
            except ValueError:
                continue


def _txt(c: Any) -> str:
    """Delta/message content: a string, or a list of parts (some OpenAI-compatible gateways)."""
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        return "".join(x.get("text", "") if isinstance(x, dict) else str(x) for x in c
                       if not isinstance(x, dict) or x.get("type") in (None, "text", "output_text"))
    return ""


def _reason(dl: Dict[str, Any]) -> str:
    """Reasoning ('thinking') text of a delta: OpenRouter 'reasoning', DeepSeek / vLLM 'reasoning_content'."""
    r = dl.get("reasoning") or dl.get("reasoning_content") or ""
    if not r and dl.get("reasoning_details"):
        r = "".join(x.get("text") or x.get("summary") or "" for x in dl["reasoning_details"] if isinstance(x, dict))
    return r if isinstance(r, str) else ""


def default_max_tokens(p: Dict[str, Any]) -> Optional[int]:
    """None = let the provider use the model's own maximum (reasoning models need room to think AND answer)."""
    v = p.get("max_tokens")
    try:
        v = int(v) if v not in (None, "") else 0
    except (TypeError, ValueError):
        v = 0
    if v > 0:
        return v
    return 16000 if p.get("kind") == "anthropic" else None


def stream_chat(p: Dict[str, Any], net: Net, system: Any, messages: List[Dict[str, Any]],
                on_delta: Callable[[str], None], stop: threading.Event,
                on_file: Optional[Callable[[Dict[str, Any]], None]] = None,
                on_reason: Optional[Callable[[str], None]] = None) -> Dict[str, Any]:
    """Streams the answer; returns usage info. Falls back to non-streaming if the endpoint refuses streams.
    system: str, or (instructions, data) tuple - the data block is marked cacheable (Anthropic prompt caching,
    automatic prefix caching elsewhere) so follow-up questions on the same data start much faster.
    on_file: receives generated files/images {"name","mime","data"(base64)} when the model returns them."""
    p = _resolved(p)
    akey = _adapt_key(p)
    for attempt in range(6):          # a 400 that names a parameter -> adapt the request and send it again
        try:
            return _stream_once(p, net, system, messages, on_delta, stop, on_file, on_reason, ADAPT.get(akey, set()))
        except AiError as e:
            raw = e.raw or str(e)
            if e.kind == "quota" and not e.partial:
                # "can only afford 32207" (OpenRouter and others): ask for fewer output tokens instead of failing
                aff = re.search(r"(?:can only afford|afford(?:able)?:?|remaining)\D{0,20}(\d{3,7})", raw, re.I)
                if aff and int(aff.group(1)) >= 1024 and not any(x.startswith("cap:") and int(x[4:]) <= int(aff.group(1))
                                                                for x in ADAPT.get(akey, set())):
                    ADAPT.setdefault(akey, set()).discard(next((x for x in ADAPT.get(akey, set()) if x.startswith("cap:")), ""))
                    ADAPT[akey].add("cap:%d" % int(int(aff.group(1)) * 0.9))
                    continue
            if e.kind != "param" or e.partial:
                raise
            cap = re.search(r"(?:max_tokens|max_completion_tokens|maxOutputTokens|max_output_tokens|output tokens).{0,160}?"
                            r"(?:at most|maximum(?: value)?(?: is| of)?|<=|less than or equal to|up to|limit(?: is| of)?)\s*:?\s*(\d{3,7})", raw, re.I)
            if cap and not any(x.startswith("cap:") for x in ADAPT.get(akey, set())):
                ADAPT.setdefault(akey, set()).add("cap:%s" % cap.group(1))
                continue
            fix = next((name for name, rx in _ADAPT_RULES if rx.search(raw) and name not in ADAPT.get(akey, set())), None)
            if not fix:
                raise
            ADAPT.setdefault(akey, set()).add(fix)
    raise AiError("%s: the request was refused repeatedly" % p["label"], "param")


# Context windows (tokens) by model family, used when the provider's model list does not say. Over-estimates are
# safe: a "context too long" reply makes the corpus engine shrink the parts and re-pack automatically.
_CTX_HINTS = [
    (r"/auto$", 128000), (r"gemini", 1000000), (r"claude", 200000), (r"gpt-4\.1", 1000000), (r"gpt-5", 400000),
    (r"(^|/)o[134](-|$)", 200000), (r"gpt-4o|gpt-4-turbo|chatgpt-4o", 128000), (r"gpt-4($|-)", 8192),
    (r"gpt-3\.5", 16000), (r"grok", 256000), (r"llama-?4", 128000), (r"llama", 128000), (r"mistral-large|mistral-medium", 128000),
    (r"mixtral|mistral", 32000), (r"deepseek", 128000), (r"qwen", 128000), (r"command", 128000), (r"sonar", 127000),
    (r"gemma", 128000), (r"phi-?[34]", 128000), (r"kimi|moonshot", 128000), (r"glm", 128000),
]
CHARS_PER_TOKEN = 2.8        # CDR text is number-heavy: fewer characters per token than prose


def context_window(p: Dict[str, Any], info: Optional[Dict[str, Any]] = None) -> int:
    """Tokens the model accepts: the provider's model list if known, else the model-family hint."""
    if info and info.get("ctx"):
        return int(info["ctx"]) if not str(p.get("model", "")).endswith("/auto") else min(int(info["ctx"]), 128000)
    mid = str(p.get("model") or "").lower()
    if p.get("id") in ("ollama", "lmstudio"):
        return 8192
    for rx, n in _CTX_HINTS:
        if re.search(rx, mid):
            return n
    return 64000


def capacity(p: Dict[str, Any], info: Optional[Dict[str, Any]] = None) -> Dict[str, int]:
    """How much data one request can carry for this model: context window minus room for the answer, the
    instructions and the conversation, in characters. Used as the part size when 'Part size' is auto."""
    ctx = context_window(p, info)
    mt = 0
    try:
        mt = int(p.get("max_tokens") or 0)
    except (TypeError, ValueError):
        pass
    out = mt or min(int((info or {}).get("max_out") or 32000), max(1024, ctx // 4))
    room = max(2000, ctx - out - 3000)
    chars = int(room * CHARS_PER_TOKEN)
    return {"ctx": ctx, "reserve_out": out, "budget": max(8000, min(chars, 3000000))}


class Limiter:
    """Shared concurrency for parallel parts that adapts to the provider: a 429 halves the number of requests in
    flight (and pauses for Retry-After), a run of successes raises it again up to the configured maximum."""

    def __init__(self, maximum: int):
        self.max = max(1, int(maximum))
        self.cap = self.max
        self.active = 0
        self.ok = 0
        self.until = 0.0
        self.cv = threading.Condition()

    def acquire(self, stop: Optional[threading.Event] = None) -> None:
        with self.cv:
            while True:
                if stop is not None and stop.is_set():
                    return
                wait = self.until - time.time()
                if self.active < self.cap and wait <= 0:
                    self.active += 1
                    return
                self.cv.wait(timeout=max(0.05, min(wait, 0.5)) if wait > 0 else 0.5)

    def release(self) -> None:
        with self.cv:
            self.active = max(0, self.active - 1)
            self.cv.notify_all()

    def throttle(self, retry_after: Optional[float]) -> None:
        with self.cv:
            self.cap = max(1, self.cap // 2)
            self.ok = 0
            self.until = max(self.until, time.time() + (retry_after if retry_after is not None else 2.0))
            self.cv.notify_all()

    def success(self) -> None:
        with self.cv:
            self.ok += 1
            if self.cap < self.max and self.ok >= 3:
                self.cap += 1
                self.ok = 0
                self.cv.notify_all()


LENGTH_FINISH = ("length", "max_tokens", "max_output_tokens")
CONTINUE_PROMPT = ("Your previous answer was cut off. Continue exactly where it stopped - start with the very next "
                   "characters, do not repeat anything, do not add a preamble.")


FINAL_ANSWER_PROMPT = ("You analysed this already (above) but wrote no answer. Write the final answer for the user NOW, "
                       "directly and completely - no further deliberation.")


def chat(p: Dict[str, Any], net: Net, system: Any, messages: List[Dict[str, Any]], on_delta: Callable[[str], None],
         stop: threading.Event, on_file: Optional[Callable[[Dict[str, Any]], None]] = None,
         on_reason: Optional[Callable[[str], None]] = None, notify: Callable[[str], None] = lambda t: None,
         limiter: Optional[Limiter] = None, tries: int = 6, max_continues: int = 6, max_wait: float = 120.0,
         nudge_prompt: Optional[str] = None, reasoning_fallback: bool = True) -> Dict[str, Any]:
    """stream_chat that does not give up on the things that go wrong in real use:
    * 429 / overloaded / 5xx / dropped or stalled connections / empty replies are retried with the provider's
      Retry-After or exponential backoff with jitter (cancel works at any moment);
    * a stream cut off mid-answer, or an answer that hit the output-token limit, is CONTINUED from where it stopped
      (up to max_continues times) instead of being lost or restarted;
    * parallel callers share a Limiter that slows down on rate limits.
    Errors that retrying cannot fix (auth, quota, model, policy, context overflow) are raised at once."""
    import random
    got: List[str] = []
    rgot: List[str] = []
    totals: Dict[str, Any] = {}
    attempt = continues = nudges = 0
    finish = ""
    base = list(messages)

    def delta(t: str) -> None:
        got.append(t)
        on_delta(t)

    def reason(t: str) -> None:
        rgot.append(t)
        if on_reason:
            on_reason(t)

    def add(u: Dict[str, Any]) -> None:
        for k, v in (u or {}).items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                totals[k] = totals.get(k, 0) + v

    def convo() -> List[Dict[str, Any]]:
        so_far = "".join(got)
        if not so_far:
            return base
        return list(base) + [{"role": "assistant", "content": so_far}, {"role": "user", "content": CONTINUE_PROMPT}]

    while True:
        if stop.is_set():
            break
        if limiter:
            limiter.acquire(stop)
        try:
            r = stream_chat(p, net, system, convo(), delta, stop, on_file, reason)
        except AiError as e:
            if limiter:
                limiter.release()
            if stop.is_set():
                break
            if e.kind == "rate" and limiter:
                limiter.throttle(e.retry_after)
            if got and e.kind in ("cut", "stall", "server", "rate", "net") and continues < max_continues:
                continues += 1           # keep what arrived and continue from there
                notify("connection problem after %s characters - continuing the answer (%d/%d)"
                       % (format(len("".join(got)), ","), continues, max_continues))
                time.sleep(min(max_wait, e.retry_after if e.retry_after is not None else 1.0 + continues))
                continue
            thought = "".join(rgot)
            if not got and thought.strip() and e.kind in ("empty", "length") and not reasoning_fallback:
                finish = "reasoning-only"           # the caller reads the thinking itself (agents)
                break
            if not got and thought.strip() and e.kind in ("empty", "length"):
                # reasoning models sometimes think at length and then stop without writing the answer: hand the
                # thinking back and ask for the answer itself; as a last resort show the end of the thinking.
                if nudges < 2:
                    nudges += 1
                    base = list(messages) + [{"role": "assistant", "content": "(my analysis so far)\n" + thought[-12000:]},
                                             {"role": "user", "content": nudge_prompt or FINAL_ANSWER_PROMPT}]
                    rgot.clear()
                    notify("the model only thought and wrote no answer - asking it for the answer (%d/2)" % nudges)
                    continue
                if not reasoning_fallback:          # the caller handles a thinking-only reply itself (agents)
                    finish = "reasoning-only"
                    break
                tail = thought.strip()[-6000:]
                delta("_The model wrote its answer only in its reasoning; this is the end of it:_\n\n" + tail)
                finish = "reasoning-only"
                break
            if not e.retryable or attempt >= tries - 1 or (e.kind == "empty" and attempt >= 1):
                if e.retryable:
                    e.args = ("%s (gave up after %d attempts)" % (e.args[0], attempt + 1),)
                raise
            wait = e.retry_after if e.retry_after is not None else min(60.0, 1.5 * 2 ** attempt) * (0.75 + random.random() / 2)
            if wait > max_wait:
                raise AiError("%s - the provider asks to wait %d s; try again later or choose another model."
                              % (e.args[0], int(wait)), e.kind, e.status, wait)
            attempt += 1
            what = {"rate": "rate limited", "server": "provider busy (%s)" % (e.status or "server error"),
                    "net": "network error", "stall": "no data from the provider", "cut": "connection dropped",
                    "empty": "empty reply"}.get(e.kind, e.kind)
            notify("%s - retrying in %.0f s (attempt %d/%d)" % (what, max(1, wait), attempt + 1, tries))
            end = time.time() + wait
            while time.time() < end and not stop.is_set():
                time.sleep(min(0.25, end - time.time()))
            continue
        if limiter:
            limiter.release()
            limiter.success()
        add(r.get("usage"))
        finish = str(r.get("finish") or "").lower()
        if finish in LENGTH_FINISH and r.get("chars") and continues < max_continues and not stop.is_set():
            continues += 1
            notify("answer reached the output limit - continuing (%d/%d)" % (continues, max_continues))
            continue
        break
    return {"usage": totals, "finish": finish, "continued": continues, "retries": attempt, "chars": len("".join(got))}


def _strip_images(m: Dict[str, Any]) -> Dict[str, Any]:
    if not m.get("parts"):
        return m
    keep = [x for x in m["parts"] if x.get("type") not in ("image", "pdf")]
    dropped = len(m["parts"]) - len(keep)
    if dropped:
        keep.append({"type": "text", "text": "(%d image/PDF attachment(s) left out: this model does not accept them)" % dropped})
    return dict(m, parts=keep)


def _stream_once(p, net, system, messages, on_delta, stop, on_file, on_reason, adapt) -> Dict[str, Any]:
    kind, base, model = p["kind"], p["base"], p.get("model") or ""
    max_tokens = None if "no_max_tokens" in adapt and kind != "anthropic" else default_max_tokens(p)
    cap = next((int(x[4:]) for x in adapt if x.startswith("cap:")), None)
    if cap:
        max_tokens = min(max_tokens or cap, cap)
    if "no_temperature" in adapt:
        p = dict(p, temperature=None)
    if "no_modalities" in adapt:
        p = dict(p, image_output=False)
    if "no_images" in adapt:
        messages = [_strip_images(m) for m in messages]
    temp = p.get("temperature")
    sys_text, sys_data = (system if isinstance(system, tuple) else (system, ""))
    sys_all = sys_text + (("\n\n" + sys_data) if sys_data else "")
    msgs = [m for m in messages if m.get("content") or m.get("parts")]
    if kind == "anthropic":
        url = base + "/v1/messages"
        sysblocks: Any = [{"type": "text", "text": sys_text}]
        if sys_data:
            sysblocks.append({"type": "text", "text": sys_data, "cache_control": {"type": "ephemeral"}})
        body: Dict[str, Any] = {"model": model, "max_tokens": max_tokens, "system": sysblocks,
                                "messages": [_to_anthropic(m) for m in msgs], "stream": True}
    elif kind == "gemini":
        url = base + "/v1beta/models/%s:streamGenerateContent?alt=sse" % urllib.parse.quote(model, safe="-._")
        body = {"systemInstruction": {"parts": [{"text": sys_all}]}, "contents": [_to_gemini(m) for m in msgs],
                "generationConfig": {}}
        if max_tokens:
            body["generationConfig"]["maxOutputTokens"] = max_tokens
        if p.get("image_output"):
            body["generationConfig"]["responseModalities"] = ["TEXT", "IMAGE"]
    elif kind == "azure":
        url = "%s/openai/deployments/%s/chat/completions?api-version=%s" % (base, urllib.parse.quote(model), p.get("api_version") or "2024-10-21")
        body = {"messages": [{"role": "system", "content": sys_all}] + [_to_openai(m, p) for m in msgs], "stream": True}
        if max_tokens:
            body["max_completion_tokens" if "max_completion_tokens" in adapt else "max_tokens"] = max_tokens
    else:
        url = base + "/chat/completions"
        body = {"model": model, "messages": [{"role": "system", "content": sys_all}] + [_to_openai(m, p) for m in msgs],
                "stream": True}
        if max_tokens and p.get("id") not in ("ollama", "lmstudio"):
            body["max_completion_tokens" if "max_completion_tokens" in adapt else "max_tokens"] = max_tokens
        if p.get("id") in ("openai", "openrouter") and "no_stream_options" not in adapt:
            body["stream_options"] = {"include_usage": True}
        if p.get("image_output"):
            body["modalities"] = ["image", "text"]
    if "no_stream" in adapt:
        body.pop("stream", None)
        body.pop("stream_options", None)
        if kind == "gemini":
            url = url.replace(":streamGenerateContent?alt=sse", ":generateContent")
    if temp not in (None, ""):
        if kind == "gemini":
            body["generationConfig"]["temperature"] = float(temp)
        else:
            body["temperature"] = float(temp)
    usage: Dict[str, Any] = {}
    seen = {"text": 0, "reason": 0, "files": 0, "finish": "", "done": False}

    def out(t: str) -> None:
        if t:
            seen["text"] += len(t)
            on_delta(t)

    def think(t: str) -> None:
        if t:
            seen["reason"] += len(t)
            if on_reason:
                on_reason(t)

    def fileout(f: Dict[str, Any]) -> None:
        seen["files"] += 1
        if on_file:
            on_file(f)
    try:
        resp = net.request("POST", url, _headers(p), json.dumps(body).encode(), timeout=max(net.timeout, 300))
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        raise classify(p["label"], e.code, raw, e.headers)
    except Exception as exc:  # noqa: BLE001
        stalled = "timed out" in str(exc) or "Timeout" in type(exc).__name__
        raise AiError(_net_error(p["label"], exc), "stall" if stalled else "net")
    try:
        _read_stream(p, kind, resp, stop, seen, out, think, fileout, usage)
    except AiError as e:
        e.partial = seen["text"]
        raise
    except Exception as exc:  # noqa: BLE001  connection dropped / read timeout in the middle of the answer
        stalled = "timed out" in str(exc) or "Timeout" in type(exc).__name__
        raise AiError("%s: the connection %s while the answer was streaming (%s)"
                      % (p["label"], "stalled" if stalled else "dropped", exc), "stall" if stalled else "cut",
                      partial=seen["text"])
    # OpenAI-compatible streams end with [DONE] / a finish_reason, Anthropic with message_stop: a stream that just stops
    # was cut off (proxy / network) and is continued by the driver. Gemini has no end marker besides finishReason
    # and some gateways omit it, so a clean end of a Gemini stream counts as complete.
    if not seen["done"] and not seen["finish"] and seen["text"] and not stop.is_set() and "no_stream" not in adapt \
            and kind != "gemini":
        raise AiError("%s: the stream ended before the answer was complete" % p["label"], "cut", partial=seen["text"])
    if not seen["text"] and not seen["files"] and not stop.is_set():
        fin = str(seen["finish"]).lower()
        if seen["reason"] and fin in ("length", "max_tokens", "max_output_tokens"):
            raise AiError("%s: the model (%s) spent the whole output limit%s on reasoning and wrote no answer. "
                          "Clear Max tokens in Advanced (auto) or raise it, or pick a non-reasoning model."
                          % (p["label"], model or "default", " (%d tokens)" % max_tokens if max_tokens else ""), "length")
        if fin in ("length", "max_tokens", "max_output_tokens"):
            raise AiError("%s: the output limit was reached before any text was written. Clear Max tokens in Advanced "
                          "(auto) or raise it." % p["label"], "length")
        raise AiError("%s: the model (%s) returned an empty answer%s. Try again, or pick another model."
                      % (p["label"], model or "default", (" (finish reason: %s)" % seen["finish"]) if seen["finish"] else ""),
                      "empty")
    usage = usage.get("_u", usage)
    return {"usage": usage, "finish": seen["finish"], "reasoning_chars": seen["reason"], "chars": seen["text"]}


def _read_stream(p, kind, resp, stop, seen, out, think, fileout, usage) -> None:
    with resp:
        ctype = resp.headers.get("content-type", "")
        if "event-stream" not in ctype:  # server ignored stream=true
            d = json.loads(resp.read().decode("utf-8") or "{}")
            out(_full_text(kind, d))
            if kind not in ("anthropic", "gemini"):
                c0 = (d.get("choices") or [{}])[0]
                think(_reason(c0.get("message") or {}))
                seen["finish"] = c0.get("finish_reason") or ""
            for f in _files_in(kind, d):
                fileout(f)
            usage["_u"] = d.get("usage") or d.get("usageMetadata") or {}
            seen["done"] = True
        else:
            for ev in _sse(resp):
                if stop.is_set():
                    break
                if ev.get("__done__"):
                    seen["done"] = True
                    continue
                if ev.get("error"):          # error event in the middle of a stream (OpenRouter, Anthropic overloaded...)
                    er = ev["error"] if isinstance(ev["error"], dict) else {"message": str(ev["error"])}
                    code = er.get("code") if isinstance(er.get("code"), int) else (529 if "overload" in json.dumps(er).lower() else 500)
                    raise classify(p["label"], code, json.dumps(ev))
                if kind == "anthropic":
                    t = ev.get("type")
                    if t == "content_block_delta":
                        dl = ev.get("delta", {})
                        out(dl.get("text", ""))
                        think(dl.get("thinking", ""))
                    elif t == "message_delta":
                        usage.update(ev.get("usage") or {})
                        seen["finish"] = (ev.get("delta") or {}).get("stop_reason") or seen["finish"]
                    elif t == "message_stop":
                        seen["done"] = True
                    elif t == "message_start":
                        usage.update((ev.get("message") or {}).get("usage") or {})
                elif kind == "gemini":
                    for c in ev.get("candidates", []) or []:
                        for part in (c.get("content") or {}).get("parts", []) or []:
                            if part.get("text"):
                                (think if part.get("thought") else out)(part["text"])
                            idata = part.get("inline_data") or part.get("inlineData")
                            if idata:
                                fileout(_mkfile(idata.get("mime_type") or idata.get("mimeType"), idata.get("data")))
                        seen["finish"] = c.get("finishReason") or seen["finish"]
                    if ev.get("usageMetadata"):
                        usage["_u"] = ev["usageMetadata"]
                else:
                    for c in ev.get("choices", []) or []:
                        dl = c.get("delta") or c.get("message") or {}
                        out(_txt(dl.get("content")))
                        think(_reason(dl))
                        for im in dl.get("images") or []:
                            u = (im.get("image_url") or {}).get("url", "")
                            if u.startswith("data:"):
                                mime, data = u[5:].split(";base64,", 1)
                                fileout(_mkfile(mime, data))
                        if c.get("finish_reason"):
                            seen["finish"] = c["finish_reason"]
                    if ev.get("usage"):
                        usage["_u"] = ev["usage"]


_FN = [0]


def _mkfile(mime: str, data: str, name: str = "") -> Dict[str, Any]:
    _FN[0] += 1
    ext = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp", "image/gif": "gif",
           "application/pdf": "pdf"}.get(mime or "", "bin")
    return {"name": name or "generated_%d.%s" % (_FN[0], ext), "mime": mime or "application/octet-stream", "data": data}


def _files_in(kind: str, d: Dict[str, Any]) -> List[Dict[str, Any]]:
    out = []
    if kind == "gemini":
        for c in d.get("candidates", []):
            for pt in (c.get("content") or {}).get("parts", []):
                idata = pt.get("inline_data") or pt.get("inlineData")
                if idata:
                    out.append(_mkfile(idata.get("mime_type") or idata.get("mimeType"), idata.get("data")))
    else:
        for c in d.get("choices", []) or []:
            for im in (c.get("message") or {}).get("images") or []:
                u = (im.get("image_url") or {}).get("url", "")
                if u.startswith("data:"):
                    mime, data = u[5:].split(";base64,", 1)
                    out.append(_mkfile(mime, data))
    return out


def _full_text(kind: str, d: Dict[str, Any]) -> str:
    if kind == "anthropic":
        return "".join(b.get("text", "") for b in d.get("content", []) if b.get("type") == "text")
    if kind == "gemini":
        return "".join(pt.get("text", "") for c in d.get("candidates", []) for pt in (c.get("content") or {}).get("parts", []))
    if d.get("error"):
        raise RuntimeError(json.dumps(d["error"])[:400])
    return _txt((d.get("choices") or [{}])[0].get("message", {}).get("content", ""))


def chat_blocking(provider: Dict[str, Any], messages: List[Dict[str, str]], context: str = "",
                  net: Optional[Net] = None) -> Dict[str, Any]:
    """Blocking helper (CLI / tests), with the same retries and continuation as the chat UI."""
    out: List[str] = []
    sys_prompt = SYSTEM + ("\n\nDecoded data in focus:\n" + context if context else "")
    chat(provider, net or Net(), sys_prompt, messages, out.append, threading.Event())
    return {"text": "".join(out)}


# ----------------------------------------------------------------------------------------------- context
def _leaf_stats(records: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    from .records import iter_leaves
    st: Dict[str, Dict[str, Any]] = {}
    for r in records:
        seen = set()
        for path, n in iter_leaves(r["root"]):
            key = re.sub(r"\[\d+\]", "[]", path)
            v = n.get("v")
            if isinstance(v, (list, tuple)):
                v = v[0] if v else ""
            s = st.get(key)
            if s is None:
                s = st[key] = {"n": 0, "recs": 0, "vals": {}, "min": None, "max": None, "sum": 0.0, "num": True}
            s["n"] += 1
            if key not in seen:
                s["recs"] += 1
                seen.add(key)
            sv = str(v)[:60]
            if len(s["vals"]) < 400 or sv in s["vals"]:
                s["vals"][sv] = s["vals"].get(sv, 0) + 1
            else:
                s["overflow"] = True
            if n.get("t") == "D" and isinstance(v, int):
                s["min"] = v if s["min"] is None else min(s["min"], v)
                s["max"] = v if s["max"] is None else max(s["max"], v)
                s["sum"] += v
            else:
                s["num"] = False
    return st


def build_context(result: Dict[str, Any], mode: str, idx: int, budget: int,
                  render: Callable[[Dict[str, Any]], str]) -> Dict[str, Any]:
    """mode: 'none' | 'record' | 'all'. Returns {text, included, total, chars, stats_fields}."""
    recs = result.get("records") or []
    total = len(recs)
    if mode == "none" or not recs:
        return {"text": "", "included": 0, "total": total, "chars": 0}
    if mode == "record":
        r = recs[max(0, min(idx, total - 1))]
        t = "File: %s | record #%d of %d\n%s" % (result.get("name", ""), idx, total, render(r))
        return {"text": t[:budget], "included": 1, "total": total, "chars": min(len(t), budget)}
    # ALL: statistics over every record + as many complete records as fit
    import collections
    heads = collections.Counter((r.get("h") or "").split(".")[-1] for r in recs)
    st = _leaf_stats(recs)
    lines = ["DATASET: file %s | engine %s | %d records" % (result.get("name", ""), (result.get("engine") or {}).get("id")
                                                             or (result.get("engine") or {}).get("engine"), total),
             "Record types: " + ", ".join("%s=%d" % kv for kv in heads.most_common(20)),
             "", "FIELD STATISTICS over ALL %d records (field: present in N records; distinct values; numeric "
                 "min/max/sum; top values):" % total]
    for k, s in sorted(st.items(), key=lambda kv: -kv[1]["recs"]):
        d = len(s["vals"])
        top = sorted(s["vals"].items(), key=lambda kv: -kv[1])[:5]
        line = "%s: in %d rec; %s%d distinct" % (k or "(value)", s["recs"], ">" if s.get("overflow") else "", d)
        if s["num"] and s["min"] is not None:
            line += "; min %s max %s sum %s" % (s["min"], s["max"], int(s["sum"]))
        line += "; top " + ", ".join("%s(x%d)" % (v, c) for v, c in top)
        lines.append(line)
    stats = "\n".join(lines)
    if len(stats) > budget * 0.45:
        stats = stats[: int(budget * 0.45)] + "\n... (statistics truncated)"
    body = [stats, "", "FULL RECORDS:"]
    used = len(stats) + 20
    inc = 0
    for i, r in enumerate(recs):
        t = "--- record #%d ---\n%s" % (i, render(r))
        if used + len(t) > budget:
            break
        body.append(t)
        used += len(t) + 1
        inc += 1
    if inc < total:
        body.append("--- %d of %d records included in full above (records #%d..#%d omitted; the statistics cover all "
                    "records). Use Deep mode to have every record read. ---" % (inc, total, inc, total - 1))
    text = "\n".join(body)
    return {"text": text, "included": inc, "total": total, "chars": len(text), "stats_fields": len(st)}


def chunk_records(result: Dict[str, Any], budget: int, render) -> List[Tuple[int, int, str]]:
    recs = result.get("records") or []
    chunks, cur, start, used = [], [], 0, 0
    for i, r in enumerate(recs):
        t = "--- record #%d ---\n%s" % (i, render(r))
        if cur and used + len(t) > budget:
            chunks.append((start, i - 1, "\n".join(cur)))
            cur, start, used = [], i, 0
        cur.append(t[:budget])
        used += len(t)
    if cur:
        chunks.append((start, len(recs) - 1, "\n".join(cur)))
    return chunks


# ----------------------------------------------------------------------------------------------- jobs
class AiJobs:
    def __init__(self):
        self.jobs: Dict[str, Dict[str, Any]] = {}
        self.lock = threading.Lock()

    def start(self, fn: Callable[[Dict[str, Any]], None]) -> str:
        jid = uuid.uuid4().hex[:12]
        job = {"id": jid, "text": "", "status": "running", "error": None, "started": time.time(), "stop": threading.Event(),
               "phase": "", "usage": {}, "files": [], "cv": threading.Condition(), "first": None, "work": "",
               "prog": None, "info": {}, "ver": 0, "reason": "", "steps": [], "sver": 0, "ask": None}
        with self.lock:
            self.jobs[jid] = job
            for k in [k for k, j in self.jobs.items() if j["status"] != "running" and time.time() - j["started"] > 3600]:
                self.jobs.pop(k, None)

        def run():
            try:
                fn(job)
                job["status"] = "stopped" if job["stop"].is_set() else "done"
            except Exception as exc:  # noqa: BLE001
                job["status"] = "error"
                job["error"] = str(exc)
            self.notify(job)
        threading.Thread(target=run, daemon=True).start()
        return jid

    @staticmethod
    def notify(job):
        with job["cv"]:
            job["ver"] += 1
            job["cv"].notify_all()

    def emit(self, job, text: str):
        if text:
            if job["first"] is None:
                job["first"] = time.time() - job["started"]
            job["text"] += text
            self.notify(job)

    def set_phase(self, job, text: str):
        job["phase"] = text
        self.notify(job)

    def add_work(self, job, text: str):
        """'Working notes' (e.g. what each part of a big dataset contained) - shown collapsed above the answer."""
        job["work"] += text
        self.notify(job)

    # ---- agent timeline: one entry per model turn (its thinking, what it decided, the action and its result)
    def step_add(self, job, **kw) -> Dict[str, Any]:
        st = {"n": len(job["steps"]) + 1, "status": "thinking", "title": "Thinking", "think": "", "note": "",
              "action": "", "args": None, "result": "", "ms": 0, "t0": time.time()}
        st.update(kw)
        job["steps"].append(st)
        job["sver"] += 1
        self.notify(job)
        return st

    def step_set(self, job, st: Dict[str, Any], **kw):
        st.update(kw)
        if kw.get("status") in ("ok", "failed", "skipped", "denied"):
            st["ms"] = int((time.time() - st["t0"]) * 1000)
        job["sver"] += 1
        self.notify(job)

    def step_think(self, job, st: Dict[str, Any], text: str):
        if text:
            st["think"] = (st["think"] + text)[-40000:]
            self.add_reason(job, text)            # streamed as "r" events; the client adds it to the open step

    def ask(self, job, title: str, detail: str = "", timeout: float = 900) -> bool:
        """Ask the person to allow an action (shown as Allow / Deny in the chat). False when denied, stopped or timed out."""
        ev = threading.Event()
        job["ask"] = {"id": uuid.uuid4().hex[:8], "title": title, "detail": detail, "answer": None, "ev": ev}
        job["sver"] += 1
        self.notify(job)
        t0 = time.time()
        while not ev.wait(0.3):
            if job["stop"].is_set() or time.time() - t0 > timeout:
                break
        ok = job["ask"].get("answer") is True
        job["ask"] = None
        job["sver"] += 1
        self.notify(job)
        return ok

    def answer(self, jid: str, aid: str, allow: bool) -> bool:
        j = self.jobs.get(jid)
        a = j and j.get("ask")
        if not a or a["id"] != aid:
            return False
        a["answer"] = bool(allow)
        a["ev"].set()
        return True

    @staticmethod
    def public_steps(job) -> List[Dict[str, Any]]:
        out = []
        for st in job.get("steps") or []:
            d = {k: v for k, v in st.items() if k != "t0"}
            if st["status"] in ("thinking", "running", "waiting"):
                d["ms"] = int((time.time() - st["t0"]) * 1000)
            out.append(d)
        return out

    @staticmethod
    def public_ask(job):
        a = job.get("ask")
        return {k: a[k] for k in ("id", "title", "detail")} if a else None

    def add_reason(self, job, text: str):
        if text:
            if job["first"] is None:
                job["first"] = time.time() - job["started"]
            job["reason"] += text
            self.notify(job)

    def set_prog(self, job, done: int, total: int):
        job["prog"] = [done, total]
        self.notify(job)

    def add_file(self, job, f: Dict[str, Any]):
        job["files"].append(f)
        self.notify(job)

    def wait(self, jid: str, ver: int, timeout: float = 15.0) -> Dict[str, Any]:
        """Blocks until anything changed since version `ver` (text, files, phase, notes, end) - no polling, no missed
        wake-ups (the version counter is bumped under the same lock)."""
        j = self.jobs[jid]
        with j["cv"]:
            if j["ver"] == ver and j["status"] == "running":
                j["cv"].wait(timeout)
        return j

    def poll(self, jid: str, offset: int = 0) -> Dict[str, Any]:
        j = self.jobs.get(jid)
        if not j:
            raise KeyError("unknown AI job")
        t = j["text"]
        return {"delta": t[offset:], "offset": len(t), "status": j["status"], "error": j["error"], "phase": j["phase"],
                "work": j["work"], "reason": j["reason"], "prog": j["prog"], "info": j["info"],
                "steps": self.public_steps(j), "ask": self.public_ask(j),
                "usage": j["usage"], "secs": round(time.time() - j["started"], 1), "files": len(j["files"]),
                "ttft": round(j["first"], 2) if j["first"] is not None else None}

    def stop(self, jid: str):
        j = self.jobs.get(jid)
        if j:
            j["stop"].set()
