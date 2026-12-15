# Changelog

## [0.1.0] — 2026-12-15 — Phase 1: the core agent

### Added
- **Desktop control through Windows UI Automation.** The whole front window is read in one cached cross-process call and shown to the model as numbered controls. Actions use UIA patterns first and SendInput second (Unicode typing, key chords, mouse, scroll, drag). Also launch, open, window switching and PowerShell.
- **Streamed, batched actions.** The model answers in JSON Lines, and each action runs as soon as its line is complete, while the model is still writing.
- **Safety gate.** Asks before send, delete, pay, install, submit, risky keys and any PowerShell command that changes something. Modes: risky (default), every action, or never. Ctrl+Alt+Esc stops a task.
- **Skill cache.** Successful tasks replay without a model call. If the screen no longer matches, the model takes over.
- **Any LLM.** The shared DataDeco AI engine: 16 providers, OpenRouter browser sign-in, keys encrypted with DPAPI, proxy and CA support, retries and continuation. A separate vision model can be set for screenshots.
- **Command bar.** Always on top, opened with Ctrl+Alt+Space. Shows a live step trace with timings, confirm/answer cards and learned skills.
- **Testing and builds.** `--task`, `--bench` (10 tasks with objective checks), `--selftest`, `--smoke`. 15 pytest tests against a simulated desktop and a mock OpenAI-compatible server. Windows CI builds `video-ai.exe`.
