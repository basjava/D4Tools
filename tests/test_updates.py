import io
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import updates


class _FakeResponse:
    def __init__(self, body, *, headers=None, chunk_size=None):
        self._stream = io.BytesIO(body)
        self.headers = headers or {}
        self._chunk_size = chunk_size

    def read(self, size=-1):
        if self._chunk_size is not None and (size < 0 or size > self._chunk_size):
            size = self._chunk_size
        return self._stream.read(size)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False


class UpdateCheckTests(unittest.TestCase):
    def test_parse_and_compare_versions(self):
        self.assertEqual(updates.parse_version("v0.7.1"), (0, 7, 1))
        self.assertEqual(updates.parse_version("0.7.1-preview.1"), (0, 7, 1))
        self.assertTrue(updates.is_newer("0.8.0", "0.7.1"))
        self.assertFalse(updates.is_newer("0.7.1", "0.7.1"))
        self.assertFalse(updates.is_newer("0.7.0", "0.7.1"))

    def test_select_exe_asset_prefers_d4tools_exe(self):
        assets = [
            {"name": "v0.7.17.zip", "browser_download_url": "https://gitee.com/basjava/D4Tools/archive/v0.7.17.zip"},
            {"name": "D4Tools-0.7.17-abc.exe", "browser_download_url": "https://gitee.com/basjava/D4Tools/releases/download/v0.7.17/D4Tools-0.7.17-abc.exe"},
            {"name": "D4Tools.exe", "browser_download_url": "https://gitee.com/basjava/D4Tools/releases/download/v0.7.17/D4Tools.exe"},
        ]
        name, url = updates.select_exe_asset(assets)
        self.assertEqual(name, "D4Tools.exe")
        self.assertTrue(url.endswith("/D4Tools.exe"))

    def test_select_exe_asset_fallback_and_empty(self):
        assets = [
            {"name": "D4Tools-custom.exe", "browser_download_url": "https://gitee.com/x/D4Tools-custom.exe"},
        ]
        name, url = updates.select_exe_asset(assets)
        self.assertEqual(name, "D4Tools-custom.exe")
        self.assertEqual(url, "https://gitee.com/x/D4Tools-custom.exe")
        self.assertEqual(updates.select_exe_asset([]), (None, None))
        self.assertEqual(updates.select_exe_asset([{"name": "src.zip", "browser_download_url": "https://x/a.zip"}]), (None, None))

    def test_check_latest_release_gitee_payload_update_and_current(self):
        payload = {
            "id": 1533179,
            "tag_name": "v0.8.0",
            "body": "Fix things",
            "assets": [
                {"name": "D4Tools.exe", "browser_download_url": "https://gitee.com/basjava/D4Tools/releases/download/v0.8.0/D4Tools.exe"},
                {"name": "v0.8.0.zip", "browser_download_url": "https://gitee.com/basjava/D4Tools/archive/refs/tags/v0.8.0.zip"},
            ],
        }
        with mock.patch("updates.urlopen") as urlopen_mock:
            response = mock.MagicMock()
            response.__enter__.return_value = response
            with mock.patch("updates.json.load", return_value=payload):
                urlopen_mock.return_value = response
                result = updates.check_latest_release("0.7.16")
        self.assertEqual(result["status"], "update")
        self.assertEqual(result["latest"], "0.8.0")
        self.assertEqual(result["url"], "https://gitee.com/basjava/D4Tools/releases/tag/v0.8.0")
        self.assertEqual(
            result["download_url"],
            "https://gitee.com/basjava/D4Tools/releases/download/v0.8.0/D4Tools.exe",
        )
        self.assertEqual(result["asset_name"], "D4Tools.exe")

        payload["tag_name"] = "v0.7.16"
        with mock.patch("updates.urlopen") as urlopen_mock:
            response = mock.MagicMock()
            response.__enter__.return_value = response
            with mock.patch("updates.json.load", return_value=payload):
                urlopen_mock.return_value = response
                result = updates.check_latest_release("0.7.16")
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

    def test_download_release_exe_success_and_progress(self):
        data = b"MZ" + (b"\x00" * 4094)
        progress_events = []
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "D4Tools-0.8.0.exe"
            fake = _FakeResponse(
                data,
                headers={"Content-Type": "application/octet-stream", "Content-Length": str(len(data))},
                chunk_size=1024,
            )
            with mock.patch("updates.urlopen", return_value=fake):
                out = updates.download_release_exe(
                    "https://gitee.com/basjava/D4Tools/releases/download/v0.8.0/D4Tools.exe",
                    dest,
                    progress_cb=lambda d, t, s: progress_events.append((d, t)),
                    min_bytes=1024,
                )
            self.assertEqual(out, dest)
            self.assertEqual(dest.read_bytes(), data)
            self.assertFalse((dest.with_name(dest.name + ".part")).exists())
            self.assertTrue(progress_events)
            self.assertEqual(progress_events[-1], (len(data), len(data)))

    def test_download_release_exe_rejects_html_and_bad_magic_and_truncation(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "D4Tools.exe"
            html_resp = _FakeResponse(b"<html>login</html>", headers={"Content-Type": "text/html; charset=utf-8"})
            with mock.patch("updates.urlopen", return_value=html_resp):
                with self.assertRaises(ValueError):
                    updates.download_release_exe("https://gitee.com/x/D4Tools.exe", dest, min_bytes=4)
            self.assertFalse(dest.exists())

            bad_magic = _FakeResponse(b"PK\x03\x04" + b"\x00" * 2048, headers={"Content-Length": "2052"})
            with mock.patch("updates.urlopen", return_value=bad_magic):
                with self.assertRaises(ValueError):
                    updates.download_release_exe("https://gitee.com/x/D4Tools.exe", dest, min_bytes=100)

            truncated = _FakeResponse(b"MZ" + b"\x00" * 1022, headers={"Content-Length": "2048"})
            with mock.patch("updates.urlopen", return_value=truncated):
                with self.assertRaises(ValueError):
                    updates.download_release_exe("https://gitee.com/x/D4Tools.exe", dest, min_bytes=100)

    def test_download_release_exe_cancel_cleans_part_file(self):
        cancel = threading.Event()
        cancel.set()
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "D4Tools.exe"
            fake = _FakeResponse(b"MZ" + b"\x00" * 4096, headers={"Content-Length": "4098"}, chunk_size=512)
            with mock.patch("updates.urlopen", return_value=fake):
                with self.assertRaises(updates.UpdateCancelledError):
                    updates.download_release_exe(
                        "https://gitee.com/x/D4Tools.exe",
                        dest,
                        cancel_event=cancel,
                        min_bytes=100,
                    )
            self.assertFalse(dest.exists())
            self.assertFalse(dest.with_name(dest.name + ".part").exists())

    def test_clean_subprocess_env_strips_pyinstaller_vars(self):
        fake_env = {
            "PATH": r"C:\Temp\_MEI12345;C:\Windows\System32",
            "_MEIPASS": r"C:\Temp\_MEI12345",
            "_MEIPASS2": r"C:\Temp\_MEI12345",
            "_PYI_ARCHIVE_FILE": r"C:\Desktop\D4Tools.exe",
            "_PYI_CUSTOM_FLAG": "1",
            "TCL_LIBRARY": r"C:\Temp\_MEI12345\_tcl_data",
            "TK_LIBRARY": r"C:\Temp\_MEI12345\_tk_data",
            "SYSTEMROOT": r"C:\Windows",
        }
        with mock.patch.object(sys, "_MEIPASS", r"C:\Temp\_MEI12345", create=True):
            cleaned = updates._clean_subprocess_env(fake_env)
        self.assertNotIn("_MEIPASS", cleaned)
        self.assertNotIn("_MEIPASS2", cleaned)
        self.assertNotIn("_PYI_ARCHIVE_FILE", cleaned)
        self.assertNotIn("_PYI_CUSTOM_FLAG", cleaned)
        self.assertNotIn("TCL_LIBRARY", cleaned)
        self.assertNotIn("TK_LIBRARY", cleaned)
        self.assertEqual(cleaned["SYSTEMROOT"], r"C:\Windows")
        self.assertEqual(cleaned["PATH"], r"C:\Windows\System32")

    def test_build_and_launch_self_updater(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            staged = tmp_path / "D4Tools-0.8.0.exe"
            staged.write_bytes(b"MZ" + b"\x00" * 16)
            target = tmp_path / "O'Connor 桌面" / "D4Tools.exe"
            with mock.patch("updates.subprocess.Popen") as popen_mock:
                script_path = updates.launch_self_updater(staged, target, pid=4321, work_dir=tmp_path)
            self.assertTrue(script_path.is_file())
            raw = script_path.read_bytes()
            self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
            text = raw.decode("utf-8-sig")
            self.assertIn("$PidToWait = 4321", text)
            self.assertIn("O''Connor 桌面", text)
            self.assertIn("Start-Process -FilePath $Target", text)
            popen_mock.assert_called_once()
            cmd = popen_mock.call_args.args[0]
            self.assertEqual(cmd[0], "powershell.exe")
            self.assertIn(str(script_path), cmd)

    def test_cleanup_stale_updates(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            old_part = tmp_path / "old.part"
            fresh_part = tmp_path / "fresh.part"
            keep_txt = tmp_path / "notes.txt"
            old_part.write_bytes(b"1")
            fresh_part.write_bytes(b"2")
            keep_txt.write_text("hi", encoding="utf-8")
            old_time = time.time() - 600
            os.utime(old_part, (old_time, old_time))
            os.utime(keep_txt, (old_time, old_time))
            updates.cleanup_stale_updates(tmp_path, max_age_seconds=120)
            self.assertFalse(old_part.exists())
            self.assertTrue(fresh_part.exists())
            self.assertTrue(keep_txt.exists())


if __name__ == "__main__":
    unittest.main()
