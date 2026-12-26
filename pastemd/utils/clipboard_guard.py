"""Windows clipboard transactions for temporary paste operations."""

import contextlib
import re
import threading
import time


_active = threading.local()
_paste_lock = threading.Lock()


class ClipboardChanged(RuntimeError):
    pass


def selected_html(data):
    """Use CF_HTML byte offsets, retaining ancestors but not unselected siblings."""
    raw = data.encode("utf-8") if isinstance(data, str) else data
    raw = raw.rstrip(b"\0")
    header = raw[:8192].split(b"<", 1)[0]
    fields = {name.lower(): int(value) for name, value in re.findall(
        rb"(?im)^(StartHTML|EndHTML|StartFragment|EndFragment):[ \t]*(-?[0-9]{1,16})[ \t]*\r?$",
        header,
    )}
    start, end = fields.get(b"starthtml", -1), fields.get(b"endhtml", -1)
    if not 0 <= start < end <= len(raw):
        start = max(0, raw.find(b"<")) if fields else 0
        end = len(raw)
    left, right = fields.get(b"startfragment", -1), fields.get(b"endfragment", -1)
    if not start <= left < right <= end:
        first = re.search(rb"<!--\s*StartFragment\s*-->", raw[start:end], re.I)
        last = re.search(rb"<!--\s*EndFragment\s*-->", raw[start:end], re.I)
        if not first or not last or first.end() > last.start():
            return raw[start:end].decode("utf-8", "replace")
        left, right = start + first.end(), start + last.start()

    try:
        fragment = raw[left:right].decode("utf-8")
    except UnicodeDecodeError:
        return raw[start:end].decode("utf-8", "replace")
    if not fragment or (left == start and right == end):
        return fragment

    # Selecting just part of a Python block/table still needs its <pre>/<td>
    # ancestors. Converting the whole document would also paste nearby text.
    from bs4 import BeautifulSoup, Comment

    mark = "MdPasteSelection"
    while mark.encode() in raw:
        mark += "X"
    soup = BeautifulSoup(
        raw[start:left].decode("utf-8", "replace") + "<!--" + mark + "A-->" + fragment
        + "<!--" + mark + "B-->" + raw[right:end].decode("utf-8", "replace"), "html.parser",
    )
    edges = [soup.find(string=lambda s: isinstance(s, Comment) and s == mark + suffix)
             for suffix in ("A", "B")]
    if any(edge is None for edge in edges):
        return fragment
    for edge, direction in zip(edges, ("previous_siblings", "next_siblings")):
        for node in (edge, *edge.parents):
            for sibling in list(getattr(node, direction)):
                if sibling.name not in ("head", "style"):
                    sibling.extract()
        edge.extract()
    return str(soup)


@contextlib.contextmanager
def _owner():
    # OpenClipboard(NULL) cannot reliably claim ownership after EmptyClipboard.
    # Use a private, invisible, message-only window on the calling thread.
    import win32gui

    hwnd = win32gui.CreateWindow("STATIC", "MdPaste Clipboard", 0, 0, 0, 0, 0,
                                 -3, 0, 0, None)
    try:
        yield hwnd
    finally:
        win32gui.DestroyWindow(hwnd)


@contextlib.contextmanager
def _opened(wc, owner):
    for attempt in range(6):
        try:
            wc.OpenClipboard(owner)
            break
        except Exception:
            if attempt == 5:
                raise
            time.sleep(0.02 * (attempt + 1))
    try:
        yield
    finally:
        wc.CloseClipboard()


def _sequence(wc):
    number = wc.GetClipboardSequenceNumber()
    if not number:
        raise ClipboardChanged("Cannot verify the clipboard version")
    return number


@contextlib.contextmanager
def converting():
    """Tie a slow Markdown conversion to the clipboard version it read."""
    import win32clipboard as wc

    previous = getattr(_active, "source", None)
    _active.source = _sequence(wc)
    try:
        yield
    finally:
        _active.source = previous


def _snapshot(wc, hdrop, log):
    """Called only with the clipboard open. Never interpret a handle as a size."""
    formats = {}
    fmt = 0
    while True:
        fmt = wc.EnumClipboardFormats(fmt)
        if not fmt:
            break
        try:
            value = wc.GetClipboardData(fmt)
            if fmt == wc.CF_HDROP and isinstance(value, (tuple, list)):
                formats[fmt] = hdrop(value)
            elif isinstance(value, (bytes, str)):
                formats[fmt] = value
        except Exception:
            log(f"Clipboard: skipped unavailable format {fmt}")
    if wc.CF_UNICODETEXT in formats:
        # Do not force synthesized, potentially lossy ANSI/OEM versions back.
        formats.pop(wc.CF_TEXT, None)
        formats.pop(wc.CF_OEMTEXT, None)
    if not formats and wc.EnumClipboardFormats(0):
        raise ClipboardChanged("Clipboard has no restorable formats")
    return formats


def _restore(wc, snapshot, log):
    wc.EmptyClipboard()
    for fmt, value in snapshot.items():
        try:
            wc.SetClipboardData(fmt, value)
        except Exception:
            log(f"Clipboard: could not restore format {fmt}")


class _Transaction:
    def __init__(self, wc, owner, hdrop, log):
        self.wc = wc
        self.owner = owner
        self.hdrop = hdrop
        self.log = log
        self.initial = _sequence(wc)
        source = getattr(_active, "source", None)
        if source is not None and source != self.initial:
            raise ClipboardChanged("转换期间剪贴板已更新，已取消本次粘贴。")
        self.written = None
        self.snapshot = None

    def check(self):
        if (self.written is None or _sequence(self.wc) != self.written
                or self.wc.GetClipboardOwner() != self.owner):
            raise ClipboardChanged("Clipboard changed before paste")

    def restore(self, delay):
        if self.written is None:
            return
        try:
            if delay > 0:
                if _sequence(self.wc) != self.written:
                    self.log("Clipboard changed; keeping the newer copy")
                    return
                time.sleep(delay)
            # The check must be inside the same lock as EmptyClipboard.
            with _opened(self.wc, self.owner):
                if _sequence(self.wc) != self.written or self.wc.GetClipboardOwner() != self.owner:
                    self.log("Clipboard changed; keeping the newer copy")
                    return
                _restore(self.wc, self.snapshot, self.log)
        except Exception as exc:
            self.log(f"Clipboard restore skipped: {type(exc).__name__}")


@contextlib.contextmanager
def preserve(wc, delay, hdrop, log):
    if not _paste_lock.acquire(blocking=False):
        raise ClipboardChanged("Another paste is in progress")
    try:
        with _owner() as owner:
            txn = _Transaction(wc, owner, hdrop, log)
            _active.transaction = txn
            try:
                yield
            finally:
                del _active.transaction
                txn.restore(delay)
    finally:
        _paste_lock.release()


def check_before_paste():
    txn = getattr(_active, "transaction", None)
    if txn is not None:
        txn.check()


def write(wc, fields, *, fallback=None):
    if not fields:
        raise ValueError("Nothing to write to the clipboard")
    txn = getattr(_active, "transaction", None)
    window = contextlib.nullcontext(txn.owner) if txn else _owner()
    with window as owner, _opened(wc, owner):
        if txn:
            if txn.written is not None or _sequence(wc) != txn.initial:
                raise ClipboardChanged("Clipboard changed before write")
            txn.snapshot = _snapshot(wc, txn.hdrop, txn.log)
        wc.EmptyClipboard()
        try:
            try:
                for fmt, value in fields.items():
                    wc.SetClipboardData(fmt, value)
            except Exception:
                if fallback is None:
                    raise
                wc.SetClipboardData(wc.CF_UNICODETEXT, fallback)
            if txn:
                txn.written = _sequence(wc)
        except Exception:
            if txn:
                _restore(wc, txn.snapshot, txn.log)
            raise
    if txn:
        # Windows may finish publishing synthesized formats in CloseClipboard.
        # Only take the post-close version if our private HWND still owns it.
        published = _sequence(wc)
        if wc.GetClipboardOwner() == txn.owner:
            txn.written = published
