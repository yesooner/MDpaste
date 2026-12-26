"""Exercise patched bytecode against a simulated clipboard and temporary settings."""

import contextlib
import copy
import ctypes
from ctypes import wintypes
import json
import marshal
import os
from pathlib import Path
import struct
import sys
import tempfile
import types
import unittest
from unittest.mock import Mock, patch

from tools import patch_release_exe as patcher


ROOT = Path(__file__).resolve().parents[1]


class FakeClipboard:
    CF_UNICODETEXT, CF_TEXT, CF_OEMTEXT, CF_HDROP = 13, 1, 7, 15

    def __init__(self):
        self.data = {13: "原始内容", 49152: b"original html"}
        self.seq = 1
        self.opened = False
        self.fail_once = None
        self.busy = 0
        self.owner = 0

    def OpenClipboard(self, owner):
        assert owner and not self.opened
        if self.busy:
            self.busy -= 1
            raise OSError("Busy")
        self.opened = True
        self.handle = owner

    def CloseClipboard(self):
        assert self.opened
        self.opened = False

    def EnumClipboardFormats(self, fmt):
        assert self.opened
        keys = [0, *self.data, 0]
        return keys[keys.index(fmt) + 1]

    def GetClipboardData(self, fmt):
        assert self.opened
        return self.data[fmt]

    def EmptyClipboard(self):
        assert self.opened
        self.owner = self.handle
        self.data.clear()
        self.seq += 1

    def SetClipboardData(self, fmt, data):
        assert self.opened
        if fmt == self.fail_once:
            self.fail_once = None
            raise OSError("format rejected")
        self.data[fmt] = data
        self.seq += 1

    def RegisterClipboardFormat(self, name):
        return {"HTML Format": 49152, "Rich Text Format": 49153}[name]

    def GetClipboardSequenceNumber(self):
        return self.seq

    def GetClipboardOwner(self):
        return self.owner

    def other_copy(self, text="新复制"):
        assert not self.opened
        self.owner = 100
        self.seq += 1
        self.data = {13: text}


class RuntimeRepairsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        exe = ROOT / "MdPaste.exe"
        if not exe.exists():
            raise unittest.SkipTest("Local EXE required")
        raw = exe.read_bytes()
        start, _, offset, length, _, _ = patcher.find_carchive_cookie(raw)
        entries = patcher.parse_carchive_toc(raw, start, offset, length)
        entry = next(e for e in entries if e["name"] == "PYZ.pyz")
        archive = patcher.extract_carchive_entry(raw, start, entry)
        patcher.ensure_runtime_magic_matches_pyz(archive[4:8])
        names = marshal.loads(archive[struct.unpack("!i", archive[8:12])[0]:])
        toc = dict(names)
        cls.modules = {}
        if os.environ.get("MDPASTE_TEST_EMBEDDED_ONLY") == "1":
            for name in (patcher.CLIPBOARD_GUARD_MODULE, patcher.MARKDOWN_REGIONS_MODULE):
                if sum(n == name for n, _ in names) != 1:
                    raise AssertionError(f"Missing or duplicated {name}")
            for name in (*patcher.RUNTIME_REPAIRS, patcher.CLIPBOARD_GUARD_MODULE):
                cls.modules[name] = marshal.loads(patcher.extract_pyz_entry(archive, toc[name]))
            cls.guard = types.ModuleType(patcher.CLIPBOARD_GUARD_MODULE)
            exec(cls.modules[patcher.CLIPBOARD_GUARD_MODULE], cls.guard.__dict__)
        else:
            from pastemd.utils import clipboard_guard
            cls.guard = clipboard_guard
            patcher.patch_runtime_modules(archive, toc, cls.modules)

    def function(self, name, target, namespace, closure=None):
        code = patcher.find_code(self.modules[name], target)
        return types.FunctionType(code, namespace, closure=closure)

    def setUp(self):
        self.wc = FakeClipboard()
        self.events = []
        self.log = []
        self.sleep = Mock()
        self.enterContext(patch.dict(sys.modules, {
            patcher.CLIPBOARD_GUARD_MODULE: self.guard, "win32clipboard": self.wc,
        }))
        self.enterContext(patch.object(self.guard, "_owner", lambda: contextlib.nullcontext(42)))
        self.enterContext(patch.object(self.guard, "time", types.SimpleNamespace(sleep=self.sleep)))
        env = dict(wc=self.wc, log=self.log.append, ClipboardError=RuntimeError, ctypes=ctypes,
                   wintypes=wintypes, time=types.SimpleNamespace(sleep=self.sleep),
                   PlacementResult=types.SimpleNamespace, VK_CONTROL=17, VK_V=86,
                   _send_key_sendinput=lambda vk, key_up: self.events.append((vk, key_up)),
                   _send_key_keybd_event=Mock())
        native = "pastemd.utils.win32.clipboard"
        for name in (*patcher.RUNTIME_REPAIRS[native], "_build_cf_html", "_build_hdrop_data"):
            env[name] = self.function(native, name, env)
        env["preserve_clipboard"] = contextlib.contextmanager(env["preserve_clipboard"])
        env["simulate_paste"] = self.function("pastemd.utils.win32.keystroke", "simulate_paste", env)
        env["simulate_paste"].__kwdefaults__ = {"timeout_s": 1}
        self.env = env
        self.place = self.function("pastemd.service.paste.text", "PlainTextPastePlacer.place", env)

    def test_paste_restores_text_and_html_without_logging_content(self):
        original = self.wc.data.copy()
        result = self.place(None, "私人正文 xyz", {"paste_delay_s": "nan"})
        self.assertTrue(result.success)
        self.assertEqual(self.wc.data, original)
        self.assertEqual(self.events, [(17, False), (86, False), (86, True), (17, True)])
        self.assertNotIn("私人", "".join(self.log))
        self.assertNotIn("preview=", "".join(self.log))
        self.assertEqual([c.args for c in self.sleep.call_args_list], [(0.3,), (1.2,)])
        self.assertFalse(self.wc.opened)

    def test_cf_html_byte_offsets_select_only_requested_chinese_text(self):
        doc = ("<html><body><p>忽略😀</p><pre><code class='language-python'>before"
               "<!--StartFragment-->中文 = 42<!--EndFragment-->after</code></pre></body></html>")
        payload = self.env["_build_cf_html"](doc)
        for name, raw in (("_extract_html_fragment", payload.decode("utf-8")),
                          ("_extract_html_fragment_bytes", payload + b"\x00")):
            result = self.env[name](raw)
            self.assertIn('<pre><code class="language-python">中文 = 42</code></pre>', result)
            for unwanted in ("before", "after", "忽略", "Fragment", "Version:"):
                self.assertNotIn(unwanted, result)

    def test_html_clipboard_markers_and_table_context(self):
        data = ("Version:1.0\r\nStartHTML:-1\r\nEndHTML:-1\r\nStartFragment:-1\r\nEndFragment:-1\r\n"
                "<html><body><table><tr><td>skip</td><!--StartFragment -->"
                "<td>甲</td><td>乙</td><!--EndFragment --><td>skip</td></tr></table></body></html>")
        result = self.env["_extract_html_fragment"](data)
        self.assertIn("<table><tr><td>甲</td><td>乙</td></tr></table>", result)
        self.assertNotIn("skip", result)
        self.assertEqual(self.env["_extract_html_fragment_bytes"](b"<p>raw</p>\0"), "<p>raw</p>")

    def test_new_copy_before_paste_aborts_without_sending_keys(self):
        self.sleep.side_effect = lambda delay: self.wc.other_copy() if delay == 0.3 else None
        self.assertFalse(self.place(None, "temporary", {}).success)
        self.assertEqual(self.events, [])
        self.assertEqual(self.wc.data, {13: "新复制"})

    def test_publishing_extra_formats_on_close_does_not_break_paste(self):
        close = self.wc.CloseClipboard
        def finalize():
            close()
            self.wc.seq += 1
        self.wc.CloseClipboard = finalize
        self.assertTrue(self.place(None, "temporary", {}).success)
        self.assertEqual(self.wc.data[13], "原始内容")

    def test_external_change_exactly_on_close_is_not_claimed_as_ours(self):
        close = self.wc.CloseClipboard
        def copy_on_close():
            close()
            self.wc.other_copy()
        self.wc.CloseClipboard = copy_on_close
        self.assertFalse(self.place(None, "temporary", {}).success)
        self.assertEqual(self.wc.data, {13: "新复制"})
        self.assertEqual(self.events, [])

    def test_same_text_copied_again_during_restore_is_not_overwritten(self):
        self.sleep.side_effect = lambda delay: self.wc.other_copy("临时") if delay > 1 else None
        self.assertTrue(self.place(None, "临时", {}).success)
        self.assertEqual(self.wc.data, {13: "临时"})

    def test_copy_just_before_lock_is_kept(self):
        old_open = self.wc.OpenClipboard
        def changing(owner):
            if self.events:
                self.wc.other_copy()
            old_open(owner)
        self.wc.OpenClipboard = changing
        self.assertTrue(self.place(None, "temporary", {}).success)
        self.assertEqual(self.wc.data, {13: "新复制"})

    def test_new_copy_before_write_is_not_replaced(self):
        with self.env["preserve_clipboard"](restore_delay_s=0):
            self.wc.other_copy()
            with self.assertRaises(RuntimeError):
                self.env["set_clipboard_text"]("late")
        self.assertEqual(self.wc.data, {13: "新复制"})

    def test_copy_during_markdown_conversion_prevents_stale_paste(self):
        errors = []
        workflow = types.SimpleNamespace(
            _read_clipboard=lambda: ("markdown", "original"), _build_md_config=lambda: {},
            _log=self.log.append, _notify_success=Mock(), _notify_error=errors.append,
            markdown_preprocessor=types.SimpleNamespace(
                process=lambda content, config: self.wc.other_copy() or "stale",
            ),
            placer=types.SimpleNamespace(place=lambda **kwargs: self.place(None, **kwargs)),
        )
        execute = self.function(
            "pastemd.app.workflows.extensible.md_workflow", "MdWorkflow.execute",
            dict(ClipboardError=RuntimeError, t=lambda key: key),
        )
        execute(workflow)
        self.assertEqual(len(errors), 1)
        self.assertIn("剪贴板已更新", errors[0])
        self.assertEqual(self.events, [])
        self.assertEqual(self.wc.data, {13: "新复制"})
        workflow._notify_success.assert_not_called()
        self.assertTrue(self.place(None, "next", {}).success)

    def test_failed_write_rolls_back_and_never_pastes(self):
        original = self.wc.data.copy()
        self.wc.fail_once = 13
        self.assertFalse(self.place(None, "fail", {}).success)
        self.assertEqual(self.wc.data, original)
        self.assertEqual(self.events, [])
        self.assertFalse(self.wc.opened)

    def test_empty_result_and_unreadable_clipboard_do_not_erase_content(self):
        self.assertFalse(self.place(None, " \n", {}).success)
        self.assertEqual(self.wc.seq, 1)
        self.wc.data = {2: 12345678}
        self.assertFalse(self.place(None, "paste", {}).success)
        self.assertEqual(self.wc.data, {2: 12345678})
        self.assertEqual(self.events, [])

    def test_retry_lock_and_reject_overlapping_pastes(self):
        self.wc.busy = 2
        with self.env["preserve_clipboard"](restore_delay_s=0):
            self.assertFalse(self.place(None, "nested", {}).success)
            self.env["set_clipboard_text"]("outer")
            self.assertEqual(self.wc.data, {13: "outer"})
        self.assertEqual(self.wc.data[13], "原始内容")
        self.assertEqual(self.sleep.call_count, 2)

    def test_rich_text_files_and_nontransient_copy(self):
        original = self.wc.data.copy()
        with self.env["preserve_clipboard"](restore_delay_s=0):
            self.env["set_clipboard_rich_text"](
                html="<p>段落</p>", rtf_bytes=b"rtf", docx_bytes=None, text="段落",
            )
            self.assertIn("段落".encode(), self.wc.data[49152])
            self.assertEqual(self.wc.data[49153], b"rtf")
        self.assertEqual(self.wc.data, original)
        self.wc.data = {15: ("a.docx", "b.docx")}
        with self.env["preserve_clipboard"](restore_delay_s=0):
            self.env["_copy_files_simple"](["c.docx"])
            self.assertIn("c.docx".encode("utf-16le"), self.wc.data[15])
        self.assertEqual(self.wc.data[15], self.env["_build_hdrop_data"](["a.docx", "b.docx"]))
        self.wc.fail_once = 15
        self.env["_copy_files_simple"](["a", "b"])
        self.assertEqual(self.wc.data, {13: "a\r\nb"})

    def test_failed_key_up_does_not_replay_paste(self):
        def send(vk, key_up):
            self.events.append((vk, key_up))
            if vk == 86 and key_up:
                raise OSError("release failed")
        self.env["_send_key_sendinput"] = send
        self.assertTrue(self.place(None, "once", {}).success)
        self.assertEqual(self.events.count((86, False)), 1)
        self.env["_send_key_keybd_event"].assert_called_once_with(86, key_up=True)

    @unittest.skipUnless(os.name == "nt", "Windows ABI required")
    def test_sendinput_uses_full_windows_input_size_and_never_sends_real_keys(self):
        name = "pastemd.utils.win32.keystroke"
        env = {"__name__": name, "__package__": "pastemd.utils.win32"}
        errors = types.ModuleType("pastemd.core.errors")
        errors.ClipboardError = RuntimeError
        with patch.dict(sys.modules, {errors.__name__: errors}):
            exec(self.modules[name], env)
        expected = 40 if ctypes.sizeof(ctypes.c_void_p) == 8 else 28
        self.assertEqual(ctypes.sizeof(env["_INPUT"]), expected)
        calls = []
        def send(count, inputs, size):
            key = inputs._obj.u.ki
            calls.append((key.wVk, key.dwFlags))
            self.assertEqual((count, size), (1, expected))
            return 1
        api = types.SimpleNamespace(SendInput=send, keybd_event=Mock())
        with patch.object(ctypes, "windll", types.SimpleNamespace(user32=api)):
            env["simulate_paste"]()
        self.assertEqual(calls, [(17, 0), (86, 0), (86, 2), (17, 2)])
        api.keybd_event.assert_not_called()

    def test_wps_failure_never_terminates_processes_or_replays_insertion(self):
        cleanup = Mock(return_value=1)
        class Base:
            insert = Mock(side_effect=RuntimeError("WPS failure"))
        class Child(Base):
            pass
        Child.insert = self.function(
            "pastemd.service.document.win32.wps_inserter", "WPSInserter.insert",
            {"cleanup_background_wps_processes": cleanup, "log": self.log.append},
            (types.CellType(Child),),
        )
        with self.assertRaisesRegex(RuntimeError, "WPS failure"):
            Child().insert("a.docx", False)
        cleanup.assert_not_called()
        Base.insert.assert_called_once_with("a.docx", False)

    def loader(self, target):
        env = dict(copy=copy, json=json, os=os, ConfigError=RuntimeError, log=self.log.append,
                   DEFAULT_CONFIG={"hotkey": "default", "nested": {"new": 1}})
        methods = {name: self.function("pastemd.config.loader", "ConfigLoader." + name, env)
                   for name in ("load", "save", "_update_recursive")}
        return type("ConfigLoader", (), dict(methods, config_path=target))()

    def test_config_migration_preserves_bom_crlf_and_user_options(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            path.write_bytes('{\r\n"hotkey":"自定义","extra":true\r\n}\r\n'.encode("utf-8-sig"))
            data = self.loader(path).load()
            self.assertEqual(data, {"hotkey": "自定义", "extra": True, "nested": {"new": 1}})
            raw = path.read_bytes()
            self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))
            self.assertTrue(raw.endswith(b"\r\n"))
            self.assertNotIn(b"\n", raw.replace(b"\r\n", b""))
            self.assertEqual(json.loads(raw), data)

    def test_bad_config_is_not_replaced_on_load_or_later_startup_save(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            for original in (b'{"partial":', b"[]", b"\xff\xfe", b"null"):
                path.write_bytes(original)
                loader = self.loader(path)
                data = loader.load()
                self.assertEqual(data["hotkey"], "default")
                with self.assertRaises(RuntimeError):
                    loader.save(data)
                self.assertEqual(path.read_bytes(), original)

    def test_failed_save_keeps_last_valid_config_and_removes_staging_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            loader = self.loader(path)
            loader.load()
            original = path.read_bytes()
            with self.assertRaises(RuntimeError):
                loader.save({"invalid": object()})
            with patch.object(os, "replace", side_effect=PermissionError), self.assertRaises(RuntimeError):
                loader.save({"hotkey": "new"})
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(list(path.parent.iterdir()), [path])
