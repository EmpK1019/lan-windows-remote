"""Regression tests for translating the existing LAN protocol into macOS events."""

import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

mac = None
if sys.platform == "darwin":
    try:
        import macos_backend as mac
    except ModuleNotFoundError as exc:
        if exc.name not in {"AppKit", "CoreMedia", "Foundation", "Quartz", "ScreenCaptureKit", "dispatch", "objc"}:
            raise


@unittest.skipUnless(mac, "macOS and its PyObjC dependencies are required")
class MacHostTests(unittest.TestCase):
    def setUp(self):
        # Never request system access, capture real desktop pixels or send input.
        self.post = self.enter_patch(mac.CG, "CGEventPost")
        self.enter_patch(mac.CG, "CGRequestPostEventAccess", side_effect=AssertionError)
        self.enter_patch(mac.CG, "CGRequestScreenCaptureAccess", side_effect=AssertionError)
        self.enter_patch(mac, "session_locked", return_value=False)
        self.enter_patch(mac.CG, "CGPreflightPostEventAccess", return_value=True)
        self.addCleanup(mac.release_input)

    def enter_patch(self, obj, name, **options):
        context = patch.object(obj, name, **options)
        result = context.start()
        self.addCleanup(context.stop)
        return result

    def get_events(self):
        return [call.args[1] for call in self.post.call_args_list]

    def test_windows_command_chord_and_release(self):
        cg = mac.CG
        for scan_code, extended, direction in [
            (0x5b, True, "down"), (0x2e, False, "down"), (0x2e, False, "up"), (0x5b, True, "up")
        ]:
            mac.handle_remote_input({"type": "native_key_" + direction, "scan_code": scan_code,
                                     "extended": extended})
        events = self.get_events()
        self.assertEqual([cg.CGEventGetIntegerValueField(e, cg.kCGKeyboardEventKeycode) for e in events],
                         [0x37, 0x08, 0x08, 0x37])
        self.assertEqual([bool(cg.CGEventGetFlags(e) & cg.kCGEventFlagMaskCommand) for e in events],
                         [True, True, True, False])

    def test_key_and_drag_released_on_disconnect(self):
        cg = mac.CG
        self.enter_patch(mac, "screen_rect", return_value=(-100, -5, 200, 100))
        mac.handle_remote_input({"type": "key_down", "key": "Shift", "code": "ShiftRight"})
        mac.handle_remote_input({"type": "mouse_down", "button": 2, "x": 42, "y": 50})
        mac.handle_remote_input({"type": "mouse_move", "x": 20, "y": 32})
        event = self.get_events()[-1]
        self.assertEqual(cg.CGEventGetType(event), cg.kCGEventRightMouseDragged)
        self.assertEqual(tuple(cg.CGEventGetLocation(event)), (-80, 27))
        self.assertTrue(cg.CGEventGetFlags(event) & cg.kCGEventFlagMaskShift)
        mac.release_input()
        self.assertFalse(mac._pressed_keys or mac._pressed_buttons)
        self.assertEqual(cg.CGEventGetType(self.get_events()[-1]), cg.kCGEventRightMouseUp)
        self.assertFalse(cg.CGEventGetFlags(self.get_events()[-1]) & cg.kCGEventFlagMaskShift)

    def test_unicode_payload_and_legacy_key(self):
        cg = mac.CG
        mac.handle_remote_input({"type": "text", "text": "中🙂"})
        events = self.get_events()
        self.assertEqual([cg.CGEventKeyboardGetUnicodeString(e, 4, None, None)[1] for e in events],
                         ["中", "中", "🙂", "🙂"])
        mac.handle_remote_input({"type": "key_press", "key": "A"})
        self.assertEqual(cg.CGEventGetIntegerValueField(self.get_events()[-1], cg.kCGKeyboardEventKeycode), 0)

    def test_lock_and_missing_permissions_refuse_without_prompting(self):
        with patch.object(mac, "session_locked", return_value=True):
            for call in [mac.capture_screen_jpeg, mac.desktop_cursor_payload, mac.read_text_clipboard,
                         lambda: mac.write_text_clipboard("x"),
                         lambda: mac.handle_remote_input({"type": "mouse_move"})]:
                with self.subTest(call=call), self.assertRaises(PermissionError):
                    call()
        with patch.object(mac.CG, "CGPreflightScreenCaptureAccess", return_value=False):
            with self.assertRaises(PermissionError):
                mac.capture_screen_jpeg()
        with patch.object(mac.CG, "CGPreflightPostEventAccess", return_value=False):
            with self.assertRaises(PermissionError):
                mac.handle_remote_input({"type": "key_press", "code": "KeyA"})
        self.post.assert_not_called()

    def test_quality_and_negative_origin_using_artificial_frames(self):
        from PIL import Image
        cg = mac.CG
        mac._close_streams()
        self.addCleanup(mac._close_streams)
        displays = [
            {"id": "101", "left": 0, "top": 0, "width": 200, "height": 100, "primary": True},
            {"id": "202", "left": -200, "top": -50, "width": 200, "height": 100, "primary": False},
        ]

        def synthetic_stream(display_id, width, height, cursor):
            color = cg.CIColor.redColor() if display_id == 101 else cg.CIColor.blueColor()
            frame = cg.CIImage.imageWithColor_(color).imageByCroppingToRect_(cg.CGRectMake(0, 0, width, height))
            return Mock(image=Mock(return_value=(frame, 1)))

        self.enter_patch(mac, "enumerate_monitors", return_value=displays)
        self.enter_patch(cg, "CGPreflightScreenCaptureAccess", return_value=True)
        self.enter_patch(cg, "CGDisplayCopyDisplayMode", return_value=None)
        self.enter_patch(mac, "_DisplayStream", side_effect=synthetic_stream)
        self.enter_patch(mac, "_capture_worker", new=object())
        self.assertEqual(mac.screen_rect("all"), (-200, -50, 400, 150))
        data = mac.capture_screen_jpeg("all", False, 85, 200, 200)
        with Image.open(io.BytesIO(data)) as image:
            self.assertEqual(image.size, (200, 75))
            self.assertGreater(image.getpixel((25, 10))[2], 235)
            self.assertGreater(image.getpixel((145, 40))[0], 235)
            # Free space above the primary monitor remains black.
            self.assertLess(max(image.getpixel((145, 10))), 10)
        self.assertIs(mac.capture_screen_jpeg("all", False, 85, 200, 200), data)

    def test_real_local_volume_and_clipboard_on_private_pasteboard(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertTrue(mac.is_local_volume(Path(directory)))
        board = mac.AppKit.NSPasteboard.pasteboardWithUniqueName()
        try:
            replacement = Mock(generalPasteboard=Mock(return_value=board))
            with patch.object(mac.AppKit, "NSPasteboard", replacement):
                sequence = mac.write_text_clipboard("远控🙂")
                self.assertEqual(mac.read_text_clipboard(),
                                 {"sequence": sequence, "text": "远控🙂", "has_text": True})
                with self.assertRaises(ValueError):
                    mac.write_text_clipboard("ab\0c")
        finally:
            board.releaseGlobally()
