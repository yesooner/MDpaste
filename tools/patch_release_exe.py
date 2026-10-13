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
APP_VERSION_OLD = "0.1.6.9rc1"
APP_VERSION_CURRENT = "0.1.9"
APP_VERSION_NEW = "0.1.10"
UPDATE_API_OLD = "https://api.github.richqaq.cn/repos/RICHQAQ/PasteMD/releases/latest"
UPDATE_API_NEW = "https://api.github.com/repos/yesooner/MDpaste/releases/latest"
ABOUT_URL_OLD = "http://pastemd.richqaq.cn"
ABOUT_URL_MAC_OLD = "https://pastemd.richqaq.cn/macos"
ABOUT_URL_NEW = "https://github.com/yesooner/MDpaste"
PANDOC_FENCE_INFO_PATTERN_OLD = r"(```\s*\w+)\s+[^\n]+"
PANDOC_FENCE_INFO_PATTERN_NEW = r"(```[ \t]*\w+)[ \t]+[^\n]+"

PATCHED_CONVERT_LATEX_SOURCE = r'''
def convert_latex_delimiters(
    text: str,
    fix_single_dollar_block: bool = True,
    convert_standard_delimiters: bool = False,
) -> str:
    """
    Preprocess LaTeX delimiters while keeping code blocks and inline code literal.
    """

    def split_code_regions(src: str):
        n = len(src)
        i = 0
        while i < n:
            line_start = i
            line_end = src.find("\n", i)
            if line_end == -1:
                line_end = n
                next_line = n
            else:
                next_line = line_end + 1
            line = src[line_start:line_end]
            stripped = line.lstrip(" \t")
            indent_len = len(line) - len(stripped)

            if indent_len <= 3 and (stripped.startswith("```") or stripped.startswith("~~~")):
                marker = stripped[0]
                fence_len = 0
                while fence_len < len(stripped) and stripped[fence_len] == marker:
                    fence_len += 1
                if fence_len >= 3:
                    j = next_line
                    while j < n:
                        end = src.find("\n", j)
                        if end == -1:
                            end = n
                            after = n
                        else:
                            after = end + 1
                        candidate = src[j:end].lstrip(" \t")
                        if candidate.startswith(marker * fence_len):
                            k = 0
                            while k < len(candidate) and candidate[k] == marker:
                                k += 1
                            if k >= fence_len and candidate[k:].strip() == "":
                                yield True, src[line_start:after]
                                i = after
                                break
                        j = after
                    else:
                        yield True, src[line_start:n]
                        i = n
                    continue

            if line.startswith("    ") or line.startswith("\t"):
                j = next_line
                while j < n:
                    end = src.find("\n", j)
                    if end == -1:
                        end = n
                        after = n
                    else:
                        after = end + 1
                    candidate = src[j:end]
                    if not (candidate.startswith("    ") or candidate.startswith("\t")):
                        break
                    j = after
                yield True, src[line_start:j]
                i = j
                continue

            start = i
            while i < n:
                if src[i] == "`":
                    run_end = i + 1
                    while run_end < n and src[run_end] == "`":
                        run_end += 1
                    fence = src[i:run_end]
                    close = src.find(fence, run_end)
                    if close != -1 and "\n" not in src[i : close + len(fence)]:
                        if start < i:
                            yield False, src[start:i]
                        yield True, src[i : close + len(fence)]
                        i = close + len(fence)
                        start = i
                        continue
                if src[i] == "\n":
                    i += 1
                    break
                i += 1
            if start < i:
                yield False, src[start:i]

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

        def find_closing_paren(start: int):
            depth = 0
            j = start
            while j < n:
                char = src[j]
                if char == "\n":
                    return None
                if char == "(":
                    depth += 1
                elif char == ")":
                    depth -= 1
                    if depth == 0:
                        return j
                j += 1
            return None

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
                end = find_closing_paren(i)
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
        inline_math = re.compile(r"(?<!\\)\$([^$\n]+)(?<!\\)\$")

        def protect_formula(match):
            body = re.sub(r"(?<!\\)\|", r"\\vert{}", match.group(1))
            return "$" + body + "$"

        result = []
        for line in src.split("\n"):
            if line.lstrip(" \t").startswith("|"):
                line = inline_math.sub(protect_formula, line)
            result.append(line)
        return "\n".join(result)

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
            parts[index] = "\n".join(normalized_lines)
        return "$$".join(parts)

    def process_segment(segment: str) -> str:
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

        segment = wrap_bare_latex_display_blocks(segment)
        segment = wrap_bare_latex_inline_math(segment)

        if fix_single_dollar_block:
            segment = _fix_inline_math_spaces(segment)
            segment = _fix_single_dollar_blocks(segment)

        segment = _normalize_inline_math_segments(segment)
        segment = repair_invalid_fraction_commands(segment)
        segment = protect_math_pipes_in_markdown_tables(segment)
        segment = promote_standalone_complex_inline_math(segment)
        segment = _normalize_display_math_blocks(segment)
        return normalize_display_math_artifacts(segment)

    def normalize_fenced_code_region(part: str) -> str:
        line_end = part.find("\n")
        if line_end == -1:
            line_end = len(part)
        first_line = part[:line_end]
        leading = len(first_line) - len(first_line.lstrip(" \t"))
        if leading > 3:
            return part

        stripped = first_line[leading:]
        if not (stripped.startswith("```") or stripped.startswith("~~~")):
            return part

        marker = stripped[0]
        fence_len = 0
        while fence_len < len(stripped) and stripped[fence_len] == marker:
            fence_len += 1
        if fence_len < 3:
            return part

        def clean_fence_info_line(line: str) -> str:
            prefix = line[:leading] + marker * fence_len
            info_text = line[leading + fence_len :].strip(" \t")
            info_text = re.sub(
                r"(?i)(?:^|\s)id\s*=\s*(?:\"[^\"]*\"|'[^']*'|[^\s}]+)",
                " ",
                info_text,
            )
            info_text = re.sub(r"(?i)(?:^|\s)id(?=\s|$)", " ", info_text)
            info_text = re.sub(r"(?:^|\s)#[^\s{}]+", " ", info_text)
            language_from_attrs = None
            non_language_classes = {".numberlines"}

            def promote_top_level_language_class(match):
                nonlocal language_from_attrs
                attr = match.group(1)
                if attr.lower() in non_language_classes:
                    return match.group(0)
                if language_from_attrs is None:
                    language_from_attrs = attr[1:]
                    return " "
                return match.group(0)

            info_text = re.sub(r"(?<!\S)(\.[A-Za-z][\w-]*)(?!\S)", promote_top_level_language_class, info_text)

            def clean_attribute_list(match):
                nonlocal language_from_attrs
                attr_text = re.sub(
                    r"(?i)(?:^|\s)id\s*=\s*(?:\"[^\"]*\"|'[^']*'|[^\s}]+)",
                    " ",
                    match.group(1),
                )
                attrs = attr_text.split()
                kept = []
                for attr in attrs:
                    attr_lower = attr.lower()
                    if attr.startswith("#") or attr_lower == "id" or attr_lower.startswith("id="):
                        continue
                    if (
                        language_from_attrs is None
                        and attr.startswith(".")
                        and attr_lower not in non_language_classes
                    ):
                        language_from_attrs = attr[1:]
                        continue
                    kept.append(attr)
                return " {" + " ".join(kept) + "}" if kept else ""

            info_text = re.sub(r"\{([^{}]*)\}", clean_attribute_list, info_text)
            info_text = " ".join(info_text.split())
            if language_from_attrs and not info_text:
                info_text = language_from_attrs
            elif language_from_attrs and info_text.startswith("{"):
                info_text = language_from_attrs + " " + info_text
            return prefix + info_text

        lines = part.splitlines(True)
        if lines:
            newline = "\n" if lines[0].endswith("\n") else ""
            lines[0] = clean_fence_info_line(lines[0].rstrip("\n")) + newline
            first_line = lines[0].rstrip("\n")
            stripped = first_line[leading:]
        while len(lines) >= 3 and lines[1].strip() == "":
            lines.pop(1)
        while len(lines) >= 3 and lines[-2].strip() == "":
            lines.pop(-2)
        if lines:
            part = "".join(lines)

        info = stripped[fence_len:].strip(" \t").lower()
        if info not in ("text", "txt", "plain", "plaintext", "文字"):
            return part

        lines = part.splitlines(True)
        if len(lines) < 3:
            return part

        content = lines[1:-1]
        nonblank = [line for line in content if line.strip()]
        if not nonblank or not all(line.startswith(" ") for line in nonblank):
            return part
        if any(line.startswith("  ") or line.startswith("\t") for line in nonblank):
            return part

        normalized = [lines[0]]
        for line in content:
            normalized.append(line[1:] if line.startswith(" ") else line)
        normalized.append(lines[-1])
        return "".join(normalized)

    parts = []
    plain_parts = []
    for is_code, part in split_code_regions(text):
        if is_code:
            if plain_parts:
                parts.append(process_segment("".join(plain_parts)))
                plain_parts = []
            parts.append(normalize_fenced_code_region(part))
        else:
            plain_parts.append(part)
    if plain_parts:
        parts.append(process_segment("".join(plain_parts)))
    result = "".join(parts)
    return result.replace("\n```\n\n```\n", "\n```\n```\n").replace("\n~~~\n\n~~~\n", "\n~~~\n~~~\n")
'''

PATCHED_PROTECT_BRACKETS_SOURCE = r'''
def protect_brackets(html: str, **options) -> str:
    """Preserve original TeX annotations before Pandoc reads rendered math."""
    soup = BeautifulSoup(html, "html.parser")
    _opaque = options.get("_opaque", False)
    _remove_col_tags(soup)
    _protect_task_list_brackets(soup)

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
        encoded = str(node.get("data-mdpaste-tex", ""))
        try:
            if encoded[:1] not in ("D", "I"):
                continue
            tex = bytes.fromhex(encoded[1:]).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            continue
        node.replace_with(source_node(tex, encoded[0] == "D"))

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
        if tex.startswith("$$") and tex.endswith("$$") and len(tex) >= 4:
            tex = tex[2:-2].strip()
            display = True
        elif tex.startswith(r"\[") and tex.endswith(r"\]"):
            tex = tex[2:-2].strip()
            display = True
        elif tex.startswith("$") and tex.endswith("$") and len(tex) >= 2:
            tex = tex[1:-1].strip()
        elif tex.startswith(r"\(") and tex.endswith(r"\)"):
            tex = tex[2:-2].strip()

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

    return str(soup)
'''

PATCHED_HTML_PROCESS_SOURCE = r'''
def process(self, html: str, config: dict) -> str:
    from pastemd.utils.html_formatter import protect_brackets

    log("Preprocessing HTML content")
    # Extract source before SVG removal, br cleanup, or CSS rewriting.
    soup = BeautifulSoup(protect_brackets(html), "html.parser")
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
    html_output = str(soup)
    if "<!DOCTYPE" not in html_output.upper():
        html_output = "<!DOCTYPE html>\n<meta charset='utf-8'>\n" + html_output
    return html_output
'''

PATCHED_MARKDOWN_PROCESS_SOURCE = r'''
def process(self, markdown: str, config: dict) -> str:
    import re

    log("Preprocessing Markdown content")
    if config.get("latex_support", True):
        markdown = convert_latex_delimiters(
            markdown,
            fix_single_dollar_block=config.get("fix_single_dollar_block", True),
            convert_standard_delimiters=config.get("convert_standard_latex_delimiters", False),
        )
    if config.get("normalize_markdown", True):
        markdown = normalize_markdown(markdown)

    pattern = re.compile(r"MDPASTETEX([DI])([0-9a-f]+)ENDMDPASTETEX")
    def restore(match):
        try:
            tex = bytes.fromhex(match.group(2)).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            return match.group(0)
        # A table cell cannot contain multiline Markdown or raw pipe separators.
        start = markdown.rfind("\n", 0, match.start()) + 1
        end = markdown.find("\n", match.end())
        if end == -1:
            end = len(markdown)
        in_table = markdown[start:end].lstrip(" \t").startswith("|")
        if in_table:
            tex = re.sub(r"(?<!\\)\|", r"\\vert{}", tex)
            tex = re.sub(r"[\r\n]+", " ", tex)
        if match.group(1) == "D" and not in_table:
            return "$$\n" + tex + "\n$$"
        return "$" + tex + "$"

    return pattern.sub(restore, markdown)
'''

PATCHED_MATRIX_BREAKS_SOURCE = r'''
def _normalize_matrix_environment_breaks(text: str) -> str:
    """Preserve TeX row breaks and the following command verbatim."""
    return text
'''

PATCHED_PANDOC_MARKDOWN_SOURCE = r'''
def convert_html_to_markdown_text(self, html_text: str) -> str:
    # Opaque tokens are restricted to the Markdown workflow, whose final
    # preprocessor restores them. DOCX/RTF/LaTeX conversions receive normal TeX.
    html_text = protect_brackets(html_text, _opaque=True)
    return self._convert_html_to_md(html_text)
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


def replace_code_object(code, target_name, replacement):
    changed = False
    consts = []
    for const in code.co_consts:
        if getattr(const, "co_name", None) == target_name:
            consts.append(replacement)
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
            "Get-CimInstance Win32_Process -Filter \"Name='MdPaste.exe'\" "
            "| ForEach-Object { $_.ExecutablePath }"
        ),
    ]
    try:
        output = subprocess.check_output(command, text=True, stderr=subprocess.DEVNULL)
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
            raw_data = extract_pyz_entry(original_data, entry)
            blob = b"" if raw_data is None else zlib.compress(raw_data, 6)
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

    backups = create_exe_backups(exe)

    work.mkdir(parents=True, exist_ok=True)
    exe_data = exe.read_bytes()
    start, end, toc_offset, toc_len, _pyvers, pylib = find_carchive_cookie(exe_data)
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
    pandoc_code, fence_pattern_changed = replace_const(
        pandoc_code,
        PANDOC_FENCE_INFO_PATTERN_OLD,
        PANDOC_FENCE_INFO_PATTERN_NEW,
    )
    if not (
        fence_pattern_changed
        or contains_const(pandoc_code, PANDOC_FENCE_INFO_PATTERN_NEW)
    ):
        raise RuntimeError("Did not find the Pandoc fence-info cleanup pattern")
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

    app_code = marshal.loads(extract_pyz_entry(original_pyz, toc_dict["pastemd"]))
    app_code, version_changed = replace_const(app_code, APP_VERSION_OLD, APP_VERSION_NEW)
    app_code, current_version_changed = replace_const(
        app_code, APP_VERSION_CURRENT, APP_VERSION_NEW
    )
    version_changed = version_changed or current_version_changed
    app_code, legacy_version_changed = replace_const(app_code, "0.1.8", APP_VERSION_NEW)
    version_changed = version_changed or legacy_version_changed
    if not (version_changed or contains_const(app_code, APP_VERSION_NEW)):
        raise RuntimeError("Did not find the embedded application version")
    if version_changed:
        patched_entries["pastemd"] = app_code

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
        exe.write_bytes(prefix + archive_path.read_bytes())

    print(f"patched {exe}")
    for backup in backups:
        print(f"backup  {backup}")


if __name__ == "__main__":
    main()
