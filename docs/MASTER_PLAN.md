# video-ai: master plan

**One Windows install, two products:**

1. **Video Studio:** creates professional short adverts from your own clips, and fresh daily update videos from configured internet sources. Editing, AI, crawling, rendering, scheduling and storage all run on the PC. It publishes to your website and Instagram.
2. **Desktop Agent** (shipped as v0.1; roadmap in [PLAN.md](PLAN.md)): controls any Windows app by voice or text, in the class of OpenAI Skydive.

The Studio specification (owner's brief, 15 Dec 2026) **replaces any earlier web-app architecture** for the Studio. Every speed or quality claim is measured and published, never assumed. Nothing is called production-ready while a release check in §20 is unverified.

---

## 0. Decisions this plan depends on

| # | Topic | Studio spec says | Earlier plan said | Plan default (owner to confirm) |
|---|---|---|---|---|
| D1 | AI location | All AI inference local; no cloud fallback; nothing sent to an online AI service | Cloud providers for LLM, video/voice/music generation | **Studio is local-only.** Cloud LLM providers stay only in the Desktop Agent, which is a separate mode with its own network indicator. Cloud generative video is dropped from the Studio. |
| D2 | UI toolkit | PySide6 / Qt Widgets; no required localhost HTTP service | pywebview + loopback HTTP | **Studio in PySide6.** The Desktop Agent's command bar moves to Qt in phase S1, so one toolkit and no localhost server. |
| D3 | Executables | VideoStudioSetup.exe, VideoStudio.exe, VideoStudioWorker.exe | one video-ai.exe | Spec names. The Desktop Agent ships as a mode of VideoStudio.exe. |
| D4 | Video sources | Read articles; reading grants **no** right to reuse their photos/video | License-aware crawler of CC/PD video | **Owner decision (15 Dec): reuse videos from the internet wherever the source permits reuse.** See D4 below the table. |
| D5 | New videos from a prompt | Not in spec (local-only AI) | Cloud video generation | **Owner decision (15 Dec): yes.** See D5 below the table. |

**D4. Reusing internet video**
- The crawler finds videos on sources whose license allows reuse and downloads the original file:
  - Creative Commons and public domain (Wikimedia Commons, Internet Archive, NASA)
  - Pexels and Pixabay under their own licenses
  - the owner's own sites and channels
  - sources with written permission recorded in the brand
- Every clip carries its license, author and URL. Credits are added to the video's closing card and the published copy automatically.
- Each clip's license decides what the app allows:
  - no-derivatives licenses: used unedited or not at all
  - non-commercial licenses: blocked for ad campaigns
  - share-alike licenses: the export is flagged to carry the same license
- Sources whose terms don't permit reuse (news sites, YouTube and similar platforms) are cited by link and text only. Their video is not downloaded.

**D5. Making new videos from a prompt**
- **Local first:** open video models (e.g. LTX-Video, Wan 2.x) run on the PC when the GPU and memory are enough. The model manager shows the requirements, and generation runs as a normal queue job.
- **Optional cloud generation:** Gemini/Veo family, Runway, Kling, Luma, MiniMax, Seedance, fal or Replicate.
  - It is an owner-approved exception to "local-only AI": off by default, enabled per brand, and shown in the network indicator and activity log.
  - Only the prompt and any reference image the user picks are sent. Raw footage and projects never leave the PC.
  - The cost is shown before each job.
- **Labelling:** generated clips are marked as AI-generated in the project, and a configurable on-screen or caption label is added where a destination or law requires it (e.g. EU AI Act Article 50, platform AI-content labels).

---

## 1. Platform, install and runtime

- **Targets:** Windows 10 22H2 x64 and Windows 11 x64. Exact OS builds tested are recorded in the test report. Every dependency is version-pinned in a manifest. An upgrade must never silently drop a supported Windows version.
- **Artifacts:** `VideoStudioSetup.exe` (Inno Setup), `VideoStudio.exe` (built with pyside6-deploy) and `VideoStudioWorker.exe`. The installer bundles the runtime, Qt plugins, FFmpeg/ffprobe, codecs, fonts, notices and exact build configurations.
- **No prerequisites for normal use:** no Python, Node, Docker, WSL, Redis, database server, terminal or admin rights.
- **Desktop integration:** Start menu, taskbar, tray indicator for background work, standard file dialogs, drag and drop from Explorer, keyboard shortcuts, ordinary uninstaller.
- **Local only:** files and SQLite. No cloud backend, web frontend, hosted DB, subscription or online login. The browser is used only for account authorization, source links and viewing published results.
- **Installer lifecycle:**
  - shortcuts and app-owned scheduled tasks
  - upgrades that preserve projects and schedules
  - uninstall that removes app-owned tasks and workers, keeps user content unless deletion is explicitly chosen, and leaves other FFmpeg/Python installs alone
- **Offline setup:** separately supplied, verified model packs. Opening or manually rendering an existing project never requires a first-launch download.
- **Updates:** integrity-verified, never interrupt active jobs, preserve working projects.
- **Signing:** release builds are code-signed when an identity exists. Unsigned development builds are clearly labelled, and their install behavior is tested.
- **Python:** 3.12 x64 is the starting point. It is locked only after checking the whole dependency set (PySide6, faster-whisper/CTranslate2, llama.cpp bindings, sherpa-onnx, OpenCV).

## 2. Architecture

| Component | Implementation |
|---|---|
| Desktop UI | Python + PySide6 Qt Widgets: QMainWindow, QDockWidget, QSplitter, item views, standard dialogs, actions, accessible controls. Custom painting only for timeline, waveforms and crop handles |
| Video processing | Bundled FFmpeg + ffprobe, documented build configuration, LGPL obligations verified |
| Clip analysis | OpenCV + small local models where justified |
| Preview | Qt Multimedia playing local proxies and conformed timeline previews |
| Script generation | Pinned llama.cpp runtime + compatible local GGUF instruction model |
| Speech recognition | faster-whisper with local weights; tested CPU configuration |
| Speech synthesis | sherpa-onnx with verified English and Hindi voice packs |
| Metadata | SQLite: transactions, versioned migrations, WAL, local disk only |
| Work execution | Separate worker processes, persistent job queue |
| OS scheduling | Windows Task Scheduler launching or supervising the background worker |
| Secrets | Windows Credential Manager or current-user DPAPI |
| Packaging | pyside6-deploy standalone build + Inno Setup installer |
| Checks | pytest, pytest-qt, packaged Windows install and recovery tests |

**Process rules:**
- Workers talk over process arguments or access-controlled Windows local IPC (named pipes with a user-only ACL), not a required localhost HTTP service.
- Parsing, inference and rendering never run on the GUI thread.
- Explicit cancellation, timeouts and process-tree cleanup (Job Objects).
- A crashed worker leaves the editor usable.
- GPU support is optional; a CPU path always exists.
- Dependency and model manifests ship with every build.

## 3. Privacy and network

- **All AI is local.** No hidden or silent cloud fallback. Models are downloaded explicitly (setup or model manager) or imported from verified local packs. Editing and rendering work with no AI model installed.
- **Network is allowed only for:**
  - configured sources
  - account authorization
  - destination uploads
  - enabled notifications/email
  - deliberate model or app updates
- **Offline switch.** Shows a clear connection status and keeps a local activity log of every outbound request (host, purpose, bytes, time).
- **Raw footage, projects, extracted article text and prompts stay on the PC.** A destination receives only the output and the metadata it needs.
- **Logs** are local and rotated. They never contain tokens or sensitive raw content, and they carry job IDs across stages.

## 4. Brands and campaigns

- One Windows user manages several brands and campaigns.
- Each brand has its own media, logos, fonts, colors, contact routes and account connections, kept separate.
- There is no SaaS organization, billing or multi-user admin layer.

## 5. Primary workflows

1. **Promotional short:**
   - import videos, photos, logo and music
   - choose brand, audience, language, duration, format and style
   - enter confirmed product or property facts and one call to action
   - get an editable first cut, revise it, export it, optionally schedule it
2. **Daily update:**
   - add websites, feeds, topics, keywords, location, freshness window and schedule
   - the app collects locally and writes a sourced script with local narration
   - it assembles the video and puts it in the local review inbox
3. **Schedule an existing export:** pick the exact video and destination, edit the post copy, set a date or recurrence, and see the next 5 occurrences in the chosen timezone.
4. **Batch processing:** queue several projects or export variants. The queue shows source, preset, progress, elapsed time, ETA, output location and recovery action, with reprioritize, pause dispatch, cancel and retry.
5. **Receive the result:** open it from a Windows notification, the local inbox or Explorer. Optional email uses the user's own provider; preview and notifications work without email.

**Daily campaigns:**
- **New episode vs repost.** A freshly generated episode each day is different from repeating the same video, and setup offers both simply. Default: fresh content.
- **Review or automatic.** Setup chooses review-before-publishing or automatic publishing. Once automatic is enabled for named destinations, routine successful runs need no daily confirmation.
- **Pause all publishing.** A persistent control that stops every future external write.

## 6. Desktop UI

- **Editor layout:**
  - left: import/project panel
  - center: large aspect-correct preview
  - right: properties
  - bottom: resizable timeline
  - export queue reachable without hiding the preview
  - panel sizes and positions remembered, with **Reset layout**
- **Pages:**
  - **Today:** next video, upcoming publication, items needing attention
  - **Sources:** last fetch, last material change, extracted sample, evidence, failure reason
  - **Calendar:** drafts, ready exports, scheduled occurrences, completed publications, skipped jobs
  - **Connections:** whether each destination is usable, and why not
  - **Storage & Models:** disk use, cache limits, installed models and their locations
- **Look:** standard Qt controls (no rebuilt buttons, menus or dialogs), restrained colors, one clear primary action, compact type. The footage is the visual focus. Light, dark and Windows high-contrast themes.
- **Displays:** 1366×768 up to high-DPI multi-monitor; tested at 100/125/150/200 % scaling.
- **Accessibility:**
  - Qt accessibility APIs, meaningful names, logical focus order, Narrator checks, reduced motion
  - WCAG 2.2 AAA where it applies to a desktop app, including 7:1 contrast for normal text
  - actual results and exceptions recorded, never a claimed certification
  - every drag has a keyboard or numeric alternative

## 7. Import and media management

- **Originals are referenced by default.** Copy into project and Collect project are explicit choices. Originals are **never** edited or deleted by rendering or cache cleanup.
- **Each file's record:** identity, size, stream info and content hash. Moved, changed or disconnected files are detected and offered for relinking.
- **Formats:** MP4/MOV/WebM, JPEG/PNG, WAV/MP3/AAC, as far as the bundled decoders support them. Each file is checked with ffprobe plus a decode test, and corrupt or unsupported files get a readable error.
- **Test matrix:**
  - phone rotation metadata, variable frame rate, HDR, mixed frame rates and sample rates
  - portrait and landscape, no audio, long Unicode filenames
- **Cache:** thumbnails, waveforms and lightweight proxies in a configurable cache. Originals are always used for the final render.
- **Timing:** timestamps normalized and audio sync handled explicitly.
- **HDR:** converted to the chosen SDR export profile, and the conversion is shown in export settings.

## 8. Timeline model and preview agreement

- **Structured, versioned timeline.** Each item records:
  - asset ID and hash, source timestamps
  - **integer frame positions against a rational project frame rate**, with source timebase mappings kept for VFR inputs
  - crop keyframes, text layers, transition overlaps, audio envelopes
  - evidence references and locks
- **Schema** is versioned with migrations.
- **Tracks:** video, audio, caption and overlay; scene thumbnails, waveform, ruler, zoom, snapping, playhead.
- **Operations:**
  - trim, split, reorder, replace, duplicate, mute
  - crop, rotate, volume envelopes, fades, transition duration, speed
  - text timing, scene locks
- **History:** undo/redo, autosave, recoverable project versions.
- **Regeneration** keeps user-locked scenes and manual edits.
- **One timeline source.** Preview and export are compiled from the same representation. Conformed previews are made after timing or compositing changes. Cheaper interactive previews show their quality state.
- **A preview never silently drops** a text layer or transition that will appear in the final output.
- **Seeking is tested.** Frame extraction and boundary seeking are tested rather than assuming QMediaPlayer seeking is frame-accurate.

## 9. Making the short vibrant and professional

- **Analysis:** scene boundaries, blur, exposure, camera motion, silence, speech, duplicate views.
  - Useful segments are ranked, with a one-line reason for each choice.
  - The owner can mark essential shots, reject shots and pick the opener.
  - Several nearly identical views are never placed back to back.
- **Styles:**

| Style | Editing direction |
|---|---|
| Property tour | Stable views, natural whites, restrained warmth, readable room labels, time to understand the layout |
| Product promotion | Clear demonstration, purposeful cuts, supported benefit statements, bolder accents, one offer |
| Daily briefing | Dated title, concise narration, short source labels, clean information cards, clear closing message |

- **Durations:** 15/30/45/60 s or custom, with a strong shot in the first 2 s.
- **Picture:**
  - color consistency and audio clean-up without distorting the property or product
  - user saturation and contrast controls
  - no aggressive sharpening, flashing transitions, or oversaturated skin and walls
- **Reframe:**
  - subject-aware vertical crop with smooth motion and manual overrides
  - a *contained* composition for wide interiors when a tight crop loses space; room proportions preserved
  - optional stabilization with a visible crop preview
  - music-synced transitions only where they help
- **Branding:** logo, contact details, property or product labels, editable title cards, closing CTA.
- **Text:**
  - wrapping, currency symbols, **Devanagari shaping** and font fallback
  - clipped-text and low-contrast detection
  - configurable safe-area guides per destination
- **Audio versions:** original audio, imported narration, local synthesized narration, or silent.
- **Scripts:** English, Hindi and Hinglish editing.
  - Code-switching and pronunciation are evaluated with test phrases, and no claim is made that a multilingual model gives natural Hinglish.
  - Pronunciation overrides, manual voice recording and imported voiceover are available.
- **Transcripts and subtitles:**
  - timestamped transcripts, editable subtitles, SRT and VTT export
  - narration fitted by shortening the script and adjusting scene durations first; only then a small, disclosed speed change
  - captions aligned to the final audio
- **Mix:**
  - music ducking and short fades
  - measured loudness: house target about −14 LUFS integrated and −1 dBTP true-peak for narrated ads (configurable)
  - destination audio rules validated separately
- **Export:**
  - default 1080×1920, 30 fps, H.264, AAC, yuv420p, MP4 with faststart
  - 1080×1080 and 1920×1080 variants with independent crops and reflowed text
  - 4K when inputs, machine and destination justify it
  - destination limits checked before publishing
- **Hardware encode:**
  - available encoders are probed, with a small encode/decode self-test
  - NVENC, Quick Sync and AMF are separate capabilities; CPU is always available
  - transcription acceleration is a separate check
  - driver or memory failures fall back explicitly and are logged
- **Safe export:**
  - written to a temp file on the destination volume, validated, then atomically renamed
  - the full decode check covers duration, audio, expected layers, captions and output profile
  - each export records the timeline revision, app version, media tool version and settings
  - a completed export survives a later failed retry

## 10. Local AI and model manager

- **Model manager:** for each model, shows purpose, languages, license, source, checksum, size, hardware needs and status.
  - Downloads resume, and offline import is supported.
  - The manifest and checksum are verified before loading.
  - Model code is never fetched during a render.
- **Uses:** script drafts, hooks, captions and source summaries.
  - Output is validated against typed schemas.
  - Context, output length, timeouts and memory are bounded.
  - Only the models the active job needs are loaded, and they are released when idle.
  - Raw content stays out of diagnostic logs.
- **Profiles:**
  - a CPU profile for a **16 GB RAM** PC
  - an enhanced profile for more RAM or a compatible GPU
  - these are design targets; measured results are published, and no render or inference time is promised before benchmarking
- **Graceful absence:**
  - manual editing, template scripts and export work with no model
  - a missing language or model is explained, with local install or manual input offered
  - smaller models are offered when memory is short
  - cloud inference is **never** silently substituted
- **Licenses:** checked separately for engines and weights (ASR, LLM, TTS, vision). Suitable samples are bundled with required notices. The actual English and Hindi voice packs are chosen, tested in the packaged app, and their pronunciation limits documented.

## 11. Demonstration fixtures

**Real estate (synthetic facts, rights-cleared clips):**
- Eight mixed-orientation shots of a 2-bedroom apartment in Pune.
- Confirmed facts: balcony, separate kitchen, viewing contact.
- Not supplied: price, area, travel time, return estimate.
- Editable 30-second draft:

| Time | Scene | Text or intent |
|---|---|---|
| 00–02 | Balcony reveal | "Start with the balcony." |
| 02–06 | Exterior and entrance | "2-bedroom apartment • Pune" |
| 06–12 | Living room | Let the viewer understand the layout |
| 12–17 | Kitchen | "Separate kitchen" |
| 17–23 | Bedrooms | Labels only after the owner confirms the room mapping |
| 23–27 | Balcony second angle | Briefly allow natural sound |
| 27–30 | Brand end card | "Book a viewing" + confirmed contact route |

- Listing fields are typed and tied to the right property, with confirmed currency, units, validity dates and contacts. Missing fields are omitted cleanly.
- Invented prices, amenities, availability, approvals, endorsements and guarantees are prevented.
- Illustrative footage is visibly labelled.

**Retail fixture:** a second promotion proving that a change of industry is configuration, not code.

## 12. Daily collection (local crawler)

- **Inputs:** article URLs, listing pages, RSS/Atom, sitemaps and permitted APIs, with topics, keywords, exclusions, language, location, crawl depth and frequency.
  - A **source test** shows the extracted text before the source is saved.
  - Feeds and explicit site monitoring are the baseline. Optional search-provider queries may discover sources, but collection and analysis stay local.
  - No promise of covering "the whole internet".
- **Fetching:**
  - bounded HTTP with readable-text extraction; feeds and APIs preferred
  - a separately installed local headless browser, enabled per source, for JavaScript-only pages (collection only; the UI stays Qt)
- **Respect:**
  - access conditions and crawl limits followed; no bypassing logins or paywalls
  - content and media usage rights recorded separately
  - timeouts, size limits, per-host rate limits, caching, conditional requests
- **SSRF safety:**
  - redirect targets validated
  - `file:` URLs and loopback, private or local-service addresses blocked
  - a deliberately configured internal source allowed only through a narrow exception
- **Extracted fields:** canonical URL, publisher, title, publication date, event date, modification date, retrieval time and relevant text. Evidence is stored locally with a hash and retention policy.
- **Web text is untrusted data.** It can never issue commands, choose destinations, reach credentials or change the model's rules.
- **Change detection:**
  - each fetch is compared with the last good snapshot, ignoring navigation and ads
  - syndicated copies of one event are grouped
  - changed facts are detected, and yesterday's story is never republished
  - default window is 24 h with overlap and dedupe
  - unknown-date, old, revised and new information are told apart
- **Episode build:**
  - up to **three** relevant changes
  - a fact table, with **every script sentence linked to evidence**
  - numbers, dates, units and qualifiers preserved; conflicts flagged for editing
  - rule-based numeric checks alongside model-output validation, described accurately; human review always available
- **Visuals:** brand footage, internet video and images whose license permits reuse (D4, with credits), prompt-generated clips (D5, labelled) or generated text cards.
  - Stock visuals that could be mistaken for the real event or property are labelled.
  - Compact source names appear on screen, and URLs go in the local report and the published copy.
- **No news / failures:**
  - no qualifying updates → local status notice, and no public episode
  - collection failure is shown separately
  - minimum coverage and freshness are set per campaign
  - a reliable **watermark** keeps unread updates through retries and partial failures
- **Example schedule (Asia/Kolkata, editable):** 06:00 fetch → 06:30 script, narration and video → 07:00 preview in inbox + notification → 08:30 review reminder → 09:00 publish if ready and authorized, else apply the missed-slot rule.
  - Lead time is estimated from measured processing, with a warning when the window is too short.
  - The whole schedule is tested with a simulated clock.

## 13. Durable scheduling and the worker

- **One queue.** Schedules, occurrences and attempts live in SQLite. The GUI and Task Scheduler are both entry points into the same persistent queue.
- **Supervisor:** a lightweight process that runs due work in child processes with resource limits. A per-user mutex and atomic DB claims make sure a job never runs twice.
- **Startup and closing:**
  - the worker is registered at sign-in, with a restart/health trigger, and is independent of the editor
  - closing the editor can leave scheduled work running, shown in the tray; the user chooses whether closing also stops it
  - **Stop all** pauses future jobs and disables auto-relaunch until resumed
- **Identity:**
  - default task runs in the user's interactive session and keeps working when the screen is locked; signing out ends it
  - an optional **unattended** identity is available, with Windows handling its logon credentials; no Windows password is ever stored in SQLite or config
  - the unattended identity's access to folders, network destinations and protected credentials is verified (S4U limits on network and encrypted files)
  - never silently switches to SYSTEM, and never claims unattended publishing works untested
- **Power:**
  - battery behavior, wake scheduling (WakeToRun) and missed-run policy shown in plain settings
  - hardware and power-policy limits respected; sleep never disabled behind the user's back
- **Missed runs:**
  - a powered-off PC runs nothing; on the next start, missed occurrences are detected
  - policy is skip, ask, or publish within a lateness window; daily news defaults to **skipping stale slots**
  - no backlog is ever published after an outage
- **Time:**
  - UTC instants + IANA timezone + recurrence rule, with bundled tz data
  - DST gaps and repeated hours, clock corrections and timezone edits handled
  - the next occurrences are shown after every change
  - a stable occurrence identity means a retry can't create a new public post
- **Checkpoints:**
  - between extraction, analysis, narration, rendering, validation and publication
  - render recovery restarts a failed stage or validated segment; no claim that FFmpeg resumes mid-encode
  - progress is persisted before shutdown, with task time limits sized for the long-running supervisor

## 14. Publishing from Windows

- **Adapters:** each covers capability check, authorization, validation, upload, status, publish, receipt, reconciliation and cancellation where supported. Each records its API version, docs URL, date checked and live-verified status.
- **WordPress:**
  - uploads video, poster and captions through the authenticated media and post endpoints
  - creates the page or post with the source list and CTA, and confirms the resulting URL
  - handles host upload limits and asynchronous processing
- **Custom website:**
  - a documented HTTPS upload + publish contract
  - optional SFTP with host-key verification; a file upload alone is never labelled a "post"
  - an example receiver and a static HTML video page export
- **Instagram Reels:**
  - official API flow for eligible accounts, preferring Meta's resumable local-file upload
  - if the flow needs `video_url`, it must be internet-reachable: the user's website, or a manual posting package; never a `C:\` path, localhost or LAN address
- **Authorization:**
  - no shared confidential app secret inside the exe
  - native or system-browser flows with state, timeout and correlation checks, and a loopback callback where allowed
  - personal developer-app setup is documented; any provider that needs a server-side exchange is disclosed, with the user's own website offered as an optional connector, and no silent cloud relay
  - tokens kept in Credential Manager with expiry tracking
  - no collecting Instagram passwords, and no faking a post with browser automation
- **Integrity:**
  - publication is bound to an **immutable export hash** + copy + destination
  - an approval covers that revision only; any change requires re-review
  - automatic mode re-validates against the saved campaign settings just before release
  - a revoked connection or paused campaign blocks the write
- **Idempotency:**
  - one delivery record per occurrence × destination, with a uniqueness constraint
  - the same idempotency key is used across retries
  - remote IDs are stored as soon as they are returned
  - after a timeout: reconcile first, otherwise mark **Needs verification** and hold; never blindly repost
  - bounded backoff retries; a failed destination is retried without repeating ones that succeeded
- **States:** uploaded, processing, published and publication-uncertain, each with its URL or ID and time. Correction or removal is offered where supported.
- **Email (optional):** the user's provider sends a small attachment or a link on their own destination. Default private delivery is the app inbox plus Windows notifications.

## 15. Storage, projects and recovery

- **Locations:**
  - Windows Known Folders + a user-chosen workspace; metadata under `%LOCALAPPDATA%`
  - media, models, cache and exports can live on another local drive
  - the exact path and required free space are shown before installing models, copying or rendering
- **Database:** never on network shares or synced folders. Online backup uses the SQLite backup API, and backup archives can be copied anywhere.
- **Cache:**
  - size limits, retention and cleanup for reconstructable data (thumbnails, proxies, temp renders)
  - never silently deletes originals, final exports, saved projects or models needed by scheduled jobs
  - abandoned temp files are cleaned only after their jobs are confirmed inactive
- **Project packages:** manifest, timeline, metadata and optionally copied media.
  - Tokens and machine-bound secrets are excluded.
  - Opening on another PC relinks media and requires accounts to be reconnected.
  - Archive paths and extracted sizes are validated.
- **Robustness:**
  - atomic saves, schema migrations with a migration backup, crash recovery
  - handles full disks, read-only folders, locked files, missing drives and Windows path characters
  - no shell interpolation; FFmpeg arguments passed as arrays, with filter and subtitle paths escaped
- **Persisted:** brands, projects, assets, timeline versions, model manifests, sources, snapshots, evidence, scripts, renders, schedules, occurrences, delivery attempts, receipts and notifications.

## 16. Later Studio features (local models, after the core spec)

Carried over from the earlier plan, now **local only** (decision D1):

- **Editing:**
  - text-based editing (edit the transcript, the video follows)
  - silence and filler-word removal
  - highlights and short clips from long videos
  - chapters and semantic search ("red car at night") via local embeddings
- **Captions and audio:**
  - animated captions with word highlight
  - local subtitle translation
  - speech enhance/denoise and stem separation
- **Image:**
  - upscaling (Real-ESRGAN) and frame interpolation (RIFE)
  - background removal, color match, motion tracking for text and blur
- **Batch and helper:**
  - **AI modifier recipes:** one plain-language pipeline applied to N clips, previewed on one first
  - **AI helper on every screen:** every UI action is also a tool, as in DataDeco; it asks before deleting, overwriting or publishing
- **Interchange:** OTIO / FCPXML / EDL with Premiere, Resolve and Final Cut.

**Not built:** face swap or impersonation, downloading from DRM or terms-restricted platforms, voice cloning without consent.

## 17. Desktop Agent (existing product)

- Keeps its own roadmap ([PLAN.md](PLAN.md)): UIA-first control, streamed actions, safety gate, skill cache.
- Keeps cloud LLM providers (OpenRouter and the full provider list), because it is the user's own explicit choice for a different job (D1). It runs as a separate mode with its own network indicator, and never touches Studio media unless the user asks it to.
- Live benchmark on the CI Windows runner with the `OPENROUTER_API_KEY` secret on real websites, with screen recordings.

## 18. Local AI components (Studio)

| Purpose | Engine | Weights (license verified before shipping) |
|---|---|---|
| Script, hooks, summaries | llama.cpp (pinned) | GGUF instruction model, 16 GB profile + enhanced profile |
| Transcription | faster-whisper (CTranslate2) | Whisper sizes by profile; English + Hindi tested |
| Narration | sherpa-onnx | Chosen English + Hindi voice packs |
| Shots, blur, exposure, motion, duplicates | OpenCV | — |
| Subject-aware crop | Small ONNX detector | Chosen after license check |

## 19. Benchmarks and resource profile

- **Measured, never promised:** CPU, RAM, GPU, disk and elapsed time on **named hardware** for every advertised mode (CPU profile, enhanced profile, each hardware encoder).
- **Studio metrics:**
  - import/probe throughput, proxy fps
  - transcription × real time and WER (English, Hindi)
  - scene-detection F1
  - script-generation tokens/s
  - render fps CPU vs GPU
  - end-to-end time for the property demo and for a daily episode
- **Desktop Agent:** success %, total time, time to first action, tokens, with screen recordings.

## 20. Acceptance evidence (all required before "release")

| Test | Passing result |
|---|---|
| Clean installation | Installs and launches on the stated builds without Python or developer tools |
| Offline editing | After model setup, network off: import 8 clips, local script + narration, edit, export a playable video |
| No AI model | Import, trim, template editing, manual narration and export still work |
| Privacy | Core editing, transcription, narration and rendering make no outbound traffic |
| Phone media | Mixed orientation, VFR, HDR and silent clips give correctly oriented, synchronized output |
| Edit preservation | Locked scenes, crops and revised text survive regeneration, save and reopen |
| Preview agreement | Frame boundaries, captions and overlay timing match the final render within the declared tolerance |
| Language | English and Hindi render and speak correctly on documented samples; Hinglish limits reported |
| Daily collection | Duplicates, old content and page-decoration changes yield the genuine update with evidence |
| Empty day and outage | Distinct statuses, correct missed-slot behavior, no accidental public episode |
| Closed editor | Scheduled collection and publication continue under the documented worker mode |
| Power and session | Locked screen, sign-out, reboot, sleep and power-off give the documented outcomes |
| Duplicate protection | Competing launches and a crash after remote acceptance cause no blind duplicate post |
| Partial publication | A failed Instagram attempt retries without repeating the successful website post |
| Storage recovery | Low space, removed drive and interrupted render preserve originals and completed exports |
| Credentials | The actual scheduled identity can read the required tokens; backups contain none |
| Accessibility | Import, edit, review and schedule entirely by keyboard; scaling and Narrator results recorded |
| Installer lifecycle | Upgrade keeps projects and schedules; uninstall removes app tasks and keeps user content |
| Resource profile | CPU, RAM, GPU, disk and time recorded on named hardware for each advertised mode |

**Testing approach:**
- Deterministic fixtures, a controllable clock, and a local HTTP fixture for crawler and CMS tests. The fixture is never a production backend.
- Live destination tests run separately, against accounts the user has authorized.
- Every report separates **simulated** from **live** results.
- Linux runs of the Python logic do not count as Windows verification. Packaging, codecs, task registration and credential checks are run on Windows (CI runner + owner's PC), and what's left is listed explicitly.

## 21. Phases (implementation order)

| Phase | Deliverable |
|---|---|
| S1 | Native PySide6 desktop, local import, timeline, real FFmpeg render, batch queue, property + retail fixtures; Desktop Agent command bar moved to Qt |
| S2 | Local transcription, voice, scripts and model manager → complete offline workflow demo |
| S3 | Website monitoring, evidence review, daily generation, local inbox |
| S4 | Background worker, Task Scheduler integration, recovery behavior |
| S5 | WordPress, custom-site/SFTP and Instagram adapters, verified with authorized credentials |
| S6 | Accessibility, performance, installer, upgrade, backup and recovery tests; security controls applied throughout |
| S3b | Internet video reuse (D4): license-aware video search and download, credits, license rules in the timeline |
| S4b | Prompt-to-video (D5): local models in the model manager, optional cloud adapters, AI-generated labels |
| S7+ | §16 later features (text-based editing, AI modifier recipes, AI helper, enhance tools, interchange) |
| Agent | In parallel: all LLM adapters, live CI benchmark with recordings ([PLAN.md](PLAN.md)) |

## 22. Deliverables and handoff

**Deliverables:**
- source code, locked dependencies, model manifests, SQL migrations
- demo fixtures and installer scripts
- a packaged release when a Windows build is available
- sample exports, a short owner guide, architecture docs and a test report
- full PowerShell commands for development, build, test and demo (end users use only the GUI)

**At handoff:**
- the exported property video and its editable project
- the daily briefing with sources
- the queue history
- a confirmed publication receipt, or a clearly named integration blocker
- what was tested on Windows, what was simulated, and what still needs hardware or credentials

**Official references** (exact versions and destination rules rechecked during development):
- Qt pyside6-deploy · Qt supported platforms · Task Scheduler WakeToRun and logon types · DPAPI
- Meta content publishing · llama.cpp models · faster-whisper · sherpa-onnx TTS
- Inno Setup · FFmpeg licensing
