"""
Phase 1 Verification Suite:
- #3: Mode- & style-specific compact few-shot prompts in OllamaEngine
- #1: General morphological & irregular-verb rules across all 12 tenses in AIPolishBrain
- #4: Clause-boundary punctuation & interrogative disambiguation in UniversalPipeline
"""
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.intelligence.ai_polish_brain import AIPolishBrain
from app.intelligence.ollama_engine import (
    OLLAMA_PROMPT_CASUAL,
    OLLAMA_PROMPT_CODE,
    OLLAMA_PROMPT_LIGHT,
    OLLAMA_SYSTEM_PROMPT,
    OllamaEngine,
)
from app.transcription.universal_pipeline import (
    UniversalPipeline,
    apply_clause_boundary_punctuation,
    is_interrogative_sentence,
)


class _FakeResp:
    def __init__(self, body_dict):
        self.status = 200
        self._raw = json.dumps(body_dict).encode("utf-8")

    def read(self):
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class TestPhase1PromptModes(unittest.TestCase):
    def test_compact_mode_prompts_selected_correctly(self):
        captured = []

        def _fake_urlopen(req, timeout=5.0):
            captured.append(json.loads(req.data.decode("utf-8"))["prompt"])
            return _FakeResp({"response": "Cleaned output."})

        with patch("app.intelligence.ollama_engine.urllib.request.urlopen", side_effect=_fake_urlopen):
            OllamaEngine.polish_text("yesterday i go to office", model_name="qwen3:1.7b", cleanup_level="light")
            OllamaEngine.polish_text("hey are you free at two", model_name="qwen3:1.7b", writing_style="casual", cleanup_level="light")
            OllamaEngine.polish_text("check user_id in app.py", model_name="qwen3:1.7b", is_code_context=True, cleanup_level="light")
            OllamaEngine.polish_text("firstly install python secondly run tests", model_name="qwen3:1.7b", cleanup_level="light")
            OllamaEngine.polish_text("summarize the meeting points", model_name="qwen3:1.7b", cleanup_level="medium")

        self.assertIn("fast, strict speech copy-editor.", captured[0])
        self.assertNotIn("Bug report:", captured[0])
        self.assertLess(len(captured[0]), len(OLLAMA_SYSTEM_PROMPT))
        self.assertIn("casual chat messages", captured[1])
        self.assertIn("technical speech copy-editor", captured[2])
        self.assertIn("22 FEW-SHOT GOLDEN ANCHOR DEMONSTRATIONS", captured[3])
        self.assertIn("22 FEW-SHOT GOLDEN ANCHOR DEMONSTRATIONS", captured[4])


class TestPhase1MorphologicalTenses(unittest.TestCase):
    def test_overregularized_past_typos(self):
        self.assertEqual(AIPolishBrain.correct_grammar("yesterday she writed a letter"), "yesterday she wrote a letter")
        self.assertEqual(AIPolishBrain.correct_grammar("he builded the module and sended it"), "he built the module and sent it")

    def test_perfect_aspect_past_participles(self):
        self.assertEqual(AIPolishBrain.correct_grammar("they have went to the office"), "they have gone to the office")
        self.assertEqual(AIPolishBrain.correct_grammar("she has saw the logs"), "she has seen the logs")
        self.assertEqual(AIPolishBrain.correct_grammar("we had already broke the build"), "we had already broken the build")
        self.assertEqual(AIPolishBrain.correct_grammar("by tomorrow he will have deploy the fix"), "by tomorrow he will have deployed the fix")

    def test_continuous_aspect_gerunds(self):
        self.assertEqual(AIPolishBrain.correct_grammar("he is build the new pipeline"), "he is building the new pipeline")
        self.assertEqual(AIPolishBrain.correct_grammar("they were deploy the service"), "they were deploying the service")
        self.assertEqual(AIPolishBrain.correct_grammar("we have been optimize the latency"), "we have been optimizing the latency")
        # Ambiguous noun guard: "this is work." must not become "this is working."
        self.assertEqual(AIPolishBrain.correct_grammar("this is work."), "this is work.")

    def test_modal_and_do_support_base_verbs(self):
        self.assertEqual(AIPolishBrain.correct_grammar("she will completes the build"), "she will complete the build")
        self.assertEqual(AIPolishBrain.correct_grammar("they didn't knew the answer"), "they didn't know the answer")
        self.assertEqual(AIPolishBrain.correct_grammar("it doesn't works properly"), "it doesn't work properly")

    def test_subject_verb_agreement_and_guards(self):
        self.assertEqual(AIPolishBrain.correct_grammar("everybody have a workstation"), "everybody has a workstation")
        self.assertEqual(AIPolishBrain.correct_grammar("they works on the backend"), "they work on the backend")
        # Causative / past guards
        self.assertEqual(AIPolishBrain.correct_grammar("make it work cleanly"), "make it work cleanly")
        self.assertEqual(AIPolishBrain.correct_grammar("yesterday he go to office"), "yesterday he went to office")


class TestPhase1ClausePunctuation(unittest.TestCase):
    def test_interrogative_disambiguation(self):
        self.assertTrue(is_interrogative_sentence("Can we deploy now"))
        self.assertTrue(is_interrogative_sentence("Hey Alex, can you review this"))
        self.assertTrue(is_interrogative_sentence("What time is the sync"))
        self.assertFalse(is_interrogative_sentence("What I need is a faster server"))
        self.assertFalse(is_interrogative_sentence("How this works is very simple"))

    def test_pipeline_multi_sentence_question_and_declarative_wh(self):
        pipe = UniversalPipeline()
        q_out = pipe.process("I checked the logs. Can we deploy now", mode="clean_dictation", app_name="Notepad")
        self.assertEqual(q_out, "I checked the logs. Can we deploy now?")

        d_out = pipe.process("What I need is a faster server", mode="clean_dictation", app_name="Notepad")
        self.assertEqual(d_out, "What I need is a faster server.")

        # Messaging app keeps '?' for questions while stripping '.' for statements
        msg_q = pipe.process("Hey, are you free at 3 PM", mode="clean_dictation", app_name="WhatsApp", app_category="messaging")
        self.assertEqual(msg_q, "Hey, are you free at 3 PM?")
        msg_s = pipe.process("I am heading out now.", mode="clean_dictation", app_name="WhatsApp", app_category="messaging")
        self.assertEqual(msg_s, "I am heading out now")

    def test_clause_boundary_commas(self):
        pipe = UniversalPipeline()
        t1 = pipe.process("However we should verify the build", mode="clean_dictation", app_name="Notepad")
        self.assertEqual(t1, "However, we should verify the build.")

        t2 = pipe.process("Since the buffer was preserved no frames were dropped", mode="clean_dictation", app_name="Notepad")
        self.assertEqual(t2, "Since the buffer was preserved, no frames were dropped.")

        t3 = pipe.process("We finished the backend but the frontend is still pending", mode="clean_dictation", app_name="Notepad")
        self.assertEqual(t3, "We finished the backend, but the frontend is still pending.")

        # Dev context must never rewrite code-adjacent punctuation
        dev_out = pipe.process("if we run pytest however it fails", mode="clean_dictation", app_name="VS Code", app_category="code")
        self.assertNotIn("However,", dev_out)


if __name__ == "__main__":
    unittest.main()
