"""Exercise the Windows tray lifecycle without touching the user's taskbar."""

import ctypes
import marshal
import os
from pathlib import Path
import queue
import struct
import sys
import tempfile
import threading
import types
import unittest
import uuid
from unittest.mock import Mock, patch

from tools import patch_release_exe as patcher
from tools import tray_lifecycle as tray


class TrayIdentityTests(unittest.TestCase):
    def test_portable_launcher_and_direct_start_share_an_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "portable-data").mkdir()
            exe = root / "MdPaste.exe"
            first = tray.tray_identity(root / "portable-data" / "Roaming", exe, self.fail)
            second = tray.tray_identity(root / "other-data", exe, self.fail)
            self.assertEqual(first, second)
            self.assertFalse((root / "other-data").exists())

    def test_stable_for_same_exe_and_new_after_portable_move(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = tray.tray_identity(root, root / "A/MdPaste.exe", self.fail)
            again = tray.tray_identity(root, root / "A/./MdPaste.exe", self.fail)
            moved = tray.tray_identity(root, root / "B/MdPaste.exe", self.fail)
            self.assertEqual(first, again)
            self.assertNotEqual(first, moved)

    def test_corrupt_identity_recovers_and_read_only_directory_still_works(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "tray-icon.txt"
            marker.write_bytes(b"\xff")
            exe = Path(directory) / "MdPaste.exe"
            value = tray.tray_identity(directory, exe, self.fail)
            self.assertEqual(value.version, 4)
            log = Mock()
            temporary = tray.tray_identity(marker, exe, log)
            self.assertEqual(temporary.version, 4)
            log.assert_called_once()


class FakeData(ctypes.Structure):
    GUID = ctypes.c_ubyte * 16
    _fields_ = [
        ("cbSize", ctypes.c_uint), ("hWnd", ctypes.c_void_p),
        ("uID", ctypes.c_uint), ("uFlags", ctypes.c_uint),
        ("guidItem", GUID), ("hIcon", ctypes.c_void_p),
    ]


class FakeShell:
    NIM_ADD, NIM_MODIFY, NIM_DELETE = range(3)
    NIF_GUID = 0x20
    NOTIFYICONDATAW = FakeData
    WM_DISPLAYCHANGE = 126
    WM_TASKBARCREATED = 50000

    def __init__(self):
        self.calls = []
        self.icons = {}
        self.available = True

    def Shell_NotifyIcon(self, code, data):
        key = bytes(data.guidItem)
        self.calls.append((code, data))
        if not self.available:
            return False
        if code == self.NIM_DELETE:
            return self.icons.pop(key, None) is not None
        if (code == self.NIM_ADD) == (key in self.icons):
            return False
        self.icons[key] = data.hWnd
        return True


class WindowsTrayTests(unittest.TestCase):
    def setUp(self):
        self.shell = FakeShell()
        self.guid = uuid.uuid4()
        self.icon = types.SimpleNamespace(
            _hwnd=123, _message_handlers={}, stop=Mock(), visible=True,
            _menu_hwnd=124, _mark_ready=Mock(), _HWND_TO_ICON={}, _log=Mock(),
        )
        self.log = Mock()
        self.owner = tray.WindowsTray(self.icon, self.shell, self.guid, self.log)
        self.owner.attach(lambda icon, item: self.owner.stop())
        self.icon._show = lambda: self.icon._message(self.shell.NIM_ADD, 7, hIcon=777)

    def codes(self):
        return [code for code, data in self.shell.calls]

    def test_real_uid_and_guid_used_for_every_call_including_delete(self):
        self.icon._message(self.shell.NIM_MODIFY, 2, hIcon=777)
        self.icon._show()
        self.icon._message(self.shell.NIM_MODIFY, 2, hIcon=888)
        self.owner.stop()
        self.owner.remove()
        self.assertEqual(self.codes(), [2, 0, 1, 2])
        for code, data in self.shell.calls:
            self.assertEqual(data.uID, 1)
            self.assertEqual(data.hWnd, 123)
            self.assertTrue(data.uFlags & self.shell.NIF_GUID)
            self.assertEqual(bytes(data.guidItem), self.guid.bytes_le)
        self.assertFalse(self.shell.icons)

    def test_display_change_updates_in_place_and_explorer_can_restore(self):
        self.icon._show()
        for event in (self.shell.WM_DISPLAYCHANGE, self.shell.WM_TASKBARCREATED):
            self.icon._message_handlers[event](0, 0)
        self.assertEqual(self.codes(), [2, 0, 1, 1])
        self.shell.icons.clear()
        self.icon._message_handlers[self.shell.WM_TASKBARCREATED](0, 0)
        self.assertEqual(self.codes()[-2:], [1, 0])
        self.assertEqual(self.shell.icons, {self.guid.bytes_le: 123})

    def test_force_quit_then_early_close_before_setup(self):
        other = uuid.uuid4().bytes_le
        self.shell.icons.update({self.guid.bytes_le: 888, other: 456})
        self.icon._message_handlers[tray.WM_CLOSE](0, 0)
        self.icon._show()
        self.icon._message_handlers[self.shell.WM_DISPLAYCHANGE](0, 0)
        self.assertEqual(self.shell.icons, {other: 456})
        self.assertEqual(self.codes(), [2])

    def test_both_windows_receive_close_but_menu_is_not_destroyed_twice(self):
        self.icon._mark_ready()
        self.icon._show()
        self.shell.DefWindowProc = Mock(return_value=9)
        menu = self.icon._HWND_TO_ICON[124]
        self.assertEqual(menu._message_handlers.get(1234, None)(1, 2), 9)
        self.shell.DefWindowProc.assert_called_once_with(124, 1234, 1, 2)
        menu._message_handlers.get(tray.WM_CLOSE, None)(0, 0)
        self.icon._message_handlers[tray.WM_CLOSE](0, 0)
        self.icon.stop.assert_called_once()
        self.owner.detach_menu()
        self.assertNotIn(124, self.icon._HWND_TO_ICON)
        self.assertFalse(self.shell.icons)

    @patch.object(threading, "Timer")
    def test_failed_refresh_still_deletes_previously_registered_icon(self, timer):
        self.icon._show()
        self.shell.available = False
        self.owner.refresh(0, 0)
        self.shell.available = True
        self.owner.stop()
        self.assertFalse(self.shell.icons)
        timer.return_value.cancel.assert_called_once()

    def test_missed_delete_is_retried_but_success_not_repeated(self):
        self.icon._show()
        self.shell.available = False
        self.owner.stop()
        self.assertTrue(self.owner.registered)
        self.shell.available = True
        self.owner.remove()
        self.owner.remove()
        self.assertEqual(self.codes(), [2, 0, 2, 2])
        self.assertFalse(self.shell.icons)

    @patch.object(threading, "Timer")
    def test_temporarily_unavailable_shell_recovers_without_polling(self, timer):
        self.shell.PostMessage = Mock()
        self.shell.available = False
        self.icon._show()
        self.icon._show()
        timer.assert_called_once()
        self.shell.available = True
        timer.call_args.args[1]()
        self.shell.PostMessage.assert_called_once_with(123, self.shell.WM_TASKBARCREATED, 0, 0)
        self.icon._message_handlers[self.shell.WM_TASKBARCREATED](0, 0)
        self.assertEqual(self.shell.icons, {self.guid.bytes_le: 123})
        self.assertIsNone(self.owner.retry)

    @patch.object(threading, "Timer")
    def test_quit_cancels_pending_show_and_suppresses_late_timer(self, timer):
        self.shell.PostMessage = Mock()
        self.shell.available = False
        self.icon._show()
        self.owner.stop()
        timer.return_value.cancel.assert_called_once()
        timer.call_args.args[1]()
        self.shell.PostMessage.assert_not_called()

    def test_cancelled_logoff_preserves_icon_confirmed_logoff_stops_once(self):
        self.icon._show()
        dispatch = self.icon._message_handlers
        self.assertEqual(dispatch[tray.WM_QUERYENDSESSION](0, 0), 1)
        dispatch[tray.WM_ENDSESSION](0, 0)
        self.assertTrue(self.shell.icons)
        dispatch[tray.WM_ENDSESSION](1, 0)
        dispatch[tray.WM_CLOSE](0, 0)
        self.icon.stop.assert_called_once()
        self.assertFalse(self.shell.icons)


class EmbeddedTrayTests(unittest.TestCase):
    """Load the real methods, including the singleton's main-loop finally hook."""

    @classmethod
    def setUpClass(cls):
        exe = Path(__file__).resolve().parents[1] / "MdPaste.exe"
        if not exe.exists():
            raise unittest.SkipTest("Local MdPaste.exe is required")
        raw = exe.read_bytes()
        start, _, offset, length, _, _ = patcher.find_carchive_cookie(raw)
        entries = patcher.parse_carchive_toc(raw, start, offset, length)
        entry = next(e for e in entries if e["name"] == "PYZ.pyz")
        archive = patcher.extract_carchive_entry(raw, start, entry)
        patcher.ensure_runtime_magic_matches_pyz(archive[4:8])
        toc_offset = struct.unpack("!i", archive[8:12])[0]
        names = marshal.loads(archive[toc_offset:])
        toc = dict(names)
        patched = {}
        if os.environ.get("MDPASTE_TEST_EMBEDDED_ONLY") == "1":
            if sum(n == patcher.TRAY_MODULE for n, _ in names) != 1:
                raise AssertionError("Expected one embedded tray lifecycle module")
        else:
            patcher.patch_tray_modules(archive, toc, patched)

        def load(name):
            if name in patched:
                return patched[name]
            return marshal.loads(patcher.extract_pyz_entry(archive, toc[name]))

        cls.lifecycle = types.ModuleType(patcher.TRAY_MODULE)
        exec(load(patcher.TRAY_MODULE), cls.lifecycle.__dict__)
        cls.methods = {}
        for name in ("pastemd.core.singleton", "pastemd.presentation.tray.menu",
                     "pastemd.presentation.tray.run"):
            for owner in load(name).co_consts:
                if isinstance(owner, types.CodeType):
                    for method in owner.co_consts:
                        if isinstance(method, types.CodeType):
                            cls.methods[method.co_qualname] = method

    def setUp(self):
        self.calls = []
        self.state = types.SimpleNamespace(
            quit_event=threading.Event(), ui_queue=queue.Queue(),
            tray_owner=types.SimpleNamespace(stop=lambda: self.calls.append("stop")),
            tray_thread=threading.current_thread(),
        )
        self.checker = types.SimpleNamespace(
            mutex_handle=99,
            kernel32=types.SimpleNamespace(
                ReleaseMutex=lambda h: self.calls.append("release"),
                CloseHandle=lambda h: self.calls.append("close"),
            ),
        )
        self.enterContext(patch.dict(sys.modules, {patcher.TRAY_MODULE: self.lifecycle}))

    def invoke(self, method, *args):
        namespace = dict(app_state=self.state, log=self.calls.append)
        return types.FunctionType(self.methods[method], namespace)(*args)

    def test_menu_quit_notifies_ui_without_joining_current_thread(self):
        self.invoke("TrayMenuManager._on_quit", None, Mock(), None)
        self.assertTrue(self.state.quit_event.is_set())
        self.assertIsNone(self.state.ui_queue.get_nowait())
        self.assertEqual(self.calls, ["stop"])

    def test_main_loop_stops_and_joins_before_unlocking(self):
        thread = self.state.tray_thread = Mock()
        thread.is_alive.return_value = False
        thread.join.side_effect = lambda timeout: self.calls.append("join")
        self.invoke("WindowsSingleInstanceChecker.release_lock", self.checker)
        self.assertEqual(self.calls[:4], ["stop", "join", "release", "close"])
        self.assertIsNone(self.checker.mutex_handle)
        self.assertTrue(self.state.quit_event.is_set())

    def test_secondary_process_cannot_stop_original_icon(self):
        self.checker.mutex_handle = None
        self.invoke("WindowsSingleInstanceChecker.release_lock", self.checker)
        self.assertFalse(self.calls)
        self.assertFalse(self.state.quit_event.is_set())
        self.assertNotIn("stop_tray", self.methods["MacOSSingleInstanceChecker.release_lock"].co_names)

    def test_window_failure_drops_the_icon_and_does_not_leave_a_headless_app(self):
        with tempfile.TemporaryDirectory() as directory:
            self.state.icon = None
            self.state.tray_started = True
            runner = Mock()
            runner._ensure_icon.side_effect = RuntimeError("no window")
            with patch.dict(sys.modules, {
                "pastemd.config.paths": types.SimpleNamespace(get_user_data_dir=lambda: directory),
                "pystray._util": types.SimpleNamespace(win32=FakeShell()),
            }):
                self.invoke("TrayRunner.run", runner, "MdPaste")
            self.assertTrue(self.state.quit_event.is_set())
            self.assertFalse(self.state.tray_started)
            self.assertIsNone(self.state.tray_owner)
            self.assertTrue(any("no window" in message for message in self.calls))
