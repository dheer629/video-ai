"""Spend as little as possible: pick the cheapest *capable* model from the provider's live price list (prices and
model names change monthly, so nothing is hard-coded), and stop a task before it passes a dollar budget."""
from __future__ import annotations

import re
import threading
from typing import Any, Dict, List, Optional

# families that follow JSON-action instructions reliably; tiny or specialised models are left out on purpose
CAPABLE = re.compile(r"(gemini-[\d.]+-flash|gpt-oss-120b|gpt-[\d.]+-(mini|nano)|gpt-[\d.]+-luna|deepseek-(chat|v\d)|"
                     r"qwen[\d.]*-(plus|flash|max|\d{3}b)|claude-haiku|grok-[\d.]+-(fast|mini)|mistral-(small|medium)|"
                     r"llama-4|ling-[\d.]+-flash|glm-[\d.]+-(air|flash)|kimi-k)", re.I)
SKIP = re.compile(r"(:free|:thinking|:online|batch|vision-only|image|audio|tts|embed|guard|preview-\d{2}-\d{2})", re.I)
AUTO = "auto-cheap"


def blended(m: Dict[str, Any]) -> float:
    """Per-token price weighted like a desktop-agent turn: ~10 prompt tokens per completion token."""
    return (10 * m.get("p_in", 0.0) + m.get("p_out", 0.0)) / 11


def pick_cheap(models: List[Dict[str, Any]], min_ctx: int = 32000) -> Optional[Dict[str, Any]]:
    c = [m for m in models
         if CAPABLE.search(m["id"]) and not SKIP.search(m["id"]) and m.get("p_in", 0) > 0
         and (m.get("ctx") or 0) >= min_ctx and "text" in (m.get("out") or ["text"])]
    c.sort(key=lambda m: (blended(m), m["id"]))
    return c[0] if c else None


class Budget:
    """Running cost of one task. cost() uses the live price of the model actually used."""

    def __init__(self, limit_usd: float, p_in: float = 0.0, p_out: float = 0.0):
        self.limit, self.p_in, self.p_out = float(limit_usd or 0), p_in, p_out
        self.spent = 0.0
        self.lock = threading.Lock()

    def add(self, usage: Dict[str, Any]) -> None:
        pt = usage.get("prompt_tokens") or usage.get("input_tokens") or 0
        ct = usage.get("completion_tokens") or usage.get("output_tokens") or 0
        with self.lock:
            if usage.get("cost") is not None:          # OpenRouter reports the exact charge
                self.spent += float(usage["cost"])
            else:
                self.spent += pt * self.p_in + ct * self.p_out

    def check(self) -> None:
        if self.limit and self.spent >= self.limit:
            raise RuntimeError("budget reached: $%.4f of $%.4f for this task (raise it in Settings)" % (self.spent, self.limit))
