"""Exercise Mac hosting through the same HTTP and CONNECT requests used by both clients."""

import contextlib
import http.client
import io
import json
import os
import socket
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

from tests.test_macos_backend import mac

if mac:
    import lan_remote as lan
    from PIL import Image
    from tests.test_lan_remote import make_state


@unittest.skipUnless(sys.platform == "darwin" and mac, "Mac host with PyObjC required")
class MacInteropTests(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        directory = self.stack.enter_context(tempfile.TemporaryDirectory())
        self.stack.enter_context(patch.dict(os.environ, {"APPDATA": directory}))

        self.screen_permission = self.replace(mac.CG, "CGPreflightScreenCaptureAccess", return_value=True)
        self.input_permission = self.replace(mac.CG, "CGPreflightPostEventAccess", return_value=True)
        self.locked = self.replace(mac, "session_locked", return_value=False)
        self.ask_permission = self.replace(mac, "request_permission", return_value=True)
        self.post_input = self.replace(mac.CG, "CGEventPost")
        self.replace(mac, "enumerate_monitors", return_value=[
            {"id": "1", "label": "内置屏幕", "primary": True, "width": 1600, "height": 900, "top": 0, "left": 0}
        ])
        sample = io.BytesIO()
        Image.new("RGB", (320, 180), color="blue").save(sample, "JPEG")
        self.frame = sample.getvalue()
        self.capture = self.replace(mac, "capture_screen_jpeg", return_value=self.frame)
        self.stack.callback(mac.release_input)

        self.state = make_state(lan.SettingsStore())
        self.server = lan.RemoteServer(("127.0.0.1", 0), lan.RemoteHandler, self.state)
        self.state.port = self.server.server_port
        self.origin = f"http://127.0.0.1:{self.state.port}"
        worker = threading.Thread(target=lambda: self.server.serve_forever(poll_interval=.03), daemon=True)
        worker.start()
        self.stack.callback(worker.join, 3)
        self.stack.callback(self.server.server_close)
        self.stack.callback(self.server.shutdown)

    def replace(self, obj, name, **kwargs):
        return self.stack.enter_context(patch.object(obj, name, **kwargs))

    def request(self, method, path, token=None, payload=None, **headers):
        if token:
            headers["X-Remote-Token"] = token
        data = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(payload).encode()
        conn = http.client.HTTPConnection("127.0.0.1", self.state.port, timeout=3)
        try:
            conn.request(method, path, body=data, headers=headers)
            with conn.getresponse() as response:
                return response.status, response.headers, response.read()
        finally:
            conn.close()

    def verify(self):
        status, _, body = self.request("POST", "/api/verify", self.state.token)
        self.assertEqual(status, 200)
        result = json.loads(body)
        self.assertTrue(result["os"].startswith("macOS"))
        self.assertIn(lan.DESKTOP_MJPEG_CAPABILITY, result["video_capabilities"])
        self.assertNotIn(lan.NATIVE_VIDEO_CAPABILITY, result["video_capabilities"])
        return result["session_token"]

    def test_verify_monitors_snapshot_and_desktop_stream(self):
        for path in ("/screen", "/screen-stream?desktop=1", "/monitors"):
            self.assertEqual(self.request("GET", path)[0], 401)
        self.capture.assert_not_called()
        token = self.verify()
        status, _, body = self.request("GET", "/monitors", token)
        self.assertEqual(status, 200)
        monitors = json.loads(body)["monitors"]
        self.assertEqual([(m["id"], m["width"], m["height"]) for m in monitors],
                         [("all", 1600, 900), ("1", 1600, 900)])
        status, headers, body = self.request("GET", "/screen?monitor=1&cursor=0", token)
        self.assertEqual((status, headers.get_content_type(), body), (200, "image/jpeg", self.frame))
        self.assertEqual(self.request("GET", "/screen-stream?monitor=1", token)[0], 409)

        # A bounded producer closes the multipart response after two synthetic frames.
        self.capture.side_effect = [self.frame, self.frame, RuntimeError("end synthetic stream")]
        status, headers, body = self.request("GET", "/screen-stream?desktop=1&monitor=1&fps=30&quality=smooth", token)
        self.assertEqual((status, headers.get_content_type()), (200, "multipart/x-mixed-replace"))
        stream = io.BytesIO(body)
        for _ in range(2):
            self.assertEqual(stream.readline().strip(), b"--" + headers.get_boundary().encode())
            part = http.client.parse_headers(stream)
            self.assertEqual(part.get_content_type(), "image/jpeg")
            self.assertEqual((part["X-Remote-Width"], part["X-Remote-Height"]), ("1600", "900"))
            self.assertEqual(stream.read(int(part["Content-Length"])), self.frame)
            self.assertEqual(stream.readline(), b"\r\n")
        self.assertEqual(stream.read(), b"")

    def test_windows_native_input_and_browser_input_with_disconnect_cleanup(self):
        cg = mac.CG
        token = self.verify()
        session = {"session_id": "interop-test-session-1", "controller_id": "windows-device",
                   "controller_name": "Windows", "view_only": False}
        self.assertEqual(self.request("POST", "/api/session/heartbeat", token, session)[0], 200)
        with socket.create_connection(("127.0.0.1", self.state.port), timeout=3) as sock, sock.makefile("rb") as r:
            request = (f"CONNECT /input-stream HTTP/1.1\r\nHost: 127.0.0.1\r\n"
                       f"X-Remote-Token: {token}\r\nConnection: keep-alive\r\n\r\n")
            sock.sendall(request.encode("ascii"))
            self.assertIn(b" 200 ", r.readline())
            self.assertEqual(http.client.parse_headers(r)["X-LAN-Input-Protocol"], "1")
            for direction in ("down", "up"):
                message = json.dumps({"type": "native_key_" + direction,
                                      "scan_code": 0x1e, "extended": False}).encode()
                sock.sendall(len(message).to_bytes(4, "big") + message)
                self.assertEqual(r.read(1), b"\0")
        self.assertEqual(self.request("POST", "/input", token, {"type": "key_down", "code": "AltLeft"})[0], 200)
        status, _, body = self.request("POST", "/api/session/end", token, session)
        self.assertEqual((status, json.loads(body)["ended"]), (200, True))
        events = [call.args[1] for call in self.post_input.call_args_list]
        self.assertEqual([cg.CGEventGetIntegerValueField(e, cg.kCGKeyboardEventKeycode) for e in events],
                         [0, 0, 0x3a, 0x3a])
        self.assertTrue(cg.CGEventGetFlags(events[2]) & cg.kCGEventFlagMaskAlternate)
        self.assertFalse(cg.CGEventGetFlags(events[3]) & cg.kCGEventFlagMaskAlternate)

    def test_view_only_missing_permissions_and_lock(self):
        token = self.verify()
        self.state.view_only = True
        event = {"type": "key_press", "code": "KeyB"}
        self.assertEqual(self.request("GET", "/screen", token)[0], 200)
        self.assertEqual(self.request("POST", "/input", token, event)[0], 403)
        self.assertEqual(self.request("CONNECT", "/input-stream", token)[0], 403)
        self.state.view_only = False
        self.screen_permission.return_value = False
        self.input_permission.return_value = False
        for path in ("/screen", "/screen-stream?desktop=1"):
            self.assertEqual(self.request("GET", path, token)[0], 403)
        self.assertEqual(self.request("POST", "/input", token, event)[0], 403)
        self.locked.return_value = True
        self.screen_permission.return_value = self.input_permission.return_value = True
        for path in ("/screen", "/screen-stream?desktop=1"):
            self.assertEqual(self.request("GET", path, token)[0], 423)
        self.assertEqual(self.request("POST", "/input", token, event)[0], 403)
        self.post_input.assert_not_called()
        self.ask_permission.assert_not_called()

    def test_only_local_management_origin_can_request_permission(self):
        path = "/api/macos/permission"
        body = {"kind": "accessibility"}
        self.assertEqual(self.request("POST", path, payload=body)[0], 403)
        self.assertEqual(self.request("POST", path, payload=body, Origin="https://example.org")[0], 403)
        accept = self.server.get_request

        def lan_client():
            connection, (_, port) = accept()
            return connection, ("192.168.1.85", port)

        with patch.object(self.server, "get_request", side_effect=lan_client):
            self.assertEqual(self.request("POST", path, payload=body, Origin=self.origin)[0], 403)
        self.ask_permission.assert_not_called()
        self.assertEqual(self.request("POST", path, payload=body, Origin=self.origin)[0], 200)
        self.ask_permission.assert_called_once_with("accessibility")
