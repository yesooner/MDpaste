"""Windows tray lifecycle, embedded in MdPaste as pastemd.presentation.tray.lifecycle."""

import os
from pathlib import Path
import sys
import threading
import uuid


WM_CLOSE = 0x0010
WM_QUERYENDSESSION = 0x0011
WM_ENDSESSION = 0x0016


def tray_identity(directory, executable, log):
    """Windows binds a notification GUID to the executable's path."""
    path = os.path.normcase(os.path.abspath(executable))
    # Direct launches and the portable launcher can have different APPDATA.
    # Use the same local marker for both, without changing either config.
    portable = Path(path).parent / "portable-data"
    if portable.is_dir():
        directory = portable / "Local" / "PasteMD"
    marker = Path(directory) / "tray-icon.txt"
    try:
        saved_path, saved_id = marker.read_text(encoding="utf-8").splitlines()
        if saved_path == path:
            saved = uuid.UUID(saved_id)
            if saved.version == 4:
                return saved
    except (OSError, ValueError):
        pass

    identity = uuid.uuid4()
    try:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text(f"{path}\n{identity}\n", encoding="utf-8")
    except OSError as exc:
        log(f"Tray: could not persist icon identity ({exc})")
    return identity


class WindowsTray:
    """Own just this application's pystray instance, never the whole taskbar."""

    def __init__(self, icon, win32, identity, log):
        import ctypes

        self.icon = icon
        self.api = win32
        self.log = log
        self.lock = threading.RLock()
        self.closing = False
        self.registered = False
        self.check_stale = True
        self.retry = None
        self.retry_count = 0
        self.guid = win32.NOTIFYICONDATAW.GUID.from_buffer_copy(identity.bytes_le)
        self.size = ctypes.sizeof(win32.NOTIFYICONDATAW)

    def _send(self, code, flags=0, **fields):
        data = self.api.NOTIFYICONDATAW(
            cbSize=self.size, hWnd=self.icon._hwnd, uID=1,
            uFlags=flags | self.api.NIF_GUID, guidItem=self.guid, **fields,
        )
        return bool(self.api.Shell_NotifyIcon(code, data))

    def _retry_show(self):
        # Retry on the tray's window thread, never from a timer after exit.
        with self.lock:
            self.retry = None
            if not self.closing and self.retry_count and self.icon._hwnd:
                self.api.PostMessage(self.icon._hwnd, self.api.WM_TASKBARCREATED, 0, 0)

    def _schedule_retry(self):
        if self.retry is not None or self.retry_count >= 4:
            return
        self.retry = threading.Timer(0.25 * 2 ** self.retry_count, self._retry_show)
        self.retry_count += 1
        self.retry.daemon = True
        self.retry.start()

    def message(self, code, flags, **fields):
        api = self.api
        with self.lock:
            if not self.icon._hwnd:
                return
            if self.check_stale:
                # The single-instance mutex is held. Also run on DELETE if
                # WM_CLOSE beats pystray's asynchronous first show.
                self.check_stale = False
                if self._send(api.NIM_DELETE):
                    self.log("Tray: removed stale registration")
            if code == api.NIM_DELETE:
                if self.retry is not None:
                    self.retry.cancel()
                    self.retry = None
                if self.registered:
                    if self._send(code):
                        self.registered = False
                    else:
                        self.log("Tray: delete failed; will retry during cleanup")
                return
            if self.closing:
                return
            if code == api.NIM_ADD:
                # pystray calls _show again after Explorer or display changes.
                if self.registered and self._send(api.NIM_MODIFY, flags, **fields):
                    self.retry_count = 0
                    return
                if (self._send(code, flags, **fields)
                        or self._send(api.NIM_MODIFY, flags, **fields)):
                    self.registered = True
                    self.retry_count = 0
                else:
                    # A transient shell outage does not prove that an earlier
                    # registration disappeared. Keep it eligible for DELETE.
                    if not self.retry_count:
                        self.log("Tray: registration failed; waiting for taskbar recovery")
                    self._schedule_retry()
            elif self.registered and not self._send(code, flags, **fields):
                self._schedule_retry()

    def refresh(self, wparam, lparam):
        if self.icon.visible and not self.closing:
            self.icon._show()

    def remove(self):
        with self.lock:
            self.closing = True
            self.message(self.api.NIM_DELETE, 0)

    def stop(self):
        try:
            self.remove()
        finally:
            # Never hold the lock while pystray joins its setup thread.
            self.icon.stop()

    def attach(self, on_quit):
        def close(wparam, lparam):
            if not self.closing:
                on_quit(self.icon, None)

        self.icon._message = self.message
        self.icon._message_handlers.update({
            self.api.WM_DISPLAYCHANGE: self.refresh,
            self.api.WM_TASKBARCREATED: self.refresh,
            WM_CLOSE: close,
            WM_QUERYENDSESSION: lambda w, l: 1,
            WM_ENDSESSION: lambda w, l: close(w, l) if w else None,
        })
        # The menu helper shares pystray's WNDPROC but isn't registered as
        # an icon. Route just its WM_CLOSE; leave popup handling to Windows.
        mark_ready = self.icon._mark_ready

        def register_menu():
            self.icon._HWND_TO_ICON[self.icon._menu_hwnd] = MenuWindow(self.icon, close, self.api)
            mark_ready()

        self.icon._mark_ready = register_menu

    def detach_menu(self):
        hwnd = self.icon._menu_hwnd
        windows = self.icon._HWND_TO_ICON
        if getattr(windows.get(hwnd), "owner", None) is self.icon:
            del windows[hwnd]


class MenuWindow:
    """Preserve DefWindowProc except when a close would destroy the helper twice."""

    def __init__(self, owner, close, api):
        self.owner = owner
        self.close = close
        self.api = api
        self._message_handlers = self
        self._log = owner._log

    def get(self, message, default):
        if message == WM_CLOSE:
            return self.close
        return lambda w, l: self.api.DefWindowProc(self.owner._menu_hwnd, message, w, l)


def run_tray(runner, app_name, state, log):
    state.tray_thread = threading.current_thread()
    icon = None
    owner = None
    try:
        if state.quit_event.is_set():
            return
        from pastemd.config.paths import get_user_data_dir
        from pystray._util import win32

        icon = runner._ensure_icon(app_name, "TrayRunner.run")
        identity = tray_identity(get_user_data_dir(), sys.executable, log)
        owner = WindowsTray(icon, win32, identity, log)
        owner.attach(runner.menu_manager._on_quit)
        state.tray_owner = owner

        def ready(current):
            if state.quit_event.is_set() or owner.closing:
                owner.stop()
            else:
                current.visible = True

        icon.run(setup=ready)
    except Exception as exc:
        log(f"Tray: window loop failed ({exc})")
    finally:
        try:
            if owner is not None:
                owner.detach_menu()
                owner.remove()
        except Exception as exc:
            log(f"Tray: final cleanup failed ({exc})")
        if state.icon is icon:
            state.icon = None
        runner.icon = None
        state.tray_owner = None
        state.tray_started = False
        if not state.quit_event.is_set():
            log("Tray: window loop ended unexpectedly; requesting application shutdown")
            state.quit_event.set()


def stop_tray(state, log, *, wait):
    """Remove before releasing the instance lock. Never join our own callback."""
    if state.quit_event is not None:
        state.quit_event.set()
    owner = getattr(state, "tray_owner", None)
    if owner is not None:
        try:
            owner.stop()
        except Exception as exc:
            log(f"Tray: stop failed ({exc})")
    thread = getattr(state, "tray_thread", None)
    if wait and thread is not None and thread is not threading.current_thread():
        thread.join(timeout=1.0)
        if thread.is_alive():
            log("Tray: timed out waiting for the window thread")
