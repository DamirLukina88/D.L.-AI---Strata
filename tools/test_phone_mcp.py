#!/usr/bin/env python3
"""tools/test_phone_mcp.py - Unit tests for tools/phone_mcp.py.

Verifies:
1. Schema Integrity: all 12 tools match the MCP tool schema.
2. Tool Dispatch & Payload: JSON-RPC formats and argument handling.
3. Offline Phone Fallback: graceful, non-crashing responses when unreachable.
"""
import json
import unittest
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import phone_mcp as M


class TestPhoneMcpServer(unittest.TestCase):
    def setUp(self):
        # Setup server instance with simulated offline environment
        self.server = M.PhoneMcpServer(base_url="http://127.0.0.1:9999", adb_enabled=False)

    def test_schema_integrity(self):
        """Test 1: Schema Integrity - all 12 tools match the MCP specification."""
        req = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/list",
            "params": {}
        }
        res = self.server.handle(req)
        self.assertIn("result", res)
        tools = res["result"].get("tools", [])

        expected_tools = {
            "phone_toggle_torch",
            "phone_get_battery",
            "phone_set_volume",
            "phone_set_alarm",
            "phone_launch_app",
            "phone_get_recent_notifications",
            "phone_get_2fa_code",
            "phone_get_now_playing",
            "phone_control_media",
            "phone_camera_snap",
            "phone_get_last_photo",
            "phone_get_gallery_image",
            "phone_get_screen",
            "phone_play_music",
            "phone_read_sensors",
            "phone_sensor_stream",
            "phone_clipboard",
            "phone_files",
            "phone_calendar",
            "phone_poweramp_play",
            "phone_poweramp_control",
            "phone_poweramp_library",
        }

        found_names = {t["name"] for t in tools}
        self.assertEqual(len(tools), 22, f"Expected 22 tools, got {len(tools)}: {found_names}")
        self.assertEqual(found_names, expected_tools, f"Missing tool declarations: {expected_tools - found_names}")

        for tool in tools:
            name = tool.get("name")
            self.assertTrue(name.startswith("phone_"), f"Tool name must start with 'phone_': {name}")
            self.assertTrue(bool(tool.get("description")), f"Tool {name} must have a description")
            schema = tool.get("inputSchema", {})
            self.assertEqual(schema.get("type"), "object", f"Tool {name} inputSchema must be type 'object'")
            self.assertIsInstance(schema.get("properties"), dict, f"Tool {name} inputSchema must have properties dict")

            # Check specific required fields
            if name == "phone_toggle_torch":
                self.assertIn("enabled", schema.get("required", []))
                self.assertEqual(schema["properties"]["enabled"]["type"], "boolean")
            elif name == "phone_set_volume":
                self.assertIn("stream", schema.get("required", []))
                self.assertIn("level", schema.get("required", []))
            elif name == "phone_set_alarm":
                self.assertIn("hour", schema.get("required", []))
                self.assertIn("minute", schema.get("required", []))
            elif name == "phone_launch_app":
                self.assertIn("package_or_name", schema.get("required", []))
            elif name == "phone_control_media":
                self.assertIn("action", schema.get("required", []))

    def test_tool_dispatch_and_payload(self):
        """Test 2: Tool Dispatch & Payload - verify JSON-RPC format and routing."""
        # Create a mock server that simulates active companion replies
        mock_server = M.PhoneMcpServer(base_url="http://127.0.0.1:9999", adb_enabled=False)
        mock_server.is_companion_connected = lambda: True
        mock_server._call_companion_api = lambda tool, args, timeout=6.0: f"MockExecuted: {tool} with {json.dumps(args)}"

        test_cases = [
            ("phone_toggle_torch", {"enabled": True}),
            ("phone_get_battery", {}),
            ("phone_set_volume", {"stream": "media", "level": 12}),
            ("phone_set_alarm", {"hour": 7, "minute": 30, "label": "Morning Workout"}),
            ("phone_launch_app", {"package_or_name": "spotify"}),
            ("phone_control_media", {"action": "play"}),
            ("phone_camera_snap", {"prompt": "inspect desk"}),
            ("phone_get_screen", {}),
        ]

        for i, (tool_name, args) in enumerate(test_cases, start=10):
            req = {
                "jsonrpc": "2.0",
                "id": i,
                "method": "tools/call",
                "params": {
                    "name": tool_name,
                    "arguments": args
                }
            }
            res = mock_server.handle(req)
            self.assertEqual(res.get("id"), i)
            self.assertIn("result", res)
            content = res["result"].get("content", [])
            self.assertTrue(len(content) > 0)
            text = content[0].get("text", "")
            self.assertIn(f"MockExecuted: {tool_name}", text)
            self.assertFalse(res["result"].get("isError", False))

    def test_offline_phone_fallback(self):
        """Test 3: Offline Phone Fallback - returns graceful message when unreachable."""
        # With adb_enabled=False and unreachable base_url
        req = {
            "jsonrpc": "2.0",
            "id": 99,
            "method": "tools/call",
            "params": {
                "name": "phone_toggle_torch",
                "arguments": {"enabled": True}
            }
        }
        res = self.server.handle(req)
        self.assertEqual(res.get("id"), 99)
        self.assertIn("result", res)
        self.assertTrue(res["result"].get("isError", False), "Result should indicate error state when offline")
        text = res["result"]["content"][0]["text"]
        self.assertIn("unreachable", text.lower())
        self.assertIn("companion app", text.lower())

    def test_adb_off_flag(self):
        """While the helmet test's flag file exists, adb is never tried; without it, it is."""
        import tempfile
        from unittest import mock
        server = M.PhoneMcpServer(base_url="http://127.0.0.1:9999", adb_enabled=True)
        with tempfile.TemporaryDirectory() as d:
            flag = Path(d) / "phone-adb-off"
            with mock.patch.object(M, "ADB_OFF_FLAG", flag), mock.patch.object(M.subprocess, "run") as run:
                run.return_value = mock.Mock(returncode=0, stdout="device\n")
                flag.touch()
                self.assertFalse(server._is_adb_connected())
                self.assertIsNone(server._run_adb_cmd(["shell", "true"]))
                run.assert_not_called()
                flag.unlink()
                self.assertTrue(server._is_adb_connected())
                run.assert_called()

    def test_adb_shell_arguments_are_quoted(self):
        """adb shell joins its arguments into one sh command line on the phone: a model's alarm label, path or
        package ran as commands there, an event id of "_id!=0" deleted every event, and push sent any PC file."""
        import shlex
        import tempfile
        from unittest import mock
        server = M.PhoneMcpServer(base_url="http://127.0.0.1:9999", adb_enabled=True)
        sent = []

        def run(cmd, **k):
            sent.append(cmd)
            return mock.Mock(returncode=0, stdout="device\n" if cmd[1:] == ["get-state"] else "ok")
        with mock.patch.object(server, "_is_adb_connected", return_value=True), \
                mock.patch.object(M.subprocess, "run", side_effect=run):
            server._execute_via_adb("phone_set_alarm", {"hour": 7, "minute": 0, "label": "x; pm uninstall com.foo"})
            line = " ".join(next(c for c in sent if "SET_ALARM" in " ".join(c))[2:])
            self.assertIn("x; pm uninstall com.foo", shlex.split(line))           # one word on the phone's sh
            sent.clear()
            server._execute_via_adb("phone_files", {"action": "search", "path": "/sdcard/a' ; rm -rf / ; '",
                                                    "pattern": "x"})
            find = [c for c in sent if "find" in " ".join(c)][0][2]
            self.assertEqual(shlex.split(find)[1], "/sdcard/a' ; rm -rf / ; '")
            self.assertIn("is not an app's package name",
                          server._execute_via_adb("phone_launch_app", {"package_or_name": "a;reboot"}))
            self.assertIn("a number", server._execute_via_adb("phone_calendar", {"action": "delete",
                                                                                  "event_id": "_id!=0 OR 1"}))
            with tempfile.TemporaryDirectory() as d, mock.patch.dict(M.os.environ, {"STRATA_WORKSPACE_DIR": d}):
                out = server._execute_via_adb("phone_files", {"action": "push", "path": "/sdcard/Download/",
                                                              "workspace_path": str(Path.home() / ".bashrc")})
            self.assertIn("only files in the workspace", out)

    def test_adb_alarm_says_not_set_when_adb_fails(self):
        """2026-12-27: the adb path answered "Alarm set" even when adb never reached the phone."""
        from unittest import mock
        server = M.PhoneMcpServer(base_url="http://127.0.0.1:9999", adb_enabled=True)
        with mock.patch.object(server, "_run_adb_cmd", return_value=None):
            self.assertTrue(server._execute_via_adb("phone_set_alarm", {"hour": 7, "minute": 0}).startswith("Alarm NOT set"))
        with mock.patch.object(server, "_run_adb_cmd", return_value="Starting: Intent { act=android.intent.action.SET_ALARM }"):
            out = server._execute_via_adb("phone_set_alarm", {"hour": 7, "minute": 5})
            self.assertTrue(out.startswith("Sent the 07:05 alarm"), out)
            self.assertIn("not checked", out)

    def test_a_glob_in_a_phone_path_still_expands(self):
        import subprocess
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            for n in ("a.jpg", "b.jpg", "c.txt"):
                Path(d, n).write_text("x")
            out = subprocess.run(["sh", "-c", "ls " + M.sh_glob_quote(f"{d}/*.jpg")], capture_output=True, text=True)
            self.assertEqual(sorted(Path(x).name for x in out.stdout.split()), ["a.jpg", "b.jpg"])
            bad = M.sh_glob_quote(f"{d}/x' ; touch {d}/pwned ; '")
            subprocess.run(["sh", "-c", "ls " + bad], capture_output=True)
            self.assertFalse(Path(d, "pwned").exists())       # quoted: no command ran

    def test_multilingual_otp_extraction(self):
        """Verify regex extraction for Croatian and English 2FA / OTP codes."""
        cases = [
            ("Your verification code is 849201", "849201"),
            ("Google: 492019 is your verification code", "492019"),
            ("PBZ: jednokratna lozinka 382910 za prijavu", "382910"),
            ("e-Gradjani: Vasa jednokratna zaporka za prijavu je 849201. Vrijedi 5 minuta.", "849201"),
            ("Zagrebacka banka: vas jednokratni kod je 719204", "719204"),
            ("Erste: vas aktivacijski kod: 582103", "582103"),
            ("Vas sigurnosni kod za prijavu je 940182", "940182"),
        ]
        for text, expected in cases:
            code = M.extract_otp_code(text)
            self.assertEqual(code, expected, f"Failed to extract '{expected}' from: '{text}'")

    def test_server_relay_dispatch_and_headers(self):
        """Test 5: Headers include Authorization and x-api-key when api_key is configured."""
        server = M.PhoneMcpServer(base_url="http://127.0.0.1:8080", adb_enabled=False, api_key="secret-key-123")
        headers = server._headers(json_type=True)
        self.assertEqual(headers.get("Authorization"), "Bearer secret-key-123")
        self.assertEqual(headers.get("x-api-key"), "secret-key-123")
        self.assertEqual(headers.get("Content-Type"), "application/json")

        headers_no_json = server._headers(json_type=False)
        self.assertNotIn("Content-Type", headers_no_json)
        self.assertEqual(headers_no_json.get("Authorization"), "Bearer secret-key-123")

    def test_companion_relay_execution(self):
        """Test 6: Companion API relay successfully dispatches tool and parses result."""
        import io
        from unittest.mock import patch, MagicMock

        server = M.PhoneMcpServer(base_url="http://127.0.0.1:8080", adb_enabled=False, api_key="test-key")

        mock_resp = MagicMock()
        mock_resp.read.return_value = json.dumps({"result": "Battery: 99%\nCharging: Yes\nHealth: Good"}).encode("utf-8")
        mock_resp.__enter__.return_value = mock_resp
        mock_resp.__exit__.return_value = None

        with patch("urllib.request.urlopen", return_value=mock_resp) as mock_urlopen:
            res = server._call_companion_api("phone_get_battery", {})
            self.assertIsNotNone(res)
            self.assertIn("Battery: 99%", res)
            self.assertEqual(mock_urlopen.call_count, 1)


if __name__ == "__main__":
    unittest.main()
