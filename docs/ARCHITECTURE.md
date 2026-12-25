# Gemini Flow — System Architecture Specification

## 1. Overview
Gemini Flow is an open-source, low-latency Windows 10/11 voice dictation and context-aware intelligence assistant. It combines sub-250ms cloud speech recognition (**Groq Whisper Large V3 Turbo**, **Google Gemini 2.5 Flash**, **Gemini 3.5 Flash-Lite**, **Deepgram Nova-3**) with **100% offline local inference** (**Faster-Whisper INT8**, **Moonshine ONNX**, **GTCRN Neural Denoiser**, **Ollama Qwen 3 1.7B**, and **AIPolishBrain**), presented inside a streamlined **7-tab Obsidian Dark & Alabaster Light Luxury UI** and a compact **`36×36` / `156×40` Liquid Glass Floating HUD**.

```mermaid
flowchart TD
    subgraph Capture ["1. Audio Capture & Acoustic DSP"]
        HW["Microphone Hardware (MMDevice / USB / BT / Array)"] -->|"Native Rate 44.1k/48k"| PA["PortAudio / sounddevice"]
        PA -->|"Lock-Free Queue"| RS["Polyphase Resampler (16 kHz Mono Float32)"]
        RS -->|"SNR-Aware DSP"| DSP["85 Hz Butterworth HPF + GTCRN ONNX / Wiener + Dynamic RMS Gate"]
        DSP -->|"Continuous PCM16 Spooler (600s Cap)"| VAD["Silero VAD (0.18 Threshold, 600ms Silence, 450ms Pad)"]
    end

    subgraph Router ["2. Multi-Provider ASR Routing & Chunking"]
        VAD -->|"Active Screen Snapshot (If Enabled & Safe)"| V["VisionEngine + Gemini 2.5 Flash"]
        VAD -->|"Model-Adaptive Streaming Chunks"| TR["UnifiedTranscriptionEngine"]
        TR -->|"Cloud LPU"| GQ["Groq Whisper Large V3 Turbo"]
        TR -->|"Cloud Multimodal"| GM["Gemini 2.5 Flash / 3.5 Flash-Lite"]
        TR -->|"Edge ONNX"| MN["Moonshine ONNX"]
        TR -->|"400/401/403 Fast-Fail or 429 Cooldown"| FW["Offline Faster-Whisper INT8 (small.en/base.en/tiny.en)"]
        GQ & GM -->|"Segment Telemetry & Echo Filter"| REC["CumulativeContextReconciler"]
        MN & FW --> REC
    end

    subgraph Polish ["3. 8-Stage Universal Pipeline & Fidelity Gate"]
        V & REC --> T2S["Tier-2 Quick Text Shield (__SNIPPET_PLACEHOLDER_i__)"]
        T2S -->|"Cloud Strict-Verbatim / Ollama Qwen 3 / AIPolishBrain"| POL["12-Tense Grammar, Backtracking & Restart Collapse"]
        POL --> FG{"Copy-Editor Fidelity Gate (Len <=15%, Edits <=25%)"}
        FG -->|"Pass / Fallback"| UP["UniversalPipeline Steps 0-8 (Quick Text, Dictionary, VocabEngine, Phonetic Rescue, Style)"]
    end

    subgraph Delivery ["4. Win32 Delivery & Passive Auto-Learner"]
        UP --> CG["Win32 Caret Context & Password Field Guard"]
        CG --> TI["TextInjector (Dual CF_HTML + CF_UNICODETEXT Paste)"]
        TI --> ACT["Active Windows Application Cursor"]
        TI --> AL["Stopword-Safe Passive Auto-Learner + Shift+Alt+Z Undo"]
    end
```

---

## 2. Audio Capture, Hardware Detection & Acoustic DSP
1. **Smart Hardware Detection (`app/audio/device_detector.py`)**: Queries Windows Core Audio (`MMDeviceAPI`), Registry capture endpoints, Bluetooth Class-of-Device metadata, and USB PnP descriptors off the GUI thread using explicit 64-bit Win32 `ctypes` signatures.
2. **Hardware Ingestion & Producer-Consumer Buffer (`app/audio_recorder.py`)**:
   - Captures audio at the device's native sample rate and downsamples to 16 kHz mono float32 via `scipy.signal.resample_poly`.
   - Callback enqueues frames into a thread-safe queue while a background writer spools continuous PCM16 WAV frames to disk (`%LOCALAPPDATA%\GeminiFlow\recordings\`).
   - Enforces a strict **600-second (10-minute)** recording safety cap.
3. **SNR-Aware Acoustic DSP (`app/audio/noise_suppressor.py`)**:
   - Optional **85 Hz 4th-order Butterworth high-pass filter** removes 50/60 Hz hum and ceiling-fan motor rumble.
   - Evaluates 20 ms frame RMS percentiles (`90th` vs `10th`) to bypass heavy denoising on clean studio microphones (`SNR >= 22 dB`) and engage **GTCRN ONNX** or spectral Wiener suppression on noisy inputs.
   - Supports optional **Dynamic RMS Noise Gate** and **Whisper Mode** (`+10.5 dB` soft-saturating `tanh` limiter).

---

## 3. Global Hotkey & Floating HUD Architecture
- **Dual Hotkey Engine (`app/hotkey_manager.py`)**: Combines Win32 `RegisterHotKey` / `pynput` listeners with a **35ms `GetAsyncKeyState` kernel watchdog** for instant Push-to-Talk key-release detection and blocks assignment of reserved Windows system shortcuts (`Win+L`, `Alt+F4`, `Win+Tab`, etc.).
- **Liquid Glass Floating HUD (`app/ui/floating_hud.py`)**: Renders a `36×36` idle glass drop that expands into a `156×40` pill with Cancel (`×`), 15-bar live speech waveform, and Send (`↑`) / Stop (`■`) controls without stealing foreground focus.

---

## 4. Multi-Provider Routing & Offline Resilience
- **Primary Cloud & Local Engines (`app/router/model_router.py`, `app/transcription/engine.py`)**:
  - `groq-whisper-turbo`: Sub-250ms Groq LPU (`verbose_json` segment gating, prompt-bias echo filtering, automatic HTTP `429` RPD cooldown).
  - `gemini-2.5-flash` & `gemini-3.5-flash-lite`: Multimodal speech/vision transcription and structured commands.
  - `offline-whisper`: Embedded Faster-Whisper INT8 (`small.en`, `base.en`, `tiny.en`) for 100% local execution.
  - `moonshine-onnx`: Sub-100ms edge speech engine (`models/moonshine/`), rescuing via Offline Whisper AI if weights are missing.
  - `ollama-qwen3`: Local Ollama text polish (`qwen3:1.7b` with `think: false`) paired with Faster-Whisper ASR.
- **Fast-Fail Isolation**: HTTP `400`, `401`, or `403` authentication errors fast-fail immediately to Offline Whisper AI without wasting timeout budgets on secondary cloud models with invalid keys.

---

## 5. 8-Stage Post-Processing, Quick Text & Fidelity Gate
1. **Quick Text Token Shielding (`VoiceTriggerExpander`)**: Expands multiline templates, links, and snippets cleanly at Step 0 and shields them inside sentinel placeholders (`__PIPELINE_SNIP_<idx>__` / `__SNIPPET_PLACEHOLDER_<idx>__`) through Tier-2 LLM polish and Steps 1–8.
2. **Deterministic Cleanup & 12-Tense Grammar (`AIPolishBrain`)**: Strips hesitation fillers, collapses connector-joined false-start restarts, resolves explicit compound self-corrections (`no, wait`, `or actually`, `I mean`), fixes subject-verb/demonstrative agreement across all 12 tenses, and formats ordinal lists into bullet points.
3. **Copy-Editor Fidelity Gate (`app/intelligence/post_processing.py`)**: Enforces $\le 15\%$ length variance, $\le 25\%$ token edit distance, preserved numbers/URLs, and protected-vocabulary phonetic allowances before pasting.
4. **Stopword-Safe Auto-Learner (`app/vocabulary/auto_learner.py`)**: Watches post-paste keyboard edits with password-field guards and rejects English stopwords, keystroke fragments, and OS usernames (`is_valid_learning_candidate`).

---

## 6. Centralized 16 Voice Commands Registry (`app/commands.py`)
Commands trigger only when matched at the **start** of dictation or applied to highlighted text (`Alt + T`):
1. `Professionalize`
2. `Make Casual`
3. `Create AI Prompt`
4. `Summarize / TLDR`
5. `Fix Grammar`
6. `Shorten / Concise`
7. `Expand / Elaborate`
8. `Explain Simply`
9. `Translate`
10. `Create Email`
11. `Create GitHub Issue`
12. `Create GitHub PR Description`
13. `Create Task List`
14. `Generate Code`
15. `Format as Table`
16. `Polish & Rewrite`

---

## 7. Security, Privacy & Clean-PC Packaging
- **DPAPI Credential Encryption (`app/security/security_manager.py`)**: Encrypts API keys locally via Windows DPAPI; redacts secrets automatically from logs.
- **Vision & Caret Privacy Guards (`app/intelligence/vision_engine.py`, `caret_context_reader.py`)**: Skips screen capture over password managers, banking windows, Incognito/InPrivate tabs, and user-defined blocklist keywords; blocks dictation in Win32 password fields.
- **Clean-PC Distribution (`scripts/setup_windows.ps1`, `scripts/build.ps1`, `Launcher.cs`, `installer/Gemini_Flow_Setup.cs`)**: Supports both 1-click `.venv` setup (`run.bat` / `run.ps1`) and native C# Windows host + Setup Wizard packaging (`dist/Gemini_Flow.exe`, `dist/Gemini_Flow_Setup_Full.exe`).
