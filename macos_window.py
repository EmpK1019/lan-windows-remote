"""Cocoa/WKWebView shell for one LAN Remote device or control window."""

from __future__ import annotations

import json
from threading import Thread, Timer
from typing import Any
from urllib.parse import urlsplit

import webview


class MacWindow:
    def __init__(self, url: str, remote: bool, vault: Any) -> None:
        self._origin = urlsplit(url).netloc
        self._remote = remote
        self._vault = vault
        self._window: Any = None
        self._fullscreen = False
        self._key_monitor = None
        self._modifier_codes: set[int] = set()
        self._closing = False
        self._close_timeout: Timer | None = None

    def window_state(self) -> dict[str, bool]:
        return {"fullscreen": self._fullscreen, "remote_window": self._remote}

    def set_window_title(self, title: str) -> None:
        self._window.set_title(str(title).strip()[:160] or "LAN Remote")

    def close_window(self) -> None:
        self._closing = True
        if self._close_timeout:
            self._close_timeout.cancel()
        # pywebview sends a JS result after this method returns. Destroying
        # WebKit first strands that non-daemon bridge thread during shutdown.
        timer = Timer(0.15, self._window.destroy)
        timer.daemon = True
        timer.start()

    def _before_close(self) -> bool:
        if not self._remote or self._closing:
            return True
        if self._close_timeout:
            return False

        def disconnect() -> None:
            # Release pressed keys/buttons and end the session before Cocoa
            # removes the WKWebView. The closing callback runs on the UI thread.
            try:
                self._window.run_js(
                    "if (typeof stopSession === 'function' && state.session?.connected) "
                    "stopSession(true, true); else window.pywebview?.api?.close_window();"
                )
            except Exception:
                self.close_window()

        self._close_timeout = Timer(6, self.close_window)
        self._close_timeout.daemon = True
        self._close_timeout.start()
        Thread(target=disconnect, daemon=True).start()
        return False

    def toggle_fullscreen(self) -> bool:
        self._window.toggle_fullscreen()
        self._fullscreen = not self._fullscreen
        return self._fullscreen

    def set_keyboard_capture(self, enabled: bool) -> None:
        if not self._remote:
            return
        import AppKit
        from PyObjCTools import AppHelper
        from macos_backend import BROWSER_KEY_CODES

        def configure() -> None:
            if not enabled:
                if self._key_monitor is not None:
                    AppKit.NSEvent.removeMonitor_(self._key_monitor)
                    self._key_monitor = None
                self._modifier_codes.clear()
                return
            if self._key_monitor is not None:
                return
            codes = {value: name for name, value in BROWSER_KEY_CODES.items()}
            flags = {"Meta": AppKit.NSEventModifierFlagCommand, "Shift": AppKit.NSEventModifierFlagShift,
                     "Control": AppKit.NSEventModifierFlagControl, "Alt": AppKit.NSEventModifierFlagOption}
            modifiers = {
                BROWSER_KEY_CODES[key + side]: key for key in flags for side in ("Left", "Right")
            }

            def handle(event: Any) -> Any:
                # This monitor sees only this application's events. Sheets,
                # other windows and other applications retain normal shortcuts.
                window = self._window.native
                if not AppKit.NSApp.isActive() or not window.isKeyWindow() or event.window() not in (None, window):
                    return event
                view = window.contentView()
                if not view.respondsToSelector_("evaluateJavaScript:completionHandler:"):
                    return event
                keycode = event.keyCode()
                code = codes.get(keycode)
                if not code:
                    return event
                modifier = modifiers.get(keycode)
                bits = event.modifierFlags()
                down = event.type() == AppKit.NSEventTypeKeyDown
                if event.type() == AppKit.NSEventTypeFlagsChanged:
                    if not modifier:
                        return event
                    down = bool(bits & flags[modifier]) and keycode not in self._modifier_codes
                if modifier:
                    if down:
                        self._modifier_codes.add(keycode)
                    else:
                        self._modifier_codes.discard(keycode)
                key = modifier or code
                if code.startswith(("Key", "Digit")) or code in (
                    "Space", "Minus", "Equal", "BracketLeft", "BracketRight", "Backslash", "Semicolon",
                    "Quote", "Backquote", "Comma", "Period", "Slash", "IntlBackslash"
                ):
                    key = str(event.charactersIgnoringModifiers() or key)
                payload = {"key": key, "code": code, "metaKey": bool(bits & flags["Meta"]),
                           "ctrlKey": bool(bits & flags["Control"]), "altKey": bool(bits & flags["Alt"]),
                           "shiftKey": bool(bits & flags["Shift"])}
                # Asynchronous WebKit dispatch preserves native event order. A
                # synchronous webview.evaluate_js would deadlock the UI thread.
                view.evaluateJavaScript_completionHandler_(
                    f"window.__lanCocoaKey?.({json.dumps(payload)}, {json.dumps(down)})", None
                )
                return None

            mask = AppKit.NSEventMaskKeyDown | AppKit.NSEventMaskKeyUp | AppKit.NSEventMaskFlagsChanged
            self._key_monitor = AppKit.NSEvent.addLocalMonitorForEventsMatchingMask_handler_(mask, handle)

        AppHelper.callAfter(configure)

    def _access_vault(self) -> Any:
        page = urlsplit(self._window.get_current_url() or "")
        if self._remote or page.scheme != "http" or page.netloc != self._origin or page.path != "/":
            raise PermissionError("仅本机设备列表可管理连接凭据")
        return self._vault

    def credential_status(self, device_id: str) -> dict[str, bool]:
        return {"access_saved": self._access_vault().has_secret("access", device_id), "lock_saved": False}

    def load_access_password(self, device_id: str) -> str:
        return self._access_vault().get_secret("access", device_id)

    def save_access_password(self, device_id: str, password: str, device_name: str = "") -> None:
        self._access_vault().set_secret("access", device_id, password, device_name)

    def clear_access_password(self, device_id: str) -> None:
        self._access_vault().remove_secret("access", device_id)


def run(url: str, maximized: bool, remote_window: bool, vault: Any) -> int:
    page = urlsplit(url)
    if page.scheme != "http" or page.hostname != "127.0.0.1" or page.username or not page.port or page.path != "/":
        raise ValueError("窗口需要本机 LAN Remote 的地址")

    bridge = MacWindow(url, remote_window, vault)
    webview.settings["ALLOW_DOWNLOADS"] = True
    webview.settings["ALLOW_FILE_URLS"] = False
    window = webview.create_window(
        "LAN Remote · 远程桌面" if remote_window else "LAN Remote",
        url,
        js_api=bridge,
        width=1280 if remote_window else 1200,
        height=800 if remote_window else 760,
        min_size=(720, 480) if remote_window else (840, 600),
        maximized=maximized,
        background_color="#0f1014",
        easy_drag=False,
    )
    bridge._window = window
    window.events.closing += bridge._before_close
    webview.start(gui="cocoa", private_mode=True)
    return 0
