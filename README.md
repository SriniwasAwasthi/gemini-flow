<div align="center">

<img src="assets/app_icon.png" alt="Gemini Flow Logo" width="108" height="108" />

# ⚡ Gemini Flow (AI Voice Dictation & Local Speech Studio)

**Transform your voice into impeccably formatted, context-aware text across every Windows app with sub-250ms Groq/Gemini cloud routing, 100% offline Faster-Whisper & Ollama Qwen 3 intelligence, and an Obsidian Luxury desktop UI.**

[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://python.org)
[![PyQt6](https://img.shields.io/badge/PyQt6-Obsidian%20UI-41CD52?style=for-the-badge&logo=qt&logoColor=white)](https://pypi.org/project/PyQt6/)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%20%2F%2011-0078D6?style=for-the-badge&logo=windows&logoColor=white)](https://microsoft.com/windows)
[![Groq LPU](https://img.shields.io/badge/Groq-Whisper%20V3%20Turbo%20%3C250ms-F55036?style=for-the-badge&logo=lightning&logoColor=white)](https://console.groq.com/)
[![Google Gemini](https://img.shields.io/badge/Google%20Gemini-2.5%20Flash%20%2F%203.5%20Lite-8E75B2?style=for-the-badge&logo=googlegemini&logoColor=white)](https://ai.google.dev/)
[![Offline AI](https://img.shields.io/badge/Offline%20Speech-Faster--Whisper%20%26%20Moonshine-orange?style=for-the-badge&logo=openai&logoColor=white)](https://github.com/SYSTRAN/faster-whisper)
[![Local Brain](https://img.shields.io/badge/Local%20Brain-Ollama%20Qwen%203%201.7B-10B981?style=for-the-badge&logo=ollama&logoColor=white)](https://ollama.com)
[![Architecture diagram](https://gitdiagram.com/diagram-badge.svg)](https://gitdiagram.com/sriniwasawasthi/gemini-flow?utm_source=readme&utm_medium=badge)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg?style=for-the-badge)](LICENSE)

<br />

[Features](#-key-features--technical-novelty) • [Application Showcase](#-application-showcase--ui-tour) • [Architecture](#-system-architecture) • [Setup Guide](#-step-by-step-implementation--setup-guide) • [How to Use](#-how-to-use--interactive-workflows) • [Project Structure](#-project-structure) • [Tech Stack](#-tech-stack) • [Verification](#-verification--testing) • [Contributing](#-contributing) • [License](#-license)

</div>

---

## 📖 Overview

**Gemini Flow** is an open-source, privacy-first AI voice dictation and prompt transformation assistant built natively for **Windows 10 and Windows 11**. Designed as a zero-subscription desktop alternative to commercial voice tools like *Wispr Flow*, Gemini Flow unifies ultra-low-latency cloud inference (**Groq Whisper Large V3 Turbo**, **Google Gemini 2.5 Flash**, **Gemini 3.5 Flash-Lite**, and **Deepgram Nova-3**) with completely **100% local on-device speech and LLM processing** (**Faster-Whisper INT8**, **Moonshine ONNX**, **GTCRN Neural Denoiser**, and **Ollama Qwen 3 1.7B**).

Whether you are writing code in **VS Code or Cursor**, replying in **Slack, Outlook, or Gmail**, or drafting technical specifications in **Notion or Word**, Gemini Flow captures hardware-native audio, cleans background noise in real time, resolves mid-sentence self-corrections (*"tomorrow at 2:00... or actually 3:00"* -> *"tomorrow at 3:00"*), normalizes domain jargon, expands voice macros, and pastes formatted output directly at your cursor.

Built with an **Obsidian Dark & Alabaster Light Luxury UI** (`Ctrl+K` Command Palette, grouped left sidebar, Apple-style pill switches, and a compact **`36x36` / `156x40` Liquid Glass Floating HUD**), Gemini Flow ensures anyone who clones or downloads the repository ZIP gets the exact same low-latency, resilient desktop experience out of the box—with zero bundled secrets and strict local DPAPI credential protection.

---

<div align="center">
  <a href="Poster/Gemini%20Flow%20AI%20Workspace%20Banner.png">
    <img src="Poster/Gemini%20Flow%20AI%20Workspace%20Banner.png" alt="Gemini Flow AI Workspace Banner" width="100%" />
  </a>
  <p><b>Gemini Flow AI Workspace Architecture Banner</b> — <i>Full 10-pillar overview surrounding the Obsidian Dark Control Center: 16 kHz acoustic DSP &amp; Silero VAD, Groq LPU (&lt;250ms), Gemini 2.5 Flash &amp; offline Faster-Whisper/Ollama routing, 8-stage post-processing, 16 voice commands, DPAPI encryption, cost analytics across 29 milestones, and 101+ languages.</i></p>
</div>

<br />

<div align="center">
  <a href="Poster/Gemini_Flow_%20AI_Voice_Productivity_Suite.png">
    <img src="Poster/Gemini_Flow_%20AI_Voice_Productivity_Suite.png" alt="Gemini Flow AI Voice Productivity Suite" width="100%" />
  </a>
  <p><b>Gemini Flow Desktop Suite Spotlight</b> — <i>Live Obsidian <code>API General</code> workspace showcasing verified Google Gemini &amp; Groq Whisper Large V3 Turbo DPAPI credentials, offline <code>small.en</code> selection, real-time Cost &amp; Productivity metrics, and the five core PyQt6 desktop capabilities.</i></p>
</div>

---

## ✨ Key Features & Technical Novelty

### 1. ⚡ Resilient Multi-Provider Routing & Instant Fast-Fail (`app/router/`, `app/transcription/`)
- **Problem**: Single-provider dictation tools freeze or stall when an API key is invalid, rate-limited, or offline—wasting precious seconds retrying dead endpoints.
- **Solution**: `ModelRouter` and `UnifiedTranscriptionEngine` route across **Groq Whisper Large V3 Turbo** (`< 0.25s` LPU), **Moonshine ONNX** (`< 0.10s` edge CPU), **Gemini 2.5 Flash** (`< 1.5s` multimodal), **Gemini 3.5 Flash-Lite** (`< 1.0s`), **Faster-Whisper INT8** (`small.en`, `base.en`, `tiny.en`), and **Ollama Qwen 3 1.7B** (`think: false`, `< 0.20s` local polish).
- **Zero-Waste Fast-Fail**: HTTP `400`, `401`, or `403` authentication failures fast-fail immediately to local **Offline Whisper AI** instead of burning timeout budgets on secondary cloud endpoints with invalid credentials.

### 2. 🎙️ Smart Audio Device Detector, Segmented VU Meter & Acoustic DSP (`app/audio/`)
- **Problem**: Windows exposes duplicate MME/DirectSound/WASAPI audio endpoints and non-mic clutter (*Stereo Mix*, *Microsoft Sound Mapper*), while `PortAudio` resets can freeze GUI threads.
- **Solution**: `device_detector.py` inspects Windows Core Audio (`MMDeviceAPI`), Registry capture endpoints, Bluetooth Class-of-Device metadata, and USB PnP descriptors to automatically prioritize Wireless Earbuds, USB-C/3.5mm Headsets, or Built-in Array Mics—all off the GUI thread.
- **SNR-Aware Acoustic DSP Frontend (`noise_suppressor.py`)**:
  - **85 Hz Butterworth High-Pass Filter**: Attenuates 50/60 Hz electrical hum and 20–75 Hz ceiling fan motor rumble without distorting speech formants.
  - **SNR Studio Bypass & GTCRN / Wiener Denoiser**: Evaluates 20 ms frame RMS percentiles (`90th` vs `10th`); clean microphones bypass denoising to preserve crisp unvoiced consonants (`/s/`, `/t/`, `/f/`), while noisy environments activate **GTCRN ONNX** (`scripts/download_rnnoise_model.py`) or spectral Wiener suppression.
  - **Dynamic RMS Noise Gate & Whisper Mode**: Suppresses room hiss during pauses and applies a soft-saturating `tanh` limiter gain (+9 dB to +12 dB) for quiet late-night dictation.

### 3. 🛡️ Zero-Truncation Streaming & Hallucination Shield (`app/audio_recorder.py`, `app/transcription/`)
- **Problem**: Fixed-size buffers truncate speech beyond ~15–30s, while Whisper decoders can loop on silence or echo initial biasing prompts (`amara.org`, random subdomains).
- **Solution**:
  - **Hardware-Native Capture + Polyphase Resampling**: Records at native device sample rates and downsamples via `scipy.signal.resample_poly` to 16 kHz mono float32, spooling continuously to PCM16 WAV with a strict `600s` (10-minute) safety cap.
  - **Silero VAD + Model-Adaptive Streaming Chunking**: Splits at natural pauses (`threshold=0.18`, `min_silence=600ms`, `speech_pad_ms=450`) and reconciles chunk boundaries via `CumulativeContextReconciler`.
  - **Always-On Telemetry & Ghost Filters**: Filters Groq `verbose_json` segments (`no_speech_prob > 0.60`, `compression_ratio > 2.4`), strips prompt-bias echoes, and blocks hallucinated URLs/subdomains.

### 4. 🧠 Zero-Config Smart Auto Cleanup, Adaptive Style & Fidelity Gate (`app/intelligence/`, `app/transformation/`)
- **Automatic Zero-Config App Routing (`AutoCleanupRouter`)**: Automatically adapts cleanup intensity (`none` / `light` / `medium`) and writing style (`code`, `casual`, `excited`, `formal`, `auto`) on every dictation with zero manual UI sliders—preserving verbatim identifiers in IDEs, relaxed flow in chat apps, structured polish in email/docs, Georgian Mkhedruli / non-English scripts without unintended casing corruption, and explicit spoken overrides (*"Exact words: ..."*, *"Polish this: ..."*).
- **Compound Backtracking Resolution**: Resolves explicit mid-sentence corrections (*"at 2:00 or actually 3:00 tomorrow"* -> *"at 3:00 tomorrow"*) without ever deleting ordinary prose containing standalone `"no"` or `"actually"`.
- **Direct Grammatical Text Transformation (`Alt + T`)**: Trained `UNIVERSAL_TEXT_SYSTEM_PROMPT` + deterministic `_strip_unsolicited_email_wrappers` guard polish grammar across all 12 English tenses, subject-verb agreement, and punctuation directly in your input's true format—preserving quoted strings (`"VOICE TRIGGER PHRASE"`, `"Preview"`), lists, and technical jargon while **never** wrapping plain questions or notes in unsolicited `"Hello,"` / `"Thank you."` email templates.
- **12-Tense Grammar Consistency & Point-Wise Structuring**: Enforces subject-verb agreement, wh-question inversion, subjunctives, and automatic bullet formatting (`• `) on ordinal lists while keeping narrative speech as clean paragraphs.
- **Copy-Editor Fidelity Gate**: Mathematical length ($\le 15\%$) and token edit-distance ($\le 25\%$) bounds ensure LLMs polish grammar without adding commentary or dropping numbers.

### 5. 🧩 Token-Shielded Quick Text, Vocabulary Engine, Arrow Navigation & AutoLearner (`app/vocabulary/`, `app/ui/`)
- **Verbatim Multiline Quick Text Macros**: Expands spoken trigger phrases into multi-line boilerplate templates with **Step-0 through Step-8 sentinel shielding** (`__PIPELINE_SNIP_<idx>__` / `__SNIPPET_PLACEHOLDER_<idx>__`) and idempotent self-referential matching—preserving blank lines, `.env` / `README.md` tokens, URLs, and terminal punctuation identically to your **Quick Text Preview** across every app (including IDEs and messaging apps).
- **Keyboard-First List Navigation (`NavigableTableWidget`)**: Full `Up`/`Down`/`Home`/`End` arrow-key traversal with live row synchronization across **Vocabulary Engine**, **Custom Dictionary**, **Quick Text**, and **History**.
- **Content-Hashed Vocabulary Engine & Bounded Phonetic Repair**: Primes project codenames and `camelCase`/`snake_case` APIs with app-scope ranking and strict consonant-skeleton repair (`SequenceMatcher >= 0.72`).
- **Passive Auto-Learner**: Monitors post-paste typing for manual corrections, filters truncated fragment noise, and saves verified pairs to your Custom Dictionary & Vocabulary Engine (`Undo Learned` supported).

### 6. 👁️ Vision-Guided Voice, Win32 Caret Context & OS Guardrails (`app/intelligence/`, `app/hotkey_manager.py`)
- **Vision-Guided Voice (`VisionEngine`)**: Captures a stateless JPEG snapshot of **only** the active foreground window when enabled so Gemini can read open code, emails, or forms—automatically blocked over password managers, Incognito/InPrivate tabs, banking/login windows, and user-defined blocklist keywords.
- **Win32 Password Field Guard & Caret Harmonization**: Inspects Windows `GUITHREADINFO` / `ES_PASSWORD` styles to block dictation inside password inputs and harmonizes leading spaces/quotes around the cursor.
- **35ms Push-to-Talk Watchdog & Reserved OS Key Guard**: Uses `GetAsyncKeyState` polling for instant PTT release detection and blocks assignment of reserved Windows shortcuts (`Win+L`, `Alt+F4`, `Win+Tab`, etc.).
- **Instant Undo AI Edit (`Shift + Alt + Z`) & `CF_HTML` Rich-Text Paste**: Reverts polished output back to the raw acoustic transcript on demand and pastes true rich formatting into Word, Outlook, Notion, and Slack.

### 7. 🌐 101+ World Languages Catalog & 16 Universal Voice Commands (`app/languages.py`, `app/commands.py`)
- **101+ Global Languages across 7 Regions**: Instant fuzzy search by English name, native script (`हिन्दी`, `मराठी`, `日本語`, `Español`, `Deutsch`), or ISO code—defaulting to English Only or switching cleanly to native script without romanized transliteration.
- **16 Built-in Voice Commands**: Triggered when spoken at the start of dictation or applied to highlighted on-screen text (`Alt + T`), validated by strict per-command output contracts.

---

## 🖼️ Application Showcase & UI Tour

Gemini Flow features a completely redesigned **Obsidian Dark & Alabaster Light Luxury UI** (`app/ui/luxury_theme.py`) with monochrome SVG icons, grouped navigation, a `Ctrl+K` Command Palette, keyboard-navigable lists (`NavigableTableWidget`), and a Liquid Glass Floating HUD.

---

### 1. Compact Liquid Glass Floating HUD (`36×36` Idle / `156×40` Active)
<div align="center">
  <img src="docs/screenshots/00-floating-hud.png?v=7" alt="Liquid Glass Floating HUD" width="820px" />
</div>

> **Zero-Focus-Stealing Voice Pill**: Expands smoothly on `Ctrl + Space` into a compact `156×40` pill with Cancel (`×`), a 15-bar live speech waveform, and Send (`↑`) / Stop (`■`), then melts back into a `36×36` idle glass drop. Right-click to toggle **Whisper Mode**, **Vision-Guided Voice**, **Auto-Hide**, or **Dark/Light Glass**.

---

### 2. API General, Multi-Provider Routing, Cost Economics & Behavior
<div align="center">
  <img src="docs/screenshots/01-main-dashboard.png?v=7" alt="API General Dashboard" width="100%" />
</div>

> **DPAPI Encrypted Credentials & Primary Model Selection**: Configure your Google Gemini and Groq LPU API keys with masked input, one-click `Paste & Test`, and live latency verification. Select your primary engine (`Groq Whisper Large V3 Turbo`, `Offline Whisper AI`, `Moonshine ONNX`, `Gemini 2.5 Flash`, `Gemini 3.5 Flash-Lite`, or `Ollama Qwen 3 1.7B`) and local Whisper weights (`small.en`, `base.en`, `tiny.en`).

<div align="center">
  <img src="docs/screenshots/01b-api-cost-productivity.png?v=7" alt="Cost & Productivity Analytics and Behavior Preferences in API General" width="100%" />
</div>

> **Integrated Cost & Productivity Analytics + Auto Cost Mode**: Directly inside **API General**, switch between **Today**, **This Week**, and **All-Time** to inspect time saved, speaking speedup multiplier, Gemini daily free-tier token quota (with zero cost and zero quota charge for offline local engines), `29` Writing Publication Milestone tiers, **Auto Cost Mode (Smart Economizer)**, and Apple-style startup & auto-paste toggles.

---

### 3. Audio Device, Vision-Guided Voice, Acoustic DSP & 101+ Spoken Languages
<div align="center">
  <img src="docs/screenshots/02-audio-device.png?v=7" alt="Audio Device, Vision-Guided Voice & Acoustic DSP" width="100%" />
</div>

> **Smart Hardware Detection, Context Intelligence & Acoustic DSP**: Automatically detects wired/wireless headsets vs. built-in arrays (`device_detector.py`), checks live gain on the segmented LED VU meter (`Test Microphone`), configures **Vision-Guided Voice** with custom privacy blocklists, **Windows Caret Context & Password Field Guard**, and **Passive Auto-Learning Dictionary**, and toggles the **85 Hz Butterworth Fan/AC Rumble Filter**, **Dynamic RMS Noise Gate**, and **Whisper Mode (+12 dB Soft Limiter)**.

<div align="center">
  <img src="docs/screenshots/02b-audio-languages.png?v=7" alt="Local Offline Speech Fallback and 101+ World Languages Selection" width="100%" />
</div>

> **Local Offline Fallback & Multilingual Selection**: Toggle embedded local **Faster-Whisper AI Fallback** for zero-internet reliability and filter/select from **101+ Curated World Languages** across 7 regions by English name, native script, or ISO code.

---

### 4. Hotkeys & Trigger Modes (`35ms` Push-to-Talk Watchdog)
<div align="center">
  <img src="docs/screenshots/03-hotkeys-mode.png?v=7" alt="Hotkeys and Trigger Modes" width="100%" />
</div>

> **Tactile Trigger Cards & OS Reserved Key Guard**: Switch cleanly between **Toggle Mode (Hands-Free)** and **Push-to-Talk Mode (`35ms` kernel `GetAsyncKeyState` watchdog)**, inspect visual keycaps, pick preset chords, or record custom shortcuts for Dictation (`Ctrl + Space`), AI Prompt (`Alt + P`), Text Transform (`Alt + T`), and Recovery (`Shift + Alt + Z`).

---

### 5. Personal AI Vocabulary Engine & Live Normalization Sandbox
<div align="center">
  <img src="docs/screenshots/05-vocabulary-engine.png?v=7" alt="Personal AI Vocabulary Engine" width="100%" />
</div>

> **Domain-Scoped Jargon Priming**: Define canonical spellings (`Antigravity`, `Faster-Whisper`, `TypeScript`, `PyTorch`), spoken aliases, and category scopes, traverse entries smoothly with keyboard Up/Down arrow keys, and verify multi-term normalization instantly inside the built-in **Live Normalization Sandbox**.

---

### 6. Custom Phonetic Dictionary & Regex Boundary Guard
<div align="center">
  <img src="docs/screenshots/06-custom-dictionary.png?v=7" alt="Custom Phonetic Dictionary" width="100%" />
</div>

> **Deterministic Sound-Alike Substitutions**: Map commonly misheard spoken phrases (`"local host"` -> `localhost`, `"fast whisper"` -> `Faster-Whisper`) with whole-word regex boundary protection, keyboard Up/Down selection, `Undo Learned` rollback for auto-learned entries, and an inline **Quick Test** verifier.

---

### 7. Quick Text · Token-Shielded Voice Macro Snippets
<div align="center">
  <img src="docs/screenshots/07-quick-text.png?v=7" alt="Quick Text Voice Macros" width="100%" />
</div>

> **Multi-Trigger Verbatim Snippet Expansion**: Attach multiple spoken trigger phrases to any multi-line template, bio, license header, or meeting agenda. Step-0-to-Step-8 sentinel shielding and idempotent trigger matching guarantee your expanded formatting, blank lines, filenames, and URLs paste identically to the Preview pane.

---

### 8. Searchable Dictation History & Raw Speech Safeguard Inspector
<div align="center">
  <img src="docs/screenshots/08-history.png?v=7" alt="Dictation History Inspector" width="100%" />
</div>

> **Dual-View Transcript Auditing**: Traverse transcripts via mouse or keyboard arrows, search across entries, filter by favorites/apps/models, manage retention policies, re-transcribe the last audio buffer, and inspect both **Converted AI Prompt** and **Raw Speech Safeguard** tabs side by side with one-click `Paste`, `Copy`, `Pin`, and `Rename` controls.

---

### 9. Global `Ctrl + K` Command Palette
<div align="center">
  <img src="docs/screenshots/10-command-palette.png?v=7" alt="Ctrl+K Command Palette" width="560px" />
</div>

> **Keyboard-First Navigation**: Press `Ctrl + K` from anywhere inside the Control Center to jump directly to any of the 7 sections, toggle Obsidian Dark / Alabaster Light themes, test your microphone, or save changes via keyboard navigation.

---

## 🏗️ System Architecture

```mermaid
flowchart TD
    subgraph Audio_Capture ["1. Hardware Audio Capture and Acoustic DSP"]
        Mic["🎤 Auto-Detected Microphone (MMDevice / USB / BT / Array)"] --> Resample["🔄 Polyphase Resampler (16 kHz Mono Float32)"]
        Resample --> HighPass["🌀 Optional 85 Hz Butterworth High-Pass Filter"]
        HighPass --> Denoise{"Clean Mic SNR >= 22 dB?"}
        Denoise -->|"Yes (Studio Bypass)"| GateBoost["🎛️ Optional Noise Gate (-42 dB) + Whisper (+10.5 dB tanh) + Peak Norm"]
        Denoise -->|"No (SNR < 12 dB)"| NeuralDSP["🔇 GTCRN ONNX or Spectral Wiener Denoiser"]
        NeuralDSP --> GateBoost
        GateBoost --> SileroVAD["⚡ Silero VAD (0.18 Threshold, 600ms Silence, 450ms Pad, 600s Cap)"]
    end

    subgraph Streaming_Router ["2. Multi-Provider Routing and Streaming Chunker"]
        SileroVAD --> VisionCheck{"Vision-Guided Voice?"}
        VisionCheck -->|"Yes + Safe Window"| VisionCap["👁️ VisionEngine Window Snapshot (<120 KB JPEG)"]
        VisionCap --> GeminiMM["✨ Gemini 2.5 Flash (Multimodal Audio + Vision)"]
        VisionCheck -->|"No"| Chunker["🌊 Model-Adaptive Streaming Chunker + Speculative Tail"]
        Chunker --> Router{"ASR Provider Router"}
        Router -->|"Cloud LPU / API"| CloudASR["☁️ Groq Whisper Turbo / Gemini 2.5 & 3.5 / Deepgram Nova-3"]
        CloudASR -->|"HTTP 400/401/403 Fast-Fail"| LocalASR["💻 Faster-Whisper INT8 / Moonshine ONNX"]
        Router -->|"Offline / Local"| LocalASR
        CloudASR --> TelemetryGate["🛡️ Segment Telemetry & Prompt-Bias Echo Filter"]
        TelemetryGate --> Reconciler["🧩 CumulativeContextReconciler (Triggers Shielded)"]
        LocalASR --> Reconciler
    end

    subgraph Intelligence_Gate ["3. Step-0-to-8 Quick Text Shielding, AI Polish & Transform"]
        Reconciler --> Tier2Shield["🛡️ Tier-2 Quick Text Placeholder Shield (__SNIPPET_PLACEHOLDER_i__)"]
        GeminiMM --> Tier2Shield
        Tier2Shield --> PolishEngine{"Tier-2 Polish Engine"}
        PolishEngine -->|"Cloud Strict-Verbatim"| CloudPolish["🧠 Groq (qwen3.8-27b / gpt-oss-20b) or Gemini 2.5 / 3.5"]
        PolishEngine -->|"Local / Fallback"| LocalBrain["🧠 Ollama Qwen 3 1.7B or AIPolishBrain (<5ms, 12-Tense)"]
        CloudPolish --> FidelityGate["📏 Copy-Editor Fidelity Gate (Length <=15%, Edit <=25%)"]
        LocalBrain --> FidelityGate
        FidelityGate --> Step0Shield["⚡ UniversalPipeline Step 0: Idempotent Expand & Shield (__PIPELINE_SNIP_i__)"]
        Step0Shield --> PipeSteps["🔧 Steps 1-8: Backtrack, 12-Tense Grammar, Dictionary, VocabEngine, IDE @tag, Style"]
        PipeSteps --> RestoreMacros["📝 Restore Verbatim Quick Text Macros After Step 8"]
        AltTransform["✨ Selected Text (Alt + T) / AI Prompt (Alt + P)"] --> TransformSvc["🧠 GeminiTransformService + Unsolicited Email Wrapper Stripper"]
    end

    subgraph OS_Delivery ["4. Win32 Caret Guard, Rich Paste and Auto-Learner"]
        RestoreMacros --> CaretGuard["🔒 Win32 Caret Context & Password Field Guard"]
        TransformSvc --> CaretGuard
        CaretGuard --> FormatCheck{"Contains Markdown / HTML?"}
        FormatCheck -->|"Yes"| RichPaste["📋 Dual Win32 CF_HTML + CF_UNICODETEXT Paste"]
        FormatCheck -->|"No"| PlainPaste["⌨️ Clipboard-Safe Win32 Paste"]
        RichPaste --> TargetApp["🖥️ Active Windows Application Cursor"]
        PlainPaste --> TargetApp
        TargetApp --> AutoLearner["💡 Passive Auto-Learner (Post-Paste Monitor)"]
        TargetApp --> UndoEdit["🔄 Instant Undo AI Edit (Shift + Alt + Z)"]
    end
```

---

## 🚀 Step-by-Step Implementation & Setup Guide

Whether you **download the ZIP file from GitHub** or **clone via Git**, you can get the exact same desktop experience on any Windows 10/11 PC in under 3 minutes.

### Step 1: Prerequisites
- **Operating System**: Windows 10 (Build 19041+) or Windows 11 (64-bit)
- **Python**: Version `3.10`, `3.11`, or `3.12` installed with **Add Python to PATH** enabled
- **Microphone**: Built-in laptop array mic, USB headset, 3.5mm TRRS mic, or Bluetooth earbuds

---

### Step 2: Obtain Optional Free Cloud API Keys (Or Run 100% Offline)
> **100% Free & Offline Friendly**: Gemini Flow works **completely offline with zero API keys** using local **Faster-Whisper INT8** + **AIPolishBrain** (and optional **Ollama Qwen 3 1.7B**). Add free cloud keys anytime for sub-250ms Groq LPU or multimodal Gemini Vision:
- **Google Gemini API Key** *(Recommended for Vision-Guided Voice & 16 Voice Commands)*:
  1. Open [Google AI Studio](https://aistudio.google.com/).
  2. Click **Get API key** -> **Create API key in new project** (starts with `AIzaSy...`).
- **Groq API Key** *(Optional — Ultra-Fast `< 250ms` Whisper Large V3 Turbo)*:
  1. Open [Groq Console](https://console.groq.com/keys).
  2. Create a free API key (starts with `gsk_...`).

---

### Step 3: Clone or Download ZIP from GitHub

#### Option A: Download ZIP (Easiest — No Git Required)
1. Click the green **Code** button at the top of this GitHub repository and select **Download ZIP**.
2. Extract `gemini-flow-main.zip` to a clean folder (for example, `C:\GeminiFlow`).
3. Open **PowerShell** inside the extracted `gemini-flow-main` folder.

#### Option B: Clone via Git
```powershell
git clone https://github.com/SriniwasAwasthi/gemini-flow.git
cd gemini-flow
```

---

### Step 4: Configure Environment Template (Optional)
```powershell
copy .env.example .env
```
*(Or skip this step and paste your keys directly inside the **API General** UI tab, which encrypts and stores them locally using Windows DPAPI in `%APPDATA%\GeminiFlow\config.json`.)*

---

### Step 5: Run Automated 1-Click Windows Setup
```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup_windows.ps1
```
This script automatically:
- Verifies Python `3.10+` and creates an isolated `.venv` virtual environment
- Installs all required packages from `requirements.txt` (`PyQt6`, `sounddevice`, `soundfile`, `scipy`, `faster-whisper`, `ctranslate2`, `moonshine-voice`, `onnxruntime`, `Pillow`, `pywin32`, `pynput`, etc.)
- Downloads the default `small.en` Faster-Whisper neural model into `models/`
- Checks local Ollama availability and probes your microphone hardware

*(Optional)* Download the GTCRN neural speech denoiser ONNX model (`models/rnnoise/gtcrn_simple.onnx`):
```powershell
.\.venv\Scripts\python.exe scripts\download_rnnoise_model.py
```

*(Optional)* Enable local **Ollama Qwen 3 1.7B** offline text polish:
```powershell
ollama pull qwen3:1.7b
```

---

### Step 6: Launch Gemini Flow
Start the application using any method below:

- **One-Click Batch Launcher** *(Double-click or run in CMD)*:
  ```cmd
  run.bat
  ```
- **PowerShell Launcher**:
  ```powershell
  .\run.ps1
  ```
- **Direct Python Entrypoint**:
  ```powershell
  .\.venv\Scripts\python.exe main.py
  ```
- **Silent Background Mode** *(No terminal window)*:
  ```cmd
  wscript scripts\Launch_Gemini_Flow.vbs
  ```

---

### Step 7: Build Clean-PC Windows Installer & Standalone `.exe` (Optional)
To package Gemini Flow into a standalone Windows host or setup wizard (`dist/`):
```powershell
powershell -ExecutionPolicy Bypass -File scripts\build.ps1
```
Or assemble a single self-extracting executable (`dist/Gemini_Flow_Standalone.exe`):
```powershell
python scripts\build_single_exe.py
```

---

## 💡 How to Use & Interactive Workflows

### 1. First-Time Onboarding
1. Launch Gemini Flow via `run.bat` or `run.ps1`—the app docks quietly in your Windows System Tray and shows the compact **`36×36` Liquid Glass HUD** near the bottom center of your screen.
2. Right-click the System Tray icon (or double-click the HUD) -> **Settings** to open the 7-tab Obsidian Control Center.
3. In **Audio Device**, confirm your microphone on the live segmented VU meter (`Test Microphone`) and optionally enable **Vision-Guided Voice & Context Intelligence** or select spoken languages.
4. In **API General**, choose **Offline Whisper AI** for 100% offline use or paste a free **Gemini** / **Groq** key and click **Test & Save**, and monitor token economics & **Auto Cost Mode** live.

### 2. Keyboard Shortcuts Reference

| Shortcut | Action | Description |
|:---|:---|:---|
| `Ctrl + Space` | **Voice Dictation** | Starts/stops dictation in **Toggle Mode**, or hold & release in **Push-to-Talk Mode** (`35ms` watchdog). |
| `Alt + P` | **AI Prompt Mode** | Dictate rough notes or transform highlighted text into a structured AI engineering prompt. |
| `Alt + T` | **Universal Text Transform** | Highlight text in any Windows app and polish/rewrite it in place. |
| `Shift + Alt + Z` | **Instant Undo AI Edit** | Sends `Ctrl + Z` and pastes your exact raw acoustic transcript from the local safeguard buffer. |
| `Ctrl + K` | **Command Palette** | Opens the quick-jump search palette inside the Settings Control Center. |
| `Esc` | **Cancel Recording** | Immediately aborts active recording, discards the audio buffer, and hides the HUD. |

### 3. 16 Built-in Universal Spoken Voice Commands

Speak any trigger phrase at the **START** of your dictation (or apply to highlighted text) to execute structured transformations in `app/commands.py`:

| # | Command | Leading Trigger Phrases | Example Transformation |
|:---:|:---|:---|:---|
| **1** | **Professionalize** | `make this professional`, `professionalize` | Informal notes -> Executive business communication |
| **2** | **Make Casual** | `make this casual`, `friendly tone` | Stiff prose -> Natural conversational message |
| **3** | **Create AI Prompt** | `turn this into a prompt`, `create an ai prompt` | Brainstorm -> Structured Role / Context / Output prompt |
| **4** | **Summarize / TLDR** | `summarize this`, `summarize`, `give me a summary` | Long speech -> Concise bullet summary |
| **5** | **Fix Grammar** | `fix grammar`, `fix my grammar`, `correct grammar` | Mixed tenses -> Grammatically accurate text |
| **6** | **Shorten / Concise** | `make this shorter`, `shorten this`, `make concise` | Wordy paragraph -> Tight, direct statement |
| **7** | **Expand / Elaborate** | `expand on this`, `elaborate on this` | Brief bullets -> Detailed explanation |
| **8** | **Explain Simply** | `explain this`, `what does this mean` | Technical jargon -> Clear plain-language breakdown |
| **9** | **Translate** | `translate this to`, `translate to`, `translate into` | Spoken phrase -> Target language output |
| **10** | **Create Email** | `create an email`, `draft an email`, `write an email` | Spoken goals -> Subject, greeting, body, and sign-off |
| **11** | **Create GitHub Issue** | `create a github issue`, `file a bug report` | Bug notes -> Markdown issue with repro & expected steps |
| **12** | **Create GitHub PR** | `create a github pr`, `create a pull request` | Change summary -> Structured PR template |
| **13** | **Create Task List** | `create a task list`, `create action items` | Meeting wrap-up -> Markdown `- [ ]` checklist |
| **14** | **Generate Code** | `generate code`, `write code`, `create code` | Spoken spec -> Typed, fenced source code |
| **15** | **Format as Table** | `format into a table`, `create a table` | Spoken items/values -> Clean Markdown table |
| **16** | **Polish & Rewrite** | `rewrite this`, `polish this`, `improve this text` | Rough draft -> Elevated, clear prose |

### 4. Troubleshooting Quick Checks
- **Microphone silent or missing**: Enable **Settings -> Privacy & Security -> Microphone -> Let desktop apps access your microphone**, then click **Rescan Devices** in the **Audio Device** tab.
- **Hotkey conflict**: Rebind `Ctrl + Space` in **Hotkeys Mode** (reserved Windows keys like `Win+L` or `Alt+F4` are automatically guarded).
- **Ollama offline polish not responding**: Ensure `ollama serve` is running locally on `http://127.0.0.1:11434` and `qwen3:1.7b` (or `gemma:2b`) is pulled.

---

## 📂 Project Structure

```text
gemini-flow/
├── app/
│   ├── audio/
│   │   ├── device_detector.py      # Non-blocking MMDevice/USB/BT mic auto-detection & COM STA safety
│   │   └── noise_suppressor.py     # SNR-aware studio bypass, GTCRN neural denoiser, Wiener & 85 Hz HPF
│   ├── benchmark/
│   │   ├── benchmark_engine.py     # End-to-end latency & throughput benchmarking engine
│   │   └── wer_suite.py            # Multi-condition Word Error Rate (WER) & CER evaluation suite
│   ├── intelligence/
│   │   ├── ai_polish_brain.py      # Deterministic <5ms 12-tense grammar & compound backtrack resolver
│   │   ├── app_intelligence.py     # Active window & IDE workspace/file extractor (VS Code, Cursor, etc.)
│   │   ├── caret_context_reader.py # Win32 GUITHREADINFO password guard & caret context reader
│   │   ├── ollama_engine.py        # Local Ollama Qwen 3 1.7B / Gemma 2B text polish backend
│   │   ├── post_processing.py      # Copy-Editor Fidelity Gate & deterministic cleanup pipeline
│   │   └── vision_engine.py        # Active-window multimodal snapshot with sensitive-app privacy guard
│   ├── intent/
│   │   └── intent_system.py        # Spoken intent & command classification
│   ├── offline/
│   │   ├── offline_engine.py       # Faster-Whisper INT8 singleton engine (CTranslate2)
│   │   └── sherpa_backend.py       # Optional Sherpa-ONNX acoustic backend
│   ├── profiles/
│   │   └── profile_manager.py      # Dictation profile presets & prompt orchestration
│   ├── reliability/
│   │   └── fallback_handler.py     # Fast-fail circuit breaker & cloud-to-local rescue logic
│   ├── router/
│   │   └── model_router.py         # Multi-engine model registry & routing (Groq, Gemini, Whisper, Ollama)
│   ├── security/
│   │   └── security_manager.py     # Windows DPAPI encryption & automatic log secret redaction
│   ├── transcription/
│   │   ├── chunker.py              # Silero VAD silence-aligned chunking & hallucination loop detector
│   │   ├── context_reconciler.py   # Streaming chunk deduplication & two-pass reconciliation
│   │   ├── deepgram_provider.py    # Deepgram Nova-3 streaming ASR adapter
│   │   ├── engine.py               # Unified multi-provider transcription engine
│   │   └── universal_pipeline.py   # 5-stage pipeline orchestrating Quick Text, Vocab, Polish & Gate
│   ├── transformation/
│   │   ├── gemini_transform_service.py # Stateless Gemini REST client & resilient JSON polish parser
│   │   └── transform_engine.py     # Highlighted-text & prompt transformation coordinator
│   ├── ui/
│   │   ├── floating_hud.py         # Compact 36x36 / 156x40 Liquid Glass floating waveform pill
│   │   ├── luxury_theme.py         # Obsidian/Alabaster QSS, SVG icons, ToggleSwitch, SegmentedVUMeter, Ctrl+K
│   │   ├── settings_dialog.py      # 7-tab Obsidian Settings Control Center (API General, Hotkeys, Audio Device, etc.)
│   │   └── tray_icon.py            # Windows System Tray controller & quick menus
│   ├── vocabulary/
│   │   ├── auto_learner.py         # Post-paste correction monitor & fragment-safe dictionary learning
│   │   └── vocab_engine.py         # Content-hashed regex normalizer & bounded phonetic repair
│   ├── audio_recorder.py           # Native hardware capture, polyphase 16 kHz resampler & disk spooler
│   ├── commands.py                 # Centralized registry & validators for 16 Universal Voice Commands
│   ├── config.py                   # Persistent settings manager, DPAPI hooks & safe defaults
│   ├── cost_awareness.py           # Token economizer, WPM speedup & 29 writing milestone tiers
│   ├── gemini_engine.py            # Direct Gemini multimodal speech client
│   ├── hotkey_manager.py           # Dual Win32 RegisterHotKey + 35ms PTT GetAsyncKeyState watchdog
│   ├── languages.py                # 101+ World Languages catalog across 7 global regions
│   ├── main.py                     # Core desktop controller, IPC single-instance lock & lifecycle
│   └── text_injector.py            # Win32 CF_HTML + CF_UNICODETEXT clipboard-safe cursor injection
├── assets/                         # App icons and branding graphics
├── docs/
│   ├── SPEECH_PIPELINE_ALGORITHMS.md # Formal specification of gating, denoising, and polish invariants
│   ├── ARCHITECTURE.md             # Deep architectural design notes
│   └── screenshots/                # Live UI screenshots captured via isolated showcase runner
├── installer/
│   └── Gemini_Flow_Setup.cs        # C# Windows Setup Wizard source
├── scripts/
│   ├── setup_windows.ps1           # 1-Click automated Windows environment bootstrap
│   ├── download_models.py          # Faster-Whisper model downloader with integrity checks
│   ├── download_rnnoise_model.py   # GTCRN ONNX neural denoiser downloader & validator
│   ├── build.ps1                   # C# launcher & release archive builder
│   ├── build_single_exe.py         # Single-file self-extracting Windows executable builder
│   └── capture_live_showcase.py    # Isolated zero-secret live screenshot generator
├── tests/                          # Unit, integration, E2E, and WER verification suites (114 files)
├── .env.example                    # Clean environment template (zero secrets)
├── settings.example.json           # Clean configuration template (zero personal data)
├── requirements.txt                # Pinned minimum Python dependencies
├── run.bat / run.ps1               # 1-Click Command Prompt & PowerShell launchers
├── main.py / main_standalone.py    # Application entrypoints
├── CONTRIBUTING.md                 # Contribution workflow & security hygiene checklist
└── LICENSE                         # MIT License
```

---

## 🛠️ Tech Stack

- **[PyQt6](https://pypi.org/project/PyQt6/)** — Desktop UI framework powering the Obsidian/Alabaster Control Center, SVG icon renderer, `Ctrl+K` Command Palette, and Liquid Glass Floating HUD
- **[Groq Cloud API](https://console.groq.com/)** — Sub-250ms `whisper-large-v3-turbo` LPU speech transcription with `verbose_json` telemetry, plus `qwen/qwen3.8-27b` & `openai/gpt-oss-20b` fast text polish
- **[Google Gemini REST API](https://ai.google.dev/)** — `gemini-2.5-flash` & `gemini-3.5-flash-lite` multimodal audio/vision inference and structured text polish/commands
- **[Faster-Whisper & CTranslate2](https://github.com/SYSTRAN/faster-whisper)** — High-speed local INT8 CPU/GPU offline speech recognition (`small.en`, `base.en`, `tiny.en`)
- **[Moonshine Voice & ONNX Runtime](https://github.com/usefulsensors/moonshine)** — Ultra-low-compute on-device edge speech recognition
- **[Ollama](https://ollama.com/)** — Local offline LLM text polish (`qwen3:1.7b` with `think: false`, `gemma:2b`)
- **[SoundDevice, SoundFile & SciPy](https://pypi.org/project/sounddevice/)** — Low-latency WASAPI/PortAudio streaming, polyphase resampling, and 85 Hz Butterworth acoustic DSP
- **[Sherpa-ONNX](https://github.com/k2-fsa/sherpa-onnx)** — Optional GTCRN neural speech enhancement ONNX denoiser
- **[Pynput, PyWin32 & Pillow](https://pypi.org/project/pywin32/)** — Win32 kernel `RegisterHotKey`, `CF_HTML` clipboard formatting, DPAPI secret storage, and active-window Vision capture
- **[.NET Framework / C#](https://learn.microsoft.com/en-us/dotnet/csharp/)** — Native Windows host (`Launcher.cs`, `SingleFileHost.cs`) and Setup Wizard (`Gemini_Flow_Setup.cs`)

---

## 🧪 Verification & Testing

Gemini Flow includes **114 automated test modules** across `tests/` covering audio frontends, chunking, fast-fail routing, phonetic fidelity gates, Quick Text token shielding, direct text transformation, arrow-key navigation, Auto-Learner, Cost & Productivity tracking, Luxury UI components, and WER benchmarks.

```powershell
# 1. Verify syntax compilation across the entire codebase (CI check):
python -m compileall -q app/ tests/

# 2. Run Quick Text, text transformation, arrow navigation, cleanup/style/101-languages, and priority E2E suites:
python -m unittest tests/test_cleanup_style_vision_caret_languages.py tests/test_stt_fidelity_and_verbatim_controls.py tests/test_strict_verbatim_polish.py tests/test_6_priority_fixes_e2e.py tests/test_mic_test_and_audio_device_no_freeze.py tests/test_history_keyboard_navigation.py tests/test_multi_trigger_quick_text.py tests/test_ui_freeze_and_transform_fix.py tests/test_crash_white_screen_prevention.py -v

# 3. Verify 101+ curated world languages catalog:
python tests/test_multilingual_languages_catalog.py
```

*Note: All UI screenshots in `docs/screenshots/` are generated reproducibly with `python scripts/capture_live_showcase.py` inside an isolated temporary `%APPDATA%` directory with zero user data or live API keys.*

---

## 🤝 Contributing

Contributions are welcome! Follow these steps to contribute:

1. **Fork the Repository**: Click the **Fork** button on GitHub.
2. **Create a Feature Branch**: `git checkout -b feature/amazing-feature`
3. **Commit Your Changes**: `git commit -m "feat: add amazing feature"`
4. **Push to the Branch**: `git push origin feature/amazing-feature`
5. **Open a Pull Request**: Submit your PR on GitHub for review.

See [`CONTRIBUTING.md`](CONTRIBUTING.md) for local setup, verification commands, and security hygiene guidelines.

---

## 📄 License

This project is licensed under the **MIT License** — see the [`LICENSE`](LICENSE) file for details.

---

## 💖 Thank You for Exploring Gemini Flow!

Thank you for visiting and exploring **Gemini Flow**! Great engineering turns complex acoustic DSP, multi-provider failover, and local neural inference into an effortless experience that disappears behind a single keystroke. If you find this project helpful for your daily coding or writing workflows, please consider giving it a ⭐ **Star** on GitHub!

Feel free to connect or reach out:
- 🌐 **LinkedIn:** [sriniwas-awasthi](https://www.linkedin.com/in/sriniwas-awasthi/)
- 💻 **GitHub:** [@SriniwasAwasthi](https://github.com/SriniwasAwasthi)
- 📧 **Email:** [sriawasthi164@gmail.com](mailto:sriawasthi164@gmail.com)

<div align="center">
  <sub>Crafted with passion by <b>Sriniwas Awasthi</b> • Powered by Google Gemini AI, Groq LPU &amp; Faster-Whisper</sub>
</div>
