"""Code boundaries shared by Pandoc cleanup, TeX conversion and Markdown layout."""

import re


_OPEN = re.compile(r"^(?P<quote>(?: {0,3}>[ \t]?)*)(?P<indent> *)(?P<mark>`{3,}|~{3,})(?P<info>.*)$")
_TICKS = re.compile(r"`+")
_LIST_ITEM = re.compile(r"^( *)(?:[-+*]|\d{1,9}[.)])([ \t]+)(?=\S)")


def fence_start(line, list_indent=0):
    match = _OPEN.fullmatch(line.rstrip("\r\n"))
    if match and list_indent is not None and len(match["indent"]) > list_indent + 3:
        return None
    if match and match["mark"][0] == "`" and "`" in match["info"]:
        return None
    return match


def fence_end(opening):
    depth = opening["quote"].count(">")
    mark = opening["mark"]
    max_indent = max(3, len(opening["indent"]))
    return re.compile(
        r"(?: {0,3}>[ \t]?){" + str(depth) + r"} {0," + str(max_indent) + "}"
        + mark[0] + "{" + str(len(mark)) + r",}[ \t]*\r?\n?"
    ).fullmatch


def blocks(text):
    """Yield (kind, original text), grouping a fence with its matching closer."""
    lines = text.splitlines(keepends=True)
    i = plain = 0
    list_indent = None
    while i < len(lines):
        line = lines[i]
        item = _LIST_ITEM.match(line)
        indent = len(line) - len(line.lstrip(" "))
        if line.strip() and list_indent is not None and indent < list_indent:
            list_indent = None
        if item and (indent < 4 or list_indent is not None):
            list_indent = item.end()
        opening = fence_start(line, list_indent or 0)
        if opening:
            closes = fence_end(opening)
            j = i + 1
            while j < len(lines) and not closes(lines[j]):
                if opening["quote"] and not lines[j].lstrip().startswith(">"):
                    break
                if (list_indent and len(opening["indent"]) >= list_indent and lines[j].strip()
                        and not lines[j].startswith(" " * list_indent)):
                    break
                j += 1
            if j < len(lines) and closes(lines[j]):
                j += 1
            kind = "fence"
        elif (line.startswith(("    ", "\t")) and line.strip()
              and (list_indent is None or indent >= list_indent + 4)):
            j = i + 1
            end = j
            while j < len(lines):
                if lines[j].startswith(("    ", "\t")):
                    end = j + 1
                elif lines[j].strip():
                    break
                j += 1
            j = end
            kind = "indent"
        else:
            i += 1
            continue
        if plain < i:
            yield "prose", "".join(lines[plain:i])
        yield kind, "".join(lines[i:j])
        i = plain = j
    if plain < i:
        yield "prose", "".join(lines[plain:])


def inline_regions(text):
    """Pair exact-length backtick runs within a line, skipping escaped openings."""
    if "`" not in text:
        yield False, text
        return
    start = offset = 0
    for line in text.splitlines(keepends=True):
        runs = list(_TICKS.finditer(line))
        next_run = {}
        partners = {}
        for tick in reversed(runs):
            size = tick.end() - tick.start()
            if size in next_run:
                partners[tick.start()] = next_run[size]
            next_run[size] = tick.end()
        for tick in runs:
            left = offset + tick.start()
            right = partners.get(tick.start())
            if left < start or right is None:
                continue
            pos = left
            while pos > offset and text[pos - 1] == "\\":
                pos -= 1
            if (left - pos) % 2:
                continue
            if start < left:
                yield False, text[start:left]
            start = offset + right
            yield True, text[left:start]
        offset += len(line)
    if start < len(text):
        yield False, text[start:]


def separate_display_formulas(text):
    """Separate paired display markers from prose without guessing lone '$$'."""
    if "$$" not in text:
        return text
    delimiters = list(re.finditer(r"(?<!\\)\$\$", text))
    if len(delimiters) < 2:
        return text
    chunks = []
    cursor = 0
    for left, right in zip(delimiters[::2], delimiters[1::2]):
        body = text[left.end():right.start()]
        if not body.strip() or "$" in body:
            continue
        if text[left.start()-1:left.start()] == "[" and text.startswith("](", right.end()):
            continue
        before = text[cursor:left.start()]
        if chunks and not before.strip(" \t") and "\n" not in before:
            before = "\n\n"
        elif before and not before.endswith("\n") and before.rsplit("\n", 1)[-1].strip():
            before = before.rstrip(" \t") + "\n"
        chunks.extend((before, "$$\n", body.strip(), "\n$$"))
        cursor = right.end()
    if not chunks:
        return text
    tail = text[cursor:]
    if tail and not tail.startswith("\n") and tail.split("\n", 1)[0].strip():
        tail = "\n" + tail.lstrip(" \t")
    chunks.append(tail)
    return "".join(chunks)


def repair_display_artifacts(body):
    """Undo identifiable Markdown emphasis artifacts inside a TeX display only."""
    if "$" in body:
        # A lost pair of parentheses around a squared difference is sometimes
        # represented by nested inline-dollar markers. Do not strip currency,
        # text content, or arbitrary dollar pairs out of an equation.
        body = re.sub(
            r"(?<!\\)\$(\\[a-zA-Z]+_(?:\d+|\w|\{\w+\})\s*[-+]\s*"
            r"\\[a-zA-Z]+_(?:\d+|\w|\{\w+\}))\$(?=\s*\^)",
            r"(\1)", body,
        )
    if not (re.search(r"\\(?:sigma|tau)_\*", body)
            and re.search(r"\\\\(?:sigma|tau)\*?\\?_", body)):
        return body
    # Require *both* forms of the corruption before interpreting an asterisk
    # as Markdown, since _* and \\* have valid meanings in undamaged TeX.
    body = re.sub(r"(\\(?:sigma|tau)_)\*(?=[a-zA-Z{])", r"\1", body)
    body = re.sub(
        r"(?<!\\)\*?\\\\(sigma|tau)\*?\\?_(?=[a-zA-Z{])", r"\\\1_", body,
    )
    body = re.sub(r"(?<!\\)\\\\right(?=[)\]}])", r"\\right", body)
    body = re.sub(r"([+-])\*[ \t]*\n(?=\\(?:sigma|tau)_)", r"\1" + "\n", body)
    body = re.sub(r"(\\(?:sigma|tau)_\{\w+\}\^\{),(\d+\})", r"\1\2", body)
    if re.search(r"\\begin\{[bpvBV]?matrix\}", body):
        body = re.sub(r"\\\\\*(?=[ \t]*\n\\(?:sigma|tau)_)", r"\\\\", body)
    return body


def inline_table_displays(text, standard):
    """Display breaks are illegal inside a Markdown table row."""
    if "|" not in text or ("$$" not in text and not (standard and r"\[" in text)):
        return text
    rows = []
    for kind, part in blocks(text):
        if kind != "prose":
            rows.append(part)
            continue
        for line in part.splitlines(True):
            if line.lstrip().startswith("|"):
                for literal, span in inline_regions(line):
                    if not literal:
                        span = re.sub(r"(?<!\\)\$\$([^$\n]+?)\$\$", r"$\1$", span)
                        if standard:
                            span = re.sub(r"(?<!\\)\\\[(.+?)\\\]", r"$\1$", span)
                    rows.append(span)
            else:
                rows.append(line)
    return "".join(rows)


def protect_literal_dollars(text):
    """Do not pair prices, escapes or unmatched dollars with the next formula."""
    if "$" not in text:
        return text, lambda value: value
    token = "\ue001"
    while token in text:
        token += "\ue002"
    chars = list(text)
    start = None
    display = False
    for match in re.finditer(r"\\+[$]|\$\$|\$|\n", text):
        i = match.start()
        if match[0].startswith("\\"):
            if len(match[0]) % 2 == 0:
                chars[match.end() - 1] = token
                continue
            i = match.end() - 1
        elif match[0] == "$$":
            display = not display
            start = None
            continue
        elif match[0] == "\n":
            start = None
            continue
        if display:
            continue
        if start is not None:
            body = text[start + 1:i]
            next_char = text[i + 1:i + 2]
            opens_another = body[-1:].isspace() and not body[:1].isspace() and (
                next_char.isalnum() or next_char in ("\\", "{", "(", "[")
            )
            if body.strip() and not opens_another:
                chars[start] = "$"
                start = None
                continue
        chars[i] = token
        start = i
    return "".join(chars), lambda value: value.replace(token, "$")


def normalize_fenced_code_region(part: str) -> str:
    lines = part.splitlines(True)
    if len(lines) < 2:
        return part
    opening = fence_start(lines[0], None)
    if not opening or not fence_end(opening)(lines[-1]):
        return part
    leading = opening.start("mark")
    marker = opening["mark"][0]
    fence_len = len(opening["mark"])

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

    newline = "\r\n" if lines[0].endswith("\r\n") else "\n"
    lines[0] = clean_fence_info_line(lines[0].rstrip("\r\n")) + newline
    stripped = lines[0][leading:].rstrip("\r\n")
    quote_depth = opening["quote"].count(">")
    def empty(line):
        return not line.strip() or (quote_depth and "".join(line.split()) == ">" * quote_depth)

    start, end = 1, len(lines) - 1
    while start < end and empty(lines[start]):
        start += 1
    while end > start and empty(lines[end - 1]):
        end -= 1
    part = "".join([lines[0], *lines[start:end], lines[-1]])

    info = stripped[fence_len:].strip(" \t").lower()
    if leading or info not in ("text", "txt", "plain", "plaintext", "文字"):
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


def normalize_layout(text, normalize):
    """Normalize prose only. Neither a fence header nor its body is prose."""
    result = []
    after_block = False
    newline = "\r\n" if "\r\n" in text else "\n"
    for kind, part in blocks(text):
        if kind == "prose":
            part = normalize(part)
        fence = kind == "fence" and not part.lstrip().startswith(">")
        if result and (after_block or fence):
            if (result[-1].strip() and not result[-1].endswith(("\n\n", "\r\n\r\n"))
                    and not part.startswith(("\n", "\r\n"))):
                result.append(newline)
        result.append(part)
        after_block = fence
    return "".join(result)


def normalize_code_editors(soup):
    """Convert CodeMirror's per-line divs to a single literal Pandoc code block."""
    for editor in list(soup.select(".cm-content")):
        lines = editor.find_all(class_="cm-line", recursive=False)
        if not lines or not editor.parent:
            continue
        wrapper = editor.find_parent("pre") or editor.find_parent(class_="cm-editor") or editor
        if len(wrapper.select(".cm-content")) > 1:
            wrapper = editor
        language = ""
        for node in (editor, *editor.parents):
            language = node.get("data-language") or node.get("data-lang") or ""
            if not language:
                language = next((c[9:] for c in node.get("class", []) if c.startswith("language-")), "")
            if language or node is wrapper:
                break
        if not language and wrapper.name == "pre":
            # Some ChatGPT selections include a language caption outside the
            # editor. Do not infer the language from the first source line.
            for caption in wrapper.find_all(string=True):
                if caption.find_parent(class_="cm-content"):
                    continue
                value = caption.strip().lower()
                if value in {"python", "javascript", "typescript", "c++", "c#", "java",
                             "rust", "bash", "sql", "json", "html", "css", "text", "matlab"}:
                    language = value
                    break
        if not re.fullmatch(r"[\w#+.-]{1,40}", language):
            language = "text"
        content = []
        for line in lines:
            # CodeMirror appends a layout-only <br> to empty lines.
            for br in line.find_all("br"):
                if br.next_sibling is not None:
                    br.replace_with("\n")
            content.append(line.get_text("").replace("\xa0", " "))
        pre = soup.new_tag("pre")
        code = soup.new_tag("code")
        code["class"] = ["language-" + language]
        code.string = "\n".join(content)
        pre.append(code)
        wrapper.replace_with(pre)


def prepare_code_blocks(soup):
    """Preserve language metadata and exclude toolbar controls, never code text."""
    for pre in soup.find_all("pre"):
        code = pre.find("code")
        if code is None:
            continue
        for control in list(pre.select("button, [role=button]")):
            if control.find_parent("code") is None and control.find("code") is None:
                control.decompose()
        language = ""
        for node in (code, pre):
            language = node.get("data-language") or node.get("data-lang") or ""
            if not language:
                for value in node.get("class", []):
                    if value.startswith(("language-", "lang-")):
                        language = value.split("-", 1)[1]
                        break
            if language:
                break
        if language and re.fullmatch(r"[\w#+.-]{1,40}", language):
            # With any attributes on <pre>, Pandoc reads language classes
            # from that tag instead of its <code> child. Keep custom CSS.
            marker = "language-" + language.lower()
            for node in (pre, code):
                node["class"] = [marker, *(c for c in node.get("class", [])
                                            if not c.startswith(("language-", "lang-")))]


def escape_code_math(html):
    """Pandoc's HTML TeX extensions can convert <code>\\[x\\]</code> to math."""
    if not re.search(r"<code\b", html, re.I) or not ("$" in html or "\\" in html):
        return html, lambda text: text
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    prefix = "MDPASTECODE"
    while prefix in html:
        prefix += "X"
    for code in soup.find_all("code"):
        if code.find_parent("pre") is not None:
            continue
        for value in list(code.find_all(string=True)):
            if "$" in value or "\\" in value:
                value.replace_with(value.replace("\\", prefix + "B").replace("$", prefix + "D"))

    def restore(text):
        return text.replace(prefix + "B", "\\").replace(prefix + "D", "$")

    return str(soup), restore


def clean_pandoc_markdown(text):
    """Undo Pandoc's GFM math syntax only outside literal code."""
    def unescape(part):
        part = re.sub(r"\\~~(.*?)\\~~", r"~~\1~~", part)
        return part.replace("{{TASK_CHECKED}}", "[x]").replace("{{TASK_UNCHECKED}}", "[ ]")

    result = []
    for kind, part in blocks(text):
        if kind == "prose":
            # Pandoc emits inline math as $`...`$. Skip other inline code,
            # including examples of that same syntax inside longer runs.
            spans = list(inline_regions(part))
            for i, (is_code, span) in enumerate(spans):
                if not is_code:
                    result.append(unescape(span))
                elif (i and i + 1 < len(spans) and span.startswith("`")
                      and not span.startswith("``") and spans[i - 1][1].endswith("$")
                      and not spans[i - 1][1].endswith("\\$") and spans[i + 1][1].startswith("$")):
                    result.append(span[1:-1])
                else:
                    result.append(span)
        elif kind == "fence":
            lines = part.splitlines(True)
            opening = fence_start(lines[0], None)
            if (not opening["quote"] and opening["info"].strip() == "math"
                    and len(lines) > 1 and fence_end(opening)(lines[-1])):
                end = "\n" if lines[-1].endswith("\n") else ""
                result.extend(("$$\n", *lines[1:-1], "$$" + end))
            else:
                result.append(part)
        else:
            result.append(part)
    return "".join(result)
