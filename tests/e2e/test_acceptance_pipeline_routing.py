"""
Acceptance Suite (AC2 + R5/F11-F15):
End-to-End Pipeline Routing, Normal vs Fallback Parity, Vocabulary/Dictionary/QuickText,
__SNIPPET_PLACEHOLDER_<idx>__ URL/Snippet Shielding, Mode/Cleanup/Style Propagation,
Self-Corrections, 12-Tense Formatting, Command & Action Command Execution,
Multilingual >15w Preservation, Shift+Alt+Z Raw Revert, & OS Safety.
"""
import sys
import time
import unittest
import unittest.mock
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# Import e2e_helpers FIRST so app.main import-time logging never touches runtime/gemini_flow.log
from tests.e2e.e2e_helpers import (
    IsolatedE2ETestCase,
    HeadlessGeminiFlowHarness,
    MockCloudHTTPRouter,
    SYNTHETIC_AUDIO_DIR,
)


class TestAcceptancePipelineRouting(IsolatedE2ETestCase):
    """AC2 Acceptance Tests: Full-Pipeline Post-Processing on Both Normal & Fallback Paths."""

    def test_normal_and_fallback_paths_apply_dict_vocab_and_quick_text(self):
        """
        AC2: Both normal (local/cloud) and fallback (Gemini 401 / Groq 429 -> offline-whisper)
        paths through GeminiFlowApp._process_speech_worker must apply Custom Dictionary,
        VocabEngine, and Quick Text expansion ('text' schema).
        """
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        snippets = [
            {"trigger": "fast accurate speech dictation", "text": "ULTRA_QUICK_TEXT_EXPANSION"}
        ]
        dictionary = [
            {"spoken": "windows", "replacement": "Windows-Enterprise"}
        ]

        # 1. Normal path: offline-whisper
        cfg_local = self.workspace.create_config({
            "model_name": "offline-whisper",
            "whisper_model": "tiny.en",
            "cleanup_level": "light",
            "mode_preset": "clean_dictation",
            "snippets": snippets,
            "dictionary": dictionary,
            "custom_dictionary": dictionary,
            "custom_vocabulary": ["Gemini Flow"],
        })
        harness_local = HeadlessGeminiFlowHarness(cfg_local, app_name="Notepad", app_category="general")
        with MockCloudHTTPRouter():
            ok, final_local, _, _, _, model_local, _ = harness_local.run_speech_worker(wav_bytes, 6.21)
        self.assertTrue(ok)
        self.assertEqual(model_local, "offline-whisper")
        self.assertIn("ULTRA_QUICK_TEXT_EXPANSION", final_local)
        self.assertIn("Windows-Enterprise", final_local)

        # 2. Fallback path: Gemini 401 -> offline-whisper
        cfg_gem_fb = self.workspace.create_config({
            "model_name": "gemini-2.5-flash",
            "api_key": "AIzaSy_MOCK_INVALID_KEY_401",
            "groq_api_key": "",
            "whisper_model": "tiny.en",
            "cleanup_level": "light",
            "mode_preset": "clean_dictation",
            "snippets": snippets,
            "dictionary": dictionary,
            "custom_dictionary": dictionary,
            "custom_vocabulary": ["Gemini Flow"],
        })
        harness_gem_fb = HeadlessGeminiFlowHarness(cfg_gem_fb, app_name="Notepad", app_category="general")
        with MockCloudHTTPRouter(routes={
            "gemini_asr": (401, {"error": {"message": "API key not valid"}}),
            "gemini_transform": (401, {"error": {"message": "API key not valid"}}),
        }):
            ok, final_gem_fb, _, _, _, model_gem_fb, _ = harness_gem_fb.run_speech_worker(wav_bytes, 6.21)
        self.assertTrue(ok)
        self.assertEqual(model_gem_fb, "offline-whisper")
        self.assertIn("ULTRA_QUICK_TEXT_EXPANSION", final_gem_fb)
        self.assertIn("Windows-Enterprise", final_gem_fb)

        # 3. Fallback path: Groq 429 -> offline-whisper (strictly isolated from HKCU Registry)
        cfg_groq_fb = self.workspace.create_config({
            "model_name": "groq-whisper-turbo",
            "groq_api_key": "gsk_mock_rate_limited",
            "api_key": "",
            "whisper_model": "tiny.en",
            "cleanup_level": "light",
            "mode_preset": "clean_dictation",
            "snippets": snippets,
            "dictionary": dictionary,
            "custom_dictionary": dictionary,
            "custom_vocabulary": ["Gemini Flow"],
        })
        harness_groq_fb = HeadlessGeminiFlowHarness(cfg_groq_fb, app_name="Notepad", app_category="general")
        with MockCloudHTTPRouter(routes={
            "groq_asr": (429, {"error": {"message": "Rate limit reached"}}),
            "groq_chat": (429, {"error": {"message": "Rate limit reached"}}),
        }):
            ok, final_groq_fb, _, _, _, model_groq_fb, _ = harness_groq_fb.run_speech_worker(wav_bytes, 6.21)
        self.assertTrue(ok)
        self.assertEqual(model_groq_fb, "offline-whisper")
        self.assertIn("ULTRA_QUICK_TEXT_EXPANSION", final_groq_fb)
        self.assertIn("Windows-Enterprise", final_groq_fb)

    def test_normal_cloud_paths_gemini_and_groq_full_post_processing(self):
        """AC2: Protocol-mocked Gemini 2.5 Flash and Groq Whisper Turbo apply full post-processing."""
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()
        snippets = [{"trigger": "license header", "content": "// Copyright 2026 MIT"}]
        dictionary = [{"spoken": "fast api", "replacement": "FastAPI"}]

        cfg_groq = self.workspace.create_config({
            "model_name": "groq-whisper-turbo",
            "groq_api_key": "gsk_valid_cloud_test",
            "snippets": snippets,
            "dictionary": dictionary,
        })
        harness_groq = HeadlessGeminiFlowHarness(cfg_groq, app_name="Notepad", app_category="general")
        with MockCloudHTTPRouter(routes={
            "groq_asr": (200, {
                "text": "um we built the fast api service yesterday and please insert license header",
                "duration": 6.2,
                "segments": [{"start": 0.0, "end": 6.2, "text": "um we built the fast api service yesterday and please insert license header"}],
            }),
            "groq_chat": (200, {
                "choices": [{"message": {"content": "We built the fast api service yesterday and please insert license header."}}]
            }),
        }):
            ok, out_groq, _, _, _, model_used, _ = harness_groq.run_speech_worker(wav_bytes, 6.2)
        self.assertTrue(ok)
        self.assertEqual(model_used, "groq-whisper-turbo")
        self.assertIn("FastAPI", out_groq)
        self.assertIn("// Copyright 2026 MIT", out_groq)

        cfg_gem = self.workspace.create_config({
            "model_name": "gemini-2.5-flash",
            "api_key": "AIzaSy_Valid_Cloud_Test",
            "groq_api_key": "",
            "snippets": snippets,
            "dictionary": dictionary,
        })
        harness_gem = HeadlessGeminiFlowHarness(cfg_gem, app_name="Notepad", app_category="general")
        with MockCloudHTTPRouter(routes={
            "gemini_asr": (200, {
                "candidates": [{"finishReason": "STOP", "content": {"parts": [{
                    "text": "We deployed the fast api gateway and added license header."
                }]}}]
            }),
        }):
            ok, out_gem, _, _, _, model_used_gem, _ = harness_gem.run_speech_worker(wav_bytes, 6.2)
        self.assertTrue(ok)
        self.assertEqual(model_used_gem, "gemini-2.5-flash")
        self.assertIn("FastAPI", out_gem)
        self.assertIn("// Copyright 2026 MIT", out_gem)

    def test_quick_text_both_content_and_text_schemas_including_runtime_config(self):
        """
        Feature 16: VoiceTriggerExpander & GeminiEngine.apply_snippets & UniversalPipeline
        must support BOTH 'content' and 'text' keys, including snippets loaded read-only
        from runtime/config.json.
        """
        from app.transcription.universal_pipeline import UniversalPipeline, VoiceTriggerExpander
        from app.gemini_engine import GeminiEngine

        cfg = self.workspace.create_config(copy_runtime_config=True)
        snips = cfg.get_snippets()
        self.assertGreaterEqual(len(snips), 4)

        pipe = UniversalPipeline(cfg)
        out_bio = pipe.process("Please add my developer bio here.", snippets=snips, dictionary=cfg.get_dictionary())
        self.assertIn("Srinivas Awasthi", out_bio)

        out_license = VoiceTriggerExpander.expand_triggers("Insert license header", snips)
        self.assertIn("MIT License", out_license)

        out_helper = GeminiEngine.apply_snippets("paste meeting sync agenda", snips)
        self.assertIn("Speech pipeline latency", out_helper)

        content_snips = [{"trigger": "standup note", "content": "Daily standup complete."}]
        out_content = pipe.process("Add standup note", snippets=content_snips)
        self.assertIn("Daily standup complete.", out_content)

    def test_custom_vocabulary_and_custom_dictionary_config_merging(self):
        """
        Features 14 & 15: ConfigManager.get_dictionary() must include custom_dictionary entries,
        and VocabEngine/UniversalPipeline must normalize terms from config['custom_vocabulary'].
        """
        from app.transcription.universal_pipeline import UniversalPipeline

        cfg = self.workspace.create_config({
            "dictionary": [{"spoken": "fast api", "replacement": "FastAPI"}],
            "custom_dictionary": [{"spoken": "kube flow", "replacement": "KubeFlow"}],
            "custom_vocabulary": ["SrinivasAwasthi", "WhisperTurbo"],
        })

        merged_dict = cfg.get_dictionary()
        spokens = {d.get("spoken", "").lower() for d in merged_dict}
        self.assertIn("fast api", spokens)
        self.assertIn("kube flow", spokens)

        pipe = UniversalPipeline(cfg)
        out = pipe.process(
            "we use fast api with kube flow and srinivasawasthi on whisperturbo",
            dictionary=merged_dict,
        )
        self.assertIn("FastAPI", out)
        self.assertIn("KubeFlow", out)
        self.assertIn("SrinivasAwasthi", out)
        self.assertIn("WhisperTurbo", out)

    def test_self_correction_compound_vs_standalone_words(self):
        """
        Feature 17: Compound self-corrections ('no, wait', 'I mean') override prior mistake,
        while standalone 'actually', 'sorry', 'wait' in ordinary sentences do NOT delete clauses.
        """
        from app.intelligence.ai_polish_brain import AIPolishBrain
        from app.transcription.universal_pipeline import UniversalPipeline

        corrected = AIPolishBrain.polish_speech("The meeting is at 2 p.m., no, wait, 3 p.m.")
        self.assertIn("3 p.m.", corrected)
        self.assertNotIn("2 p.m.", corrected)

        corrected2 = UniversalPipeline().process("We should deploy on Monday, I mean Tuesday.")
        self.assertIn("Tuesday", corrected2)
        self.assertNotIn("Monday", corrected2)

        s_actually = AIPolishBrain.polish_speech("I actually think we should deploy today.")
        self.assertIn("actually", s_actually.lower())
        self.assertIn("think we should deploy today", s_actually.lower())

        s_wait = AIPolishBrain.polish_speech("Please wait for the build to finish.")
        self.assertIn("wait", s_wait.lower())
        self.assertIn("build to finish", s_wait.lower())

        s_sorry = AIPolishBrain.polish_speech("I am sorry that the server crashed earlier.")
        self.assertIn("sorry", s_sorry.lower())
        self.assertIn("server crashed earlier", s_sorry.lower())

    def test_fallback_from_gemini_to_whisper_still_runs_tier2_polish_and_short_utterance_routing(self):
        """
        Feature 18:
        1. When active_model='gemini-2.5-flash' falls back to offline-whisper, Tier-2 polish MUST still run.
        2. Short <=15 word utterances with grammar/tense errors MUST still get 12-tense polish when LLM is active.
        3. Quick Text & Dictionary triggers MUST remain protected from premature LLM mutation.
        """
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()

        cfg = self.workspace.create_config({
            "model_name": "gemini-2.5-flash",
            "api_key": "AIzaSy_INVALID_GEMINI_KEY",
            "groq_api_key": "gsk_valid_polish_key",
            "whisper_model": "tiny.en",
            "cleanup_level": "light",
            "mode_preset": "clean_dictation",
            "snippets": [{"trigger": "fast accurate speech dictation", "text": "PROTECTED_SNIPPET_BODY"}],
            "dictionary": [{"spoken": "windows", "replacement": "Windows-Pro"}],
        })
        harness = HeadlessGeminiFlowHarness(cfg, app_name="Notepad", app_category="general")
        with MockCloudHTTPRouter(routes={
            "gemini_asr": (401, {"error": {"message": "API key not valid"}}),
            "groq_chat": (200, {
                "choices": [{"message": {"content": "Welcome to Gemini Flow. Fast, accurate speech dictation for Windows."}}]
            }),
        }) as router:
            ok, final_txt, _, _, _, model_used, _ = harness.run_speech_worker(wav_bytes, 6.21)
        self.assertTrue(ok)
        self.assertEqual(model_used, "offline-whisper")
        self.assertGreaterEqual(len(router.requests_for("groq_chat")), 1)
        self.assertIn("PROTECTED_SNIPPET_BODY", final_txt)
        self.assertIn("Windows-Pro", final_txt)

        cfg_long = self.workspace.create_config({
            "model_name": "groq-whisper-turbo",
            "groq_api_key": "gsk_valid_cloud",
            "snippets": [{"trigger": "my developer bio", "text": "Srinivas Awasthi | AI Engineer"}],
            "dictionary": [{"spoken": "pie dantic", "replacement": "Pydantic"}],
        })
        harness_long = HeadlessGeminiFlowHarness(cfg_long, app_name="Notepad", app_category="general")
        with MockCloudHTTPRouter(routes={
            "groq_asr": (200, {
                "text": (
                    "yesterday i go to the architecture review meeting and we discuss pie dantic schemas "
                    "and then i insert my developer bio at the end of the summary document"
                ),
                "duration": 9.0,
                "segments": [],
            }),
            "groq_chat": (200, {
                "choices": [{"message": {"content": (
                    "Yesterday I went to the architecture review meeting, discussed pie dantic schemas, "
                    "and inserted my developer biography at the end of the summary document."
                )}}]
            }),
        }):
            ok, final_long, _, _, _, _, _ = harness_long.run_speech_worker(wav_bytes, 9.0)
        self.assertTrue(ok)
        self.assertIn("Pydantic", final_long)
        self.assertIn("Srinivas Awasthi | AI Engineer", final_long)

    def test_execute_command_category_offline_fallback_no_nameerror(self):
        """
        Feature 17: execute_command_category offline fallback must not raise NameError.
        """
        from app.transformation.gemini_transform_service import GeminiTransformService
        from app.commands import COMMAND_MAP

        cfg = self.workspace.create_config({"api_key": "", "groq_api_key": ""})
        svc = GeminiTransformService(config_manager=cfg)
        cmd = COMMAND_MAP["summarize"]
        res = svc.execute_command_category(cmd, "First we tested audio. Second we verified fallback routing.")
        self.assertIsNotNone(res)
        self.assertTrue(res.success)
        self.assertGreater(len(res.text.strip()), 0)

    def test_multilingual_config_language_none_safe(self):
        """
        Features 4 & 18: Multilingual config (where get_primary_language_code() returns None)
        must not crash CumulativeContextReconciler.finalize or UniversalPipeline.process.
        """
        from app.transcription.context_reconciler import CumulativeContextReconciler
        from app.transcription.universal_pipeline import UniversalPipeline

        cfg = self.workspace.create_config({
            "model_name": "offline-whisper",
            "whisper_model": "tiny.en",
            "selected_languages": ["English", "Hindi"],
        })
        primary_lang = cfg.get_primary_language_code()
        pipe = UniversalPipeline(cfg)
        out = pipe.process("Hello team this is a multilingual test", language=primary_lang)
        self.assertIn("Hello team", out)

        rec = CumulativeContextReconciler()
        rec.add_chunk(1, "Hello team", language=primary_lang or "en")
        final = rec.finalize(language=primary_lang)
        self.assertIn("Hello team", final)

    def test_on_transcription_finished_within_quotes_no_re_nameerror(self):
        """
        Feature 18: _on_transcription_finished with caret_ctx.is_within_quotes=True
        must not raise NameError for missing 'import re' in app/main.py.
        """
        from app.intelligence.caret_context_reader import CaretContext

        cfg = self.workspace.create_config({"model_name": "offline-whisper", "auto_paste": True})
        harness = HeadlessGeminiFlowHarness(cfg)
        harness.app._active_caret_context = CaretContext(
            needs_leading_space=True,
            should_capitalize=False,
            is_within_quotes=True,
        )
        with unittest.mock.patch("pyperclip.copy"), unittest.mock.patch("pyperclip.paste", return_value=""):
            harness.app._on_transcription_finished(
                True, "Hello world", 1.5, "clean_dictation", "Notepad", "offline-whisper", "hello world"
            )
        self.assertEqual(len(harness.app.text_injector.pasted_texts), 1)
        pasted_val = harness.app.text_injector.pasted_texts[0][0]
        self.assertIn("hello world", pasted_val)

    def test_clipboard_restore_and_reserved_windows_keys_rejected(self):
        """
        Feature 20: TextInjector.paste_text(restore_clipboard=True) restores previous clipboard,
        and HotkeyCaptureButton rejects reserved Windows system keys (Win+1, Win+I, Alt+F4).
        """
        from PyQt6.QtWidgets import QApplication
        from pynput import keyboard
        from app.text_injector import TextInjector
        from app.ui.settings_dialog import HotkeyCaptureButton

        injector = TextInjector()
        clipboard_state = {"value": "PRIOR_USER_CLIPBOARD_SECRET"}

        def fake_paste():
            return clipboard_state["value"]

        def fake_copy(val):
            clipboard_state["value"] = val

        with unittest.mock.patch("pyperclip.paste", side_effect=fake_paste):
            with unittest.mock.patch("pyperclip.copy", side_effect=fake_copy):
                with unittest.mock.patch.object(injector, "focus_target_window"):
                    with unittest.mock.patch.object(injector, "is_terminal_target", return_value=False):
                        with unittest.mock.patch("app.text_injector.release_held_modifiers", return_value=[]):
                            with unittest.mock.patch("app.text_injector.send_atomic_paste"):
                                ok = injector.paste_text("Injected dictation", restore_clipboard=True)
                                self.assertTrue(ok)
                                deadline = time.time() + 1.0
                                while clipboard_state["value"] != "PRIOR_USER_CLIPBOARD_SECRET" and time.time() < deadline:
                                    time.sleep(0.02)
                                self.assertEqual(clipboard_state["value"], "PRIOR_USER_CLIPBOARD_SECRET")

        qapp = QApplication.instance() or QApplication([])
        btn = HotkeyCaptureButton(default_display="Ctrl + Space", default_internal="<ctrl>+<space>")
        reserved_cases = [
            {keyboard.Key.cmd, keyboard.KeyCode.from_char("1")},
            {keyboard.Key.cmd, keyboard.KeyCode.from_char("i")},
            {keyboard.Key.alt_l, keyboard.Key.f4},
        ]
        for combo in reserved_cases:
            btn.is_recording = True
            btn._is_current_reserved = False
            btn._pressed_keys = set(combo)
            btn._process_pressed_keys()
            qapp.processEvents()
            self.assertTrue(btn._is_current_reserved)
            btn.stop_recording()
            self.assertEqual(btn.display_str, "Ctrl + Space")
            self.assertEqual(btn.internal_str, "<ctrl>+<space>")

    def test_quick_text_url_shielding_and_app_category_styles_acceptance(self):
        """
        AC2 / PROJECT.md F11 & F15:
        1. Quick Text URL snippet survives aggressive Dictionary + VocabEngine + dev @filename tagging.
        2. AppIntelligence 'dev' category tags @filename & skips period; 'communication' with formal keeps period.
        """
        from app.transcription.universal_pipeline import UniversalPipeline

        url_snip = "https://github.com/org/wisper/blob/main.py?raw=true"
        cfg = self.workspace.create_config({
            "snippets": [{"trigger": "source link", "content": url_snip}],
            "dictionary": [{"spoken": "github", "replacement": "GITHUB_REPL"}],
            "custom_vocabulary": ["Main", "True"],
            "writing_style": "formal",
        })
        pipe = UniversalPipeline(cfg)

        out_dev = pipe.process("check engine.py and source link", app_name="VS Code", app_category="dev")
        self.assertIn("@engine.py", out_dev)
        self.assertIn(url_snip, out_dev)
        self.assertNotIn("GITHUB_REPL", out_dev)

        out_msg_formal = pipe.process("Please confirm the timeline.", app_name="Slack", app_category="communication")
        self.assertTrue(out_msg_formal.endswith("."))

    def test_multilingual_gt15w_action_commands_and_raw_revert_acceptance(self):
        """
        AC2 / PROJECT.md F13, F14, F15:
        1. >15w non-English dictation is preserved without English overwrite.
        2. ACTION_COMMANDS ('bullet point: ship release') execute locally with 0 LLM calls.
        3. Shift+Alt+Z reverts AI-edited paste back to true pre-Tier-2 raw acoustic transcript.
        """
        wav_bytes = (SYNTHETIC_AUDIO_DIR / "clip_5s.wav").read_bytes()

        # 1. >15w Spanish preservation
        spanish_17w = (
            "Estamos verificando el sistema completo de reconocimiento de voz para confirmar "
            "que mantiene el idioma espanol intacto"
        )
        cfg_es = self.workspace.create_config({
            "model_name": "groq-whisper-turbo",
            "groq_api_key": "gsk_acc_es",
            "selected_languages": ["Spanish"],
        })
        h_es = HeadlessGeminiFlowHarness(cfg_es)
        with MockCloudHTTPRouter(routes={
            "groq_asr": (200, {"text": spanish_17w, "duration": 5.0, "segments": []}),
            "groq_chat": (200, {"choices": [{"message": {"content": "English overwrite"}}]}),
        }):
            ok_es, out_es, _, _, _, _, _ = h_es.run_speech_worker(wav_bytes, 5.0)
        self.assertTrue(ok_es)
        self.assertIn("reconocimiento", out_es.lower())

        # 2. Local action command execution
        cfg_act = self.workspace.create_config({"model_name": "groq-whisper-turbo", "groq_api_key": "gsk_acc_act"})
        h_act = HeadlessGeminiFlowHarness(cfg_act)
        with MockCloudHTTPRouter(routes={
            "groq_asr": (200, {"text": "bullet point: deploy tonight", "duration": 2.0, "segments": []}),
        }) as router:
            ok_act, out_act, _, _, _, _, _ = h_act.run_speech_worker(wav_bytes, 2.0)
        self.assertTrue(ok_act)
        self.assertEqual(len(router.requests_for("groq_chat")), 0)
        self.assertTrue(out_act.startswith("• ") or out_act.startswith("- "))

        # 3. Shift+Alt+Z true raw transcript revert
        cfg_rev = self.workspace.create_config({"model_name": "groq-whisper-turbo", "groq_api_key": "gsk_acc_rev", "auto_paste": True})
        h_rev = HeadlessGeminiFlowHarness(cfg_rev)
        raw_asr = "um yesterday i deploy the new server with five workers and verified latency"
        polished = "Yesterday I deployed the new server with 5 workers and verified the latency."
        with MockCloudHTTPRouter(routes={
            "groq_asr": (200, {"text": raw_asr, "duration": 4.0, "segments": []}),
            "groq_chat": (200, {"choices": [{"message": {"content": polished}}]}),
        }):
            h_rev.run_full_dictation(wav_bytes, 4.0)
        self.assertEqual(h_rev.app._last_raw_transcript, raw_asr)


if __name__ == "__main__":
    unittest.main()
