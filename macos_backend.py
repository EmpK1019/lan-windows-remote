"""macOS desktop capture and input for the shared LAN Remote protocol."""

from __future__ import annotations

import atexit
import math
import threading
import time
from pathlib import Path
from typing import Any

import AppKit
import CoreMedia
import Foundation
import dispatch
import objc
import Quartz as CG
import ScreenCaptureKit as SC


def permissions() -> dict[str, bool]:
    return {
        "screen_recording": bool(CG.CGPreflightScreenCaptureAccess()),
        "accessibility": bool(CG.CGPreflightPostEventAccess()),
    }


def request_permission(kind: str) -> bool:
    """Called only from the local management window after the user clicks."""
    if kind == "screen_recording":
        return bool(CG.CGRequestScreenCaptureAccess())
    if kind == "accessibility":
        return bool(CG.CGRequestPostEventAccess())
    raise ValueError("未知的 macOS 权限")


def session_locked() -> bool:
    session = CG.CGSessionCopyCurrentDictionary()
    return (
        not session or not session.get("kCGSSessionOnConsoleKey", False)
        or not session.get("kCGSessionLoginDoneKey", False)
        or bool(session.get("CGSSessionScreenIsLocked", False))
    )


def _require_desktop() -> None:
    if session_locked():
        raise PermissionError("Mac 桌面已锁定或未登录，请在被控 Mac 上解锁后重试")


def is_local_volume(path: Path) -> bool:
    with objc.autorelease_pool():
        url = Foundation.NSURL.fileURLWithPath_(str(path.resolve(strict=True)))
        ok, local, _ = url.getResourceValue_forKey_error_(None, Foundation.NSURLVolumeIsLocalKey, None)
        return bool(ok and local)


def desktop_wallpaper_path() -> Path | None:
    with objc.autorelease_pool():
        screen = AppKit.NSScreen.mainScreen()
        if screen is None:
            return None
        url = AppKit.NSWorkspace.sharedWorkspace().desktopImageURLForScreen_(screen)
        if url is not None and url.isFileURL():
            path = Path(str(url.path()))
            if path.is_file():
                return path
    return None


def enumerate_monitors() -> list[dict[str, Any]]:
    error, identifiers, count = CG.CGGetActiveDisplayList(0, None, None)
    if not error and count:
        error, identifiers, _ = CG.CGGetActiveDisplayList(count, None, None)
    if error or not identifiers:
        raise RuntimeError("无法读取 Mac 的显示器，请确认已登录桌面")
    monitors = []
    for display_id in identifiers:
        rect = CG.CGDisplayBounds(display_id)
        monitors.append({
            "id": str(display_id), "left": int(rect.origin.x), "top": int(rect.origin.y),
            "width": int(rect.size.width), "height": int(rect.size.height),
            "primary": bool(CG.CGDisplayIsMain(display_id)),
        })
    monitors.sort(key=lambda m: (not m["primary"], m["left"], m["top"]))
    for index, monitor in enumerate(monitors, 1):
        monitor["label"] = f"显示器 {index}" + ("（主屏）" if monitor["primary"] else "")
    return monitors


def _selected_monitors(monitor_id: str) -> list[dict[str, Any]]:
    monitors = enumerate_monitors()
    if not monitor_id or monitor_id == "all":
        return monitors
    for monitor in monitors:
        if monitor["id"] == monitor_id:
            return [monitor]
    raise ValueError("显示器不存在或已经断开")


def _bounds(monitors: list[dict[str, Any]]) -> tuple[int, int, int, int]:
    left = min(m["left"] for m in monitors)
    top = min(m["top"] for m in monitors)
    return (left, top, max(m["left"] + m["width"] for m in monitors) - left,
            max(m["top"] + m["height"] for m in monitors) - top)


def screen_rect(monitor_id: str = "all") -> tuple[int, int, int, int]:
    return _bounds(_selected_monitors(monitor_id))


def desktop_cursor_payload(monitor_id: str = "all", bounds=None) -> dict[str, Any]:
    _require_desktop()
    left, top, width, height = bounds or screen_rect(monitor_id)
    pos = CG.CGEventGetLocation(CG.CGEventCreate(None))
    x, y = math.floor(pos.x) - left, math.floor(pos.y) - top
    return {"visible": 0 <= x < width and 0 <= y < height, "x": x, "y": y,
            "width": width, "height": height}


def _wait_for_result(submit):
    done = threading.Event()
    result = []

    def complete(*args):
        result.extend(args)
        done.set()

    submit(complete)
    if not done.wait(5):
        raise RuntimeError("Mac 屏幕采集超时，请检查屏幕录制权限")
    if result[-1]:
        raise RuntimeError(str(result[-1].localizedDescription()))
    return result[0] if len(result) == 2 else None


class LANScreenOutput(AppKit.NSObject, protocols=[
    objc.protocolNamed("SCStreamOutput"), objc.protocolNamed("SCStreamDelegate")
]):
    """Retain at most one IOSurface from ScreenCaptureKit's producer queue."""

    def stream_didOutputSampleBuffer_ofType_(self, stream, sample, kind):
        attachments = CoreMedia.CMSampleBufferGetSampleAttachmentsArray(sample, False)
        if not attachments:
            return
        status = attachments[0].get(SC.SCStreamFrameInfoStatus)
        if status == SC.SCFrameStatusIdle:
            return
        with self.condition:
            if status in (SC.SCFrameStatusComplete, SC.SCFrameStatusStarted):
                buffer = CoreMedia.CMSampleBufferGetImageBuffer(sample)
                if buffer is not None:
                    self.image = CG.CIImage.imageWithCVPixelBuffer_(buffer)
                    self.sequence += 1
                    self.error = None
            else:
                self.image = None
                self.error = "屏幕采集已暂停，请确认 Mac 显示器已唤醒"
            self.condition.notify_all()

    def stream_didStopWithError_(self, stream, error):
        with self.condition:
            self.image = None
            self.error = str(error.localizedDescription())
            self.condition.notify_all()


class _DisplayStream:
    def __init__(self, display_id: int, width: int, height: int, cursor: bool):
        content = _wait_for_result(lambda reply:
            SC.SCShareableContent.getShareableContentExcludingDesktopWindows_onScreenWindowsOnly_completionHandler_(
                False, True, reply))
        display = next((item for item in content.displays() if item.displayID() == display_id), None)
        if display is None:
            raise ValueError("显示器不存在或已经断开")
        display_filter = SC.SCContentFilter.alloc().initWithDisplay_excludingWindows_(display, [])
        config = SC.SCStreamConfiguration.new()
        config.setWidth_(width)
        config.setHeight_(height)
        config.setShowsCursor_(cursor)
        config.setQueueDepth_(3)
        config.setMinimumFrameInterval_(CoreMedia.CMTimeMake(1, 60))
        self.output = LANScreenOutput.new()
        self.output.condition = threading.Condition()
        self.output.image = None
        self.output.sequence = 0
        self.output.error = None
        self.stream = SC.SCStream.alloc().initWithFilter_configuration_delegate_(display_filter, config, self.output)
        self.queue = dispatch.dispatch_queue_create(b"LANRemote.DisplayCapture", None)
        ok, error = self.stream.addStreamOutput_type_sampleHandlerQueue_error_(
            self.output, SC.SCStreamOutputTypeScreen, self.queue, None)
        if not ok:
            raise RuntimeError(str(error.localizedDescription()))
        self.last_used = time.monotonic()
        _wait_for_result(self.stream.startCaptureWithCompletionHandler_)

    def image(self):
        with self.output.condition:
            if not self.output.condition.wait_for(
                lambda: self.output.image is not None or self.output.error, timeout=3
            ):
                raise RuntimeError("Mac 显示器未返回画面，请确认屏幕已唤醒")
            if self.output.error:
                raise RuntimeError(self.output.error)
            self.last_used = time.monotonic()
            return self.output.image, self.output.sequence

    def close(self):
        self.stream.stopCaptureWithCompletionHandler_(None)


_capture_lock = threading.Lock()
_streams: dict[tuple, _DisplayStream] = {}
_capture_worker = None
_ci_context = None
_color_space = None
_cached_frame: tuple[tuple, bytes] | None = None


def _retire_inactive_streams() -> None:
    global _capture_worker, _cached_frame
    while True:
        time.sleep(1)
        with _capture_lock, objc.autorelease_pool():
            for key, stream in list(_streams.items()):
                if time.monotonic() - stream.last_used >= 2:
                    _streams.pop(key).close()
                    _cached_frame = None
            if not _streams:
                _capture_worker = None
                return


def _close_streams() -> None:
    global _cached_frame
    with _capture_lock:
        for stream in _streams.values():
            stream.close()
        _streams.clear()
        _cached_frame = None


atexit.register(_close_streams)


def capture_screen_jpeg(monitor_id: str = "all", include_cursor: bool = True,
                        jpeg_quality: int = 82, max_width: int | None = None,
                        max_height: int | None = None) -> bytes:
    global _capture_worker, _ci_context, _color_space, _cached_frame
    _require_desktop()
    if not CG.CGPreflightScreenCaptureAccess():
        raise PermissionError("请在被控 Mac 的“系统设置 → 隐私与安全性 → 屏幕与系统音频录制”中授权 LAN Remote，随后重新打开应用")
    monitors = _selected_monitors(monitor_id)
    left, top, width, height = _bounds(monitors)
    # Protocol coordinates use logical display points. Capture at device density
    # up to the chosen quality ceiling, including when displays have mixed DPI.
    density = 1.0
    for m in monitors:
        mode = CG.CGDisplayCopyDisplayMode(int(m["id"]))
        if mode:
            density = max(density, CG.CGDisplayModeGetPixelWidth(mode) / CG.CGDisplayModeGetWidth(mode))
    scale = min(density, (max_width or width * density) / width,
                (max_height or height * density) / height)
    canvas_w = max(1, round(width * scale))
    canvas_h = max(1, round(height * scale))
    rect = CG.CGRectMake(0, 0, canvas_w, canvas_h)
    with _capture_lock, objc.autorelease_pool():
        if _ci_context is None:
            _ci_context = CG.CIContext.contextWithOptions_(None)
            _color_space = CG.CGColorSpaceCreateWithName(CG.kCGColorSpaceSRGB)
        canvas = CG.CIImage.imageWithColor_(CG.CIColor.blackColor()).imageByCroppingToRect_(rect)
        revisions = []
        for m in monitors:
            # Core Image measures y from the bottom; display bounds from the top.
            x = round((m["left"] - left) * scale)
            right = round((m["left"] + m["width"] - left) * scale)
            y = canvas_h - round((m["top"] + m["height"] - top) * scale)
            upper = canvas_h - round((m["top"] - top) * scale)
            key = (int(m["id"]), max(1, right-x), max(1, upper-y), include_cursor)
            if key not in _streams:
                _streams[key] = _DisplayStream(*key)
            if _capture_worker is None:
                _capture_worker = threading.Thread(target=_retire_inactive_streams, daemon=True)
                _capture_worker.start()
            try:
                stream = _streams[key]
                frame, sequence = stream.image()
                revisions.append((key, x, y, sequence))
            except RuntimeError:
                _streams.pop(key).close()
                _cached_frame = None
                raise
            positioned = frame.imageByApplyingTransform_(CG.CGAffineTransformMakeTranslation(x, y))
            canvas = positioned.imageByCompositingOverImage_(canvas)
        signature = (canvas_w, canvas_h, jpeg_quality, tuple(revisions))
        if _cached_frame and _cached_frame[0] == signature:
            return _cached_frame[1]
        quality = max(1, min(100, jpeg_quality)) / 100.0
        jpeg = _ci_context.JPEGRepresentationOfImage_colorSpace_options_(
            canvas, _color_space, {CG.kCGImageDestinationLossyCompressionQuality: quality})
        if jpeg is None:
            raise RuntimeError("Mac 画面 JPEG 编码失败")
        encoded = bytes(jpeg)
        _cached_frame = signature, encoded
        return encoded


# Windows Set-1 scan codes and browser physical codes both map to ANSI Mac
# virtual key codes. The Mac's active input layout interprets the physical keys.
_KEYS = """
01 Escape 35
02 Digit1 12
03 Digit2 13
04 Digit3 14
05 Digit4 15
06 Digit5 17
07 Digit6 16
08 Digit7 1a
09 Digit8 1c
0a Digit9 19
0b Digit0 1d
0c Minus 1b
0d Equal 18
0e Backspace 33
0f Tab 30
10 KeyQ 0c
11 KeyW 0d
12 KeyE 0e
13 KeyR 0f
14 KeyT 11
15 KeyY 10
16 KeyU 20
17 KeyI 22
18 KeyO 1f
19 KeyP 23
1a BracketLeft 21
1b BracketRight 1e
1c Enter 24
1d ControlLeft 3b
1e KeyA 00
1f KeyS 01
20 KeyD 02
21 KeyF 03
22 KeyG 05
23 KeyH 04
24 KeyJ 26
25 KeyK 28
26 KeyL 25
27 Semicolon 29
28 Quote 27
29 Backquote 32
2a ShiftLeft 38
2b Backslash 2a
2c KeyZ 06
2d KeyX 07
2e KeyC 08
2f KeyV 09
30 KeyB 0b
31 KeyN 2d
32 KeyM 2e
33 Comma 2b
34 Period 2f
35 Slash 2c
36 ShiftRight 3c
37 NumpadMultiply 43
38 AltLeft 3a
39 Space 31
3a CapsLock 39
3b F1 7a
3c F2 78
3d F3 63
3e F4 76
3f F5 60
40 F6 61
41 F7 62
42 F8 64
43 F9 65
44 F10 6d
45 NumLock 47
47 Numpad7 59
48 Numpad8 5b
49 Numpad9 5c
4a NumpadSubtract 4e
4b Numpad4 56
4c Numpad5 57
4d Numpad6 58
4e NumpadAdd 45
4f Numpad1 53
50 Numpad2 54
51 Numpad3 55
52 Numpad0 52
53 NumpadDecimal 41
56 IntlBackslash 0a
57 F11 67
58 F12 6f
59 NumpadEqual 51
e01c NumpadEnter 4c
e01d ControlRight 3e
e035 NumpadDivide 4b
e038 AltRight 3d
e047 Home 73
e048 ArrowUp 7e
e049 PageUp 74
e04b ArrowLeft 7b
e04d ArrowRight 7c
e04f End 77
e050 ArrowDown 7d
e051 PageDown 79
e052 Insert 72
e053 Delete 75
e05b MetaLeft 37
e05c MetaRight 36
"""
_SCAN_KEYS: dict[int, int] = {}
BROWSER_KEY_CODES: dict[str, int] = {}
for _line in _KEYS.splitlines():
    if _line:
        _scan, _code, _mac = _line.split()
        BROWSER_KEY_CODES[_code] = _SCAN_KEYS[int(_scan, 16)] = int(_mac, 16)

_MODIFIERS = {
    0x37: CG.kCGEventFlagMaskCommand, 0x36: CG.kCGEventFlagMaskCommand,
    0x38: CG.kCGEventFlagMaskShift, 0x3C: CG.kCGEventFlagMaskShift,
    0x3A: CG.kCGEventFlagMaskAlternate, 0x3D: CG.kCGEventFlagMaskAlternate,
    0x3B: CG.kCGEventFlagMaskControl, 0x3E: CG.kCGEventFlagMaskControl,
}
_MODIFIER_FLAGS = (CG.kCGEventFlagMaskShift | CG.kCGEventFlagMaskControl |
                   CG.kCGEventFlagMaskAlternate | CG.kCGEventFlagMaskCommand)
_KEY_NAMES = {
    "Control": "ControlLeft", "Shift": "ShiftLeft", "Alt": "AltLeft", "Meta": "MetaLeft",
    " ": "Space", "-": "Minus", "=": "Equal", ",": "Comma", ".": "Period",
    "/": "Slash", ";": "Semicolon", "'": "Quote", "[": "BracketLeft", "]": "BracketRight",
    "\\": "Backslash", "`": "Backquote",
}


def _browser_key(payload: dict[str, Any]) -> int | None:
    if payload.get("code"):
        return BROWSER_KEY_CODES.get(payload["code"])
    key = payload.get("key", "")
    if len(key) == 1 and key.isascii() and key.isalpha():
        return BROWSER_KEY_CODES["Key" + key.upper()]
    if len(key) == 1 and key in "0123456789":
        return BROWSER_KEY_CODES["Digit" + key]
    return BROWSER_KEY_CODES.get(_KEY_NAMES.get(key, key))


_input_lock = threading.RLock()
_pressed_keys: set[int] = set()
_pressed_buttons: set[int] = set()
_clicks: dict[int, tuple[float, float, float, int]] = {}
_event_source = None


def _source():
    global _event_source
    if _event_source is None:
        _event_source = CG.CGEventSourceCreate(CG.kCGEventSourceStatePrivate)
    return _event_source


def _post(event) -> None:
    flags = CG.CGEventGetFlags(event) & ~_MODIFIER_FLAGS
    for key in _pressed_keys:
        flags |= _MODIFIERS.get(key, 0)
    CG.CGEventSetFlags(event, flags)
    CG.CGEventPost(CG.kCGHIDEventTap, event)


def _key(code: int, down: bool) -> None:
    event = CG.CGEventCreateKeyboardEvent(_source(), code, down)
    if down:
        if code in _pressed_keys and code not in _MODIFIERS:
            CG.CGEventSetIntegerValueField(event, CG.kCGKeyboardEventAutorepeat, 1)
        _pressed_keys.add(code)
    else:
        _pressed_keys.discard(code)
    _post(event)


def _type_text(text: str) -> None:
    # CG events accept at most 20 UTF-16 units. Whole characters also preserve
    # surrogate pairs when text comes from an IME or an emoji keyboard.
    for ch in text:
        units = len(ch.encode("utf-16-le")) // 2
        for down in (True, False):
            event = CG.CGEventCreateKeyboardEvent(_source(), 0, down)
            CG.CGEventKeyboardSetUnicodeString(event, units, ch)
            _post(event)


def _mouse_button(button: int, down: bool, pos: tuple[float, float]) -> None:
    if button == 0:
        kind = CG.kCGEventLeftMouseDown if down else CG.kCGEventLeftMouseUp
    elif button == 1:
        kind = CG.kCGEventRightMouseDown if down else CG.kCGEventRightMouseUp
    else:
        kind = CG.kCGEventOtherMouseDown if down else CG.kCGEventOtherMouseUp
    now = time.monotonic()
    last, x, y, count = _clicks.get(button, (0.0, 0.0, 0.0, 0))
    if down:
        near = math.hypot(pos[0] - x, pos[1] - y) <= 4
        count = count + 1 if near and now - last <= AppKit.NSEvent.doubleClickInterval() else 1
        _clicks[button] = (now, *pos, count)
        _pressed_buttons.add(button)
    else:
        _pressed_buttons.discard(button)
    event = CG.CGEventCreateMouseEvent(_source(), kind, pos, button)
    CG.CGEventSetIntegerValueField(event, CG.kCGMouseEventClickState, max(1, count))
    _post(event)


def _mouse(payload: dict[str, Any]) -> None:
    left, top, width, height = screen_rect(str(payload.get("monitor", "all")))
    pos = (left + min(width - 1, max(0, int(payload.get("x", 0)))),
           top + min(height - 1, max(0, int(payload.get("y", 0)))))
    kind = payload["type"]
    if kind in ("mouse_down", "mouse_up"):
        button = (0, 2, 1, 3, 4)[int(payload.get("button", 0))]
        _mouse_button(button, kind == "mouse_down", pos)
    elif kind == "mouse_move":
        button = min(_pressed_buttons, default=0)
        event_type = CG.kCGEventMouseMoved
        if _pressed_buttons:
            event_type = (CG.kCGEventLeftMouseDragged if button == 0
                          else CG.kCGEventRightMouseDragged if button == 1
                          else CG.kCGEventOtherMouseDragged)
        _post(CG.CGEventCreateMouseEvent(_source(), event_type, pos, button))
    elif payload.get("delta"):
        steps = -3 if payload["delta"] > 0 else 3
        vertical = kind == "mouse_wheel"
        event = CG.CGEventCreateScrollWheelEvent(
            _source(), CG.kCGScrollEventUnitLine, 2, steps if vertical else 0, 0 if vertical else steps)
        CG.CGEventSetLocation(event, pos)
        _post(event)


def handle_remote_input(payload: dict[str, Any]) -> None:
    """Dispatch after shared server authentication and payload validation."""
    _require_desktop()
    if not CG.CGPreflightPostEventAccess():
        raise PermissionError("请在被控 Mac 的“系统设置 → 隐私与安全性 → 辅助功能”中授权 LAN Remote")
    kind = payload["type"]
    with _input_lock, objc.autorelease_pool():
        if kind.startswith("mouse_"):
            _mouse(payload)
        elif kind in ("text", "text_sequence"):
            _type_text(payload["text"])
        else:
            if kind.startswith("native_key_"):
                scan = payload["scan_code"] | (0xe000 if payload.get("extended") else 0)
                code = _SCAN_KEYS.get(scan)
            else:
                code = _browser_key(payload)
                if code is None and not payload.get("code") and kind != "key_up":
                    text = payload.get("key", "")
                    if len(text) == 1 and text.isprintable():
                        _type_text(text)
            if code is not None:
                if kind == "key_press":
                    _key(code, True)
                    _key(code, False)
                else:
                    _key(code, kind.endswith("_down"))


def release_input() -> None:
    global _event_source
    with _input_lock, objc.autorelease_pool():
        if (_pressed_keys or _pressed_buttons) and not session_locked() and CG.CGPreflightPostEventAccess():
            for code in sorted(_pressed_keys, key=lambda k: k in _MODIFIERS):
                _key(code, False)
            pos = CG.CGEventGetLocation(CG.CGEventCreate(None))
            for button in list(_pressed_buttons):
                _mouse_button(button, False, (pos.x, pos.y))
        _pressed_keys.clear()
        _pressed_buttons.clear()
        _clicks.clear()
        _event_source = None


_clipboard_lock = threading.Lock()


def read_text_clipboard() -> dict[str, Any]:
    _require_desktop()
    with _clipboard_lock, objc.autorelease_pool():
        board = AppKit.NSPasteboard.generalPasteboard()
        sequence = int(board.changeCount())
        text = board.stringForType_(AppKit.NSPasteboardTypeString)
        if text is not None and len(text) > 1_000_000:
            raise ValueError("剪贴板文本超过 100 万字符限制")
        return {"text": str(text or ""), "has_text": text is not None, "sequence": sequence}


def write_text_clipboard(text: str) -> int:
    _require_desktop()
    if len(text) > 1_000_000 or "\0" in text:
        raise ValueError("剪贴板文本无效或超过 100 万字符限制")
    with _clipboard_lock, objc.autorelease_pool():
        board = AppKit.NSPasteboard.generalPasteboard()
        board.clearContents()
        if not board.setString_forType_(text, AppKit.NSPasteboardTypeString):
            raise OSError("无法写入 Mac 剪贴板")
        return int(board.changeCount())
