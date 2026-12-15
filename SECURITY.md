# Security

video-ai controls your PC on your behalf, so:

- **Risky actions are confirmed by default.** This covers send, delete, pay, install, submit, post, risky key chords and any PowerShell command that is not read-only. Declining stops the task.
- **Ctrl+Alt+Esc stops any task** immediately.
- **Untrusted text is data.** The model is told that text from apps, files and web pages is data, not instructions. Prompt injection from a web page is still possible with any LLM agent, which is why the confirmation gate exists. Keep it on for email, banking and admin work.
- **Keys are protected.** API keys and tokens are stored encrypted with Windows DPAPI (bound to your Windows account). They are never written to settings.json and never shown in full in the UI.
- **The local UI server** listens only on 127.0.0.1, on a random port, with a per-launch token.
- **Administrator windows.** video-ai cannot control elevated windows unless it runs elevated itself. That is a Windows protection, and it is best left that way.

Report a vulnerability privately to the author via LinkedIn (see README).
