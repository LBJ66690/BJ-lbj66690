"""Check runtime config precedence before using paid services."""
from pathlib import Path
import tempfile
import unittest

from backend.config import RuntimeSettings
from backend.agent.quotes import quote_services


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.root / ".env").write_text(
            "TRAVEL_M19_QUOTES=true\nROLLINGGO_HOTEL_API_KEY=repair-test-only-credential\n"
            "TRAVEL_MODEL_PROVIDER=modelarts\n", encoding="utf-8")

    def test_t01_01_quotes_enabled_from_file(self):
        settings = RuntimeSettings.load(self.root, environ={})
        self.assertIn("rollinggo", quote_services(settings))

    def test_t01_02_explicit_zero_overrides_env_file(self):
        settings = RuntimeSettings.load(self.root, environ={"TRAVEL_M19_QUOTES": "0"})
        self.assertEqual(quote_services(settings), {})

    def test_t01_03_launcher_does_not_overwrite_provider_or_effort(self):
        launcher = Path(__file__).resolve().parents[3] / "scripts/start-demo.ps1"
        text = launcher.read_text(encoding="utf-8-sig")
        self.assertNotRegex(text, r"\$env:TRAVEL_MODEL_(?:PROVIDER|REASONING_EFFORT)\s*=")
        settings = RuntimeSettings.load(self.root, environ={
            "TRAVEL_MODEL_PROVIDER": "radeon", "TRAVEL_MODEL_REASONING_EFFORT": "high"})
        self.assertEqual((settings.provider, settings.reasoning_effort), ("radeon", "high"))

    def test_t01_04_invalid_boolean_error_is_safe(self):
        settings = RuntimeSettings.load(self.root, environ={})
        self.assertNotIn("repair-test-only-credential", repr(settings))
        with self.assertRaisesRegex(ValueError, "TRAVEL_M19_QUOTES"):
            RuntimeSettings.load(self.root, environ={"TRAVEL_M19_QUOTES": "repair-test-only-credential"})
