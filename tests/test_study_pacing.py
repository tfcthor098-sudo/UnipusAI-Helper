from __future__ import annotations

import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import UnipusAI_Helper as app
from unipus_helper.study_pacing import estimate_reading_seconds, typing_interval_seconds


class StudyPacingCalculationTests(unittest.TestCase):
    def test_estimates_english_words_and_chinese_characters(self):
        self.assertEqual(estimate_reading_seconds("Two short sentences.", 120), 1.5)
        self.assertEqual(estimate_reading_seconds("中文阅读", 120), 2.0)

    def test_rejects_nonpositive_speed(self):
        with self.assertRaises(ValueError):
            estimate_reading_seconds("Text", 0)
        with self.assertRaises(ValueError):
            typing_interval_seconds(-1)

    def test_converts_typing_speed_to_character_interval(self):
        self.assertAlmostEqual(typing_interval_seconds(120), 0.5)

    def test_config_parses_pacing_defaults_and_rejects_invalid_speed(self):
        import json
        import tempfile

        with tempfile.TemporaryDirectory() as directory:
            config_path = Path(directory) / "config.json"
            config_path.write_text(json.dumps({"username": "user", "password": "pw"}), encoding="utf-8")
            config = app.Config.from_json(str(config_path))
            self.assertFalse(config.study_pacing_enabled)
            self.assertEqual(config.reading_speed_wpm, 220)
            self.assertEqual(config.typing_speed_cpm, 180)

            config_path.write_text(json.dumps({
                "username": "user", "password": "pw", "typing_speed_cpm": 0,
            }), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "30–600"):
                app.Config.from_json(str(config_path))


class _StopEvent:
    def __init__(self, stop_on_wait=False):
        self.waits = []
        self.stop_on_wait = stop_on_wait

    def is_set(self):
        return False

    def wait(self, timeout=None):
        self.waits.append(timeout)
        return self.stop_on_wait


class StudyPacingTypingTests(unittest.TestCase):
    def setUp(self):
        self.driver = MagicMock()
        self.element = MagicMock()
        self.helpers = (
            patch("UnipusAI_Helper.WebDriverHelper.ensure_focused"),
            patch("UnipusAI_Helper.WebDriverHelper.human_like_delay"),
            patch("UnipusAI_Helper.WebDriverHelper.clear_input_verified", return_value=True),
            patch("UnipusAI_Helper.WebDriverHelper._is_element_focused", return_value=True),
        )
        for helper in self.helpers:
            helper.start()
            self.addCleanup(helper.stop)

    def test_types_at_configured_interval(self):
        from UnipusAI_Helper import WebDriverHelper

        stop_event = _StopEvent()
        with patch("UnipusAI_Helper.time.sleep"):
            typed = WebDriverHelper.simulate_typing(
                self.driver, self.element, "abc", char_interval=0.5,
                stop_requested=stop_event)

        self.assertTrue(typed)
        self.assertEqual([call.args[0] for call in self.element.send_keys.call_args_list], list("abc"))
        self.assertEqual(stop_event.waits, [0.5, 0.5, 0.5])

    def test_stop_interrupts_typing(self):
        from UnipusAI_Helper import WebDriverHelper

        stop_event = _StopEvent(stop_on_wait=True)
        typed = WebDriverHelper.simulate_typing(
            self.driver, self.element, "abc", char_interval=0.5,
            stop_requested=stop_event)

        self.assertFalse(typed)
        self.element.send_keys.assert_called_once_with("a")

    def test_reading_pause_waits_once_per_passage_and_can_stop(self):
        solver = object.__new__(app.AISolver)
        solver.config = SimpleNamespace(reading_speed_wpm=60)
        solver._paced_passages = set()
        solver.stop_requested = MagicMock()
        solver.stop_requested.wait.return_value = False
        solver.stop_requested.is_set.return_value = False
        solver._should_stop = lambda: solver.stop_requested.is_set()

        self.assertTrue(app.AISolver._wait_for_reading_passage(solver, "One two three."))
        self.assertEqual(solver.stop_requested.wait.call_args.args[0], 3.0)
        solver.stop_requested.wait.reset_mock()
        self.assertTrue(app.AISolver._wait_for_reading_passage(solver, "One two three."))
        solver.stop_requested.wait.assert_not_called()

        solver.stop_requested.wait.return_value = True
        self.assertFalse(app.AISolver._wait_for_reading_passage(solver, "Different passage."))
        self.assertEqual(len(solver._paced_passages), 1)


if __name__ == "__main__":
    unittest.main()
