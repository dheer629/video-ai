# video-ai: master plan

**Goal:** one Windows app, local first, with any AI provider, made of two parts.

1. **Desktop Agent** (shipped as v0.1; its roadmap is in [PLAN.md](PLAN.md)): controls any Windows app by voice or text, in the class of OpenAI Skydive.
2. **Studio** (new): an AI video studio with
   - a license-aware video crawler
   - a bulk importer
   - an AI batch modifier
   - a full timeline editor
   - an AI helper that can do anything in the app, as in DataDeco

Every claim of speed or quality is measured by the benchmark suite, never assumed.

## 1. Architecture

| Layer | Choice | Why |
|---|---|---|
| App shell | Python 3.12 + pywebview (WebView2) + local engine; one `video-ai.exe` | Proven in DataDeco and v0.1; CI already green |
| Media engine | FFmpeg (LGPL build), bundled; hardware encode/decode auto-detected (NVENC / Quick Sync / AMF / D3D11VA) | Every codec and container; GPU render speed |
| Timeline core | JSON project model, an OpenTimelineIO-compatible schema, frame-accurate; proxies for smooth playback | Interchange with Premiere / Resolve / Final Cut (OTIO, FCPXML, EDL, SRT/VTT) |
| Preview | WebCodecs in WebView2 for proxies; FFmpeg-rendered frames for effects | 4K sources play smoothly from proxies |
| Local AI | ONNX Runtime + DirectML (NVIDIA, AMD, Intel GPUs; CPU fallback). Models downloaded on first use, not in the exe | Private, offline, no per-minute cost |
| Cloud AI | One adapter interface per capability; changing provider is a setting | Providers retire models often (see §3) |
| Agent | Every UI action is also an API method, and the AI helper calls them as tools. Outside the app, the Desktop Agent takes over | "Do anything in the app", as in DataDeco |
| Jobs | Queue with parallel workers, resumable, progress and ETA, cost estimate before cloud jobs | Bulk work on hundreds of files |

## 2. Studio features

**A. Crawler (license-aware)**
- Sources with official APIs and clear licenses:
  - Wikimedia Commons (CC / public domain)
  - Internet Archive (public-domain and CC collections)
  - NASA Image & Video Library
  - Pexels and Pixabay (their own free licenses, labelled as such)
  - Openverse (images and audio)
- Topic search: "rocket launch, 4K, CC-BY" ranks results across all sources by relevance, resolution and duration.
- Generic site scan for pages you own or have rights to: finds `<video>`, `og:video` and direct files. It respects robots.txt, rate-limits itself, and skips DRM and sites whose terms forbid downloading.
- Every clip keeps its source, author, license and URL, and a **credits/attribution file** is produced automatically on export.

**B. Bulk importer**
- Brings in folders, drag and drop, URL lists, crawler results and watch folders.
- Parallel probe, thumbnails and filmstrips, proxies, duplicate detection (perceptual hash) and loudness analysis.
- Auto-indexing:
  - transcript
  - shots and scenes
  - objects and faces (on-device, opt-in)
  - on-screen text (OCR)
  - semantic embeddings, so you can search for "a red car at night"

**C. AI modifier (batch)**
- **Recipes** apply one pipeline to N videos. For example: reframe to 9:16, remove silences and filler words, burn captions, normalize to −14 LUFS, add a logo and intro, translate the subtitles to Hindi, export for Shorts.
- Write a recipe in plain words and the AI builds the pipeline. Preview it on one clip, then run it on all.

**D. Editor studio**
- **Timeline**
  - Multi-track; cut, trim, ripple, roll, slip and slide; markers
  - Speed ramps and reverse; keyframes; transitions; titles and templates
  - Masks, picture-in-picture, chroma key
  - LUTs and color wheels; audio mixer with ducking
- **Text-based editing:** edit the transcript and the video follows. Removes silences, filler words and retakes.
- **Captions:** animated styles and word highlight; subtitles in 100+ languages (SRT/VTT/burned-in).
- **Smart cuts:**
  - auto-edit to the music beat
  - highlights and short clips from long videos, with a score
  - chapters, scene detection, multicam auto-switch by active speaker
- **Reframe and tracking:** subject and face tracking for 9:16, 1:1 and 4:5; motion tracking for text and blur.
- **Enhance:**
  - speech enhance and denoise; stem separation (voice, music, effects)
  - upscale (Real-ESRGAN), frame interpolation and slow motion (RIFE)
  - stabilization, color match between clips, auto color and exposure
- **Generative** (cloud providers, cost shown first):
  - text-to-video and image-to-video; generative extend; B-roll from a prompt
  - background removal and replacement; object removal
  - images, music and sound effects
  - text-to-speech, AI dubbing with lip-sync, and voice cloning **only of your own voice or with recorded consent**
- **Delivery:** export presets (YouTube, Shorts, Reels, TikTok, LinkedIn, ProRes, H.264/H.265/AV1, GPU encode), batch render queue, OTIO/FCPXML/EDL.

**E. AI helper (in every screen)**
- Chat or voice. It plans, then runs app tools, for example: "cut this into three 30-second shorts with captions and export them".
- It shows each step, can be stopped, and asks before deleting, overwriting or spending cloud credits.

**Not built:** face swap or impersonating real people, ripping DRM or terms-restricted platforms, and voice cloning without consent.

## 3. Providers ("all that are possible")

One adapter per capability, so a new provider is a config entry:

- **LLM / vision:** OpenRouter, OpenAI, Anthropic, Google Gemini, Vertex AI, Azure OpenAI, AWS Bedrock, Mistral, Groq, Cerebras, DeepSeek, xAI, Together, Fireworks, DeepInfra, Perplexity, Cohere, AI21, Hugging Face, NVIDIA NIM, SambaNova, Novita, Hyperbolic, Moonshot, Zhipu GLM, Qwen (DashScope), MiniMax, GitHub Models, Cloudflare Workers AI, LiteLLM / any OpenAI-compatible endpoint; local Ollama, LM Studio, llama.cpp, vLLM
- **Video generation:** Gemini API (Gemini Omni / Veo family), Runway, Luma, Kling, MiniMax Hailuo, Seedance (BytePlus), Pika; aggregators fal.ai and Replicate
- **Speech-to-text:** local Whisper (faster-whisper / whisper.cpp), OpenAI, Deepgram, AssemblyAI, Azure, Google, ElevenLabs Scribe
- **TTS / voice / dubbing:** ElevenLabs, OpenAI, Azure, Google; local Piper / Kokoro
- **Image / music / SFX:** OpenAI Images, Gemini image, Stability, Black Forest Labs (Flux), Ideogram, fal, Replicate; ElevenLabs Music & SFX, Stable Audio

> Provider churn is real. The Sora API was removed on 24 Sep 2026, and the Veo 3.1 previews on the Gemini API on 22 Oct 2026. A nightly CI "provider health" job catches retired models before users do.

## 4. Benchmarks (published with every release)

| Area | Metric | How |
|---|---|---|
| Desktop Agent | success %, total s, time to first action, tokens, cost | 10 → 30 tasks on real apps and real websites (Wikipedia, GitHub, Internet Archive, example.com), with a screen recording of every run |
| Crawler | results/min, license-correct %, dead links | Fixed topic queries against the open sources |
| Importer | files/min, proxy fps, index time per hour of video | Fixed 50-clip openly licensed set |
| Transcription | × real time, WER | Clips with official subtitles (NASA, Wikimedia) |
| Scene detection | F1 against hand-marked cuts | Same set |
| Render | fps CPU vs GPU, VMAF | 1080p / 4K reference timelines |
| AI modifier | end-to-end time, recipe × N clips | Shorts recipe on 20 clips |
| Providers | latency, success, $ per operation | Nightly, per adapter |

**Where it runs:** the GitHub Windows runner, using the `OPENROUTER_API_KEY` secret (plus any other provider keys you add). The runner has no GPU, so GPU numbers come from `Benchmark.bat` on your PC.

## 5. Phases

| Phase | Deliverable | Done when |
|---|---|---|
| **0 — Prove it live** (next) | All LLM adapters; CI live benchmark with the real key on real websites, with screen recordings; crawler v1 (Commons, Archive, NASA); openly licensed test-video set | Recordings and benchmark table published on a release |
| 1 — Media core | FFmpeg bundle, project model, bulk importer, library, basic timeline, export presets, OTIO/FCPXML/EDL | 50 clips imported, edited and exported, benchmarked |
| 2 — AI understanding | Transcription, text-based editing, captions + translation, silence/filler removal, scenes, semantic search, highlights | WER and scene-F1 published |
| 3 — Modifier + helper | Recipes, batch runs, AI helper with every action as a tool, voice | "Make 3 Shorts from this" works end to end |
| 4 — Generative + enhance | Video/image/music generation adapters, dubbing, TTS, upscale, interpolation, background/object removal, reframe, color, audio enhance | Each feature with a cost estimate and a benchmark |
| 5 — Polish | GPU acceleration everywhere, plugins, signed installer, auto-update, docs | Release 1.0 |

**Honest scope:** "every feature of every AI editor" is what large teams build over years. Each phase ships a working, tested release, highest-impact features first. Heavy local models are opt-in downloads so the exe stays small.
