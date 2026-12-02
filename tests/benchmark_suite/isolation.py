"""
BenchmarkIsolationContext: Extends IsolatedWorkspace to guarantee zero writes to
runtime/, recordings/, %LOCALAPPDATA%, or reports/, and clean credential isolation.
"""
from pathlib import Path
from typing import Any, Dict, Optional

from tests.e2e.e2e_helpers import IsolatedWorkspace


class BenchmarkIsolationContext:
    """
    Wraps IsolatedWorkspace and additionally patches:
    - app.config.WORKSPACE_RECORDINGS_DIR
    - app.audio_recorder.get_recordings_dir
    - app.benchmark.benchmark_engine.METRICS_FILE
    - app.vocabulary.vocab_engine.VocabularyEngine._cached_instance
    - app.config.DEFAULT_CONFIG['api_key' / 'groq_api_key' / 'deepgram_api_key'] (when zero_default_keys=True)
    - Optional OfflineSpeechEngine cache reset for cold-start measurements
    """

    def __init__(
        self,
        clear_env_keys: bool = True,
        zero_default_keys: Optional[bool] = None,
        env_overrides: Optional[Dict[str, str]] = None,
        reset_whisper_cache: bool = False,
    ):
        self.clear_env_keys = clear_env_keys
        self.zero_default_keys = clear_env_keys if zero_default_keys is None else bool(zero_default_keys)
        self.env_overrides = dict(env_overrides or {})
        self.reset_whisper_cache = reset_whisper_cache
        self._inner: Optional[IsolatedWorkspace] = None
        self.tmp_path: Optional[Path] = None
        self._saved_ws_recordings_dir: Any = None
        self._saved_get_recordings_dir: Any = None
        self._saved_metrics_file: Any = None
        self._saved_default_keys: Dict[str, Any] = {}
        self._has_deepgram_default: bool = False

    def __enter__(self) -> "BenchmarkIsolationContext":
        import app.config as app_config
        import app.audio_recorder as audio_recorder
        import app.benchmark.benchmark_engine as bench_engine

        self._inner = IsolatedWorkspace(
            clear_env_keys=self.clear_env_keys,
            env_overrides=self.env_overrides,
        )
        self._inner.__enter__()
        self.tmp_path = self._inner.tmp_path
        assert self.tmp_path is not None

        ws_rec = self.tmp_path / "workspace_recordings"
        ws_rec.mkdir(parents=True, exist_ok=True)
        rec_dir = self.tmp_path / "recordings"
        rec_dir.mkdir(parents=True, exist_ok=True)

        self._saved_ws_recordings_dir = app_config.WORKSPACE_RECORDINGS_DIR
        app_config.WORKSPACE_RECORDINGS_DIR = ws_rec

        self._saved_get_recordings_dir = audio_recorder.get_recordings_dir
        audio_recorder.get_recordings_dir = lambda: rec_dir

        self._saved_metrics_file = bench_engine.METRICS_FILE
        bench_engine.METRICS_FILE = str(self.tmp_path / "metrics.json")

        if self.zero_default_keys:
            for k in ("api_key", "groq_api_key", "deepgram_api_key"):
                if k in app_config.DEFAULT_CONFIG:
                    self._saved_default_keys[k] = app_config.DEFAULT_CONFIG[k]
                    app_config.DEFAULT_CONFIG[k] = ""
                else:
                    if k == "deepgram_api_key":
                        self._has_deepgram_default = False
                    app_config.DEFAULT_CONFIG[k] = ""

        try:
            from app.vocabulary.vocab_engine import VocabularyEngine
            VocabularyEngine._cached_instance = None
        except Exception:
            pass

        if self.reset_whisper_cache:
            self.clear_whisper_cache()

        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        import app.config as app_config
        import app.audio_recorder as audio_recorder
        import app.benchmark.benchmark_engine as bench_engine

        try:
            from app.vocabulary.vocab_engine import VocabularyEngine
            VocabularyEngine._cached_instance = None
        except Exception:
            pass

        if self.zero_default_keys:
            for k in ("api_key", "groq_api_key", "deepgram_api_key"):
                if k in self._saved_default_keys:
                    app_config.DEFAULT_CONFIG[k] = self._saved_default_keys[k]
                elif k == "deepgram_api_key" and not self._has_deepgram_default:
                    app_config.DEFAULT_CONFIG.pop(k, None)
            self._saved_default_keys.clear()

        if self._saved_metrics_file is not None:
            bench_engine.METRICS_FILE = self._saved_metrics_file
        if self._saved_get_recordings_dir is not None:
            audio_recorder.get_recordings_dir = self._saved_get_recordings_dir
        if self._saved_ws_recordings_dir is not None:
            app_config.WORKSPACE_RECORDINGS_DIR = self._saved_ws_recordings_dir

        if self._inner is not None:
            self._inner.__exit__(exc_type, exc_val, exc_tb)
            self._inner = None

    @staticmethod
    def clear_whisper_cache() -> None:
        try:
            from app.offline.offline_engine import OfflineSpeechEngine
            OfflineSpeechEngine._whisper_models.clear()
            OfflineSpeechEngine._whisper_instance = None
            OfflineSpeechEngine._active_model_name = "tiny.en"
        except Exception:
            pass

    def create_config(self, *args, **kwargs):
        assert self._inner is not None
        return self._inner.create_config(*args, **kwargs)
