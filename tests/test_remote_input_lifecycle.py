"""Ordinary Windows input must be released when a LAN session disappears."""

import contextlib
import os
import tempfile
import time
import unittest
from unittest.mock import patch

import lan_remote as lan
from tests.test_lan_remote import make_state


class WindowsHeldInputTests(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        tmpdir = self.stack.enter_context(tempfile.TemporaryDirectory())
        self.stack.enter_context(patch.dict(os.environ, {"APPDATA": tmpdir}))
        def replace(obj, name, **kwargs):
            return self.stack.enter_context(patch.object(obj, name, **kwargs))
        replace(lan, "IS_MACOS", new=False)
        replace(lan, "IS_WINDOWS", new=True)
        self.secure = replace(lan, "secure_desktop_active", return_value=False)
        self.locked = replace(lan, "current_session_locked", return_value=False)
        self.elevated = replace(lan, "try_send_elevated_input", return_value=False)
        self.send = replace(lan, "handle_remote_input")
        self.secure_send = replace(lan, "send_secure_input")
        replace(lan, "desktop_cursor_payload", return_value={"x": 83, "y": 74})
        self.state = make_state(lan.SettingsStore())
        self.server = lan.RemoteServer(("127.0.0.1", 0), lan.RemoteHandler, self.state)
        self.addCleanup(self.server.server_close)

    def start_session(self):
        sid = "windows-test-session"
        self.state.touch_remote_session(sid, "interop-controller", "Mac", False, "127.0.0.1")
        return sid

    def dispatch(self, kind, **payload):
        lan.dispatch_remote_input(self.state, {"type": kind, **payload})

    def test_end_uses_only_successful_unmatched_downs_at_current_pointer(self):
        sid = self.start_session()
        self.dispatch("key_down", code="ControlLeft", key="Control")
        self.dispatch("key_down", code="ControlLeft", key="Control")
        self.dispatch("native_key_down", scan_code=0x2e)
        self.dispatch("native_key_up", scan_code=0x2e)
        self.dispatch("mouse_down", button=1, x=5, y=8)
        with patch.object(lan, "handle_remote_input", side_effect=OSError):
            with self.assertRaises(OSError):
                self.dispatch("native_key_down", scan_code=0x31)
        self.send.reset_mock()
        self.assertTrue(self.state.end_remote_session(sid))
        self.assertEqual([call.args[0] for call in self.send.call_args_list], [
            {"type": "mouse_up", "button": 1, "monitor": "all", "x": 83, "y": 74},
            {"type": "key_up", "code": "ControlLeft", "key": "Control"},
        ])
        self.assertFalse(self.state.held_windows_inputs)

    def test_periodic_cleanup_on_heartbeat_timeout_and_legacy_idle(self):
        self.start_session()
        self.dispatch("native_key_down", scan_code=0x1d, extended=True)
        self.state.active_remote_session["last_seen"] = time.time() - lan.ACTIVE_REMOTE_SESSION_TTL_SECONDS - 1
        self.server.service_actions()
        self.send.assert_called_with({"type": "native_key_up", "scan_code": 0x1d, "extended": True})
        self.assertIsNone(self.state.active_remote_session)
        self.dispatch("native_key_down", scan_code=0x1e)
        self.state.last_remote_input_at = time.monotonic() - lan.ACTIVE_REMOTE_SESSION_TTL_SECONDS - 1
        self.server.next_session_check = 0
        self.server.service_actions()
        self.send.assert_called_with({"type": "native_key_up", "scan_code": 0x1e})

    def test_view_only_shutdown_and_locked_boundary(self):
        self.dispatch("key_down", code="ShiftLeft")
        self.state.set_view_only(True)
        self.send.assert_called_with({"type": "key_up", "code": "ShiftLeft"})
        with self.assertRaises(PermissionError):
            self.dispatch("key_down", code="ShiftLeft")
        self.state.set_view_only(False)
        for boundary in [self.secure, self.locked]:
            with self.subTest(boundary=boundary):
                sid = self.start_session()
                self.dispatch("native_key_down", scan_code=0x1d)
                boundary.return_value = True
                self.send.reset_mock()
                self.elevated.reset_mock()
                self.state.end_remote_session(sid)
                self.assertFalse(self.state.held_windows_inputs)
                self.elevated.assert_not_called()
                self.send.assert_not_called()
                self.secure_send.assert_not_called()
                boundary.return_value = False
        self.dispatch("native_key_down", scan_code=0x1e)
        self.server.server_close()
        self.send.assert_called_with({"type": "native_key_up", "scan_code": 0x1e})
        with self.assertRaises(PermissionError):
            self.dispatch("native_key_down", scan_code=0x1e)
