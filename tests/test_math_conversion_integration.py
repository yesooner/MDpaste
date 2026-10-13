"""Exercise the EXE's real preprocessors and bundled Pandoc together.

Set MDPASTE_TEST_EMBEDDED_ONLY=1 to verify the installed patch rather than
overlaying the current patch sources in memory. No clipboard/vault writes.
"""

import html
import marshal
import os
import re
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import patch_release_exe as patcher


ROOT = Path(__file__).resolve().parents[1]


def find_function(code, name):
    if code.co_name == name:
        return code
    for child in code.co_consts:
        if isinstance(child, types.CodeType):
            found = find_function(child, name)
            if found is not None:
                return found
    return None


class MathConversionIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        exe = ROOT / "MdPaste.exe"
        cls.pandoc = ROOT / "_internal" / "pandoc" / "pandoc.exe"
        if not exe.exists() or not cls.pandoc.exists():
            raise unittest.SkipTest("Local EXE and bundled Pandoc are required")
        raw = exe.read_bytes()
        start, _, offset, length, _, _ = patcher.find_carchive_cookie(raw)
        entries = patcher.parse_carchive_toc(raw, start, offset, length)
        entry = next(item for item in entries if item["name"] == "PYZ.pyz")
        with tempfile.TemporaryDirectory(prefix="mdpaste-integration-") as tmp:
            pyz = Path(tmp) / "PYZ.pyz"
            pyz.write_bytes(patcher.extract_carchive_entry(raw, start, entry))
            archive, magic, toc = patcher.read_pyz(pyz)
        patcher.ensure_runtime_magic_matches_pyz(magic)
        modules = dict(toc)

        def load(name):
            return marshal.loads(patcher.extract_pyz_entry(archive, modules[name]))

        formatter_code = load("pastemd.utils.html_formatter")
        latex_code = load("pastemd.utils.latex")
        normalizer_code = load("pastemd.utils.md_normalizer")
        html_code = load("pastemd.service.preprocessor.html")
        markdown_code = load("pastemd.service.preprocessor.markdown")
        pandoc_code = load("pastemd.integrations.pandoc")
        update_code = load("pastemd.utils.version_checker")
        app_code = load("pastemd")
        if os.environ.get("MDPASTE_TEST_EMBEDDED_ONLY") != "1":
            def replace(code, source, name):
                code, changed = patcher.replace_code_object(
                    code, name, patcher.compile_replacement_function(source, name)
                )
                assert changed, name
                return code

            formatter_code = replace(
                formatter_code, patcher.PATCHED_PROTECT_BRACKETS_SOURCE, "protect_brackets"
            )
            latex_code = replace(
                latex_code, patcher.PATCHED_CONVERT_LATEX_SOURCE, "convert_latex_delimiters"
            )
            latex_code = replace(
                latex_code, patcher.PATCHED_MATRIX_BREAKS_SOURCE, "_normalize_matrix_environment_breaks"
            )
            html_code = replace(html_code, patcher.PATCHED_HTML_PROCESS_SOURCE, "process")
            markdown_code = replace(markdown_code, patcher.PATCHED_MARKDOWN_PROCESS_SOURCE, "process")
            pandoc_code, _ = patcher.replace_const(
                pandoc_code, patcher.PANDOC_FENCE_INFO_PATTERN_OLD,
                patcher.PANDOC_FENCE_INFO_PATTERN_NEW,
            )
            pandoc_code = replace(
                pandoc_code, patcher.PATCHED_PANDOC_MARKDOWN_SOURCE,
                "convert_html_to_markdown_text",
            )
            update_code, _ = patcher.replace_const(
                update_code, patcher.UPDATE_API_OLD, patcher.UPDATE_API_NEW,
            )
            for old_version in (patcher.APP_VERSION_OLD, patcher.APP_VERSION_CURRENT, "0.1.8"):
                app_code, _ = patcher.replace_const(app_code, old_version, patcher.APP_VERSION_NEW)

        cls.app_code = app_code
        logging_module = types.ModuleType("pastemd.utils.logging")
        logging_module.log = lambda message: None
        detect_module = types.ModuleType("pastemd.utils.system_detect")
        detect_module.is_windows = lambda: os.name == "nt"
        update_namespace = {"__package__": "pastemd.utils"}
        with patch.dict(sys.modules, {
            "pastemd.utils.logging": logging_module,
            "pastemd.utils.system_detect": detect_module,
        }):
            exec(update_code, update_namespace)
        cls.version_checker = update_namespace["VersionChecker"]

        formatter = types.ModuleType("pastemd.utils.html_formatter")
        exec(formatter_code, formatter.__dict__)
        cls.formatter = formatter
        latex = {}
        exec(latex_code, latex)
        normalizer = {}
        exec(normalizer_code, normalizer)
        cls.latex = latex
        cls.html_process = staticmethod(types.FunctionType(
            find_function(html_code, "process"),
            dict(formatter.__dict__, log=lambda message: None),
        ))
        cls.markdown_process = staticmethod(types.FunctionType(
            find_function(markdown_code, "process"),
            dict(latex, normalize_markdown=normalizer["normalize_markdown"], log=lambda message: None),
        ))
        cls.pandoc_convert = staticmethod(types.FunctionType(
            find_function(pandoc_code, "_convert_html_to_md"),
            dict(protect_brackets=formatter.protect_brackets, os=os, subprocess=subprocess,
                 re=re, log=lambda message: None, PandocError=RuntimeError),
        ))
        cls.markdown_convert = staticmethod(types.FunctionType(
            find_function(pandoc_code, "convert_html_to_markdown_text"),
            dict(protect_brackets=formatter.protect_brackets),
        ))
        cls.pandoc_self = types.SimpleNamespace(
            pandoc_path=str(cls.pandoc), _build_filter_args=lambda custom_filters: []
        )
        cls.pandoc_self._convert_html_to_md = lambda markup: cls.pandoc_convert(
            cls.pandoc_self, markup, None
        )

    @staticmethod
    def rendered(tex, display=True):
        outer = "katex-display" if display else "inline-holder"
        attribute = ' display="block"' if display else ""
        return (
            f'<span class="{outer}"><span class="katex">'
            f'<span class="katex-mathml"><math{attribute}><semantics>'
            f'<annotation encoding="application/x-tex">{html.escape(tex)}</annotation>'
            '</semantics></math></span><span class="katex-html">'
            'RENDERED_FALLBACK_MUST_NOT_LEAK</span></span></span>'
        )

    def convert(self, markup):
        with patch.dict(sys.modules, {"pastemd.utils.html_formatter": self.formatter}):
            preprocessed = self.html_process(None, markup, {})
        markdown = self.markdown_convert(self.pandoc_self, preprocessed)
        result = self.markdown_process(None, markdown, {})
        self.assertNotIn("MDPASTETEX", result)
        self.assertNotIn("RENDERED_FALLBACK_MUST_NOT_LEAK", result)
        return result

    def test_thread_formulas_preserve_source_through_entire_pipeline(self):
        formulas = [
            r"\boxed{T_{\text{FEM}}=1}",
            r"\boxed{C_{\text{eff}}\leq\sum_r c_rC_r=C_V}",
            r"\boxed{\frac{d\bar C}{dc}=\frac{1}{1-c}\left[(C_1-\bar C)^{-1}+\bar S^E:\bar C^{-1}\right]^{-1}}",
            r"\begin{aligned}E&=\frac{9KG}{3K+G},\\\nu&=\frac{3K-2G}{2(3K+G)}.\end{aligned}",
            r"\boxed{\begin{bmatrix}\mathbf N\\\mathbf M\end{bmatrix}=\begin{bmatrix}\mathbf A&\mathbf B\\\mathbf B&\mathbf D\end{bmatrix}\begin{bmatrix}\boldsymbol{\varepsilon}_0\\\boldsymbol{\kappa}\end{bmatrix}}",
            r"\boxed{\begin{aligned}u&=u_0-z\frac{\partial w_0}{\partial x},\\v&=v_0-z\frac{\partial w_0}{\partial y},\\w&=w_0.\end{aligned}}",
            r"\boxed{\begin{aligned}\text{CPT}&:\text{只考虑弯曲}\\\text{FSDT}&:\text{增加横向剪切变形}\end{aligned}}",
            r"\underbrace{S^E}_{\text{夹杂形状}}:\underbrace{\bar C^{-1}}_{\text{整体柔度}}:\underbrace{(C_r-\bar C)}_{\text{材料刚度差}}",
        ]
        for tex in formulas:
            with self.subTest(tex=tex):
                result = self.convert("<p>公式：</p>" + self.rendered(tex) + "<p>得到：</p>")
                self.assertIn("$$\n" + tex + "\n$$", result)
                self.assertEqual(result.count("$$"), 2)
                self.assertIn("得到：", result)

    def test_inline_source_is_preserved_without_display_promotion(self):
        tex = r"E_{\text{eff}}=(1-d)E_0"
        result = self.convert("<p>有效刚度 " + self.rendered(tex, False) + " 保持不变。</p>")
        self.assertIn("$" + tex + "$", result)
        self.assertNotIn("$$", result)

    def test_table_formula_keeps_two_columns(self):
        tex = r"q_\phi(z|x)"
        markup = '<table><tr><th>模型</th><th>公式</th></tr><tr><td>VAE</td><td>'
        result = self.convert(markup + self.rendered(tex, False) + '</td></tr></table>')
        self.assertIn(r"q_\phi(z\vert{}x)", result)
        row = next(line for line in result.splitlines() if "VAE" in line)
        self.assertEqual(row.count("|"), 3)

    def test_code_and_formula_can_be_copied_together(self):
        code = 'from pymoo.algorithms.moo.nsga2 import NSGA2\n\nalgorithm = NSGA2(\n    pop_size=100\n)'
        markup = self.rendered(r"\frac{1}{2}")
        markup += '<pre><code class="language-python">' + html.escape(code) + '</code></pre>'
        result = self.convert(markup)
        self.assertIn(code, result)
        self.assertIn("```python", result)

    def test_direct_markdown_preserves_command_after_row_break(self):
        tex = r"\begin{aligned}E&=\frac{9KG}{3K+G},\\\nu&=\frac{3K-2G}{2(3K+G)}.\end{aligned}"
        result = self.markdown_process(None, "$$\n" + tex + "\n$$", {})
        self.assertIn(tex, result)

    def test_docx_conversion_intermediate_has_no_opaque_tokens(self):
        markup = self.rendered(r"\frac{1}{2}")
        with patch.dict(sys.modules, {"pastemd.utils.html_formatter": self.formatter}):
            preprocessed = self.html_process(None, markup, {})
        markdown = self.pandoc_convert(self.pandoc_self, preprocessed, None)
        self.assertNotIn("MDPASTETEX", markdown)
        self.assertIn(r"\frac{1}{2}", markdown)

    def test_thread_fraction_damage_is_repaired_on_plain_markdown_path(self):
        cases = [
            (r"\frac_12", r"\frac{1}{2}"),
            (r"\frac_43G_0", r"\frac{4}{3}G_0"),
            (r"\frac_1{1-c}", r"\frac{1}{1-c}"),
            (r"\frac_{dc}{1-c}", r"\frac{dc}{1-c}"),
            (r"\frac{{9KG}{3K+G}}", r"\frac{9KG}{3K+G}"),
            (r"\frac{{3K-2G}{2(3K+G)}}", r"\frac{3K-2G}{2(3K+G)}"),
        ]
        for damaged, expected in cases:
            with self.subTest(damaged=damaged):
                result = self.markdown_process(None, "$$\n" + damaged + "\n$$", {})
                self.assertIn(expected, result)

    def test_duplicate_display_wrappers_from_thread_are_collapsed(self):
        tex = r"\boxed{w(x,y,z)=w_0(x,y)}"
        source = "$$\n$$\n" + tex + "\n$$\n$$"
        result = self.markdown_process(None, source, {})
        self.assertEqual(result.count("$$"), 2)
        self.assertIn(tex, result)

    def test_adjacent_display_formulas_remain_separate(self):
        source = "$$\nx=1\n$$\n$$\ny=2\n$$"
        result = self.markdown_process(None, source, {})
        self.assertEqual(result.count("$$"), 4)
        self.assertIn("x=1", result)
        self.assertIn("y=2", result)

    def test_valid_fraction_with_grouped_numerator_is_not_rewritten(self):
        tex = r"\frac{{a}{b}}{c}"
        result = self.markdown_process(None, "$$\n" + tex + "\n$$", {})
        self.assertIn(tex, result)

    def test_update_checker_detects_010_as_newer_than_09(self):
        checker = self.version_checker("0.1.9")
        checker._fetch_latest_release = lambda: {
            "tag_name": "v0.1.10",
            "html_url": "https://github.com/yesooner/MDpaste/releases/tag/v0.1.10",
            "body": "Formula conversion fixes",
        }
        update = checker.check_update()
        self.assertTrue(update["has_update"])
        self.assertEqual(update["latest_version"], "0.1.10")
        self.assertEqual(checker.GITHUB_API_URL, patcher.UPDATE_API_NEW)

    def test_embedded_app_version_is_current_release(self):
        self.assertTrue(patcher.contains_const(self.app_code, patcher.APP_VERSION_NEW))
        self.assertFalse(patcher.contains_const(self.app_code, patcher.APP_VERSION_CURRENT))


if __name__ == "__main__":
    unittest.main()
