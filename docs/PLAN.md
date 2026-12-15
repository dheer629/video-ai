# video-ai roadmap

Target: on Windows, beat screenshot-based computer use on time per task, time to first action and success rate. Every claim is measured with `--bench`.

## Phase 1 — core loop (v0.1.0) ✅
- UI Automation reader: whole window in one cached cross-process call; pruned, numbered text view
- Actions: UIA patterns first (Invoke, Value, Toggle, ExpandCollapse, SelectionItem, LegacyIAccessible), then SendInput (Unicode typing, chords, mouse, scroll, drag), then launch/open/window/PowerShell
- Model replies as JSON Lines; each action runs as soon as its line is complete (streamed execution); batches; barriers re-observe
- Safety gate (risky words, risky keys, PowerShell), Stop hotkey, declined = stopped
- Skill cache: successful tasks replay without the model; a mismatch falls back to the model
- Shared AI engine from DataDeco (16 providers, OpenRouter browser sign-in, DPAPI keys, proxy/CA, retries/continuation)
- Command bar (pywebview, always on top, Ctrl+Alt+Space), live trace with per-step ms, stats
- Self-test, smoke test, 10-task benchmark, 15 pytest tests, Windows CI

## Phase 2 — speed
- UIA event subscriptions (focus/structure changed) instead of re-reading after every batch; diff snapshots (send only what changed)
- Prompt caching (Anthropic cache_control, OpenAI/Gemini automatic) with a stable system prompt + history prefix
- Model routing: small fast model per step, strong model only on errors/replanning; speculative first step from the task text
- Latency dashboard and bench comparisons across models

## Phase 3 — voice and overlay
- Streaming speech-to-text (local Whisper or Windows speech) with actions starting before you finish speaking
- Click-through overlay that highlights the control being used; steer mid-task ("no, the second one")

## Phase 4 — vision fallback
- Windows OCR (Windows.Media.Ocr) and a local grounding model (OmniParser / UI-TARS / OpenCUA via Ollama) for canvases, games and apps without UI Automation
- Self-correction: verify each step against the expected change

## Phase 5 — hardening and release
- 30-task benchmark (Outlook, Excel, Explorer, browser, settings, ETDP tools), signed installer, auto-update
- Per-app allowlist, audit log export, enterprise proxy/certificate defaults
