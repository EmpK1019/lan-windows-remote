"""Exercise the real Cocoa controller against a loopback fixture with a synthetic screen.

Run on macOS with the project environment: python tests/macos_controller_e2e.py windows
The test opens its own control window and sends keyboard events only to its process.
"""

import argparse
import io
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import AppKit
import Quartz
import webview
from PIL import Image
from PyObjCTools import AppHelper

import macos_window


def wait_until(check, timeout=5):
    until = time.monotonic() + timeout
    while not check():
        if time.monotonic() >= until:
            raise AssertionError("Timed out waiting for " + repr(check))
        time.sleep(0.04)


class Peer:
    def __init__(self, platform):
        self.platform = platform
        self.translate = True
        self.events = []
        self.ended = False
        self.requests = set()
        buf = io.BytesIO()
        Image.new("RGB", (160, 100), (42, 131, 200)).save(buf, format="JPEG")
        self.frame = buf.getvalue()

    def handoff(self):
        caps = {"mac": [], "windows": ["mjpeg_desktop_v1"], "legacy": ["native_h264_v1", "mjpeg_v1"]}
        return {
            "device": {"name": "Fixture", "id": "peer", "ip": "127.0.0.1", "port": self.port,
                       "os": "macOS 14" if self.platform == "mac" else "Windows 11",
                       "video_capabilities": caps[self.platform]},
            "token": "test", "authMethod": "permanent", "controllerSessionId": "session" * 4,
            "controllerId": "controller", "controllerName": "Test controller",
        }


def handler_for(peer):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, body, mime):
            self.send_response(200)
            self.send_header("Content-Type", mime)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "X-Remote-Token, Content-Type")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            if body is not None:
                self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            if body:
                self.wfile.write(body)

        def do_OPTIONS(self):
            self.reply(b"", "text/plain")

        def do_GET(self):
            url = urlsplit(self.path)
            path = url.path
            result = {"ok": True}
            if path == "/":
                return self.reply((ROOT / "web" / "index.html").read_bytes(), "text/html; charset=utf-8")
            if path == "/api/settings":
                if self.command == "POST":
                    values = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                    peer.translate = values["translate_shortcuts"]
                result["settings"] = {"platform": "macOS", "translate_shortcuts": peer.translate}
            elif path == "/api/remote-window/session":
                result["session"] = peer.handoff()
            elif path == "/monitors":
                result["monitors"] = [{"id": "all", "label": "All", "width": 320, "height": 200}]
            elif path in ("/screen-stream", "/screen", "/input", "/api/session/end"):
                assert parse_qs(url.query)["token"] == ["test"]
                peer.requests.add(path)
                if path == "/screen-stream":
                    assert parse_qs(url.query)["desktop"] == ["1"]
                    self.reply(None, "multipart/x-mixed-replace; boundary=screen")
                    packet = (b"--screen\r\nContent-Type: image/jpeg\r\nContent-Length: " +
                              str(len(peer.frame)).encode() + b"\r\n\r\n" + peer.frame + b"\r\n")
                    try:
                        while not peer.ended:
                            self.wfile.write(packet)
                            self.wfile.flush()
                            time.sleep(0.05)
                    except OSError:
                        pass
                    return
                if path == "/screen":
                    return self.reply(peer.frame, "image/jpeg")
                if path == "/input":
                    peer.events.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                if path == "/api/session/end":
                    peer.ended = True
            self.reply(json.dumps(result).encode(), "application/json")

        do_POST = do_GET

    return Handler


def post_key(code, down, flags=0):
    event = Quartz.CGEventCreateKeyboardEvent(None, code, down)
    Quartz.CGEventSetFlags(event, flags)
    Quartz.CGEventPostToPid(os.getpid(), event)
    time.sleep(0.06)


def assert_copy(peer, modifier, explicit):
    peer.events.clear()
    flags = Quartz.kCGEventFlagMaskCommand
    if explicit:
        post_key(55, True, flags)
    post_key(8, True, flags)
    post_key(8, False, flags)
    if explicit:
        post_key(55, False)
    try:
        wait_until(lambda: len(peer.events) >= 4)
    except AssertionError as error:
        raise AssertionError((modifier, explicit, peer.events)) from error
    assert [(e["type"], e["code"]) for e in peer.events] == [
        ("key_down", modifier), ("key_down", "KeyC"), ("key_up", "KeyC"), ("key_up", modifier)
    ], peer.events


def exercise(window, peer):
    wait_until(lambda: window.evaluate_js("state.remoteFrameWidth === 320 && $('remoteScreen').naturalWidth === 160"))
    wait_until(lambda: window._js_api._key_monitor is not None and window.native.isKeyWindow())
    assert "/screen" in peer.requests if peer.platform == "legacy" else "/screen-stream" in peer.requests
    cross = peer.platform != "mac"
    assert window.evaluate_js("!$('shortcutButton').hidden") == cross
    for explicit in (True, False):
        assert_copy(peer, "ControlLeft" if cross else "MetaLeft", explicit)
    if cross:
        window.evaluate_js("$('shortcutButton').click()")
        wait_until(lambda: peer.translate is False)
        for explicit in (True, False):
            assert_copy(peer, "MetaLeft", explicit)

    # Switch to a second native window in the same fixture process so a
    # programmable mouse cannot send its shortcut into the background desktop.
    local_panel = {}
    def show_local_window():
        panel = AppKit.NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            AppKit.NSMakeRect(150, 150, 240, 70), AppKit.NSWindowStyleMaskTitled,
            AppKit.NSBackingStoreBuffered, False)
        field = AppKit.NSTextField.alloc().initWithFrame_(AppKit.NSMakeRect(15, 15, 210, 30))
        panel.contentView().addSubview_(field)
        panel.setReleasedWhenClosed_(False)
        panel.makeKeyAndOrderFront_(None)
        panel.makeFirstResponder_(field)
        local_panel.update(panel=panel, field=field)

    AppHelper.callAfter(show_local_window)
    wait_until(lambda: "panel" in local_panel and not window.native.isKeyWindow())
    peer.events.clear()
    post_key(7, True)
    post_key(7, False)
    wait_until(lambda: str(local_panel["field"].stringValue()) == "x")
    assert not peer.events, peer.events
    def restore_desktop():
        local_panel["panel"].close()
        window.native.makeKeyAndOrderFront_(None)

    AppHelper.callAfter(restore_desktop)
    wait_until(lambda: window.native.isKeyWindow())
    window.evaluate_js("""var field = document.createElement('input'); document.body.append(field); field.focus()""")
    wait_until(lambda: window._js_api._key_monitor is None)
    peer.events.clear()
    post_key(7, True)
    post_key(7, False)
    wait_until(lambda: window.evaluate_js("field.value") == "x")
    assert not peer.events, peer.events
    window.evaluate_js("""
        $('remoteStage').focus();
        const rect = $('remoteScreen').getBoundingClientRect();
        $('remoteStage').dispatchEvent(new WheelEvent('wheel', {
            bubbles: true, clientX: rect.left + rect.width / 2, clientY: rect.top + rect.height / 2, deltaY: 18
        }));
    """)
    wait_until(lambda: bool(peer.events))
    wheel = peer.events[-1]
    assert (wheel["type"], wheel["x"], wheel["y"]) == ("mouse_wheel", 160, 100), wheel


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("peer", choices=["mac", "windows", "legacy"])
    args = parser.parse_args()
    if not Quartz.CGPreflightPostEventAccess():
        raise SystemExit("This opt-in keyboard test requires existing accessibility authorization.")
    peer = Peer(args.peer)
    errors = []
    create = webview.create_window

    def create_test_window(*args, **kwargs):
        window = create(*args, **kwargs)

        def run_checks():
            try:
                exercise(window, peer)
            except Exception as error:
                errors.append(error)
            finally:
                AppHelper.callAfter(window.native.performClose_, None)

        window.events.loaded += run_checks
        return window

    previous = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
    try:
        with (ThreadingHTTPServer(("127.0.0.1", 0), handler_for(peer)) as local,
              ThreadingHTTPServer(("127.0.0.1", 0), handler_for(peer)) as remote):
            peer.port = remote.server_port
            for server in (local, remote):
                threading.Thread(target=server.serve_forever, daemon=True).start()
            with patch.object(webview, "create_window", create_test_window):
                macos_window.run(f"http://127.0.0.1:{local.server_port}/?remote=1&handoff=test", False, True, None)
    finally:
        if previous:
            previous.activateWithOptions_(AppKit.NSApplicationActivateIgnoringOtherApps)
    if errors:
        raise errors[0]
    assert peer.ended, "closing the Cocoa window must release the remote session"
    print(f"{args.peer} controller display, input, focus and session close OK")


if __name__ == "__main__":
    main()
