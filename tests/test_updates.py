from pathlib import Path
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import updates


class UpdateCheckTests(unittest.TestCase):
    def test_parse_and_compare_versions(self):
        self.assertEqual(updates.parse_version("v0.7.1"), (0, 7, 1))
        self.assertEqual(updates.parse_version("0.7.1-preview.1"), (0, 7, 1))
        self.assertTrue(updates.is_newer("0.8.0", "0.7.1"))
        self.assertFalse(updates.is_newer("0.7.1", "0.7.1"))
        self.assertFalse(updates.is_newer("0.7.0", "0.7.1"))

    def test_check_latest_release_update_and_current(self):
        payload = {"tag_name": "v0.8.0", "html_url": "https://github.com/basjava/D4Tools/releases/tag/v0.8.0"}
        with mock.patch("updates.urlopen") as urlopen_mock:
            response = mock.MagicMock()
            response.__enter__.return_value = response
            response.read.return_value = b""
            with mock.patch("updates.json.load", return_value=payload):
                urlopen_mock.return_value = response
                result = updates.check_latest_release("0.7.1")
        self.assertEqual(result["status"], "update")
        self.assertEqual(result["latest"], "0.8.0")

        payload["tag_name"] = "v0.7.1"
        with mock.patch("updates.urlopen") as urlopen_mock:
            response = mock.MagicMock()
            response.__enter__.return_value = response
            with mock.patch("updates.json.load", return_value=payload):
                urlopen_mock.return_value = response
                result = updates.check_latest_release("0.7.1")
        self.assertEqual(result["status"], "current")

    def test_check_latest_release_error_is_soft(self):
        with mock.patch("updates.urlopen", side_effect=TimeoutError("slow")):
            result = updates.check_latest_release("0.7.1")
        self.assertEqual(result["status"], "error")
        self.assertIn("url", result)

    def test_check_latest_release_network_error(self):
        with mock.patch("updates.urlopen", side_effect=updates.URLError("offline")):
            result = updates.check_latest_release("0.7.1")
        self.assertEqual(result["status"], "error")
        self.assertIn("url", result)


if __name__ == "__main__":
    unittest.main()
