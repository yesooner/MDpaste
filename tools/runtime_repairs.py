"""Replacements compiled into the original modules, using their existing globals.

Keep call signatures and closure layouts compatible with the packaged classes.
The patcher only inserts the named code objects; it never imports this module.
"""


def _extract_html_fragment_bytes(cf_html_bytes):
    from pastemd.utils.clipboard_guard import selected_html

    return selected_html(cf_html_bytes)


def _extract_html_fragment(cf_html):
    from pastemd.utils.clipboard_guard import selected_html

    return selected_html(cf_html)


def preserve_clipboard(*, restore_delay_s):
    from pastemd.utils.clipboard_guard import preserve

    with preserve(wc, restore_delay_s, _build_hdrop_data, log):
        yield


def set_clipboard_text(text):
    from pastemd.utils.clipboard_guard import write

    try:
        write(wc, {wc.CF_UNICODETEXT: text})
    except Exception as exc:
        raise ClipboardError("Failed to write clipboard text") from exc


def set_clipboard_rich_text(*, html, rtf_bytes, docx_bytes, text):
    from pastemd.utils.clipboard_guard import write

    try:
        fields = {}
        if html:
            fields[wc.RegisterClipboardFormat("HTML Format")] = _build_cf_html(html)
        if rtf_bytes:
            fields[wc.RegisterClipboardFormat("Rich Text Format")] = rtf_bytes
        if text:
            fields[wc.CF_UNICODETEXT] = text
        write(wc, fields)
    except Exception as exc:
        raise ClipboardError("Failed to write rich text to clipboard") from exc


def _copy_files_simple(file_paths):
    from pastemd.utils.clipboard_guard import write

    write(wc, {wc.CF_HDROP: _build_hdrop_data(file_paths)}, fallback="\r\n".join(file_paths))


class _INPUT_UNION:
    # Compiled into the original ctypes.Union. Even for keyboard events,
    # INPUT must reserve space for the larger MOUSEINPUT variant.
    class _MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG), ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD), ("dwExtraInfo", wintypes.ULONG_PTR),
        ]

    _fields_ = [("ki", _KEYBDINPUT), ("mi", _MOUSEINPUT)]


def simulate_paste(*, timeout_s):
    from pastemd.utils.clipboard_guard import check_before_paste

    # If Ctrl+V was already dispatched, a key-up failure must not send it again.
    for send in (_send_key_sendinput, _send_key_keybd_event):
        check_before_paste()
        pressed = []
        try:
            for vk in (VK_CONTROL, VK_V):
                send(vk, key_up=False)
                pressed.append(vk)
        except Exception as exc:
            if send is _send_key_keybd_event:
                raise ClipboardError("Failed to simulate Ctrl+V") from exc
            continue
        finally:
            release_error = None
            for vk in reversed(pressed):
                try:
                    send(vk, key_up=True)
                except Exception:
                    try:
                        _send_key_keybd_event(vk, key_up=True)
                    except Exception as exc:
                        release_error = exc
            if release_error is not None:
                raise ClipboardError("Failed to release paste keys") from release_error
        return


class PlainTextPastePlacer:
    def place(self, content, config, **kwargs):
        method = "clipboard_plain_text"
        if not content or not content.strip():
            return PlacementResult(success=False, method=method, error="转换结果为空，已取消粘贴。")

        def delay(name, default):
            try:
                seconds = float(config.get(name, default))
            except (TypeError, ValueError, OverflowError):
                return default
            return seconds if 0 <= seconds <= 60 else default

        wait = delay("paste_delay_s", 0.3)
        restore = max(delay("clipboard_restore_delay_s", 1.2), wait + 0.6)
        log(f"PlainTextPastePlacer: length={len(content)}, paste_delay_s={wait}, restore_delay_s={restore}")
        try:
            with preserve_clipboard(restore_delay_s=restore):
                set_clipboard_text(content)
                time.sleep(wait)
                simulate_paste()
            return PlacementResult(success=True, method=method)
        except Exception as exc:
            log(f"Plain text paste failed: {type(exc).__name__}")
            return PlacementResult(success=False, method=method, error=str(exc))


class WPSInserter:
    def insert(self, docx_path, move_cursor_to_end):
        # A document/COM failure says nothing about other WPS processes.
        # The first call may already have inserted content; never replay it.
        return super().insert(docx_path, move_cursor_to_end)


class MdWorkflow:
    def execute(self):
        from pastemd.utils.clipboard_guard import converting

        try:
            kind, content = self._read_clipboard()
            self._log(f"MD workflow: content_type={kind}")
            with converting():
                config = self._build_md_config()
                if kind == "html":
                    content = self.html_preprocessor.process(content, config)
                    content = self.doc_generator.convert_html_to_markdown_text(content, config)
                markdown = self.markdown_preprocessor.process(content, config)
                result = self.placer.place(content=markdown, config=config)
            if result.success:
                self._notify_success(t("workflow.md.paste_success"))
            else:
                self._notify_error(result.error or t("workflow.generic.failure"))
        except ClipboardError:
            self._notify_error(t("workflow.clipboard.read_failed"))
        except Exception as exc:
            self._log(f"MD workflow failed: {type(exc).__name__}")
            self._notify_error(t("workflow.generic.failure"))


class OfficeOmmlBaseWorkflow:
    def execute(self):
        content_type = None
        try:
            content_type, content, from_file, count = self._read_clipboard()
            self._log(f"Clipboard content type: {content_type}")
            from pastemd.utils.clipboard_guard import converting
            with converting():
                if content_type == "html":
                    content = self.html_preprocessor.process(content, self.config)
                    content = self.doc_generator.convert_html_to_markdown_text(content, self.config)
                # Restore TeX tokens *before* the second Pandoc pass to MathML.
                markdown = self.markdown_preprocessor.process(content, self.config)
                markup = self.doc_generator.convert_markdown_to_html_text(markdown, self.config)
                body = self._convert_html_mathml_to_omml(extract_html_body(markup))
                result = self.placer.place(
                    content=markdown, config=self.config, html=generate_office_html(body),
                )
            if not result.success:
                self._notify_error(result.error or t("workflow.generic.failure"))
                return
            if from_file and count > 1:
                message = t("workflow.md_file.insert_success_multi", count=count, app=self.app_name)
            elif from_file:
                message = t("workflow.md_file.insert_success", app=self.app_name)
            elif content_type == "html":
                message = t("workflow.html.insert_success", app=self.app_name)
            else:
                message = t("workflow.word.insert_success", app=self.app_name)
            self._notify_success(message)
        except ClipboardError:
            self._notify_error(t("workflow.clipboard.read_failed"))
        except PandocError:
            key = "workflow.html.convert_failed_generic" if content_type == "html" else "workflow.markdown.convert_failed"
            self._notify_error(t(key))
        except Exception as exc:
            self._log(f"{self.app_name} workflow failed: {type(exc).__name__}")
            self._notify_error(t("workflow.generic.failure"))


def convert_html_mathml_to_omml(html, *, skip_table_mathml):
    import html as entities

    ranges = _extract_table_ranges(html) if skip_table_mathml else []
    result = []
    cursor = 0
    annotation = re.compile(r"<annotation\b[^>]*>(.*?)</annotation\s*>", re.I | re.S)
    for mathml, start, end in extract_mathml_elements(html):
        if ranges and _is_within_ranges(start, end, ranges):
            continue
        # Pandoc appends the original TeX as an annotation. The converter
        # prints unsupported annotation text to stdout, and stripping tags
        # from the entire node duplicates it in the non-Office fallback.
        tex = annotation.search(mathml)
        presentation = annotation.sub("", mathml)
        try:
            equation = convert_mathml_to_omml(presentation)
            fallback = tex[1] if tex else re.sub(r"<[^>]+>", "", presentation)
            fallback = entities.escape(entities.unescape(fallback), quote=False)
            replacement = wrap_omml_conditional(equation, fallback)
        except Exception as exc:
            log(f"MathML conversion failed: {type(exc).__name__}")
            continue
        result.extend((html[cursor:start], replacement))
        cursor = end
    result.append(html[cursor:])
    return "".join(result)


class VersionChecker:
    def check_update(self):
        try:
            release = self._fetch_latest_release()
            if not isinstance(release, dict):
                return None
            tag = release.get("tag_name")
            if not isinstance(tag, str) or not re.fullmatch(
                r"[vV]?\d+(?:\.\d+)+(?:[-.]?(?:dev|rc)\.?\d*)?(?:\+[\w.-]+)?", tag.strip(), re.I,
            ):
                log("Release check: missing or invalid version tag")
                return None
            version = tag.strip().lstrip("vV")
            newer = self._compare_versions(version, self.current_version)
            result = dict(has_update=newer, latest_version=version, current_version=self.current_version)
            if newer:
                # GitHub may omit release notes or return JSON null.
                notes = release.get("body")
                page = release.get("html_url")
                base = "https://github.com/yesooner/MDpaste/releases/"
                if not isinstance(page, str) or not page.lower().startswith(base.lower()):
                    page = base + "latest"
                result.update(release_url=page,
                              release_notes=notes[:200] if isinstance(notes, str) and notes else "暂无发布说明")
            else:
                log(f"Already on latest version: {self.current_version}")
            return result
        except Exception as exc:
            log(f"Version check failed: {type(exc).__name__}")
            return None


class ConfigLoader:
    def load(self):
        config = copy.deepcopy(DEFAULT_CONFIG)
        missing = not os.path.exists(self.config_path)
        if not missing:
            try:
                with open(self.config_path, encoding="utf-8-sig") as stream:
                    raw = json.load(stream)
                if not isinstance(raw, dict):
                    raise ValueError("Expected a configuration object")
            except (OSError, ValueError) as exc:
                log(f"Cannot read configuration ({type(exc).__name__}); preserving the original file")
                raw = None
        else:
            raw = {}
        if raw is not None:
            changed = self._update_recursive(config, raw)
            if missing or changed:
                try:
                    self.save(config)
                except ConfigError:
                    log("Configuration migration deferred; using in-memory settings")
        if isinstance(config.get("save_dir"), str):
            config["save_dir"] = os.path.expandvars(config["save_dir"])
        return config

    def save(self, config):
        import tempfile
        from pathlib import Path

        target = Path(self.config_path)
        staging = None
        try:
            if not isinstance(config, dict):
                raise ValueError("Expected a configuration object")
            data = json.dumps(config, ensure_ascii=False, indent=2, allow_nan=False)
            encoding = "utf-8"
            if target.exists():
                original = target.read_bytes()
                # Startup may try another save (e.g. language detection) even
                # after a failed load. Never overwrite a broken config then.
                if not isinstance(json.loads(original.decode("utf-8-sig")), dict):
                    raise ValueError("Invalid configuration file")
                if original.startswith(b"\xef\xbb\xbf"):
                    encoding = "utf-8-sig"
                if original.endswith(b"\n"):
                    data += "\n"
                if b"\r\n" in original:
                    data = data.replace("\n", "\r\n")
            with tempfile.NamedTemporaryFile(
                mode="wb", prefix=".mdpaste-config-", dir=target.parent, delete=False,
            ) as stream:
                staging = Path(stream.name)
                stream.write(data.encode(encoding))
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(staging, target)
            staging = None
        except Exception as exc:
            log(f"Save config error: {type(exc).__name__}")
            raise ConfigError("配置保存失败，请检查文件格式和写入权限。") from exc
        finally:
            if staging is not None:
                staging.unlink(missing_ok=True)
