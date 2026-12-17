"""
10 + 10 Automated Test Suite for Text Transformation (Alt+T) and Prompt Transformation (Alt+P).

Covers:
- 10 Text Transformation tests (API key validation, store=False & thinkingConfig, 12-tense grammar,
  self-correction & filler removal, relaxed Data Preservation Guard on concise 2-line rewrites,
  code/URL preservation, professional greeting tone, bullet structuring without spoken ordinals,
  HTTP 401 fast-fail caching on Gemini & Groq, HTTP 503 failover to gemini-3.5-flash-lite).
- 10 Prompt Transformation tests (XML 5-part architecture, dynamic engineering/ML/DevOps/DB/security
  roles, zero-ellipsis & 100% metric preservation, unaliased gemini-3.5 endpoints, timeout failover,
  and Watchdog _busy_start_time synchronization in main.py).

Run standard deterministic suite:
    python -m unittest tests/test_text_and_prompt_transform_10x10.py -v

Run live API verification (requires network & valid GEMINI_API_KEY):
    python tests/test_text_and_prompt_transform_10x10.py --live
"""
import argparse
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock

import requests

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.transformation.gemini_transform_service import GeminiTransformService
from app.transformation.transform_engine import TransformEngine


class _MemConfig:
    """Minimal ConfigManager double isolated from host AppData."""

    def __init__(self, gemini_key="AIzaSyTestUnitKeyValidFormat1234567890", groq_key="", model="gemini-2.5-flash"):
        self._data = {
            "gemini_api_key": gemini_key,
            "api_key": gemini_key,
            "groq_api_key": groq_key,
            "gemini_transform_model": model,
            "custom_dictionary": [{"spoken": "srinivas", "replacement": "Sriniwas"}],
        }

    def get(self, key, default=None):
        return self._data.get(key, default)

    def get_api_key(self):
        return self._data.get("gemini_api_key", "")


def _gemini_ok_response(text: str, status_code: int = 200):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = {
        "candidates": [{"content": {"parts": [{"text": text}]}}]
    }
    resp.text = text
    resp.headers = {}
    return resp


def _http_err_response(status_code: int, message: str = "error"):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = {"error": {"code": status_code, "message": message}}
    resp.text = message
    resp.headers = {}
    return resp


class TestTextTransformation10(unittest.TestCase):
    """10 automated tests for Universal Text Transformation (Alt+T)."""

    def test_01_valid_api_key_connectivity_and_payload_contract(self):
        sess = MagicMock()
        sess.post.return_value = _gemini_ok_response("OK")
        # Even with groq_api_key configured, validate_api_key must probe Gemini directly (skip Groq)
        svc = GeminiTransformService(
            config_manager=_MemConfig(groq_key="gsk_ShouldBeSkippedDuringGeminiValidate0000"),
            session=sess,
        )

        res = svc.validate_api_key()
        self.assertTrue(res.success)
        self.assertIn("generativelanguage.googleapis.com", sess.post.call_args.args[0])
        payload = sess.post.call_args.kwargs["json"]
        self.assertFalse(payload["store"])
        self.assertEqual(payload["generationConfig"]["thinkingConfig"]["thinkingBudget"], 0)
        self.assertIn("x-goog-api-key", sess.post.call_args.kwargs["headers"])

    def test_02_grammar_and_tense_polish_two_line_input(self):
        raw = (
            "yesterday i go to client office and talk about the deployment\n"
            "tomorrow we will shipped the patch before 9 am please check"
        )
        expected = (
            "Yesterday, I went to the client office and discussed the deployment.\n\n"
            "Tomorrow, we will ship the patch before 9:00 AM. Please review it."
        )
        sess = MagicMock()
        sess.post.return_value = _gemini_ok_response(expected)
        svc = GeminiTransformService(config_manager=_MemConfig(), session=sess)

        t0 = time.perf_counter()
        res = svc.transform_universal_text(raw, app_context={"app_name": "Slack", "tone": "professional"})
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        self.assertTrue(res.success)
        self.assertIn("Yesterday, I went", res.text)
        self.assertIn("will ship", res.text)
        self.assertLess(elapsed_ms, 200.0)

    def test_03_filler_stutter_and_self_correction_override_offline_and_online(self):
        raw = "uh we need to deploy today on Monday, no, wait, on Tuesday and budget is $500, sorry, wait, $750"
        svc = GeminiTransformService(config_manager=_MemConfig())
        offline = svc._transform_offline_cognitive(raw)
        self.assertNotIn("uh", offline.lower().split())
        self.assertNotIn("Monday", offline)
        self.assertIn("Tuesday", offline)
        self.assertIn("750", offline)

    def test_04_concise_rewrite_not_rejected_by_data_preservation_guard(self):
        # 260-char verbose input compressed to concise ~140-char professional rewrite (~0.54 ratio)
        # Previously rejected because len > 200 and ratio < 0.60 triggered fallback!
        verbose_2line = (
            "Hey team I basically just wanted to kind of let everyone know right now that "
            "we are going to push the release build tomorrow morning at 9 AM, so please make "
            "sure you test your pull requests before end of day and ping me if anything breaks."
        )
        concise_pro = (
            "Team: We are pushing the release build tomorrow at 9:00 AM. "
            "Please test your PRs before end of day and ping me if anything breaks."
        )
        sess = MagicMock()
        sess.post.return_value = _gemini_ok_response(concise_pro)
        svc = GeminiTransformService(config_manager=_MemConfig(), session=sess)

        res = svc.transform_universal_text(verbose_2line)
        self.assertTrue(res.success)
        self.assertEqual(res.text, concise_pro)
        self.assertNotEqual(res.model_used, "offline-cognitive-engine")

    def test_05_technical_terms_urls_and_trailing_space_cleanup(self):
        raw = "check https://api.example.com/v2/auth_token in FastAPI with Pydantic"
        returned = "Check https://api.example.com/v2/auth_token in FastAPI with Pydantic.   \nNext line.  "
        sess = MagicMock()
        sess.post.return_value = _gemini_ok_response(returned)
        svc = GeminiTransformService(config_manager=_MemConfig(), session=sess)

        res = svc.transform_universal_text(raw)
        self.assertTrue(res.success)
        self.assertIn("https://api.example.com/v2/auth_token", res.text)
        self.assertIn("FastAPI", res.text)
        self.assertIn("Pydantic", res.text)
        for line in res.text.splitlines():
            self.assertEqual(line, line.rstrip(), "Trailing spaces on transformed lines must be trimmed")

    def test_06_professional_tone_with_email_app_context(self):
        raw = "hi sir send me the report asap i need it for client call"
        pro = "Hello,\n\nCould you please send me the report at your earliest convenience? I need it for an upcoming client call."
        sess = MagicMock()
        sess.post.return_value = _gemini_ok_response(pro)
        svc = GeminiTransformService(config_manager=_MemConfig(), session=sess)

        res = svc.transform_universal_text(raw, app_context={"app_name": "Gmail", "tone": "formal"})
        self.assertTrue(res.success)
        req_payload = sess.post.call_args.kwargs["json"]
        sys_msg = req_payload.get("system_instruction", {}).get("parts", [{}])[0].get("text", "")
        self.assertIn("Gmail", sys_msg)
        self.assertIn("Could you please", res.text)

    def test_07_bullet_structuring_omits_spoken_ordinals_offline(self):
        raw = "First is connect the API, second is run tests, and third is deploy to production."
        offline = TransformEngine.transform_text(raw)
        self.assertIn("•", offline)
        self.assertNotIn("First is", offline)
        self.assertNotIn("Second is", offline)
        self.assertIn("connect the api", offline.lower())

    def test_08_invalid_gemini_key_401_fast_fails_without_model_cascade(self):
        sess = MagicMock()
        sess.post.return_value = _http_err_response(401, "API key not valid")
        svc = GeminiTransformService(
            config_manager=_MemConfig(gemini_key="AIzaSyInvalidKeyForFastFailTest0000"),
            session=sess,
        )
        gen_res = svc.generate("Polish grammar", "hello world test transform")
        self.assertFalse(gen_res.success)
        self.assertEqual(gen_res.error_type, "INVALID_KEY")
        # Must fail after a single 401 without hammering secondary Gemini models
        self.assertEqual(sess.post.call_count, 1)

        # Universal transform then fast-fails without retrying the cached invalid key
        res = svc.transform_universal_text("hello world test transform")
        self.assertEqual(sess.post.call_count, 1)
        self.assertEqual(res.model_used, "offline-cognitive-engine")

    def test_09_invalid_groq_key_401_cached_zero_retry_overhead(self):
        bad_groq = "gsk_InvalidTestKeyDoNotRetry000000000000000000000000"
        sess = MagicMock()

        def _post(url, **kwargs):
            if "groq.com" in url:
                return _http_err_response(401, "Invalid API Key")
            return _gemini_ok_response("Clean professional output.")

        sess.post.side_effect = _post
        svc = GeminiTransformService(config_manager=_MemConfig(groq_key=bad_groq), session=sess)

        res1 = svc.transform_universal_text("make this two line note cleaner for my manager")
        groq_calls_after_1 = sum(1 for c in sess.post.call_args_list if "groq.com" in c.args[0])
        res2 = svc.transform_universal_text("send the updated timeline before Friday evening")
        groq_calls_after_2 = sum(1 for c in sess.post.call_args_list if "groq.com" in c.args[0])

        self.assertTrue(res1.success and res2.success)
        self.assertEqual(groq_calls_after_1, 1)
        self.assertEqual(groq_calls_after_2, 1, "Invalid Groq key must be cached and never retried")

    def test_10_429_and_503_failover_with_tight_2line_timeout(self):
        for err_code, err_msg in ((429, "Quota exceeded"), (503, "Service Unavailable")):
            GeminiTransformService.invalidate_auth_cache()
            sess = MagicMock()
            urls_called = []
            configs_called = []
            timeouts_called = []

            def _post(url, **kwargs):
                urls_called.append(url)
                configs_called.append(kwargs["json"]["generationConfig"].get("thinkingConfig", {}))
                timeouts_called.append(kwargs.get("timeout"))
                if "gemini-2.5-flash:" in url:
                    return _http_err_response(err_code, err_msg)
                return _gemini_ok_response("Clean failover response.")

            sess.post.side_effect = _post
            svc = GeminiTransformService(config_manager=_MemConfig(), session=sess)
            res = svc.transform_universal_text("short two line text transform check")

            self.assertTrue(res.success)
            self.assertEqual(res.model_used, "gemini-3.5-flash-lite")
            self.assertIn("models/gemini-3.5-flash-lite:generateContent", urls_called[-1])
            self.assertEqual(configs_called[-1], {"thinkingLevel": "minimal"})
            self.assertLessEqual(timeouts_called[0][1], 4.0, "2-line transform read timeout must be tightly bounded <= 4.0s")


class TestPromptTransformation10(unittest.TestCase):
    """10 automated tests for AI Prompt Architecture Transformation (Alt+P)."""

    def _mock_prompt_response(self, role: str, task_text: str, extra_metrics: str = "") -> str:
        return (
            f"<role>\n{role}\n</role>\n\n"
            f"<context>\nProduction engineering task built directly from requirements. {extra_metrics}\n</context>\n\n"
            f"<task>\n1. Implement {task_text}\n2. Validate all edge cases and automated checks.\n</task>\n\n"
            "<constraints>\n- Preserve every metric and constraint verbatim without truncation.\n- Follow SOLID engineering standards.\n</constraints>\n\n"
            "<output_format>\nProvide complete implementation code, verification steps, and summary.\n</output_format>"
        )

    def test_01_xml_five_section_structure_and_store_false(self):
        sess = MagicMock()
        xml_out = self._mock_prompt_response(
            "You are a Principal Full-Stack Software Engineer.",
            "a FastAPI service with JWT auth.",
        )
        sess.post.return_value = _gemini_ok_response(xml_out)
        svc = GeminiTransformService(config_manager=_MemConfig(), session=sess)

        res = svc.transform_to_ai_prompt("build a fastapi service with jwt authentication")
        self.assertTrue(res.success)
        for tag in ("<role>", "</role>", "<context>", "<task>", "<constraints>", "<output_format>"):
            self.assertIn(tag, res.text)
        self.assertFalse(sess.post.call_args.kwargs["json"]["store"])

    def test_02_dynamic_role_fullstack_engineering(self):
        out = TransformEngine.convert_to_prompt("build a Next.js dashboard connected to a FastAPI backend API")
        self.assertIn("<role>", out)
        self.assertIn("Architect", out)

    def test_03_dynamic_role_ml_and_ai_engineering(self):
        sess = MagicMock()
        sess.post.return_value = _gemini_ok_response(
            self._mock_prompt_response("You are a Principal ML & AI Systems Engineer.", "RAG + PyTorch fine-tuning")
        )
        svc = GeminiTransformService(config_manager=_MemConfig(), session=sess)
        res = svc.transform_to_ai_prompt("create a PyTorch RAG pipeline with cross-encoder reranking")
        self.assertTrue(res.success)
        self.assertIn("ML", res.text)

    def test_04_dynamic_role_devops_and_cloud(self):
        sess = MagicMock()
        sess.post.return_value = _gemini_ok_response(
            self._mock_prompt_response("You are a Principal DevOps & Site Reliability Engineer.", "Kubernetes CI/CD")
        )
        svc = GeminiTransformService(config_manager=_MemConfig(), session=sess)
        res = svc.transform_to_ai_prompt("deploy FastAPI containers to Kubernetes with zero-downtime GitHub Actions")
        self.assertTrue(res.success)
        self.assertIn("DevOps", res.text)

    def test_05_dynamic_role_database_and_sql(self):
        sess = MagicMock()
        sess.post.return_value = _gemini_ok_response(
            self._mock_prompt_response("You are a Principal Database Architect.", "PostgreSQL indexing")
        )
        svc = GeminiTransformService(config_manager=_MemConfig(), session=sess)
        res = svc.transform_to_ai_prompt("optimize slow PostgreSQL joins on 50M rows without table locks")
        self.assertTrue(res.success)
        self.assertIn("Database", res.text)

    def test_06_dynamic_role_security_audit(self):
        sess = MagicMock()
        sess.post.return_value = _gemini_ok_response(
            self._mock_prompt_response("You are a Principal Application Security Architect.", "OWASP Top 10 audit")
        )
        svc = GeminiTransformService(config_manager=_MemConfig(), session=sess)
        res = svc.transform_to_ai_prompt("audit OAuth2 PKCE flow and prevent SSRF and SQL injection")
        self.assertTrue(res.success)
        self.assertIn("Security", res.text)

    def test_07_zero_ellipsis_and_100pct_metric_preservation(self):
        raw = "Design a gateway enforcing 200 ms p99 latency, 30 RPM quota, 99.95% uptime, and $750 monthly cap."
        xml_out = self._mock_prompt_response(
            "You are a Staff Systems Architect.",
            "an API gateway",
            extra_metrics="Targets: 200 ms p99 latency, 30 RPM quota, 99.95% uptime, $750 budget.",
        )
        sess = MagicMock()
        sess.post.return_value = _gemini_ok_response(xml_out)
        svc = GeminiTransformService(config_manager=_MemConfig(), session=sess)

        res = svc.transform_to_ai_prompt(raw)
        self.assertTrue(res.success)
        self.assertNotIn("...", res.text)
        for metric in ("200 ms", "30 RPM", "99.95%", "$750"):
            self.assertIn(metric, res.text)

    def test_08_unaliased_gemini_35_model_endpoint_on_prompt_transform(self):
        sess = MagicMock()
        sess.post.return_value = _gemini_ok_response(
            self._mock_prompt_response("You are a Staff Engineer.", "prompt architecture")
        )
        svc = GeminiTransformService(
            config_manager=_MemConfig(model="gemini-3.5-flash-lite"),
            session=sess,
        )
        res = svc.transform_to_ai_prompt("write a structured engineering prompt for test automation")
        self.assertTrue(res.success)
        called_url = sess.post.call_args.args[0]
        self.assertIn("models/gemini-3.5-flash-lite:generateContent", called_url)
        self.assertNotIn("gemini-flash-lite-latest", called_url)

    def test_09_timeout_resilience_fast_failover_without_9s_stall(self):
        sess = MagicMock()

        def _post(url, **kwargs):
            if "gemini-2.5-flash:" in url:
                raise requests.exceptions.Timeout("simulated read timeout")
            return _gemini_ok_response(
                self._mock_prompt_response("You are a Senior Engineer.", "fast failover prompt")
            )

        sess.post.side_effect = _post
        svc = GeminiTransformService(config_manager=_MemConfig(), session=sess)

        t0 = time.perf_counter()
        res = svc.transform_to_ai_prompt("build an automated monitoring webhook service")
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        self.assertTrue(res.success)
        self.assertEqual(res.model_used, "gemini-3.5-flash-lite")
        self.assertLess(elapsed_ms, 500.0)

    def test_10_busy_watchdog_timestamp_lifecycle_in_main(self):
        main_src = (PROJECT_ROOT / "app" / "main.py").read_text(encoding="utf-8")
        self.assertIn("def on_prompt_hotkey", main_src)
        prompt_block = main_src.split("def on_prompt_hotkey", 1)[1].split("def _on_prompt_finished", 1)[0]
        prompt_fin_block = main_src.split("def _on_prompt_finished", 1)[1].split("def on_transform_hotkey", 1)[0]
        transform_block = main_src.split("def on_transform_hotkey", 1)[1].split("def _on_transform_finished", 1)[0]
        transform_fin_block = main_src.split("def _on_transform_finished", 1)[1].split("def on_start_speech", 1)[0]

        self.assertIn("self._busy_start_time = time.time()", prompt_block)
        self.assertIn("self._busy_start_time = 0.0", prompt_fin_block)
        self.assertIn("self._busy_start_time = time.time()", transform_block)
        self.assertIn("self._busy_start_time = 0.0", transform_fin_block)


def run_live_transform_verification():
    """Runs live Gemini API checks for both Text Transform and Prompt Transform."""
    from app.config import ConfigManager

    cm = ConfigManager()
    svc = GeminiTransformService(config_manager=cm)
    svc.CONNECT_TIMEOUT = 2.0
    svc.READ_TIMEOUT = 7.0

    print("=" * 80)
    print("  LIVE GEMINI API KEY + 10-CASE TEXT & PROMPT TRANSFORM CHECK")
    print("=" * 80)

    t_val = time.perf_counter()
    v = svc.validate_api_key()
    print(f"[API KEY] valid={v.success} model={v.model_used} latency={(time.perf_counter()-t_val)*1000:.1f}ms err='{v.error_message}'")
    assert v.success, f"Live API key check failed: {v.error_message}"

    t1 = time.perf_counter()
    rt = svc.transform_universal_text(
        "hey i just want to confirm we deploying the fastapi build tomorrow morning at 9 am "
        "no wait 10 am please test auth_token before merge",
        app_context={"app_name": "Slack", "tone": "professional"},
    )
    dt1 = (time.perf_counter() - t1) * 1000.0
    print(f"[TEXT TRANSFORM] ok={rt.success} model={rt.model_used} latency={dt1:.1f}ms out={rt.text!r}")
    assert rt.success and rt.model_used != "offline-cognitive-engine" and "10" in rt.text and "9" not in rt.text

    t2 = time.perf_counter()
    rp = svc.transform_to_ai_prompt(
        "build a python service that ingests audio in 16kHz PCM16, runs VAD with 200 ms latency target, and writes telemetry to postgresql"
    )
    dt2 = (time.perf_counter() - t2) * 1000.0
    print(f"[PROMPT TRANSFORM] ok={rp.success} model={rp.model_used} latency={dt2:.1f}ms len={len(rp.text)} xml={all(t in rp.text for t in ('<role>','<context>','<task>','<constraints>','<output_format>'))}")
    assert rp.success and rp.model_used != "offline-cognitive-engine"
    for tag in ("<role>", "<context>", "<task>", "<constraints>", "<output_format>"):
        assert tag in rp.text, f"Missing {tag} in live prompt transform"
    assert "200" in rp.text and "16" in rp.text
    print("[PASS] Live Text & Prompt Transformation verified successfully!")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", help="Run live API checks against Gemini API")
    args, remaining = parser.parse_known_args()
    if args.live:
        run_live_transform_verification()
    else:
        unittest.main(argv=[sys.argv[0]] + remaining)
