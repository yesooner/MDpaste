import unittest
import re
import marshal
import tempfile
import zlib
from pathlib import Path
from unittest.mock import patch

from bs4 import BeautifulSoup

from tools import patch_release_exe as patcher
from tools.patch_release_exe import (
    ABOUT_URL_MAC_OLD,
    ABOUT_URL_NEW,
    ABOUT_URL_OLD,
    PATCHED_CONVERT_LATEX_SOURCE,
    PATCHED_PROTECT_BRACKETS_SOURCE,
    PATCHED_SHOULD_PREFER_CLIPBOARD_TEXT_SOURCE,
    PYZ_MAGIC,
    write_pyz,
    read_pyz,
)


def load_convert_latex_delimiters():
    namespace = {}

    def identity(text):
        return text

    namespace.update(
        {
            "_unwrap_blockquoted_math": identity,
            "_convert_bare_bracket_display_math": identity,
            "_convert_standard_latex_delimiters": identity,
            "_fix_inline_math_spaces": identity,
            "_fix_single_dollar_blocks": identity,
            "_normalize_inline_math_segments": identity,
            "_normalize_display_math_blocks": identity,
            "re": re,
        }
    )
    exec(PATCHED_CONVERT_LATEX_SOURCE, namespace)
    return namespace["convert_latex_delimiters"]


def load_should_prefer_clipboard_text(*, semantic_math=False):
    namespace = {
        "is_markdown": lambda text: True,
        "has_latex_math": lambda text: False,
        "has_parenthesized_math": lambda text: False,
        "_parse_html": lambda html: BeautifulSoup(html, "html.parser"),
        "re": re,
        "is_fragmented_math_text": lambda text: False,
        "log": lambda message: None,
    }
    exec(patcher.PATCHED_SEMANTIC_MATH_SOURCE, namespace)
    if semantic_math:
        namespace["_has_semantic_math_nodes"] = lambda soup: True
    exec(PATCHED_SHOULD_PREFER_CLIPBOARD_TEXT_SOURCE, namespace)
    return namespace["should_prefer_clipboard_text"]


def load_protect_brackets():
    namespace = {
        "BeautifulSoup": BeautifulSoup,
        "_remove_col_tags": lambda soup: None,
        "_protect_task_list_brackets": lambda soup: None,
    }
    exec(PATCHED_PROTECT_BRACKETS_SOURCE, namespace)
    return lambda html: namespace["protect_brackets"](html, _opaque=True)


def restore_protected_tex(text):
    namespace = {
        "log": lambda message: None,
        "convert_latex_delimiters": lambda text, **options: text,
        "normalize_markdown": lambda text: text,
    }
    exec(patcher.PATCHED_MARKDOWN_PROCESS_SOURCE, namespace)
    return namespace["process"](None, text, {})


class FenceInfoCleanupTests(unittest.TestCase):
    def setUp(self):
        self.convert = load_convert_latex_delimiters()

    def test_removes_double_quoted_id_from_python_fence(self):
        markdown = '```python id="c2m9kk"\nprint("ok")\n```\n'

        result = self.convert(markdown)

        self.assertEqual(result, '```python\nprint("ok")\n```\n')
        self.assertNotIn("id=", result.splitlines()[0])

    def test_removes_id_from_text_and_other_language_fences(self):
        cases = [
            ("```text id='c2m9kk'\nhello\n```\n", "```text\nhello\n```\n"),
            ("```javascript id=c2m9kk\nconsole.log(1)\n```\n", "```javascript\nconsole.log(1)\n```\n"),
            ("```python id\nprint(1)\n```\n", "```python\nprint(1)\n```\n"),
            ("```python #c2m9kk\nprint(1)\n```\n", "```python\nprint(1)\n```\n"),
            ("~~~~python id=\"c2m9kk\"\nprint(1)\n~~~~\n", "~~~~python\nprint(1)\n~~~~\n"),
        ]

        for markdown, expected in cases:
            with self.subTest(markdown=markdown):
                self.assertEqual(self.convert(markdown), expected)

    def test_removes_markdown_attribute_id_from_fence_info(self):
        cases = [
            ("```python {#c2m9kk}\nprint(1)\n```\n", "```python\nprint(1)\n```\n"),
            ("```python {.numberLines #c2m9kk}\nprint(1)\n```\n", "```python {.numberLines}\nprint(1)\n```\n"),
            ("```python {id=\"c2m9kk\" .numberLines}\nprint(1)\n```\n", "```python {.numberLines}\nprint(1)\n```\n"),
            ("```python {id = \"c2m9kk\" .numberLines}\nprint(1)\n```\n", "```python {.numberLines}\nprint(1)\n```\n"),
            ("```python {id .numberLines}\nprint(1)\n```\n", "```python {.numberLines}\nprint(1)\n```\n"),
            ("```python {id = \"c2m9kk\" caption=\"two words\"}\nprint(1)\n```\n", "```python {caption=\"two words\"}\nprint(1)\n```\n"),
            ("```python data-id=\"keep\" id=\"drop\"\nprint(1)\n```\n", "```python data-id=\"keep\"\nprint(1)\n```\n"),
        ]

        for markdown, expected in cases:
            with self.subTest(markdown=markdown):
                self.assertEqual(self.convert(markdown), expected)

    def test_promotes_pandoc_language_class_to_fence_language(self):
        cases = [
            ("```{.python #c2m9kk}\nprint(1)\n```\n", "```python\nprint(1)\n```\n"),
            ("```{#c2m9kk .javascript}\nconsole.log(1)\n```\n", "```javascript\nconsole.log(1)\n```\n"),
            ("```{.python .numberLines #c2m9kk}\nprint(1)\n```\n", "```python {.numberLines}\nprint(1)\n```\n"),
            ("```{.numberLines #c2m9kk}\nprint(1)\n```\n", "```{.numberLines}\nprint(1)\n```\n"),
            ("```.python #c2m9kk\nprint(1)\n```\n", "```python\nprint(1)\n```\n"),
            ("~~~.javascript #c2m9kk\nconsole.log(1)\n~~~\n", "~~~javascript\nconsole.log(1)\n~~~\n"),
        ]

        for markdown, expected in cases:
            with self.subTest(markdown=markdown):
                self.assertEqual(self.convert(markdown), expected)

    def test_preserves_code_content_ids(self):
        markdown = '```python id="outer"\nprint(\'id="inner"\')\n```\n'

        result = self.convert(markdown)

        self.assertEqual(result, "```python\nprint('id=\"inner\"')\n```\n")

    def test_chinese_text_fence_gets_plain_text_normalization(self):
        markdown = "```文字\n hello\n```\n"

        result = self.convert(markdown)

        self.assertEqual(result, "```文字\nhello\n```\n")

    def test_removes_all_edge_blank_lines_from_every_fence_style(self):
        cases = [
            ("```\n\n\nfirst\n\nsecond\n\n\n```", "```\nfirst\n\nsecond\n```"),
            (
                "```python\n\n\nprint(1)\n\n\n```",
                "```python\nprint(1)\n```",
            ),
            (
                "````text\n\n\n1st-principal stress\n\n\n````",
                "````text\n1st-principal stress\n````",
            ),
            ("~~~~json\n\n\n{}\n\n\n~~~~", "~~~~json\n{}\n~~~~"),
        ]

        for markdown, expected in cases:
            with self.subTest(markdown=markdown):
                self.assertEqual(self.convert(markdown), expected)


class ClipboardPreferenceTests(unittest.TestCase):
    def test_chatgpt_data_math_source_prefers_html(self):
        prefer_text = load_should_prefer_clipboard_text()
        markup = '<span data-math-source="x_1" data-math-display="false">\\(x_1\\)</span>'

        self.assertFalse(prefer_text(markup, r"正文 \(x_1\)"))

    def test_semantic_math_html_wins_even_when_plaintext_is_not_fragmented(self):
        prefer_text = load_should_prefer_clipboard_text(semantic_math=True)
        damaged_plaintext = r"""[
\boldsymbol{\sigma}=
\begin{bmatrix}
\sigma_*x & \tau*_{xy} & \tau_*{xz}\\
\tau_*{xy} & \sigma_*y & \tau*_{yz}\\
\tau_*{xz} & \tau*_{yz} & \sigma_z
\end{bmatrix}
]"""
        semantic_html = (
            '<span class="katex"><math><semantics>'
            '<annotation encoding="application/x-tex">'
            r"\boldsymbol{\sigma}=\begin{bmatrix}\sigma_x\end{bmatrix}"
            "</annotation></semantics></math></span>"
        )

        self.assertFalse(prefer_text(semantic_html, damaged_plaintext))

    def test_plain_markdown_still_uses_clipboard_text(self):
        prefer_text = load_should_prefer_clipboard_text(semantic_math=False)

        self.assertTrue(prefer_text("<p><strong>title</strong></p>", "**title**"))


class BareLatexDisplayRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.convert = load_convert_latex_delimiters()

    def test_wraps_user_formula_that_lost_its_display_delimiters(self):
        damaged_source = r"""\frac{\sigma_a+\sigma_b}{2}
+
\sqrt{
\left(\frac{\sigma_a-\sigma_b}{2}\right)^2+
\tau_{ab}^{,2}
}
]"""

        result = self.convert(damaged_source)

        self.assertEqual(
            result,
            "\n".join(
                [
                    "$$",
                    r"\frac{\sigma_a+\sigma_b}{2}",
                    "+",
                    r"\sqrt{",
                    r"\left(\frac{\sigma_a-\sigma_b}{2}\right)^2+",
                    r"\tau_{ab}^{,2}",
                    "}",
                    "$$",
                ]
            ),
        )
        self.assertNotIn("*", result)
        self.assertNotIn("\n]\n", result)

    def test_recovers_formula_between_ordinary_prose_lines(self):
        source = r"""主应力计算如下：
\frac{\sigma_a+\sigma_b}{2}
+
\sqrt{\tau_{ab}^2}
计算结束。"""

        result = self.convert(source)

        self.assertEqual(
            result,
            "\n".join(
                [
                    "主应力计算如下：",
                    "$$",
                    r"\frac{\sigma_a+\sigma_b}{2}",
                    "+",
                    r"\sqrt{\tau_{ab}^2}",
                    "$$",
                    "计算结束。",
                ]
            ),
        )

    def test_keeps_one_display_block_across_blank_formula_lines(self):
        source = r"""[
\sigma_{\mathrm{in,min}}
=

\frac{\sigma_a+\sigma_b}{2}
+

\sqrt{
\left(\frac{\sigma_a-\sigma_b}{2}\right)^2+
\tau_{ab}^{,2}
}
]"""

        result = self.convert(source)

        self.assertEqual(result.count("$$"), 2)
        self.assertTrue(result.startswith("$$\n"))
        self.assertTrue(result.endswith("\n$$"))
        self.assertIn(r"\sigma_{\mathrm{in,min}}", result)
        self.assertIn(r"\sqrt{", result)
        self.assertNotIn("\n\n", result)

    def test_collapses_setext_equals_inside_display_formula(self):
        source = r"""[
\sigma_{\mathrm{VM}}
====================

\frac{1}{\sqrt2}
\sqrt{
(\sigma_x-\sigma_y)^2+
(\sigma_y-\sigma_z)^2+
(\sigma_z-\sigma_x)^2+
6(\tau_{xy}^2+\tau_{yz}^2+\tau_{zx}^2)
}
]"""

        result = self.convert(source)

        self.assertEqual(result.count("$$"), 2)
        self.assertIn("\n=\n", result)
        self.assertNotIn("==", result)

    def test_keeps_numeric_fraction_denominator_in_one_display_formula(self):
        source = r"""[
\sigma_{\mathrm{VM}}
=
\sqrt{
\frac{
(\sigma_1-\sigma_2)^2+
(\sigma_2-\sigma_3)^2+
(\sigma_3-\sigma_1)^2
}{2}
}
]"""

        result = self.convert(source)

        self.assertEqual(result.count("$$"), 2)
        self.assertTrue(result.startswith("$$\n"))
        self.assertTrue(result.endswith("\n$$"))
        self.assertIn(r"(\sigma_1-\sigma_2)^2+", result)
        self.assertIn("\n}{2}\n", result)
        self.assertNotIn(r"$(\sigma", result)

    def test_does_not_wrap_inline_latex_in_normal_prose(self):
        source = "Use \\frac{a}{b} in prose.\nThis remains ordinary text."

        self.assertEqual(self.convert(source), source)

    def test_does_not_double_wrap_existing_display_math(self):
        source = "$$\n\\frac{\\sigma_a}{2}\n+\n\\sqrt{\\tau_{ab}^2}\n$$"

        self.assertEqual(self.convert(source), source)

    def test_does_not_nest_display_math_when_integral_suffix_is_plain_text(self):
        source = r"""$$
\bar{\varepsilon}^{p}
=
\int
\sqrt{\frac{2}{3}\mathbf{D}^{p}:\mathbf{D}^{p}}
\,dt
$$"""

        result = self.convert(source)

        self.assertEqual(result, source)
        self.assertEqual(result.count("$$"), 2)
        self.assertIn(r"\,dt", result)

    def test_repairs_lost_thin_space_before_integral_differential(self):
        source = r"""$$
\bar{\varepsilon}^{p}
=
\int
\sqrt{\frac{2}{3}\mathbf{D}^{p}:\mathbf{D}^{p}}
,dt
$$"""
        expected = source.replace("\n,dt\n", "\n\\,dt\n")

        result = self.convert(source)

        self.assertEqual(result, expected)
        self.assertNotIn("\n,dt\n", result)

    def test_does_not_wrap_bare_latex_inside_fenced_code(self):
        source = (
            "```latex\n"
            "\\frac{\\sigma_a+\\sigma_b}{2}\n"
            "+\n"
            "\\sqrt{\\tau_{ab}^2}\n"
            "```"
        )

        self.assertEqual(self.convert(source), source)


class BareLatexInlineRecoveryTests(unittest.TestCase):
    def setUp(self):
        self.convert = load_convert_latex_delimiters()

    def test_wraps_double_parenthesized_formula_inside_chinese_prose(self):
        source = (
            "应按第一种，即((\\sigma_1-\\sigma_3)/2)理解。"
            "可用一个单轴应力区域验证：若von Mises约为100 MPa，"
            "而该结果约为50 MPa，说明输出的是最大剪应力。"
        )

        result = self.convert(source)

        self.assertEqual(
            result,
            source.replace(
                r"((\sigma_1-\sigma_3)/2)",
                r"$((\sigma_1-\sigma_3)/2)$",
            ),
        )

    def test_preserves_existing_inline_math(self):
        source = r"正文 $((\sigma_1-\sigma_3)/2)$ 保持不变。"

        self.assertEqual(self.convert(source), source)

    def test_includes_power_after_parenthesized_inline_formula(self):
        source = r"正文 (\sigma_1-\sigma_2)^2 用于计算。"

        self.assertEqual(
            self.convert(source),
            r"正文 $(\sigma_1-\sigma_2)^2$ 用于计算。",
        )

    def test_does_not_wrap_explanatory_parentheses(self):
        source = r"Use (where \sigma_1 is the first stress) as an explanation."

        self.assertEqual(self.convert(source), source)

    def test_repairs_pandoc_fraction_subscript_and_restores_display_layout(self):
        source = (
            r"$\bar{\sigma} = \frac_{1}{V} \int_V "
            r"\sigma(\mathbf{x}) dV$ "
            r"$\bar{\varepsilon} = \frac_{1}{V} \int_V "
            r"\varepsilon(\mathbf{x}) dV$"
        )

        result = self.convert(source)

        self.assertEqual(
            result,
            "\n".join(
                [
                    "$$",
                    r"\bar{\sigma} = \frac{1}{V} \int_V \sigma(\mathbf{x}) dV",
                    "$$",
                    "",
                    "$$",
                    r"\bar{\varepsilon} = \frac{1}{V} \int_V \varepsilon(\mathbf{x}) dV",
                    "$$",
                ]
            ),
        )
        self.assertNotIn(r"\frac_", result)

    def test_preserves_short_adjacent_inline_formulas(self):
        source = r"$x$ $y$"

        self.assertEqual(self.convert(source), source)

    def test_does_not_repair_fraction_text_inside_code(self):
        source = "```latex\n\\frac_{1}{V}\n```"

        self.assertEqual(self.convert(source), source)

    def test_protects_vertical_bar_inside_math_in_gfm_table(self):
        source = (
            r"| 模型 | 公式 |" "\n"
            r"|---|---|" "\n"
            r"| VAE | $q_\phi(z|x)$ |"
        )

        result = self.convert(source)

        self.assertEqual(
            result,
            source.replace(r"z|x", r"z\vert{}x"),
        )

    def test_keeps_vertical_bar_in_math_outside_tables(self):
        source = r"条件概率 $q_\phi(z|x)$ 保持原样。"

        self.assertEqual(self.convert(source), source)


class SemanticTexPreservationTests(unittest.TestCase):
    def setUp(self):
        self.protect = load_protect_brackets()

    def test_replaces_inline_katex_rendering_with_original_annotation(self):
        html = (
            '<p>VAE '
            '<span class="katex">'
            '<span class="katex-mathml"><math><semantics>'
            '<annotation encoding="application/x-tex">q_\\phi(z|x)</annotation>'
            '</semantics></math></span>'
            '<span class="katex-html">damaged rendered formula</span>'
            '</span> end</p>'
        )

        result = restore_protected_tex(self.protect(html))

        self.assertIn(r"$q_\phi(z|x)$", result)
        self.assertNotIn("damaged rendered formula", result)

    def test_preserves_display_fraction_and_subscript_braces(self):
        tex = r"\frac{1}{N}\sum_{i=1}^{N}(y_i-\hat y_i)^2"
        html = (
            '<div><span class="katex-display"><span class="katex">'
            '<span class="katex-mathml"><math display="block"><semantics>'
            f'<annotation encoding="application/x-tex">{tex}</annotation>'
            '</semantics></math></span>'
            '<span class="katex-html">damaged rendered formula</span>'
            '</span></span></div>'
        )

        result = restore_protected_tex(self.protect(html))

        self.assertIn("$$\n" + tex + "\n$$", result)
        self.assertNotIn("damaged rendered formula", result)

    def test_unwraps_annotation_delimiters_without_nesting_them(self):
        html = (
            '<math display="block"><semantics>'
            '<annotation encoding="application/x-tex">'
            r'$$\frac{1}{B}\sum_{i=1}^{B}L_i$$'
            '</annotation></semantics></math>'
        )

        result = restore_protected_tex(self.protect(html))

        self.assertEqual(result.count("$$"), 2)
        self.assertIn(r"\frac{1}{B}\sum_{i=1}^{B}L_i", result)
        self.assertNotIn("$$$$", result)


class AboutUrlPatchTests(unittest.TestCase):
    def test_replaces_both_upstream_about_urls(self):
        raw_code = compile(
            f'WINDOWS_URL = "{ABOUT_URL_OLD}"\nMAC_URL = "{ABOUT_URL_MAC_OLD}"\n',
            "pastemd/presentation/tray/menu.py",
            "exec",
        )

        patched, windows_changed = patcher.replace_const(
            raw_code, ABOUT_URL_OLD, ABOUT_URL_NEW
        )
        patched, mac_changed = patcher.replace_const(
            patched, ABOUT_URL_MAC_OLD, ABOUT_URL_NEW
        )

        self.assertTrue(windows_changed)
        self.assertTrue(mac_changed)
        self.assertEqual(patched.co_consts.count(ABOUT_URL_NEW), 2)
        self.assertNotIn(ABOUT_URL_OLD, patched.co_consts)
        self.assertNotIn(ABOUT_URL_MAC_OLD, patched.co_consts)

    def test_recognizes_an_already_patched_about_url(self):
        raw_code = compile(
            f'ABOUT_URL = "{ABOUT_URL_NEW}"\n',
            "pastemd/presentation/tray/menu.py",
            "exec",
        )

        self.assertTrue(patcher.contains_const(raw_code, ABOUT_URL_NEW))


class PyzWriterTests(unittest.TestCase):
    def test_write_pyz_creates_missing_parent_directory(self):
        raw_code = compile("VALUE = 1\n", "sample.py", "exec")
        compressed = zlib.compress(marshal.dumps(raw_code), 6)
        original_data = bytearray(b"\0" * 17)
        offset = len(original_data)
        original_data.extend(compressed)
        toc = [("sample", (0, offset, len(compressed)))]

        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "missing" / "PYZ.pyz"

            write_pyz(output, b"\xf3\r\r\n", bytes(original_data), toc, {})

            data, py_magic, written_toc = read_pyz(output)
            self.assertEqual(data[:4], PYZ_MAGIC)
            self.assertEqual(py_magic, b"\xf3\r\r\n")
            self.assertEqual(written_toc[0][0], "sample")
            _, start, size = written_toc[0][1]
            self.assertEqual(data[start:start+size], compressed)

    def test_malformed_toc_cannot_loop_forever(self):
        with self.assertRaisesRegex(RuntimeError, "entry length"):
            patcher.parse_carchive_toc(bytes(64), 0, 0, 64)


class PandocFenceCleanupTests(unittest.TestCase):
    def cleanup(self, markdown):
        from pastemd.utils.markdown_regions import clean_pandoc_markdown

        return load_convert_latex_delimiters()(clean_pandoc_markdown(markdown))

    def test_cleanup_does_not_consume_first_python_code_line(self):
        markdown = "```python\nDEAP\n```\n"

        result = self.cleanup(markdown)

        self.assertEqual(result, markdown)

    def test_cleanup_keeps_code_after_same_line_fence_attributes(self):
        markdown = '```python id="c2m9kk"\nfrom pymoo import NSGA2\n```\n'

        result = self.cleanup(markdown)

        self.assertEqual(
            result,
            "```python\nfrom pymoo import NSGA2\n```\n",
        )


class PythonMagicGuardTests(unittest.TestCase):
    def test_rejects_pyz_magic_that_does_not_match_runtime(self):
        checker = getattr(patcher, "ensure_runtime_magic_matches_pyz", None)
        self.assertIsNotNone(checker, "patch script must guard against wrong Python versions")

        with self.assertRaisesRegex(RuntimeError, "Python bytecode magic mismatch"):
            checker(b"\x00\x00\x00\x00", runtime_magic=b"\xf3\r\r\n")


class RunningExeGuardTests(unittest.TestCase):
    def test_rejects_patching_same_running_exe_path(self):
        checker = getattr(patcher, "ensure_exe_not_running", None)
        self.assertIsNotNone(checker, "patch script must refuse to patch a running exe")

        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "MdPaste.exe"
            exe.write_bytes(b"placeholder")

            with self.assertRaisesRegex(RuntimeError, "MdPaste.exe is currently running"):
                checker(exe, running_paths=[str(exe)])

    def test_allows_different_running_mdpaste_path(self):
        checker = getattr(patcher, "ensure_exe_not_running", None)
        self.assertIsNotNone(checker, "patch script must refuse to patch a running exe")

        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "target" / "MdPaste.exe"
            other = Path(tmp) / "other" / "MdPaste.exe"
            exe.parent.mkdir()
            other.parent.mkdir()
            exe.write_bytes(b"target")
            other.write_bytes(b"other")

            checker(exe, running_paths=[str(other)])


class ExeBackupTests(unittest.TestCase):
    def test_concurrent_update_wins_over_stale_patch(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(patcher, "ensure_exe_not_running"):
            exe = Path(tmp) / "MdPaste.exe"
            exe.write_bytes(b"newer")
            with self.assertRaisesRegex(RuntimeError, "changed"):
                patcher.install_patched_exe(exe, b"old", b"patched")
            self.assertEqual(exe.read_bytes(), b"newer")
            self.assertEqual(list(exe.parent.iterdir()), [exe])

    def test_install_failure_preserves_executable_and_backup(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(patcher, "ensure_exe_not_running"):
            exe = Path(tmp) / "MdPaste.exe"
            exe.write_bytes(b"working executable")
            with patch.object(patcher.os, "replace", side_effect=PermissionError), self.assertRaises(PermissionError):
                patcher.install_patched_exe(exe, exe.read_bytes(), b"new executable")
            self.assertEqual(exe.read_bytes(), b"working executable")
            self.assertFalse(list(exe.parent.glob("*.tmp")))
            backup = next(exe.parent.glob("MdPaste.exe.before-patch-*"))
            self.assertEqual(backup.read_bytes(), exe.read_bytes())

    def test_create_exe_backups_preserves_original_and_creates_timestamped_copy(self):
        create_backups = getattr(patcher, "create_exe_backups", None)
        self.assertIsNotNone(create_backups, "patch script must create per-run backups")

        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "MdPaste.exe"
            exe.write_bytes(b"current exe")
            original_backup = Path(tmp) / "MdPaste.exe.before-codeblock-patch"
            original_backup.write_bytes(b"first backup")

            backups = create_backups(exe, timestamp="20260620-020000")

            timestamped_backup = Path(tmp) / "MdPaste.exe.before-patch-20260620-020000"
            self.assertEqual(original_backup.read_bytes(), b"first backup")
            self.assertEqual(timestamped_backup.read_bytes(), b"current exe")
            self.assertIn(timestamped_backup, backups)

    def test_create_exe_backups_uses_suffix_when_timestamped_backup_exists(self):
        create_backups = getattr(patcher, "create_exe_backups", None)
        self.assertIsNotNone(create_backups, "patch script must create per-run backups")

        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "MdPaste.exe"
            exe.write_bytes(b"current exe")
            existing_backup = Path(tmp) / "MdPaste.exe.before-patch-20260620-020000"
            existing_backup.write_bytes(b"previous exe")

            backups = create_backups(exe, timestamp="20260620-020000")

            suffixed_backup = Path(tmp) / "MdPaste.exe.before-patch-20260620-020000-1"
            self.assertEqual(existing_backup.read_bytes(), b"previous exe")
            self.assertEqual(suffixed_backup.read_bytes(), b"current exe")
            self.assertIn(suffixed_backup, backups)


class AppVersionPatchTests(unittest.TestCase):
    def test_patch_script_updates_embedded_app_version_constant(self):
        APP_VERSION_OLD = getattr(patcher, "APP_VERSION_OLD", None)
        APP_VERSION_CURRENT = getattr(patcher, "APP_VERSION_CURRENT", None)
        APP_VERSION_NEW = getattr(patcher, "APP_VERSION_NEW", None)

        self.assertEqual(APP_VERSION_OLD, "0.1.6.9rc1")
        self.assertEqual(APP_VERSION_CURRENT, "0.1.9")
        self.assertEqual(APP_VERSION_NEW, "0.1.10")

        raw_code = compile('VERSION = "0.1.6.9rc1"\n', "pastemd/__init__.py", "exec")
        patched, changed = patcher.replace_const(raw_code, APP_VERSION_OLD, APP_VERSION_NEW)

        self.assertTrue(changed)
        self.assertIn(APP_VERSION_NEW, patched.co_consts)
        self.assertNotIn(APP_VERSION_OLD, patched.co_consts)

        current_code = compile('VERSION = "0.1.9"\n', "pastemd/__init__.py", "exec")
        patched, changed = patcher.replace_const(
            current_code, APP_VERSION_CURRENT, APP_VERSION_NEW
        )

        self.assertTrue(changed)
        self.assertIn(APP_VERSION_NEW, patched.co_consts)
        self.assertNotIn(APP_VERSION_CURRENT, patched.co_consts)


if __name__ == "__main__":
    unittest.main()
