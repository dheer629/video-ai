# video-ai

*Crafted by [Dheeraj Vishwakarma](https://www.linkedin.com/in/dheeraj-vishwakarma-61350918/)*

**A local Windows AI agent that operates your desktop for you. Type or say what you want, and it clicks, types and switches between apps. It runs on any LLM you bring: OpenRouter (400+ models), OpenAI, Anthropic, Gemini, Groq, Cerebras, Azure, local Ollama / LM Studio, or any OpenAI-compatible gateway.**

It is built for speed and accuracy on Windows. The model reads the app's real controls through Windows UI Automation instead of looking at screenshots. Actions start running while the model is still writing its reply. Tasks that have succeeded once are replayed instantly, with no model call.

> Status: **v0.1.0**. The Desktop Agent is in place; the AI video Studio is planned in [docs/MASTER_PLAN.md](docs/MASTER_PLAN.md). The agent loop, desktop control, command bar, safety gate, skill cache and benchmark are in place. Voice is a browser-dependent preview. Phases 2 to 5 are planned; see [docs/PLAN.md](docs/PLAN.md).

## Why it is fast

| | Screenshot agents | video-ai |
|---|---|---|
| What the model gets | a 1–2 MB image per step | a few KB of text: `[12] Button "Save"`, `[7] Edit "To" ="..."` |
| Finding a control | the model guesses pixel coordinates | an exact id from Windows UI Automation |
| Pressing it | moves the mouse and clicks, which can miss | `Invoke()` / `SetValue()` on the control, which cannot miss |
| Reading the screen | one capture plus a vision call | **one** cross-process UIA call for the whole window (CacheRequest) |
| Model calls | one per action | several actions per call, run **as they stream** |
| A task done before | the same cost again | replayed from the skill cache, **no model call** |
| Files, settings, system info | clicks through dialogs | one PowerShell command (with your approval) |

Screenshots are still used when needed: the model can ask for one with `look`, and a separate vision model can be set for it.

## Use it

1. Download `video-ai.exe` from [Releases](../../releases), or the CI artifact of the latest build. Double-click it. Nothing to install.
2. ⚙ Settings: choose a provider and paste an API key (stored encrypted with Windows DPAPI). OpenRouter also has **Sign in with browser**. Then pick a model, or keep the fast default.
3. Click into the app you want to work in, press **Ctrl+Alt+Space**, and type your request:
   - *open Notepad, write a shopping list and save it to Desktop as list.txt*
   - *in Excel, bold row 1 and sort the table by column B*
   - *which processes use the most memory?*
4. **Ctrl+Alt+Esc** stops a task at any moment.

**Safety.** Before anything risky, it stops and asks you: send, delete, pay, install, submit, post, any PowerShell command that changes something, and similar. You can set it to *every action* or *never* (fully autonomous). Text found in apps, files and web pages is treated as data, never as instructions.

**Privacy.** Only the text of the controls in the window in front goes to your model provider, plus a screenshot when one is asked for. Nothing is stored except your settings, the encrypted keys, learned skills (action lists, no screen content) and a local log. With Ollama or LM Studio, nothing leaves the PC.

## Command line

```
video-ai.exe --task "open calculator and compute 1234*5678"   run one task, print JSON (time, turns, tokens)
video-ai.exe --bench                                          10 benchmark tasks -> bench_results\*.md / *.json
video-ai.exe --bench --only 2,5 --repeat 3
video-ai.exe --selftest                                       agent self-test on a simulated desktop
video-ai.exe --smoke                                          check this PC (UIA, capture, input, DPAPI, server)
video-ai.exe --browser                                        command bar in an Edge/Chrome app window
```

## Benchmark

`Benchmark.bat` runs 10 real tasks: Notepad save, Calculator and clipboard, a folder on the Desktop, Edge navigation, edit and save a file, Paint, rename a file, a system question, a dated note, and Settings. Each has an objective success check. It records the total time, **time to first action**, model time, turns and tokens. Run it with different models to compare them, and against other computer-use tools on the same tasks.

## Measure it on your PC

Run `Smoke_Test.bat`, then `Benchmark.bat`. Results are written to `bench_results\`.

## Build

- `Build_EXE.bat` builds `dist\video-ai.exe` (needs Python 3.12 x64 on the build PC only).
- `Run.bat` runs from source.
- CI (`.github/workflows/build-windows.yml`) builds on `windows-latest`, runs the tests and the exe self-test, and attaches the exe to tagged releases.

```
app/main.py                 launcher, CLI
app/videoai/core.py         settings, keys, tasks, ask/confirm
app/videoai/agent/          loop (streamed actions), safety gate, skill cache, prompts, JSON stream parser
app/videoai/desktop/        windows.py (UI Automation), win.py (SendInput, windows, capture), sim.py (simulated apps)
app/videoai/llm/            AI engine shared with DataDeco: 16 providers, OpenRouter sign-in, DPAPI, retries
app/web/index.html          command bar
tests/                      pytest: simulated desktop + mock OpenAI-compatible SSE server
```

## License

Source-available; see [LICENSE](LICENSE). © 2026 Dheeraj Vishwakarma.
