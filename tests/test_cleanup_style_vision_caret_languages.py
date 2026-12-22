"""
End-to-end verification tests for:
1. Smart Auto Cleanup (auto, none, light, medium) & Writing Styles (auto, formal, casual, very_casual, excited)
2. Vision-Guided Voice & Context Intelligence (VisionEngine, Extra Privacy Blocklist,
   Windows Caret Context & Password Field Guard, Passive Auto-Learning Dictionary)
3. All 101 Spoken Language Selections across ConfigManager, Languages catalog,
   UnifiedTranscriptionEngine (Gemini, Groq, Deepgram, Whisper), AIPolishBrain, and UniversalPipeline.
"""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from faster_whisper.tokenizer import _LANGUAGE_CODES as FW_LANG_CODES

from app.config import ConfigManager
from app.languages import (
    LANGUAGES_DB,
    format_language_prompt_instruction,
    is_language_supported_by_backend,
)
from app.intelligence.app_intelligence import AutoCleanupRouter
from app.intelligence.ai_polish_brain import AIPolishBrain
from app.intelligence.caret_context_reader import CaretContextReader, CaretContext
from app.intelligence.vision_engine import VisionEngine
from app.transcription.universal_pipeline import UniversalPipeline
from app.transcription.engine import UnifiedTranscriptionEngine, WHISPER_INITIAL_PROMPT
from app.transcription.deepgram_provider import DeepgramProvider
from app.vocabulary.auto_learner import AutoLearner


class _StubConfig:
    def __init__(self, initial=None):
        self.data = {
            "cleanup_level": "auto",
            "writing_style": "auto",
            "caret_context_enabled": True,
            "vision_guided_enabled": False,
            "vision_privacy_blocklist": [],
            "auto_learn_enabled": True,
            "selected_languages": ["English"],
            "asr_provider": "auto",
            "model_name": "groq-whisper-turbo",
            "api_key": "",
            "groq_api_key": "",
            "mode_preset": "quick_grammar",
            "snippets": [],
            "dictionary": [],
            "custom_vocabulary": [],
        }
        if initial:
            self.data.update(initial)

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value, save=True):
        self.data[key] = value

    def get_cleanup_level(self):
        return self.data.get("cleanup_level", "auto")

    def get_writing_style(self):
        return self.data.get("writing_style", "auto")

    def get_selected_languages(self):
        return list(self.data.get("selected_languages", ["English"]))

    def set_selected_languages(self, langs):
        self.data["selected_languages"] = list(langs) if langs else ["English"]

    def get_primary_language_code(self):
        cfg = ConfigManager.__new__(ConfigManager)
        cfg.config = self.data
        return ConfigManager.get_primary_language_code(cfg)

    def get_asr_provider(self):
        return self.data.get("asr_provider", "auto")

    def get_api_key(self):
        return self.data.get("api_key", "")

    def get_groq_api_key(self):
        return self.data.get("groq_api_key", "")

    def get_snippets(self):
        return list(self.data.get("snippets", []))

    def get_dictionary(self):
        return list(self.data.get("dictionary", []))


class TestCleanupAndWritingStyles(unittest.TestCase):
    def test_all_cleanup_modes_and_writing_styles_in_router_and_pipeline(self):
        sample = "um yesterday i go to the meeting and talked with the team."
        for mode in ("auto", "none", "light", "medium"):
            for style in ("auto", "formal", "casual", "very_casual", "excited"):
                lvl, resolved_style, adj, _ = AutoCleanupRouter.decide(
                    sample,
                    app_name="Notepad",
                    app_category="general",
                    configured_cleanup=mode,
                    configured_style=style,
                )
                if mode != "auto":
                    self.assertEqual(lvl, mode)
                if style != "auto":
                    self.assertEqual(resolved_style, style)

                cfg = _StubConfig({"cleanup_level": mode, "writing_style": style})
                pipe = UniversalPipeline(cfg)
                out = pipe.process(
                    raw_text=adj,
                    mode="quick_grammar",
                    language="en",
                    cleanup_level=lvl,
                    app_name="Notepad",
                    app_category="general",
                    auto_routed=(mode == "auto"),
                    writing_style=resolved_style,
                )
                if mode == "none":
                    # Verbatim preserves exact spoken filler 'um' and original verb 'go'
                    self.assertIn("um", out.lower())
                    self.assertIn("go", out.lower())
                else:
                    self.assertNotIn("um ", out.lower())
                    if style == "excited":
                        self.assertTrue(out.endswith("!"), f"Expected '!' for excited, got: {out!r}")
                    elif style in ("casual", "very_casual"):
                        self.assertFalse(out.endswith("."), f"Expected no trailing '.' for {style}, got: {out!r}")
                    elif style == "formal":
                        self.assertTrue(out.endswith("."), f"Expected '.' for formal, got: {out!r}")

    def test_casual_strips_period_on_multi_sentence_non_chat_up_to_10(self):
        cfg = _StubConfig({"cleanup_level": "light", "writing_style": "casual"})
        pipe = UniversalPipeline(cfg)
        out = pipe.process(
            raw_text="First sentence is done. Second sentence is ready.",
            mode="quick_grammar",
            language="en",
            cleanup_level="light",
            app_name="Notepad",
            app_category="general",
            writing_style="casual",
        )
        self.assertFalse(out.endswith("."), f"Casual should omit trailing period in Notepad too: {out!r}")


class TestVisionAndContextIntelligence(unittest.TestCase):
    def test_vision_blocklist_handles_both_list_and_string(self):
        sens_str, reason_str = VisionEngine.is_sensitive_window(
            window_title="My Secret-Doc Notes",
            process_name="notepad.exe",
            extra_blocklist="chase, secret-doc, slack-dm",
        )
        self.assertTrue(sens_str)
        self.assertIn("secret-doc", reason_str.lower())

        # Ensure string blocklist doesn't match unrelated windows character-by-character!
        not_sens, _ = VisionEngine.is_sensitive_window(
            window_title="Readme",
            process_name="notepad.exe",
            extra_blocklist="chase, fidelity",
        )
        self.assertFalse(not_sens)

    def test_caret_context_leading_space_inside_quotes_and_parens(self):
        with patch.object(CaretContextReader, "get_focused_control", return_value=(100, "Edit")), \
             patch.object(CaretContextReader, "is_password_field", return_value=False), \
             patch("app.intelligence.caret_context_reader._send_message_timeout") as mock_smt:
            # Simulate EM_GETSEL (caret_pos=8), WM_GETTEXTLENGTH (8), WM_GETTEXT ('prompt("')
            def _smt_side(hwnd, msg, wparam=0, lparam=0, timeout_ms=40):
                if msg == 0x00B0:  # EM_GETSEL
                    import ctypes
                    ctypes.cast(wparam, ctypes.POINTER(ctypes.c_ulong))[0] = 8
                    return 1
                if msg == 0x000E:  # WM_GETTEXTLENGTH
                    return 8
                if msg == 0x000D:  # WM_GETTEXT
                    lparam.value = 'prompt("'
                    return 8
                return 0

            mock_smt.side_effect = _smt_side
            ctx = CaretContextReader.get_context()
            self.assertFalse(ctx.is_password)
            self.assertTrue(ctx.is_within_quotes)
            self.assertFalse(ctx.should_capitalize)
            self.assertFalse(ctx.needs_leading_space)

    def test_caret_context_enabled_gate_in_main(self):
        from app.main import GeminiFlowApp

        app = GeminiFlowApp.__new__(GeminiFlowApp)
        app.config = _StubConfig({"caret_context_enabled": False, "enable_marathon_streaming": False})
        app.text_injector = MagicMock()
        app.hotkey_mgr = MagicMock()
        app.recorder = MagicMock()
        app.recorder.is_recording = False
        app.recorder.start_recording.return_value = True
        app.hud = MagicMock()
        app.tray = MagicMock()
        app._streaming_consumer_done = MagicMock()
        app._streaming_tail_done = MagicMock()
        app._context_reconciler = MagicMock()
        app._capture_lifecycle_lock = None
        app.is_busy_processing = False

        # Even if CaretContextReader.is_password_field() would return True,
        # disabling caret_context_enabled bypasses it and allows recording!
        with patch("app.intelligence.caret_context_reader.CaretContextReader.is_password_field", return_value=True) as mock_pwd, \
             patch("threading.Thread"):
            app.on_start_speech()
            mock_pwd.assert_not_called()
            app.recorder.start_recording.assert_called_once()

    def test_vision_preserves_multilingual_prompt_instruction(self):
        cfg = _StubConfig({"selected_languages": ["Hindi", "Marathi"], "api_key": "AIza_TEST_KEY"})
        eng = UnifiedTranscriptionEngine(api_key="AIza_TEST_KEY", config_manager=cfg)
        captured = {}

        def _fake_single(model, wav_bytes, system_instruction, duration=None, image_b64=None, decode_mode="auto"):
            captured["sys"] = system_instruction
            from app.transcription.contract import Transcript
            return Transcript(text="नमस्ते", segments=[], audio_seconds=1.0, covered_seconds=1.0, model=model, success=True)

        with patch.object(eng, "_transcribe_single_gemini", side_effect=_fake_single):
            res = eng._transcribe_gemini(
                model="gemini-2.5-flash",
                wav_bytes=b"RIFF" + b"\x00" * 1000,
                duration=1.0,
                system_instruction="Base prompt",
                language=None,
                image_b64="ZmFrZQ==",
            )
            self.assertTrue(res.success)
            self.assertIn("Hindi", captured["sys"])
            self.assertIn("Marathi", captured["sys"])

    def test_vision_and_context_card_moved_from_ai_dictation_to_audio_device(self):
        import app.config as app_cfg
        from PyQt6.QtWidgets import QApplication, QFrame, QWidget
        from app.ui.settings_dialog import SettingsDialog
        from app.gemini_engine import GeminiEngine
        from app.text_injector import TextInjector

        qapp = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_cfg = Path(tmpdir) / "config.json"
            tmp_hist = Path(tmpdir) / "history.json"
            with patch.object(app_cfg, "CONFIG_FILE", tmp_cfg), \
                 patch.object(app_cfg, "HISTORY_FILE", tmp_hist):
                cfg = ConfigManager()
                ge = GeminiEngine(api_key="")
                ti = TextInjector()
                dlg = SettingsDialog(cfg, ge, ti)
                try:
                    self.assertEqual(dlg.tabs.count(), 7)
                    tab_names = [dlg.tabs.tabText(i) for i in range(dlg.tabs.count())]
                    self.assertNotIn("AI Dictation", tab_names)
                    self.assertNotIn("Cost_Productivity", tab_names)
                    self.assertFalse(hasattr(dlg, "cleanup_level_combo"))
                    self.assertFalse(hasattr(dlg, "writing_style_combo"))

                    audio_tab = dlg.tabs.widget(6)
                    self.assertEqual(dlg.tabs.tabText(6), "Audio Device")

                    # Placed in Audio Device between micCard and dspCard
                    audio_child = audio_tab.findChild(QWidget, "audioScrollChild")
                    self.assertIsNotNone(audio_child)
                    audio_layout = audio_child.layout()
                    card_names = [
                        audio_layout.itemAt(i).widget().objectName()
                        for i in range(audio_layout.count())
                        if audio_layout.itemAt(i).widget() is not None
                    ]
                    self.assertIn("micCard", card_names)
                    self.assertIn("contextIntelligenceCard", card_names)
                    self.assertIn("dspCard", card_names)
                    self.assertEqual(card_names.index("micCard") + 1, card_names.index("contextIntelligenceCard"))
                    self.assertEqual(card_names.index("contextIntelligenceCard") + 1, card_names.index("dspCard"))

                    # Toggle, blocklist, save, and reload persistence work seamlessly
                    dlg.cb_vision_guided.setChecked(True)
                    dlg.vision_blocklist_input.setText("chase, secret-doc")
                    dlg.cb_caret_context.setChecked(False)
                    dlg.cb_auto_learner.setChecked(False)
                    dlg._save_settings()

                    self.assertTrue(cfg.get("vision_guided_enabled"))
                    self.assertEqual(cfg.get("vision_privacy_blocklist"), ["chase", "secret-doc"])
                    self.assertFalse(cfg.get("caret_context_enabled"))
                    self.assertFalse(cfg.get("auto_learn_enabled"))

                    dlg._load_values(defer_heavy_tabs=True)
                    self.assertTrue(dlg.cb_vision_guided.isChecked())
                    self.assertFalse(dlg.vision_privacy_notice.isHidden())
                    self.assertEqual(dlg.vision_blocklist_input.text(), "chase, secret-doc")
                    self.assertFalse(dlg.cb_caret_context.isChecked())
                    self.assertFalse(dlg.cb_auto_learner.isChecked())
                finally:
                    dlg.close()


class TestAllSpokenLanguages(unittest.TestCase):
    def test_every_catalog_language_resolves_across_config_and_engines(self):
        for lang in LANGUAGES_DB:
            # 1. Config resolution by name and by code
            for sel in ([lang.name], [lang.code]):
                cfg = _StubConfig({"selected_languages": sel})
                self.assertEqual(cfg.get_primary_language_code(), lang.code, f"Failed primary code for {sel}")

                eng = UnifiedTranscriptionEngine(config_manager=cfg)
                resolved = eng._resolve_single_language_code(lang.code)
                expected_whisper = "jw" if lang.code == "jv" else lang.code.split("-")[0].lower()
                self.assertEqual(resolved, expected_whisper, f"Bad Whisper code for {lang.code}")
                self.assertIn(resolved, FW_LANG_CODES, f"Whisper code {resolved!r} for {lang.name} missing from faster-whisper!")

                # 2. Whisper prompt must NOT inject English boilerplate for non-English languages
                w_prompt = eng._build_whisper_prompt(language=lang.code)
                if lang.code != "en":
                    self.assertNotIn(
                        "grammatically correct English dictation",
                        w_prompt,
                        f"English boilerplate leaked into Whisper prompt for {lang.name}",
                    )
                    if lang.sample_hints:
                        self.assertIn(lang.native_name, w_prompt)

            # 3. Language prompt formatting
            instr = format_language_prompt_instruction([lang.name])
            self.assertTrue(instr)
            if lang.code != "en":
                self.assertIn(lang.name, instr)
                self.assertIn(lang.native_name, instr)

    def test_deepgram_zh_cn_zh_tw_and_auto_upgrade(self):
        dg = DeepgramProvider(api_key="dg_test")
        with patch.object(dg.session, "post") as mock_post:
            mock_resp = MagicMock()
            mock_resp.status_code = 200
            mock_resp.json.return_value = {"results": {"channels": [{"alternatives": [{"transcript": "你好", "confidence": 0.99, "words": []}]}]}}
            mock_post.return_value = mock_resp
            dg.transcribe(b"RIFF" + b"\x00" * 500, language="zh-TW")
            called_params = mock_post.call_args.kwargs["params"]
            self.assertEqual(called_params["language"], "zh-TW")

        # Auto provider with Deepgram selected upgrades unsupported language (e.g. Marathi)
        from app.main import GeminiFlowApp
        app = GeminiFlowApp.__new__(GeminiFlowApp)
        app.config = _StubConfig({
            "asr_provider": "auto",
            "model_name": "deepgram-nova-3",
            "selected_languages": ["Marathi"],
            "groq_api_key": "gsk_test",
        })
        self.assertEqual(app._resolve_active_asr_model(), "groq-whisper-turbo")

        # Default groq-whisper-turbo without groq_api_key routes to gemini-2.5-flash when Gemini key is present
        app.config = _StubConfig({
            "asr_provider": "auto",
            "model_name": "groq-whisper-turbo",
            "selected_languages": ["Marathi"],
            "api_key": "AIza_test",
            "groq_api_key": "",
        })
        self.assertEqual(app._resolve_active_asr_model(), "gemini-2.5-flash")

        # Verbatim / None cleanup_level emits raw literal system instruction
        app.config = _StubConfig({"cleanup_level": "none", "selected_languages": ["English"]})
        instr_none = app._get_language_system_instruction()
        self.assertIn("literal, word-for-word", instr_none)

    def test_text_injector_respects_verbatim_none_in_chat(self):
        from app.text_injector import TextInjector
        ti = TextInjector()
        fake_cfg = _StubConfig({"cleanup_level": "none", "writing_style": "auto"})
        with patch("app.config.ConfigManager.get_instance", return_value=fake_cfg):
            res = ti.apply_contextual_formatting("Um I went there.", context={"category": "chat"})
            self.assertEqual(res, "Um I went there.")

    def test_non_english_words_not_corrupted_by_english_polish(self):
        # Portuguese "um" must survive AIPolishBrain.polish_speech when language="pt"
        pt_in = "Eu tenho um livro e um amigo."
        self.assertEqual(AIPolishBrain.polish_speech(pt_in, cleanup_level="light", language="pt"), pt_in)

        # German "um" and "so" must survive AIPolishBrain + UniversalPipeline when language="de"
        de_in = "Um zehn Uhr gehen wir so los."
        self.assertEqual(AIPolishBrain.polish_speech(de_in, cleanup_level="light", language="de"), de_in)
        pipe = UniversalPipeline(_StubConfig({"cleanup_level": "light", "writing_style": "formal"}))
        self.assertEqual(pipe.process(de_in, mode="quick_grammar", language="de", cleanup_level="light"), de_in)

        # Multi-language (language=None) must not apply English-only clause punctuation
        ml_in = "How many books do we have"
        ml_out = pipe.process(ml_in, mode="quick_grammar", language=None, cleanup_level="light")
        self.assertFalse(ml_out.endswith("?"), f"English interrogative punctuation leaked into language=None: {ml_out!r}")

    def test_smart_auto_cleanup_and_adaptive_style_end_to_end(self):
        from app.main import GeminiFlowApp
        from app.text_injector import TextInjector
        from app.transcription.contract import Transcript
        from app.intelligence.app_intelligence import AppContext

        ti = TextInjector()
        fake_cfg = _StubConfig({"cleanup_level": "none", "writing_style": "excited"})

        # 1. Cleanup Mode = Verbatim / None overrides ANY writing_style (auto, formal, casual, very_casual, excited)
        for style in ("auto", "formal", "casual", "very_casual", "excited"):
            fake_cfg.data["writing_style"] = style
            pipe = UniversalPipeline(fake_cfg)
            raw_in = "Um we should ship today."
            out = pipe.process(
                raw_in,
                mode="quick_grammar",
                language="en",
                cleanup_level="none",
                app_name="WhatsApp",
                app_category="chat",
                writing_style=style,
            )
            self.assertEqual(out, raw_in, f"Verbatim/None mutated text under writing_style={style}: {out!r}")
            with patch("app.config.ConfigManager.get_instance", return_value=fake_cfg):
                pasted = ti.apply_contextual_formatting(out, context={"category": "chat", "app_name": "WhatsApp"}, writing_style=style)
                self.assertEqual(pasted, raw_in, f"TextInjector mutated Verbatim/None text under writing_style={style}: {pasted!r}")

        # 2. Spoken override 'Exact words:' in Auto mode keeps verbatim words, restarts, and punctuation even in chat apps
        lvl, st, adj, reason = AutoCleanupRouter.decide(
            "Exact words: Um no, wait, keep this literal.",
            app_name="WhatsApp",
            app_category="chat",
            configured_cleanup="auto",
            configured_style="auto",
        )
        self.assertEqual(lvl, "none")
        self.assertEqual(reason, "spoken_verbatim_override")
        pipe_auto = UniversalPipeline(_StubConfig({"cleanup_level": "auto", "writing_style": "auto"}))
        out_exact = pipe_auto.process(
            adj,
            mode="quick_grammar",
            language="en",
            cleanup_level=lvl,
            app_name="WhatsApp",
            app_category="chat",
            auto_routed=True,
            writing_style=st,
        )
        self.assertEqual(out_exact, "Um no, wait, keep this literal.")
        self.assertEqual(
            ti.apply_contextual_formatting(
                out_exact,
                context={"category": "chat", "app_name": "WhatsApp"},
                writing_style=st,
                cleanup_level=lvl,
            ),
            "Um no, wait, keep this literal.",
        )

        # 3. Spoken override 'Polish this:' in chat resolves ('medium', 'formal') and GeminiFlowApp preserves period through TextInjector.paste_text
        pasted_capture = []
        app = GeminiFlowApp.__new__(GeminiFlowApp)
        app.config = _StubConfig({"cleanup_level": "auto", "writing_style": "auto", "asr_provider": "auto", "model_name": "gemini-2.5-flash", "api_key": "", "groq_api_key": "", "auto_learn_enabled": False})
        app.config.get_offline_fallback_enabled = lambda: False
        app.config.add_history_entry = lambda **kw: None
        app._is_cancelled = False
        app._timed_out_sessions = set()
        app._active_screen_b64 = None
        app._active_caret_context = None
        app.hud = MagicMock()
        app.tray = MagicMock()
        app.settings_dialog = None
        app.hotkey_mgr = MagicMock()
        app.recorder = MagicMock()
        app.recorder.rolling_chunks_were_emitted.return_value = False
        app.recorder.get_last_vad_speech_seconds.return_value = None
        app.recorder.get_last_untrimmed_wav_bytes.return_value = None
        app.voice_cmd_engine = MagicMock()
        app.voice_cmd_engine.find_command.return_value = None

        app.text_injector = TextInjector()
        app.text_injector.last_target_hwnd = 12345
        app.text_injector.get_target_app_name = lambda: "WhatsApp"
        app.text_injector.get_target_window_title = lambda: "WhatsApp"
        app.text_injector.get_foreground_context = lambda: {"category": "chat", "app_name": "WhatsApp", "window_title": "WhatsApp"}
        def _fake_paste(text, restore_clipboard=False, leave_in_clipboard=None, writing_style=None, cleanup_level=None):
            formatted = app.text_injector.apply_contextual_formatting(
                text,
                context={"category": "chat", "app_name": "WhatsApp"},
                writing_style=writing_style or "auto",
                cleanup_level=cleanup_level,
            )
            pasted_capture.append((formatted, writing_style, cleanup_level))
            return True
        app.text_injector.paste_text = _fake_paste

        emitted = []
        app.signals = MagicMock()
        app.signals.finished = MagicMock()
        app.signals.finished.emit = lambda *args: emitted.append(args)

        app.transcription_engine = MagicMock()
        app.transcription_engine.transcribe.return_value = Transcript(
            text="Polish this: um hello team please ship today",
            segments=[],
            audio_seconds=1.5,
            covered_seconds=1.5,
            model="gemini-2.5-flash",
            warnings=[],
            success=True,
        )

        with patch("app.intelligence.app_intelligence.AppIntelligenceManager.get_active_app_context", return_value=AppContext(app_name="WhatsApp", category="chat", preferred_model="gemini-2.5-flash", tone_directive="Casual", formatting_directive="Chat")):
            app._process_speech_worker("dummy.wav", b"RIFF" + b"\x00" * 600, 1.5)

        self.assertEqual(len(emitted), 1)
        self.assertTrue(emitted[0][0])
        self.assertEqual(emitted[0][1], "Hello, team please ship today.")
        with patch("app.config.ConfigManager.get_instance", return_value=app.config):
            app._on_transcription_finished(*emitted[0])
        self.assertEqual(pasted_capture[-1], ("Hello, team please ship today.", "formal", "medium"))

        # 4. System instruction adapts to writing_style when cleanup != 'none'
        for st_name, expected_frag in (
            ("formal", "formal, complete grammar"),
            ("casual", "relaxed conversational"),
            ("very_casual", "very casual"),
            ("excited", "energetic tone"),
        ):
            app.config.data["cleanup_level"] = "light"
            app.config.data["writing_style"] = st_name
            instr = app._get_language_system_instruction()
            self.assertIn(expected_frag, instr, f"Style instruction missing for {st_name}: {instr}")

        # 5. Excited, very_casual, and casual end-to-end formatting consistency
        for st_name, cat, app_nm, sample, expected in (
            ("excited", "general", "Notepad", "We shipped the release.", "We shipped the release!"),
            ("very_casual", "email", "Gmail", "Sounds good. We can ship tomorrow.", "Sounds good. We can ship tomorrow"),
            ("casual", "email", "Gmail", "Are you ready?", "Are you ready?"),
            ("formal", "chat", "WhatsApp", "Please review the pull request.", "Please review the pull request."),
        ):
            cfg_s = _StubConfig({"cleanup_level": "medium", "writing_style": st_name})
            p_s = UniversalPipeline(cfg_s)
            out_s = p_s.process(sample, mode="quick_grammar", language="en", cleanup_level="medium", app_name=app_nm, app_category=cat, writing_style=st_name)
            with patch("app.config.ConfigManager.get_instance", return_value=cfg_s):
                pasted_s = ti.apply_contextual_formatting(out_s, context={"category": cat, "app_name": app_nm}, writing_style=st_name, cleanup_level="medium")
            self.assertEqual(pasted_s, expected, f"Style={st_name} in {app_nm}: got {pasted_s!r} instead of {expected!r}")

        # 6. Zero-config backend automatic switching (without any UI exposure or manual config changes)
        zero_cfg = _StubConfig({"cleanup_level": "auto", "writing_style": "auto", "asr_provider": "auto", "model_name": "gemini-2.5-flash", "api_key": "", "groq_api_key": "", "auto_learn_enabled": False})
        zero_cfg.get_offline_fallback_enabled = lambda: False
        zero_cfg.add_history_entry = lambda **kw: None
        app.config = zero_cfg
        for ctx_app, ctx_cat, spoken, exp_txt, exp_style, exp_lvl in (
            ("WhatsApp", "chat", "um see you at five", "See you at five", "casual", "light"),
            ("WhatsApp", "chat", "we launched the update!", "We launched the update!", "excited", "light"),
            ("Gmail", "email", "um please review the quarterly report before tomorrow afternoon.", "Please review the quarterly report before tomorrow afternoon.", "formal", "medium"),
            ("VS Code", "dev", "get_user_profile", "get_user_profile", "code", "none"),
        ):
            emitted.clear()
            pasted_capture.clear()
            app.text_injector.get_target_app_name = lambda _a=ctx_app: _a
            app.text_injector.get_target_window_title = lambda _a=ctx_app: _a
            app.text_injector.get_foreground_context = lambda _a=ctx_app, _c=ctx_cat: {"category": _c, "app_name": _a, "window_title": _a}
            def _fake_auto_paste(text, restore_clipboard=False, leave_in_clipboard=None, writing_style=None, cleanup_level=None, _c=ctx_cat, _a=ctx_app):
                formatted = app.text_injector.apply_contextual_formatting(
                    text,
                    context={"category": _c, "app_name": _a},
                    writing_style=writing_style or "auto",
                    cleanup_level=cleanup_level,
                )
                pasted_capture.append((formatted, writing_style, cleanup_level))
                return True
            app.text_injector.paste_text = _fake_auto_paste
            app.transcription_engine.transcribe.return_value = Transcript(
                text=spoken, segments=[], audio_seconds=1.2, covered_seconds=1.2, model="gemini-2.5-flash", warnings=[], success=True
            )
            with patch("app.intelligence.app_intelligence.AppIntelligenceManager.get_active_app_context", return_value=AppContext(app_name=ctx_app, category=ctx_cat, preferred_model="gemini-2.5-flash", tone_directive="Auto", formatting_directive="Auto")):
                app._process_speech_worker("dummy.wav", b"RIFF" + b"\x00" * 600, 1.2)
            with patch("app.config.ConfigManager.get_instance", return_value=zero_cfg):
                app._on_transcription_finished(*emitted[0])
            self.assertEqual(pasted_capture[-1], (exp_txt, exp_style, exp_lvl), f"Zero-config failed in {ctx_app}: {pasted_capture[-1]}")

    def test_audio_device_language_selection_all_101_dictation_end_to_end(self):
        from PyQt6.QtWidgets import QApplication
        from PyQt6.QtCore import Qt
        from tests.e2e.e2e_helpers import IsolatedWorkspace
        from app.ui.settings_dialog import SettingsDialog
        from app.main import GeminiFlowApp
        from app.text_injector import TextInjector
        from app.transcription.contract import Transcript
        from app.intelligence.app_intelligence import AppContext
        from app.audio_recorder import AudioRecorder

        qapp = QApplication.instance() or QApplication([])

        with IsolatedWorkspace(clear_env_keys=True) as ws, \
             patch.object(AudioRecorder, "get_audio_environment_status", return_value={"connection_status": "internal_only", "recommended_device": None, "devices": []}):
                cfg = ws.create_config({
                    "asr_provider": "auto",
                    "model_name": "gemini-2.5-flash",
                    "groq_api_key": "gsk_test",
                    "api_key": "AIza_test",
                    "deepgram_api_key": "dg_test",
                    "cleanup_level": "light",
                    "writing_style": "auto",
                })

                ge = MagicMock()
                ti = TextInjector()
                dlg = SettingsDialog(cfg, ge, ti)
                try:
                    # Locate and open Audio Device tab
                    audio_idx = next(i for i in range(dlg.tabs.count()) if "audio" in dlg.tabs.tabText(i).lower())
                    dlg.tabs.setCurrentIndex(audio_idx)
                    qapp.processEvents()
                    self.assertEqual(dlg.lang_table.rowCount(), len(LANGUAGES_DB))

                    # Verify Select All / Clear All / English Only buttons + search & region filter
                    dlg.btn_lang_select_all.click()
                    self.assertEqual(len(cfg.get_selected_languages()), len(LANGUAGES_DB))
                    self.assertIn(str(len(LANGUAGES_DB)), dlg.lang_status_badge.text())

                    dlg.btn_lang_clear.click()
                    self.assertEqual(cfg.get_selected_languages(), ["English"])

                    dlg.btn_lang_default_en.click()
                    self.assertEqual(cfg.get_selected_languages(), ["English"])
                    self.assertIn("English Only", dlg.lang_status_badge.text())

                    dlg.lang_region_buttons["Indian & South Asian"].click()
                    dlg.lang_search.setText("मराठी")
                    qapp.processEvents()
                    visible_names = [
                        dlg.lang_table.item(r, 1).text()
                        for r in range(dlg.lang_table.rowCount())
                        if not dlg.lang_table.isRowHidden(r)
                    ]
                    self.assertIn("Marathi", visible_names)
                    dlg.lang_search.setText("")
                    dlg.lang_region_buttons["All"].click()
                    qapp.processEvents()

                    # Wire GeminiFlowApp worker harness sharing the saved ConfigManager
                    app = GeminiFlowApp.__new__(GeminiFlowApp)
                    app.config = cfg
                    app._is_cancelled = False
                    app._timed_out_sessions = set()
                    app._active_screen_b64 = None
                    app._active_caret_context = None
                    app.hud = MagicMock()
                    app.tray = MagicMock()
                    app.settings_dialog = None
                    app.hotkey_mgr = MagicMock()
                    app.recorder = MagicMock()
                    app.recorder.rolling_chunks_were_emitted.return_value = False
                    app.recorder.get_last_vad_speech_seconds.return_value = None
                    app.recorder.get_last_untrimmed_wav_bytes.return_value = None
                    app.voice_cmd_engine = MagicMock()
                    app.voice_cmd_engine.find_command.return_value = None
                    app.text_injector = ti
                    app.text_injector.last_target_hwnd = 999
                    app.text_injector.get_target_app_name = lambda: "Notepad"
                    app.text_injector.get_target_window_title = lambda: "Notepad"
                    app.text_injector.get_foreground_context = lambda: {"category": "general", "app_name": "Notepad"}
                    app.transcription_engine = MagicMock()

                    lang_by_name = {l.name: l for l in LANGUAGES_DB}

                    with patch("app.intelligence.app_intelligence.AppIntelligenceManager.get_active_app_context", return_value=AppContext(app_name="Notepad", category="general", preferred_model="gemini-2.5-flash", tone_directive="Natural", formatting_directive="Standard")):
                        # Test EVERY single row in Audio Device Spoken Language Selection
                        for r in range(dlg.lang_table.rowCount()):
                            row_lang_name = dlg.lang_table.item(r, 0).data(Qt.ItemDataRole.UserRole)
                            lang_obj = lang_by_name[row_lang_name]

                            # Clear all checkboxes cleanly then click row r in Audio Device language table
                            dlg.lang_table.blockSignals(True)
                            for rr in range(dlg.lang_table.rowCount()):
                                item_rr = dlg.lang_table.item(rr, 0)
                                if item_rr:
                                    item_rr.setCheckState(Qt.CheckState.Unchecked)
                            dlg.lang_table.blockSignals(False)

                            dlg._on_lang_cell_clicked(r, 1)
                            self.assertEqual(dlg.lang_table.item(r, 0).checkState(), Qt.CheckState.Checked)

                            # Persist via Save Settings
                            with patch.object(dlg, "_refresh_saved_prompts"), \
                                 patch.object(dlg, "_on_profile_combo_changed"), \
                                 patch.object(dlg, "_on_vocab_test_changed"):
                                dlg._save_settings()

                            self.assertEqual(cfg.get_selected_languages(), [lang_obj.name])
                            self.assertEqual(cfg.get_primary_language_code(), lang_obj.code)
                            if lang_obj.name != "English":
                                self.assertIn(lang_obj.name, dlg.lang_status_badge.text())

                            # Exercise active ASR routing (default saved Gemini + explicit Deepgram upgrade check) + prompt + full worker pipeline
                            self.assertEqual(app._resolve_active_asr_model(), "gemini-2.5-flash")
                            cfg.set("asr_provider", "deepgram", save=False)
                            dg_routed = app._resolve_active_asr_model()
                            if is_language_supported_by_backend(lang_obj.name, "deepgram"):
                                self.assertEqual(dg_routed, "deepgram-nova-3")
                            else:
                                self.assertNotEqual(dg_routed, "deepgram-nova-3")
                            cfg.set("asr_provider", "auto", save=False)

                            resolved_model = app._resolve_active_asr_model()
                            sys_instr = app._get_language_system_instruction()
                            if lang_obj.name != "English":
                                self.assertIn(lang_obj.native_name, sys_instr)

                            sample_utterance = (
                                "Hello world from Gemini Flow."
                                if lang_obj.code == "en"
                                else f"{lang_obj.native_name} 2026."
                            )
                            emitted_res = []
                            app.signals = MagicMock()
                            app.signals.finished = MagicMock()
                            app.signals.finished.emit = lambda *args, _box=emitted_res: _box.append(args)

                            def _fake_transcribe(**kwargs):
                                return Transcript(
                                    text=sample_utterance,
                                    segments=[],
                                    audio_seconds=1.2,
                                    covered_seconds=1.2,
                                    model="groq-whisper-turbo" if not is_language_supported_by_backend(lang_obj.name, "deepgram") else resolved_model,
                                    warnings=[],
                                    success=True,
                                    metadata={"detected_language": lang_obj.code},
                                )
                            app.transcription_engine.transcribe.side_effect = _fake_transcribe

                            app._process_speech_worker("dummy.wav", b"RIFF" + b"\x00" * 600, 1.2)

                            self.assertEqual(len(emitted_res), 1, f"Dictation emitted nothing for {lang_obj.name}")
                            ok, final_txt, _, _, _, _, _ = emitted_res[0]
                            self.assertTrue(ok, f"Dictation failed for {lang_obj.name}: {final_txt}")
                            if lang_obj.code == "en":
                                self.assertEqual(final_txt, "Hello, world from Gemini Flow.")
                            else:
                                cap_native = (
                                    (lang_obj.native_name[0].upper() + lang_obj.native_name[1:])
                                    if lang_obj.native_name and lang_obj.native_name[0].isascii() and lang_obj.native_name[0].islower()
                                    else lang_obj.native_name
                                )
                                self.assertTrue(
                                    (lang_obj.native_name in final_txt) or (cap_native in final_txt),
                                    f"Native script corrupted for {lang_obj.name}: {final_txt!r}",
                                )
                finally:
                    dlg.close()
                    dlg.deleteLater()
                    qapp.processEvents()

    def test_cost_and_productivity_moved_to_api_general_and_bugs_fixed(self):
        import datetime
        from PyQt6.QtWidgets import QApplication, QWidget
        from tests.e2e.e2e_helpers import IsolatedWorkspace
        from app.cost_awareness import calculate_entry_cost, CostAwarenessTracker
        from app.router.model_router import ModelRouter
        from app.ui.settings_dialog import SettingsDialog
        from app.text_injector import TextInjector
        from app.audio_recorder import AudioRecorder

        # 1. Bug fix verification: local/offline models have $0.00 cost and 0 Gemini API token consumption
        self.assertEqual(calculate_entry_cost("offline-whisper", duration_sec=30.0, input_chars=400, output_chars=400), 0.0)
        self.assertEqual(calculate_entry_cost("Offline Local Speech (Whisper AI)", duration_sec=45.0, input_chars=500, output_chars=500), 0.0)
        self.assertEqual(calculate_entry_cost("moonshine-onnx", duration_sec=10.0, input_chars=200, output_chars=200), 0.0)
        self.assertEqual(calculate_entry_cost("ollama-qwen3", duration_sec=10.0, input_chars=200, output_chars=200), 0.0)
        self.assertEqual(calculate_entry_cost("gemini-2.5-flash", duration_sec=0.0, input_chars=0, output_chars=0), 0.0)
        self.assertGreater(calculate_entry_cost("groq-whisper-turbo", duration_sec=60.0, input_chars=400, output_chars=400), 0.0)
        self.assertGreater(calculate_entry_cost("gemini-2.5-flash", duration_sec=60.0, input_chars=400, output_chars=400), 0.0)

        now_iso_z = datetime.datetime.now(datetime.timezone.utc).isoformat().replace("+00:00", "Z")
        hist_entries = [
            {
                "timestamp": now_iso_z,
                "text": " ".join(["local"] * 20),
                "raw_text": " ".join(["local"] * 20),
                "duration_sec": 8.0,  # fallback duration_sec field
                "mode": "clean_dictation",
                "model": "Offline Local Speech (Whisper AI)",
            },
            {
                "timestamp": now_iso_z,
                "text": " ".join(["cloud"] * 40),
                "raw_text": " ".join(["cloud"] * 40),
                "duration": 12.0,
                "mode": "transform_improve",
                "model": "gemini-2.5-flash",
                "api_key_tag": "testtag1",
            },
        ]
        stats = CostAwarenessTracker.get_aggregated_stats(hist_entries, current_api_key="AIza_testtag1")
        self.assertEqual(stats["today"]["total_words"], 60)
        self.assertEqual(stats["today"]["dictations"], 1)
        self.assertEqual(stats["today"]["transformations"], 1)
        # Gemini token quota counts ONLY the Gemini entry (12s * 25 + int(40 * 1.35) = 354 tokens), NOT the offline Whisper entry
        self.assertEqual(stats["today"]["tokens_used"], 354)

        # 2. ModelRouter Auto Cost Mode (Smart Economizer) routing verification
        r_eco = ModelRouter.route_model(task_type="dictate", duration_sec=5.0, app_category="chat", auto_cost_mode=True)
        self.assertEqual(r_eco.model_name, "gemini-3.5-flash-lite")
        r_code = ModelRouter.route_model(task_type="dictate", duration_sec=5.0, app_category="dev", auto_cost_mode=True)
        self.assertEqual(r_code.model_name, "gemini-2.5-flash")
        r_std = ModelRouter.route_model(task_type="dictate", duration_sec=5.0, app_category="chat", auto_cost_mode=False)
        self.assertEqual(r_std.model_name, "gemini-2.5-flash")

        # 3. UI verification: Cost & Productivity removed as standalone tab and embedded in API_General
        qapp = QApplication.instance() or QApplication([])
        with IsolatedWorkspace(clear_env_keys=True) as ws, \
             patch.object(AudioRecorder, "get_audio_environment_status", return_value={"connection_status": "internal_only", "recommended_device": None, "devices": []}):
            cfg = ws.create_config({"auto_cost_mode": True})
            cfg.set_history(hist_entries) if hasattr(cfg, "set_history") else None
            # Persist sample history into isolated HISTORY_FILE directly so _refresh_cost_stats reads it on open
            import json
            import app.config as app_cfg
            app_cfg.HISTORY_FILE.write_text(json.dumps(hist_entries, indent=2), encoding="utf-8")

            ge = MagicMock()
            ti = TextInjector()
            dlg = SettingsDialog(cfg, ge, ti)
            try:
                tab_names = [dlg.tabs.tabText(i) for i in range(dlg.tabs.count())]
                self.assertEqual(tab_names, [
                    "API_General", "Hotkeys_Mode", "Vocabulary Engine",
                    "Custom Dictionary", "Quick Text", "History", "Audio Device"
                ])
                self.assertEqual(len(dlg.nav_buttons), 7)

                api_tab = dlg.tabs.widget(0)
                gen_child = api_tab.findChild(QWidget, "generalScrollChild")
                self.assertIsNotNone(gen_child)
                gen_lay = gen_child.layout()
                child_names = [
                    gen_lay.itemAt(i).widget().objectName()
                    for i in range(gen_lay.count())
                    if gen_lay.itemAt(i).widget() is not None
                ]
                self.assertIn("costProductivitySection", child_names)
                cp_idx = child_names.index("costProductivitySection")
                # Placed directly after Model Selection card (secCard) and before Behavior & Startup card (secCard)
                self.assertEqual(child_names[cp_idx - 1], "secCard")
                self.assertEqual(child_names[cp_idx + 1], "secCard")

                # KPIs are populated immediately on dialog open (no tab switch needed)
                self.assertIn("60", dlg._cost_kpi_widgets["volume"][0].text())
                self.assertEqual(dlg._cost_kpi_widgets["tokens"][0].text(), "354")

                # Switching Today / This Week / All-Time and toggling Auto Cost Mode works seamlessly
                dlg.cost_period_seg.set_current_index(0, emit_signal=True)
                self.assertIn("Left", dlg._cost_kpi_widgets["tokens"][1].text())
                dlg.cb_auto_cost_mode.setChecked(False)
                dlg._save_settings()
                self.assertFalse(cfg.get("auto_cost_mode"))
            finally:
                dlg.close()
                dlg.deleteLater()
                qapp.processEvents()


if __name__ == "__main__":
    unittest.main(verbosity=2)
