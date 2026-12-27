import dis
import marshal
import importlib.util
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib
from datetime import datetime
from pathlib import Path


OLD_FENCED_PATTERN = r"(^|\n)(```|~~~).*?(?:\n\2.*?$)"
NEW_CODE_BLOCK_PATTERN = (
    r"(^|\n)(?:(`{3,}|~{3,})[^\n]*(?:\n.*?)*?\n\2[ \t]*(?=\n|$)"
    r"|(?:[ \t]{4}|\t)[^\n]*(?:\n(?:[ \t]{4}|\t)[^\n]*)*)"
    r"|(`+)[^\n]*?\3"
)
APP_VERSION_PREVIOUS = ("0.1.6.9rc1", "0.1.8", "0.1.9", "0.1.10")
APP_VERSION_NEW = "0.1.20"
UPDATE_API_OLD = "https://api.github.richqaq.cn/repos/RICHQAQ/PasteMD/releases/latest"
UPDATE_API_NEW = "https://api.github.com/repos/yesooner/MDpaste/releases/latest"
ABOUT_URL_OLD = "http://pastemd.richqaq.cn"
ABOUT_URL_MAC_OLD = "https://pastemd.richqaq.cn/macos"
ABOUT_URL_NEW = "https://github.com/yesooner/MDpaste"

PATCHED_CONVERT_LATEX_SOURCE = r'''
def convert_latex_delimiters(
    text: str,
    fix_single_dollar_block: bool = True,
    convert_standard_delimiters: bool = False,
) -> str:
    """
    Preprocess LaTeX delimiters while keeping code blocks and inline code literal.
    """

    from pastemd.utils.markdown_regions import blocks, inline_regions, normalize_fenced_code_region, protect_literal_dollars
    from pastemd.utils.markdown_regions import inline_table_displays, separate_display_formulas
    from pastemd.utils.markdown_regions import repair_display_artifacts

    def wrap_bare_latex_display_blocks(src: str) -> str:
        """Recover multiline TeX blocks whose display delimiters were lost."""
        normalized = src.replace("\r\n", "\n").replace("\r", "\n")
        lines = normalized.split("\n")
        boundary_markers = {"[", "]"}
        existing_display_markers = {"$$", r"\[", r"\]"}
        math_only_line = re.compile(r"^[0-9+\-*/=<>^_{}\[\](),.&|:;\\\s]+$")
        command_re = re.compile(r"\\([A-Za-z]+)")
        strong_commands = {
            "boxed",
            "boldsymbol",
            "begin",
            "end",
            "frac",
            "int",
            "left",
            "prod",
            "right",
            "sqrt",
            "sum",
        }

        def is_formula_line(line: str) -> bool:
            stripped = line.strip()
            if not stripped:
                return False
            if stripped in existing_display_markers:
                return False
            if stripped in boundary_markers or math_only_line.fullmatch(stripped):
                return True
            if not command_re.search(stripped):
                return False
            if re.search(r"[\u3400-\u9fff]", stripped):
                return False

            residue = re.sub(
                r"\\(?:text|operatorname)\s*\{[^{}]*\}", "", stripped
            )
            residue = re.sub(
                r"\\(?:begin|end)\s*\{[A-Za-z*]+\}", "", residue
            )
            residue = re.sub(r"\\[A-Za-z]+", "", residue)
            residue = re.sub(r"\\.", "", residue)
            residue = re.sub(r"\{[A-Za-z]{1,3}\}", "", residue)
            return re.search(r"[A-Za-z]{4,}", residue) is None

        result = []
        i = 0
        while i < len(lines):
            opening_marker = lines[i].strip()
            if opening_marker in {"$$", r"\["}:
                closing_marker = "$$" if opening_marker == "$$" else r"\]"
                closing_index = i + 1
                while (
                    closing_index < len(lines)
                    and lines[closing_index].strip() != closing_marker
                ):
                    closing_index += 1
                if closing_index < len(lines):
                    result.extend(lines[i : closing_index + 1])
                    i = closing_index + 1
                    continue

            if not is_formula_line(lines[i]):
                result.append(lines[i])
                i += 1
                continue

            start = i
            while i < len(lines):
                if is_formula_line(lines[i]):
                    i += 1
                    continue
                if not lines[i].strip():
                    next_nonblank = i
                    while next_nonblank < len(lines) and not lines[next_nonblank].strip():
                        next_nonblank += 1
                    if next_nonblank < len(lines) and is_formula_line(lines[next_nonblank]):
                        i = next_nonblank
                        continue
                break
            run = lines[start:i]
            core = [line.strip() for line in run if line.strip()]
            while core and core[0] in boundary_markers:
                core.pop(0)
            while core and core[-1] in boundary_markers:
                core.pop()

            body = "\n".join(core)
            commands = command_re.findall(body)
            bounded_by_existing_display = (
                start > 0
                and i < len(lines)
                and lines[start - 1].strip() in {"$$", r"\["}
                and lines[i].strip() in {"$$", r"\]"}
            )
            is_bare_display = (
                len(core) >= 2
                and len(commands) >= 3
                and any(command in strong_commands for command in commands)
                and "$$" not in body
                and not bounded_by_existing_display
            )
            if is_bare_display:
                result.extend(["$$", *core, "$$"])
            else:
                result.extend(run)

        return "\n".join(result)

    def wrap_bare_latex_inline_math(src: str) -> str:
        """Wrap short parenthesized TeX expressions that lost `$` delimiters."""
        if "\\" not in src or "(" not in src:
            return src
        result = []
        n = len(src)
        i = 0
        command_re = re.compile(r"\\([A-Za-z]+)")
        math_commands = {
            "alpha", "beta", "gamma", "delta", "epsilon", "theta", "lambda",
            "mu", "nu", "pi", "rho", "sigma", "tau", "phi", "psi", "omega",
            "Delta", "Gamma", "Lambda", "Omega", "Phi", "Pi", "Psi", "Sigma",
            "Theta", "Xi", "frac", "sqrt", "left", "right", "mathrm", "mathbf",
            "boldsymbol", "hat", "bar", "sum", "prod", "int",
        }

        # Build matching pairs once. Pasted logs often contain many unmatched
        # parentheses; scanning the remaining line for each one is quadratic.
        stack = []
        pairs = {}
        for pos, char in enumerate(src):
            if char == "\n":
                stack.clear()
            elif char == "(":
                stack.append(pos)
            elif char == ")" and stack:
                pairs[stack.pop()] = pos

        def looks_like_inline_math(candidate: str) -> bool:
            if re.search(r"[\u3400-\u9fff]", candidate):
                return False
            commands = command_re.findall(candidate)
            if not commands or not any(command in math_commands for command in commands):
                return False
            residue = re.sub(r"\\[A-Za-z]+", "", candidate)
            residue = re.sub(r"\{[A-Za-z]{1,3}\}", "", residue)
            if re.search(r"[A-Za-z]{4,}", residue):
                return False
            return bool(re.search(r"[_^=+\-*/<>]", candidate))

        def extend_math_suffix(end: int) -> int:
            """Keep powers/subscripts attached to a recovered parenthesized term."""
            suffix = re.match(
                r"(?:\s*[\^_]\s*(?:\{[^{}\n]+\}|\\[A-Za-z]+|[A-Za-z0-9]+))+",
                src[end + 1 :],
            )
            if suffix is None:
                return end
            return end + suffix.end()

        while i < n:
            if src.startswith("$$", i):
                end = src.find("$$", i + 2)
                if end == -1:
                    result.append(src[i:])
                    break
                result.append(src[i : end + 2])
                i = end + 2
                continue
            if src[i] == "$":
                end = src.find("$", i + 1)
                if end == -1:
                    result.append(src[i])
                    i += 1
                    continue
                result.append(src[i : end + 1])
                i = end + 1
                continue
            if src[i] == "(":
                end = pairs.get(i)
                if end is not None:
                    end = extend_math_suffix(end)
                    candidate = src[i : end + 1]
                    if looks_like_inline_math(candidate):
                        result.extend(["$", candidate, "$"])
                        i = end + 1
                        continue
            result.append(src[i])
            i += 1

        return "".join(result)

    def repair_invalid_fraction_commands(src: str) -> str:
        """Repair Pandoc output such as ``\frac_{1}{V}`` inside math only."""
        fraction = re.compile(r"(?<!\\)\\frac(?![A-Za-z])")

        def atom(text, pos):
            while pos < len(text) and text[pos].isspace():
                pos += 1
            if pos == len(text):
                return None
            if text[pos] == "{":
                start = pos + 1
                depth = 1
                pos += 1
                while pos < len(text):
                    if text[pos] == "\\" and pos + 1 < len(text) and text[pos + 1] in "{}":
                        pos += 2
                        continue
                    if text[pos] == "{":
                        depth += 1
                    elif text[pos] == "}":
                        depth -= 1
                        if depth == 0:
                            return text[start:pos], pos + 1
                    pos += 1
                return None
            if text[pos].isalnum():
                return text[pos], pos + 1
            command = re.match(r"\\[A-Za-z]+", text[pos:])
            if command:
                return command.group(0), pos + command.end()
            return None

        def repair_body(body: str) -> str:
            pieces = []
            cursor = 0
            search = 0
            while True:
                match = fraction.search(body, search)
                if match is None:
                    break
                pos = match.end()
                while pos < len(body) and body[pos].isspace():
                    pos += 1
                replacement = None
                end = match.end()
                if pos < len(body) and body[pos] == "_":
                    numerator = atom(body, pos + 1)
                    denominator = atom(body, numerator[1]) if numerator else None
                    if denominator:
                        replacement = r"\frac{" + numerator[0] + "}{" + denominator[0] + "}"
                        end = denominator[1]
                elif pos < len(body) and body[pos] == "{":
                    outer = atom(body, pos)
                    # Exact malformed shape: \frac{{numerator}{denominator}}.
                    following = body[outer[1]:].lstrip() if outer else ""
                    if outer and outer[0].startswith("{") and not following.startswith("{"):
                        numerator = atom(outer[0], 0)
                        denominator = atom(outer[0], numerator[1]) if numerator else None
                        if denominator and denominator[1] == len(outer[0]):
                            replacement = r"\frac{" + numerator[0] + "}{" + denominator[0] + "}"
                            end = outer[1]
                if replacement is not None:
                    pieces.extend([body[cursor:match.start()], replacement])
                    cursor = end
                search = end
            pieces.append(body[cursor:])
            return "".join(pieces)

        result = []
        n = len(src)
        i = 0
        while i < n:
            if src.startswith("$$", i):
                end = src.find("$$", i + 2)
                if end == -1:
                    result.append(src[i:])
                    break
                result.extend(["$$", repair_body(src[i + 2 : end]), "$$"])
                i = end + 2
                continue
            if src[i] == "$":
                end = src.find("$", i + 1)
                if end == -1:
                    result.append(src[i:])
                    break
                result.extend(["$", repair_body(src[i + 1 : end]), "$"])
                i = end + 1
                continue
            result.append(src[i])
            i += 1

        return "".join(result)

    def protect_math_pipes_in_markdown_tables(src: str) -> str:
        """Keep TeX vertical bars from becoming GFM table separators."""
        if "|" not in src or "$" not in src:
            return src
        inline_math = re.compile(r"(?<!\\)\$([^$\n]+)(?<!\\)\$")

        def protect_formula(match):
            body = re.sub(r"(?<!\\)\|", r"\\vert{}", match.group(1))
            return "$" + body + "$"

        result = []
        for kind, part in blocks(src):
            if kind != "prose":
                result.append(part)
                continue
            for line in part.splitlines(True):
                if line.lstrip(" \t").startswith("|") and "$" in line:
                    for literal, span in inline_regions(line):
                        if not literal:
                            span, restore = protect_literal_dollars(span)
                            span = restore(inline_math.sub(protect_formula, span))
                        result.append(span)
                else:
                    result.append(line)
        return "".join(result)

    def promote_standalone_complex_inline_math(src: str) -> str:
        """Restore display layout when HTML conversion emits math-only `$...$`."""
        math_only_line = re.compile(r"^\s*(?:\$[^$\n]+\$\s*)+$")
        inline_formula = re.compile(r"\$([^$\n]+)\$")
        display_signal = re.compile(
            r"\\(?:begin|frac|int|prod|sqrt|sum)\b"
        )
        result = []

        for line in src.split("\n"):
            if not math_only_line.fullmatch(line):
                result.append(line)
                continue

            formulas = inline_formula.findall(line)
            should_promote = formulas and all(
                "=" in formula and display_signal.search(formula)
                for formula in formulas
            )
            if not should_promote:
                result.append(line)
                continue

            for index, formula in enumerate(formulas):
                if index:
                    result.append("")
                result.extend(["$$", formula.strip(), "$$"])

        return "\n".join(result)

    def normalize_display_math_artifacts(src: str) -> str:
        """Repair Markdown artifacts without changing ordinary text."""
        parts = src.split("$$")
        for index in range(1, len(parts), 2):
            lines = parts[index].split("\n")
            has_integral = r"\int" in parts[index]
            normalized_lines = []
            for line in lines:
                if re.fullmatch(r"[ \t]*={2,}[ \t]*", line):
                    line = "="
                elif has_integral:
                    stripped = line.strip()
                    if re.fullmatch(r",\s*d(?:[A-Za-z]|\\[A-Za-z]+)", stripped):
                        leading = line[: len(line) - len(line.lstrip(" \t"))]
                        line = leading + r"\," + stripped[1:].lstrip()
                normalized_lines.append(line)
            parts[index] = repair_display_artifacts("\n".join(normalized_lines))
        return "$$".join(parts)

    def strip_upload_source_labels(segment: str) -> str:
        """Remove opaque ChatGPT upload labels outside literal/link/math content."""
        if "user-" not in segment:
            return segment
        label = r"(?<![\w/.-])user-[A-Za-z0-9_-]{12,}/[A-Za-z0-9_./%+~=-]+(?:…)?(?![\w/])"
        protected = re.compile(
            r"\$\$[\s\S]*?\$\$|(?<!\\)\$[^$\n]+\$"
            r"|\\\([\s\S]*?\\\)|\\\[[\s\S]*?\\\]"
            r"|!?\[[^\]\n]*\]\([^\n)]*\)"
            r"|<https?://[^>]+>|(?:https?://|sandbox:/)[^\s<>]+"
        )
        result = []
        cursor = 0
        for match in protected.finditer(segment):
            result.append(re.sub(r"[ \t]*" + label, "", segment[cursor:match.start()]))
            result.append(match.group(0))
            cursor = match.end()
        result.append(re.sub(r"[ \t]*" + label, "", segment[cursor:]))
        return "".join(result)

    def process_segment(segment: str) -> str:
        segment = strip_upload_source_labels(segment)
        # A split integral can have duplicate opening markers, while the
        # escaped thin space and differential end up outside the inner block.
        segment = re.sub(
            r"(?m)^\$\$[ \t]*\n\$\$[ \t]*\n([^$]*?\\int\b[^$]*)\n\$\$[ \t]*\n"
            r"[ \t]*(\\?,[ \t]*d(?:[a-zA-Z]|\\[a-zA-Z]+))[ \t]*\n\$\$(?=\n|$)",
            lambda m: "$$\n" + m[1] + "\n" + m[2] + "\n$$", segment,
        )
        # Collapse only a complete duplicated wrapper, leaving the boundary
        # between two ordinary adjacent display formulas intact.
        segment = re.sub(
            r"(?m)^([ \t]*)\$\$[ \t]*\n[ \t]*\$\$[ \t]*\n"
            r"([^$]+?)\n[ \t]*\$\$[ \t]*\n[ \t]*\$\$[ \t]*(?=\n|$)",
            lambda match: match.group(1) + "$$\n" + match.group(2) + "\n" + match.group(1) + "$$",
            segment,
        )
        segment = _unwrap_blockquoted_math(segment)
        segment = _convert_bare_bracket_display_math(segment)

        if convert_standard_delimiters:
            segment = _convert_standard_latex_delimiters(segment)

        segment = separate_display_formulas(segment)
        if fix_single_dollar_block:
            segment = _fix_single_dollar_blocks(segment)

        segment, restore_dollars = protect_literal_dollars(segment)
        segment = wrap_bare_latex_display_blocks(segment)
        segment = wrap_bare_latex_inline_math(segment)

        segment = _normalize_inline_math_segments(segment)
        segment = repair_invalid_fraction_commands(segment)
        segment = promote_standalone_complex_inline_math(segment)
        segment = _normalize_display_math_blocks(segment)
        return restore_dollars(normalize_display_math_artifacts(segment))

    crlf = "\r\n" in text
    source = text.replace("\r\n", "\n") if crlf else text
    source = inline_table_displays(source, convert_standard_delimiters)
    parts = []
    for kind, part in blocks(source):
        if kind == "fence":
            parts.append(normalize_fenced_code_region(part))
        elif kind == "indent":
            parts.append(part)
        else:
            parts.extend(span if literal else process_segment(span)
                         for literal, span in inline_regions(part))
    result = "".join(parts)
    result = protect_math_pipes_in_markdown_tables(result)
    return result.replace("\n", "\r\n") if crlf else result
'''

PATCHED_PROTECT_BRACKETS_SOURCE = r'''
def protect_brackets(html: str, **options) -> str:
    """Preserve original TeX annotations before Pandoc reads rendered math."""
    import re

    soup = BeautifulSoup(html, "html.parser")
    if "cm-content" in html:
        from pastemd.utils.markdown_regions import normalize_code_editors
        normalize_code_editors(soup)
    if soup.find("pre"):
        from pastemd.utils.markdown_regions import prepare_code_blocks
        prepare_code_blocks(soup)
    _opaque = options.get("_opaque", False)
    _remove_col_tags(soup)

    def unwrap_tex(tex, display):
        for left, right, block in (("$$", "$$", True), (r"\[", r"\]", True),
                                    (r"\(", r"\)", False), ("$", "$", False)):
            if len(tex) > len(left) + len(right) and tex.startswith(left) and tex.endswith(right):
                return tex[len(left):-len(right)].strip(), display or block
        return tex, display

    def source_node(tex, display):
        kind = "D" if display else "I"
        encoded = tex.encode("utf-8").hex()
        node = soup.new_tag("div" if display else "span")
        if _opaque:
            node.string = "MDPASTETEX" + kind + encoded + "ENDMDPASTETEX"
        else:
            node["data-mdpaste-tex"] = kind + encoded
            node.string = ("\\[\n" + tex + "\n\\]") if display else ("\\(" + tex + "\\)")
        return node

    for node in list(soup.find_all(attrs={"data-mdpaste-tex": True})):
        if node.name in ("pre", "code") or node.find_parent(["pre", "code"]):
            continue
        encoded = str(node.get("data-mdpaste-tex", ""))
        try:
            if encoded[:1] not in ("D", "I"):
                continue
            tex = bytes.fromhex(encoded[1:]).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            continue
        node.replace_with(source_node(tex, encoded[0] == "D"))

    # ChatGPT's copy button now serializes formula source as data attributes
    # rather than MathML annotations. Preserve it through the same pipeline.
    for node in list(soup.find_all(attrs={"data-math-source": True})):
        if (node.name in ("pre", "code", "script", "style")
                or node.find_parent(["pre", "code", "script", "style"]) is not None):
            continue
        tex = str(node.get("data-math-source", "")).strip()
        if not tex:
            continue
        display = str(node.get("data-math-display", "")).strip().lower() in ("1", "true", "block", "display")
        for parent in (node, *node.parents):
            if parent.name in ("p", "li", "td", "th", "body", "html"):
                break
            classes = set(parent.get("class", []))
            if ("katex-display" in classes or {"math", "display"} <= classes
                    or (parent.name in ("math", "mjx-container")
                        and str(parent.get("display", "")).lower() in ("block", "true"))):
                display = True
                break
        tex, display = unwrap_tex(tex, display)
        node.replace_with(source_node(tex, display))

    for annotation in list(soup.find_all("annotation")):
        encoding = str(annotation.get("encoding", "")).strip().lower()
        if encoding not in (
            "application/x-tex",
            "application/tex",
            "text/latex",
        ):
            continue

        math = annotation.find_parent("math")
        if math is None or annotation.parent is None:
            continue

        tex = annotation.get_text("", strip=False).strip()
        if not tex:
            continue

        display = str(math.get("display", "")).strip().lower() in (
            "block",
            "true",
        )
        tex, display = unwrap_tex(tex, display)

        container = math
        node = math.parent
        while node is not None:
            name = getattr(node, "name", None)
            if not name:
                break
            classes = node.get("class", [])
            if isinstance(classes, str):
                classes = classes.split()
            classes = [str(value).lower() for value in classes]

            if name == "mjx-container":
                container = node
                display = display or str(node.get("display", "")).lower() in (
                    "block",
                    "true",
                )
                break
            if "katex" in classes:
                container = node
            if "katex-display" in classes:
                container = node
                display = True
                break
            if name in ("p", "li", "td", "th", "body", "html"):
                break
            node = node.parent

        if container.find_parent(["pre", "code"]) is not None:
            continue
        # Keep source opaque through HTML cleanup, Pandoc, and legacy TeX
        # normalization. Hex is reversible UTF-8 encoding, not a checksum.
        container.replace_with(source_node(tex, display))

    # Pandoc escapes literal [references] as \[references\]. With standard
    # TeX delimiter conversion enabled, those escapes look like display math.
    # Preserve references as plain text until all math processing has finished.
    # Protect both ends separately: references can be split across HTML tags.
    # Exclude actual TeX, e.g. \[...\] and optional arguments of \sqrt[3].
    literal_or_tex = re.compile(
        r"\\\[.*?\\\]|\\\(.*?\\\)|\$\$.*?\$\$|(?<!\\)\$[^$\n]+\$"
        r"|(?P<bracket>(?<!\\)[\[\]])", re.S
    )
    bold = r"(?<![\\*])\*\*(?=\S)([^*\n]*?\S)\*\*(?!\*)"
    upload_label = re.compile(r"(?<![\w/.-])user-[A-Za-z0-9_-]{12,}/[A-Za-z0-9_./%+~=-]+(?:…)?(?![\w/])")
    for text_node in list(soup.find_all(string=True)):
        node = text_node.parent
        protected = False
        while node is not None and getattr(node, "name", None):
            if node.name in ("pre", "code", "math", "annotation", "script", "style") or node.has_attr("data-mdpaste-tex"):
                protected = True
                break
            if any(str(value).lower() in ("katex", "katex-html", "katex-mathml", "katex-display") for value in node.get("class", [])):
                protected = True
                break
            node = node.parent
        if protected:
            continue

        text = str(text_node)
        anchor = text_node.find_parent("a")
        if anchor is None or not anchor.get("href"):
            text = upload_label.sub("", text)
        if _opaque and ("[" in text or "]" in text):
            text = literal_or_tex.sub(
                lambda m: ("MDPASTELITERAL" + m[0].encode("utf-8").hex() + "ENDMDPASTELITERAL")
                if m["bracket"] else m[0], text,
            )

        pieces = []
        cursor = 0
        for match in re.finditer(bold, text):
            before = text[cursor:match.start()]
            if before:
                pieces.append(soup.new_string(before))
            if match.start() and not text[match.start() - 1].isspace():
                pieces.append(soup.new_string(" "))
            strong = soup.new_tag("strong")
            strong.string = match.group(1)
            pieces.append(strong)
            if match.end() < len(text) and not text[match.end()].isspace():
                pieces.append(soup.new_string(" "))
            cursor = match.end()
        if pieces:
            pieces.append(soup.new_string(text[cursor:]))
            for piece in pieces:
                text_node.insert_before(piece)
            text_node.extract()
        elif text != str(text_node):
            text_node.replace_with(soup.new_string(text))

    return str(soup)
'''

PATCHED_HTML_PROCESS_SOURCE = r'''
def process(self, html: str, config: dict) -> str:
    from pastemd.utils.html_formatter import protect_brackets

    log("Preprocessing HTML content")
    # Extract source before SVG removal, br cleanup, or CSS rewriting.
    soup = BeautifulSoup(protect_brackets(html), "html.parser")
    # CSS and strike-through cleanup must never rewrite code strings or
    # original TeX. Keep the exact nodes, including <br> and syntax spans.
    protected = []
    for node in list(soup.select("pre, code, [data-mdpaste-tex]")):
        if node.find_parent(["pre", "code"]) or node.find_parent(attrs={"data-mdpaste-tex": True}):
            continue
        slot = soup.new_tag("mdpaste-slot")
        node.replace_with(slot)
        protected.append((slot, node))
    clean_html_content(soup, config)
    html_formatting = config.get("html_formatting") or config.get("Html_formatting") or {}
    if not isinstance(html_formatting, dict):
        html_formatting = {}
    if html_formatting.get("strikethrough_to_del", True):
        convert_strikethrough_to_del(soup)
    if html_formatting.get("css_font_to_semantic", True):
        convert_css_font_to_semantic(soup)
    if html_formatting.get("bold_first_row_to_header", False):
        promote_bold_first_row_to_header(soup)
    for slot, node in protected:
        slot.replace_with(node)
    html_output = str(soup)
    if "<!DOCTYPE" not in html_output.upper():
        html_output = "<!DOCTYPE html>\n<meta charset='utf-8'>\n" + html_output
    return html_output
'''

PATCHED_MARKDOWN_PROCESS_SOURCE = r'''
def process(self, markdown: str, config: dict) -> str:
    import re
    from pastemd.utils.markdown_regions import blocks, inline_regions, normalize_layout

    log("Preprocessing Markdown content")
    if config.get("latex_support", True):
        markdown = convert_latex_delimiters(
            markdown,
            fix_single_dollar_block=config.get("fix_single_dollar_block", True),
            convert_standard_delimiters=config.get("convert_standard_latex_delimiters", False),
        )
    else:
        from pastemd.utils.markdown_regions import normalize_fenced_code_region
        markdown = "".join(
            normalize_fenced_code_region(part) if kind == "fence" else part
            for kind, part in blocks(markdown)
        )
    if config.get("normalize_markdown", True):
        markdown = normalize_layout(markdown, normalize_markdown)

    if "MDPASTE" not in markdown:
        return markdown

    pattern = re.compile(r"MDPASTETEX([DI])([0-9a-f]+)ENDMDPASTETEX")
    def restore(match, in_table):
        try:
            tex = bytes.fromhex(match.group(2)).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            return match.group(0)
        # A table cell cannot contain multiline Markdown or raw pipe separators.
        if in_table:
            tex = re.sub(r"(?<!\\)\|", r"\\vert{}", tex)
            tex = re.sub(r"[\r\n]+", " ", tex)
        if match.group(1) == "D" and not in_table:
            return "$$\n" + tex + "\n$$"
        gap = " " if match.string.startswith("MDPASTETEXI", match.end()) else ""
        return "$" + tex + "$" + gap

    def restore_literal(match):
        try:
            return bytes.fromhex(match.group(1)).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            return match.group(0)
    def restore_line(line):
        in_table = line.lstrip(" \t").startswith("|")
        def restore_prose(part):
            part = pattern.sub(lambda m: restore(m, in_table), part)
            return re.sub(r"MDPASTELITERAL([0-9a-f]+)ENDMDPASTELITERAL", restore_literal, part)
        return "".join(span if literal else restore_prose(span)
                       for literal, span in inline_regions(line))

    return "".join(
        part if kind != "prose" else "".join(restore_line(line) for line in part.splitlines(True))
        for kind, part in blocks(markdown)
    )
'''

PATCHED_MATRIX_BREAKS_SOURCE = r'''
def _normalize_matrix_environment_breaks(text: str) -> str:
    """Preserve TeX row breaks and the following command verbatim."""
    return text
'''

PATCHED_PANDOC_MARKDOWN_SOURCE = r'''
def convert_html_to_markdown_text(self, html_text: str, *, custom_filters=None) -> str:
    # Opaque tokens are restricted to the Markdown workflow, whose final
    # preprocessor restores them. DOCX/RTF/LaTeX conversions receive normal TeX.
    html_text = protect_brackets(html_text, _opaque=True)
    return self._convert_html_to_md(html_text, custom_filters)
'''

PATCHED_PANDOC_READER_SOURCE = r'''
def _convert_html_to_md(self, html_text, custom_filters):
    from pastemd.utils.markdown_regions import clean_pandoc_markdown, escape_code_math

    # Keep the existing reader, writer and Lua filter contract. Only prose
    # should be rewritten after Pandoc; example code may contain literal math.
    html_text = protect_brackets(html_text)
    html_text, restore_code = escape_code_math(html_text)
    cmd = [
        self.pandoc_path, "-f",
        "html+tex_math_dollars+raw_tex+tex_math_double_backslash+tex_math_single_backslash",
        "-t", "gfm-raw_html+tex_math_dollars", "-o", "-", "--wrap", "none",
        *self._build_filter_args(custom_filters),
    ]
    options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    try:
        result = subprocess.run(
            cmd, input=html_text.encode("utf-8"), capture_output=True, timeout=60, **options
        )
    except subprocess.TimeoutExpired as exc:
        raise PandocError("HTML to Markdown conversion timed out") from exc
    if result.returncode:
        log(f"Pandoc HTML to Markdown failed (exit {result.returncode})")
        raise PandocError(result.stderr.decode("utf-8", "replace") or "Pandoc conversion failed")
    text = result.stdout.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")
    return restore_code(clean_pandoc_markdown(text))
'''

PATCHED_SEMANTIC_MATH_SOURCE = r'''
def _has_semantic_math_nodes(soup) -> bool:
    if soup.find(["math", "annotation", "semantics", "mjx-container"]) is not None:
        return True
    if soup.find(class_=re.compile(r"katex|mathjax", re.I)) is not None:
        return True
    if soup.find("script", attrs={"type": re.compile(r"math/tex", re.I)}) is not None:
        return True
    return any(
        str(node.get("data-math-source", "")).strip()
        and node.name not in ("pre", "code", "script", "style")
        and not node.find_parent(["pre", "code", "script", "style"])
        for node in soup.find_all(attrs={"data-math-source": True})
    )
'''

PATCHED_SHOULD_PREFER_CLIPBOARD_TEXT_SOURCE = r'''
def should_prefer_clipboard_text(html: str, text: str) -> bool:
    """
    Prefer plaintext only when it really preserves Markdown/math structure.

    ChatGPT fragment copy exposes rich HTML for code blocks, while the Unicode
    text clipboard format can drop Markdown fences and damage rendered formulas.
    In those cases HTML must win so Pandoc can reconstruct the original structure.
    """
    if not text:
        return False

    lowered_html = (html or "").lower()
    has_html_code = (
        "<pre" in lowered_html
        or "<code" in lowered_html
        or "code-block-viewer" in lowered_html
        or "cm-content" in lowered_html
    )
    text_has_fence = "```" in text or "~~~" in text
    if has_html_code and not text_has_fence:
        return False

    if not (is_markdown(text) or has_latex_math(text) or has_parenthesized_math(text)):
        return False

    soup = _parse_html(html)
    if soup is not None and _has_semantic_math_nodes(soup):
        log("Clipboard HTML keeps semantic math; using HTML path")
        return False

    return True
'''

MARKDOWN_REGIONS_MODULE = "pastemd.utils.markdown_regions"
CLIPBOARD_GUARD_MODULE = "pastemd.utils.clipboard_guard"
RUNTIME_REPAIRS = {
    "pastemd.utils.win32.clipboard": (
        "preserve_clipboard", "set_clipboard_text", "set_clipboard_rich_text", "_copy_files_simple",
        "_extract_html_fragment", "_extract_html_fragment_bytes",
    ),
    "pastemd.utils.win32.keystroke": ("_INPUT_UNION", "simulate_paste"),
    "pastemd.service.paste.text": ("PlainTextPastePlacer.place",),
    "pastemd.app.workflows.extensible.md_workflow": ("MdWorkflow.execute",),
    "pastemd.config.loader": ("ConfigLoader.load", "ConfigLoader.save"),
    "pastemd.service.document.win32.wps_inserter": ("WPSInserter.insert",),
    "pastemd.app.workflows.office_omml.office_omml_base": ("OfficeOmmlBaseWorkflow.execute",),
    "pastemd.utils.omml": ("convert_html_mathml_to_omml",),
    "pastemd.utils.version_checker": ("VersionChecker.check_update",),
}
TRAY_MODULE = "pastemd.presentation.tray.lifecycle"
PATCHED_TRAY_RUN_SOURCE = '''
def run(self, app_name):
    from pastemd.presentation.tray.lifecycle import run_tray
    run_tray(self, app_name, app_state, log)
'''
PATCHED_TRAY_QUIT_SOURCE = '''
def _on_quit(self, icon, item):
    from pastemd.presentation.tray.lifecycle import stop_tray
    stop_tray(app_state, log, wait=False)
    if app_state.ui_queue is not None:
        app_state.ui_queue.put(None)
'''
PATCHED_TRAY_RELEASE_SOURCE = '''
def release_lock(self):
    if not self.mutex_handle:
        return
    try:
        from pastemd.presentation.tray.lifecycle import stop_tray
        stop_tray(app_state, log, wait=True)
    except Exception as exc:
        log(f"Tray: shutdown failed ({exc})")
    try:
        self.kernel32.ReleaseMutex(self.mutex_handle)
        self.kernel32.CloseHandle(self.mutex_handle)
        self.mutex_handle = None
        log("Mutex released")
    except Exception as exc:
        log(f"Error releasing mutex: {exc}")
'''

PYZ_MAGIC = b"PYZ\0"
PYZ_HEADER_LEN = 17
CARCHIVE_COOKIE_MAGIC = b"MEI\014\013\012\013\016"
CARCHIVE_COOKIE_FORMAT = "!8sIIII64s"
CARCHIVE_COOKIE_LEN = struct.calcsize(CARCHIVE_COOKIE_FORMAT)
CARCHIVE_TOC_ENTRY_FORMAT = "!IIIIBc"
CARCHIVE_TOC_ENTRY_LEN = struct.calcsize(CARCHIVE_TOC_ENTRY_FORMAT)


def replace_const(code, old, new):
    changed = False
    consts = []
    for const in code.co_consts:
        if const == old:
            consts.append(new)
            changed = True
        elif hasattr(const, "co_consts"):
            patched, sub_changed = replace_const(const, old, new)
            consts.append(patched)
            changed = changed or sub_changed
        else:
            consts.append(const)
    if changed:
        return code.replace(co_consts=tuple(consts)), True
    return code, False


def contains_const(code, target):
    for const in code.co_consts:
        if const == target:
            return True
        if hasattr(const, "co_consts") and contains_const(const, target):
            return True
    return False


def patch_app_version(code):
    """Upgrade known distributions without downgrading an unknown newer build."""
    previous = None
    for instr in dis.get_instructions(code):
        if instr.opname == "STORE_NAME" and instr.argval == "__version__":
            if previous is None or previous.opname != "LOAD_CONST":
                break
            if previous.argval == APP_VERSION_NEW:
                return code
            if previous.argval not in APP_VERSION_PREVIOUS:
                break
            consts = list(code.co_consts)
            consts[previous.arg] = APP_VERSION_NEW
            return code.replace(co_consts=tuple(consts))
        previous = instr
    raise RuntimeError("Did not find the embedded application version")


def stamp_windows_version(bootloader):
    """Edit only the staged PE resources, before appending the PyInstaller archive."""
    import win32api
    import win32verstamp

    version = APP_VERSION_NEW + ".0"
    strings = {
        "FileDescription": "MDPASTE Portable",
        "FileVersion": version,
        "OriginalFilename": "MdPaste.exe",
        "ProductName": "MDPASTE Portable",
        "ProductVersion": APP_VERSION_NEW,
    }
    resource = win32verstamp.VS_VERSION_INFO(
        *map(int, version.split(".")), strings,
        {"Translation": struct.pack("<HH", 0x0409, 1252)}, is_dll=0,
    )
    handle = win32api.BeginUpdateResource(str(bootloader), False)
    try:
        win32api.UpdateResource(handle, 16, 1, resource, 0)  # RT_VERSION
    except BaseException:
        win32api.EndUpdateResource(handle, True)
        raise
    win32api.EndUpdateResource(handle, False)
    product = win32api.GetFileVersionInfo(str(bootloader), r"\StringFileInfo\040904E4\ProductVersion")
    if product != APP_VERSION_NEW:
        raise RuntimeError("Failed to update the Windows product version")


def replace_code_object(code, target_name, replacement):
    changed = False
    consts = []
    for const in code.co_consts:
        if getattr(const, "co_name", None) == target_name:
            consts.append(replacement)
            changed = True
        elif getattr(const, "co_qualname", None) == target_name:
            consts.append(replacement.replace(co_qualname=const.co_qualname))
            changed = True
        elif hasattr(const, "co_consts"):
            patched, sub_changed = replace_code_object(const, target_name, replacement)
            consts.append(patched)
            changed = changed or sub_changed
        else:
            consts.append(const)
    if changed:
        return code.replace(co_consts=tuple(consts)), True
    return code, False


def compile_replacement_function(source, name):
    namespace = {}
    exec(compile(source, f"<pastemd patch:{name}>", "exec"), namespace)
    return namespace[name].__code__


def find_code(code, qualname):
    """Reject a missing or ambiguous target before writing the executable."""
    for name in qualname.split("."):
        matches = [c for c in code.co_consts if getattr(c, "co_name", None) == name]
        if len(matches) != 1:
            raise RuntimeError(f"Expected one code object for {qualname}, found {len(matches)}")
        code = matches[0]
    return code


def patch_runtime_modules(original_pyz, toc, patched_entries):
    source = Path(__file__).with_name("runtime_repairs.py")
    repairs = compile(source.read_bytes(), "tools/runtime_repairs.py", "exec")

    def signature(code):
        count = code.co_argcount + code.co_kwonlyargcount
        return (code.co_posonlyargcount, code.co_kwonlyargcount, code.co_varnames[:count],
                code.co_freevars, code.co_flags & (4 | 8 | 32 | 128))

    for name, targets in RUNTIME_REPAIRS.items():
        code = patched_entries.get(name)
        if code is None:
            code = marshal.loads(extract_pyz_entry(original_pyz, toc[name]))
        for target in targets:
            original = find_code(code, target)
            replacement = find_code(repairs, target)
            if signature(original) != signature(replacement):
                raise RuntimeError(f"Incompatible function signature: {name}.{target}")
            code, changed = replace_code_object(code, target, replacement)
            if not changed:
                raise RuntimeError(f"Did not patch {name}.{target}")
        patched_entries[name] = code


def patch_tray_modules(original_pyz, toc, patched_entries):
    source = Path(__file__).with_name("tray_lifecycle.py")
    patched_entries[TRAY_MODULE] = compile(
        source.read_bytes(), TRAY_MODULE.replace(".", "/") + ".py", "exec"
    )
    for name, target, body in (
        ("pastemd.presentation.tray.run", "TrayRunner.run", PATCHED_TRAY_RUN_SOURCE),
        ("pastemd.presentation.tray.menu", "TrayMenuManager._on_quit", PATCHED_TRAY_QUIT_SOURCE),
        ("pastemd.core.singleton", "WindowsSingleInstanceChecker.release_lock", PATCHED_TRAY_RELEASE_SOURCE),
    ):
        code = patched_entries.get(name)
        if code is None:
            code = marshal.loads(extract_pyz_entry(original_pyz, toc[name]))
        replacement = compile_replacement_function(body, target.rsplit(".", 1)[1])
        code, found = replace_code_object(code, target, replacement)
        if not found:
            raise RuntimeError(f"Did not find {target} in {name}")
        patched_entries[name] = code


def read_pyz(path):
    data = path.read_bytes()
    if data[:4] != PYZ_MAGIC:
        raise RuntimeError(f"Not a PYZ archive: {path}")
    py_magic = data[4:8]
    toc_offset = struct.unpack("!i", data[8:12])[0]
    toc = marshal.loads(data[toc_offset:])
    return data, py_magic, toc


def ensure_runtime_magic_matches_pyz(py_magic, runtime_magic=None):
    runtime_magic = importlib.util.MAGIC_NUMBER if runtime_magic is None else runtime_magic
    if py_magic != runtime_magic:
        raise RuntimeError(
            "Python bytecode magic mismatch: "
            f"PYZ uses {py_magic.hex()}, runtime uses {runtime_magic.hex()}. "
            "Run this patch script with the same Python version used by MdPaste.exe."
        )


def get_running_mdpaste_paths():
    if os.name != "nt":
        return []
    command = [
        "powershell",
        "-NoProfile",
        "-Command",
        (
            "$ErrorActionPreference = 'Stop'\n"
            "[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)\n"
            "Get-CimInstance Win32_Process -Filter \"Name='MdPaste.exe'\" "
            "| ForEach-Object { $_.ExecutablePath }"
        ),
    ]
    try:
        output = subprocess.check_output(
            command, encoding="utf-8", stderr=subprocess.DEVNULL,
            timeout=15, creationflags=subprocess.CREATE_NO_WINDOW,
        )
    except Exception as exc:
        raise RuntimeError(f"Could not check running MdPaste.exe processes: {exc}") from exc
    return [line.strip() for line in output.splitlines() if line.strip()]


def ensure_exe_not_running(exe, running_paths=None):
    exe_path = Path(exe).resolve()
    running_paths = get_running_mdpaste_paths() if running_paths is None else running_paths
    for running_path in running_paths:
        try:
            candidate = Path(running_path).resolve()
        except OSError:
            continue
        if os.path.normcase(str(candidate)) == os.path.normcase(str(exe_path)):
            raise RuntimeError(
                f"MdPaste.exe is currently running from {exe_path}. "
                "Quit MdPaste before patching the executable."
            )


def create_exe_backups(exe, timestamp=None):
    exe = Path(exe)
    timestamp = timestamp or datetime.now().strftime("%Y%m%d-%H%M%S")
    original_backup = exe.with_name(f"{exe.name}.before-codeblock-patch")
    timestamped_backup = exe.with_name(f"{exe.name}.before-patch-{timestamp}")
    suffix = 1
    while timestamped_backup.exists():
        timestamped_backup = exe.with_name(f"{exe.name}.before-patch-{timestamp}-{suffix}")
        suffix += 1

    created = []
    if not original_backup.exists():
        shutil.copy2(exe, original_backup)
        created.append(original_backup)
    shutil.copy2(exe, timestamped_backup)
    created.append(timestamped_backup)
    return created


def install_patched_exe(exe, original, replacement):
    """Do not truncate a working app on a failed write or concurrent upgrade."""
    staging = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=exe.parent, prefix="MdPaste-patch-", suffix=".tmp", delete=False,
        ) as stream:
            staging = Path(stream.name)
            stream.write(replacement)
            stream.flush()
            os.fsync(stream.fileno())
        ensure_exe_not_running(exe)
        if exe.read_bytes() != original:
            raise RuntimeError("MdPaste.exe changed while the patch was being prepared")
        backups = create_exe_backups(exe)
        os.replace(staging, exe)
        staging = None
        return backups
    finally:
        if staging is not None:
            staging.unlink(missing_ok=True)


def extract_pyz_entry(data, entry):
    typecode, offset, length = entry
    raw = data[offset : offset + length]
    if typecode == 3:
        return None
    return zlib.decompress(raw)


def write_pyz(path, py_magic, original_data, toc, patched_code):
    output = bytearray(b"\0" * PYZ_HEADER_LEN)
    new_toc = []

    for name, entry in toc:
        typecode, _offset, _length = entry
        offset = len(output)
        if name in patched_code:
            raw_data = marshal.dumps(patched_code[name])
            blob = zlib.compress(raw_data, 6)
        else:
            # Copy unchanged compressed data verbatim, including namespace
            # package entries. Most of the archive does not need recompression.
            blob = original_data[_offset:_offset + _length]
            if len(blob) != _length:
                raise RuntimeError(f"Truncated PYZ entry: {name}")
        output.extend(blob)
        new_toc.append((name, (typecode, offset, len(blob))))

    toc_offset = len(output)
    output.extend(marshal.dumps(new_toc))
    output[0:4] = PYZ_MAGIC
    output[4:8] = py_magic
    output[8:12] = struct.pack("!i", toc_offset)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f"{path.name}.tmp")
    tmp_path.write_bytes(output)
    tmp_path.replace(path)


def find_carchive_cookie(data):
    offset = data.rfind(CARCHIVE_COOKIE_MAGIC)
    if offset < 0:
        raise RuntimeError("Could not find PyInstaller CArchive cookie")
    cookie = data[offset : offset + CARCHIVE_COOKIE_LEN]
    magic, archive_len, toc_offset, toc_len, pyvers, pylib = struct.unpack(
        CARCHIVE_COOKIE_FORMAT, cookie
    )
    start = offset + CARCHIVE_COOKIE_LEN - archive_len
    end = offset + CARCHIVE_COOKIE_LEN
    pylib = pylib.split(b"\0", 1)[0].decode("ascii")
    return start, end, toc_offset, toc_len, pyvers, pylib


def parse_carchive_toc(data, start, toc_offset, toc_len):
    toc_data = data[start + toc_offset : start + toc_offset + toc_len]
    pos = 0
    entries = []
    while pos < len(toc_data):
        header = toc_data[pos : pos + CARCHIVE_TOC_ENTRY_LEN]
        entry_len, offset, length, uncompressed, compressed, typecode = struct.unpack(
            CARCHIVE_TOC_ENTRY_FORMAT, header
        )
        if entry_len <= CARCHIVE_TOC_ENTRY_LEN or pos + entry_len > len(toc_data):
            raise RuntimeError("Invalid CArchive directory entry length")
        if offset + length > toc_offset:
            raise RuntimeError("CArchive entry extends beyond payload")
        name_bytes = toc_data[pos + CARCHIVE_TOC_ENTRY_LEN : pos + entry_len]
        name = name_bytes.split(b"\0", 1)[0].decode("utf-8")
        entries.append(
            {
                "name": name,
                "offset": offset,
                "length": length,
                "uncompressed": uncompressed,
                "compressed": compressed,
                "typecode": typecode.decode("ascii"),
            }
        )
        pos += entry_len
    return entries


def extract_carchive_entry(exe_data, start, entry):
    blob = exe_data[start + entry["offset"] : start + entry["offset"] + entry["length"]]
    return zlib.decompress(blob) if entry["compressed"] else blob


def write_carchive(path, entries, pylib_name):
    toc = []
    with path.open("wb") as fp:
        for entry in entries:
            offset = fp.tell()
            raw = Path(entry["src"]).read_bytes()
            if entry["compressed"]:
                blob = zlib.compress(raw, 9)
            else:
                blob = raw
            fp.write(blob)
            toc.append(
                {
                    "name": entry["name"],
                    "offset": offset,
                    "length": len(blob),
                    "uncompressed": len(raw),
                    "compressed": 1 if entry["compressed"] else 0,
                    "typecode": entry["typecode"],
                }
            )

        toc_offset = fp.tell()
        for item in toc:
            name = item["name"].encode("utf-8") + b"\0"
            entry_len = CARCHIVE_TOC_ENTRY_LEN + len(name)
            padding = (16 - (entry_len % 16)) % 16
            entry_len += padding
            fp.write(
                struct.pack(
                    CARCHIVE_TOC_ENTRY_FORMAT,
                    entry_len,
                    item["offset"],
                    item["length"],
                    item["uncompressed"],
                    item["compressed"],
                    item["typecode"].encode("ascii"),
                )
            )
            fp.write(name)
            fp.write(b"\0" * padding)

        toc_len = fp.tell() - toc_offset
        archive_len = toc_offset + toc_len + CARCHIVE_COOKIE_LEN
        pyvers = sys.version_info[0] * 100 + sys.version_info[1]
        fp.write(
            struct.pack(
                CARCHIVE_COOKIE_FORMAT,
                CARCHIVE_COOKIE_MAGIC,
                archive_len,
                toc_offset,
                toc_len,
                pyvers,
                pylib_name.encode("ascii"),
            )
        )


def main():
    root = Path(__file__).resolve().parents[1]
    exe = root / "MdPaste.exe"
    work = root / "exe-extract-tmp"
    pyz_path = work / "PYZ.pyz"
    patched_pyz = work / "PYZ.patched.pyz"

    if not exe.exists():
        raise RuntimeError(f"Missing exe: {exe}")

    ensure_exe_not_running(exe)

    work.mkdir(parents=True, exist_ok=True)
    exe_data = exe.read_bytes()
    start, end, toc_offset, toc_len, _pyvers, pylib = find_carchive_cookie(exe_data)
    if start < 0 or end != len(exe_data):
        raise RuntimeError("Unsupported executable layout; original left unchanged")
    c_entries = parse_carchive_toc(exe_data, start, toc_offset, toc_len)
    pyz_entry = next((entry for entry in c_entries if entry["name"] == "PYZ.pyz"), None)
    if pyz_entry is None:
        raise RuntimeError("Could not find PYZ.pyz in MdPaste.exe")
    pyz_path.write_bytes(extract_carchive_entry(exe_data, start, pyz_entry))

    original_pyz, py_magic, pyz_toc = read_pyz(pyz_path)
    ensure_runtime_magic_matches_pyz(py_magic)
    toc_dict = dict(pyz_toc)
    latex_code = marshal.loads(extract_pyz_entry(original_pyz, toc_dict["pastemd.utils.latex"]))
    latex_code, regex_changed = replace_const(
        latex_code, OLD_FENCED_PATTERN, NEW_CODE_BLOCK_PATTERN
    )
    # Older v0.1.1 packages may already have replaced this constant. Keep the
    # script idempotent so it can patch those executables with the newer
    # linear scanner without requiring the original upstream binary.
    replacement = compile_replacement_function(
        PATCHED_CONVERT_LATEX_SOURCE, "convert_latex_delimiters"
    )
    latex_code, function_changed = replace_code_object(
        latex_code, "convert_latex_delimiters", replacement
    )
    if not function_changed:
        raise RuntimeError("Did not find convert_latex_delimiters code object")
    latex_code, matrix_changed = replace_code_object(
        latex_code,
        "_normalize_matrix_environment_breaks",
        compile_replacement_function(PATCHED_MATRIX_BREAKS_SOURCE, "_normalize_matrix_environment_breaks"),
    )
    if not matrix_changed:
        raise RuntimeError("Did not find matrix row-break normalizer")

    html_analyzer_code = marshal.loads(
        extract_pyz_entry(original_pyz, toc_dict["pastemd.utils.html_analyzer"])
    )
    replacement = compile_replacement_function(
        PATCHED_SHOULD_PREFER_CLIPBOARD_TEXT_SOURCE,
        "should_prefer_clipboard_text",
    )
    html_analyzer_code, preference_changed = replace_code_object(
        html_analyzer_code, "should_prefer_clipboard_text", replacement
    )
    if not preference_changed:
        raise RuntimeError("Did not find should_prefer_clipboard_text code object")
    html_analyzer_code, semantic_changed = replace_code_object(
        html_analyzer_code, "_has_semantic_math_nodes",
        compile_replacement_function(PATCHED_SEMANTIC_MATH_SOURCE, "_has_semantic_math_nodes"),
    )
    if not semantic_changed:
        raise RuntimeError("Did not find the semantic math detector")

    patched_entries = {
        "pastemd.utils.latex": latex_code,
        "pastemd.utils.html_analyzer": html_analyzer_code,
    }

    html_formatter_code = marshal.loads(
        extract_pyz_entry(original_pyz, toc_dict["pastemd.utils.html_formatter"])
    )
    replacement = compile_replacement_function(
        PATCHED_PROTECT_BRACKETS_SOURCE,
        "protect_brackets",
    )
    html_formatter_code, protect_brackets_changed = replace_code_object(
        html_formatter_code,
        "protect_brackets",
        replacement,
    )
    if not protect_brackets_changed:
        raise RuntimeError("Did not find protect_brackets code object")
    # BeautifulSoup renamed the text-node filter to string. In this formatter
    # the keyword is only used for find_all(text=True).
    html_formatter_code, _ = replace_const(html_formatter_code, ("text",), ("string",))
    patched_entries["pastemd.utils.html_formatter"] = html_formatter_code

    for module_name, source in (
        ("pastemd.service.preprocessor.html", PATCHED_HTML_PROCESS_SOURCE),
        ("pastemd.service.preprocessor.markdown", PATCHED_MARKDOWN_PROCESS_SOURCE),
    ):
        module_code = marshal.loads(
            extract_pyz_entry(original_pyz, toc_dict[module_name])
        )
        module_code, changed = replace_code_object(
            module_code, "process", compile_replacement_function(source, "process")
        )
        if not changed:
            raise RuntimeError(f"Did not find process in {module_name}")
        patched_entries[module_name] = module_code

    pandoc_code = marshal.loads(
        extract_pyz_entry(original_pyz, toc_dict["pastemd.integrations.pandoc"])
    )
    pandoc_code, reader_changed = replace_code_object(
        pandoc_code,
        "_convert_html_to_md",
        compile_replacement_function(PATCHED_PANDOC_READER_SOURCE, "_convert_html_to_md"),
    )
    if not reader_changed:
        raise RuntimeError("Did not find the HTML to Markdown reader")
    pandoc_code, wrapper_changed = replace_code_object(
        pandoc_code,
        "convert_html_to_markdown_text",
        compile_replacement_function(PATCHED_PANDOC_MARKDOWN_SOURCE, "convert_html_to_markdown_text"),
    )
    if not wrapper_changed:
        raise RuntimeError("Did not find Markdown conversion wrapper")
    patched_entries["pastemd.integrations.pandoc"] = pandoc_code

    update_code = marshal.loads(
        extract_pyz_entry(original_pyz, toc_dict["pastemd.utils.version_checker"])
    )
    update_code, update_changed = replace_const(update_code, UPDATE_API_OLD, UPDATE_API_NEW)
    if not (update_changed or contains_const(update_code, UPDATE_API_NEW)):
        raise RuntimeError("Did not find the update-check API URL")
    patched_entries["pastemd.utils.version_checker"] = update_code

    tray_menu_code = marshal.loads(
        extract_pyz_entry(original_pyz, toc_dict["pastemd.presentation.tray.menu"])
    )
    tray_menu_code, about_url_changed = replace_const(
        tray_menu_code, ABOUT_URL_OLD, ABOUT_URL_NEW
    )
    tray_menu_code, about_url_mac_changed = replace_const(
        tray_menu_code, ABOUT_URL_MAC_OLD, ABOUT_URL_NEW
    )
    if not (
        about_url_changed
        or about_url_mac_changed
        or contains_const(tray_menu_code, ABOUT_URL_NEW)
    ):
        raise RuntimeError("Did not find the About page URL constants")
    patched_entries["pastemd.presentation.tray.menu"] = tray_menu_code
    patch_tray_modules(original_pyz, toc_dict, patched_entries)
    if TRAY_MODULE not in toc_dict:
        pyz_toc.append((TRAY_MODULE, (0, 0, 0)))
    patch_runtime_modules(original_pyz, toc_dict, patched_entries)
    for name in (MARKDOWN_REGIONS_MODULE, CLIPBOARD_GUARD_MODULE):
        filename = name.replace(".", "/") + ".py"
        patched_entries[name] = compile((root / filename).read_bytes(), filename, "exec")
        if name not in toc_dict:
            pyz_toc.append((name, (0, 0, 0)))

    app_code = marshal.loads(extract_pyz_entry(original_pyz, toc_dict["pastemd"]))
    patched_entries["pastemd"] = patch_app_version(app_code)

    write_pyz(
        patched_pyz,
        py_magic,
        original_pyz,
        pyz_toc,
        patched_entries,
    )

    prefix = exe_data[:start]

    with tempfile.TemporaryDirectory(prefix="pastemd-patch-") as tmp:
        tmp_path = Path(tmp)
        writer_entries = []
        for entry in c_entries:
            src = tmp_path / entry["name"].replace("\\", "_").replace("/", "_")
            if entry["name"] == "PYZ.pyz":
                shutil.copy2(patched_pyz, src)
                compressed = False
            else:
                raw = extract_carchive_entry(exe_data, start, entry)
                src.write_bytes(raw)
                compressed = bool(entry["compressed"])
            writer_entries.append(
                {
                    "name": entry["name"],
                    "src": src,
                    "compressed": compressed,
                    "typecode": entry["typecode"],
                }
            )

        archive_path = tmp_path / "patched.pkg"
        write_carchive(archive_path, writer_entries, pylib)
        if os.name == "nt":
            bootloader = tmp_path / "MdPaste-bootloader.exe"
            bootloader.write_bytes(prefix)
            stamp_windows_version(bootloader)
            prefix = bootloader.read_bytes()
        candidate = prefix + archive_path.read_bytes()
        new_start, _, new_offset, new_size, _, _ = find_carchive_cookie(candidate)
        new_entries = parse_carchive_toc(candidate, new_start, new_offset, new_size)
        if [e["name"] for e in new_entries] != [e["name"] for e in c_entries]:
            raise RuntimeError("Rebuilt executable has an inconsistent entry directory")
        backups = install_patched_exe(exe, exe_data, candidate)

    print(f"patched {exe}")
    for backup in backups:
        print(f"backup  {backup}")


if __name__ == "__main__":
    main()
