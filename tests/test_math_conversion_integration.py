"""Exercise the EXE's real preprocessors and bundled Pandoc together.

Set MDPASTE_TEST_EMBEDDED_ONLY=1 to verify the installed patch rather than
overlaying the current patch sources in memory. No clipboard/vault writes.
"""

import contextlib
import html
import io
import marshal
import os
import re
import subprocess
import sys
import tempfile
import types
import unittest
import zipfile
from xml.etree import ElementTree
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
        generator_code = load("pastemd.service.document.generator")
        workflow_code = load("pastemd.app.workflows.extensible.md_workflow")
        analyzer_code = load("pastemd.utils.html_analyzer")
        update_code = load("pastemd.utils.version_checker")
        app_code = load("pastemd")
        if os.environ.get("MDPASTE_TEST_EMBEDDED_ONLY") != "1":
            replacements = {}
            patcher.patch_runtime_modules(archive, modules, replacements)
            workflow_code = replacements["pastemd.app.workflows.extensible.md_workflow"]
            update_code = replacements["pastemd.utils.version_checker"]
            def replace(code, source, name):
                code, changed = patcher.replace_code_object(
                    code, name, patcher.compile_replacement_function(source, name)
                )
                assert changed, name
                return code

            formatter_code = replace(
                formatter_code, patcher.PATCHED_PROTECT_BRACKETS_SOURCE, "protect_brackets"
            )
            formatter_code, _ = patcher.replace_const(formatter_code, ("text",), ("string",))
            latex_code = replace(
                latex_code, patcher.PATCHED_CONVERT_LATEX_SOURCE, "convert_latex_delimiters"
            )
            latex_code = replace(
                latex_code, patcher.PATCHED_MATRIX_BREAKS_SOURCE, "_normalize_matrix_environment_breaks"
            )
            html_code = replace(html_code, patcher.PATCHED_HTML_PROCESS_SOURCE, "process")
            markdown_code = replace(markdown_code, patcher.PATCHED_MARKDOWN_PROCESS_SOURCE, "process")
            analyzer_code = replace(
                analyzer_code, patcher.PATCHED_SEMANTIC_MATH_SOURCE, "_has_semantic_math_nodes",
            )
            analyzer_code = replace(
                analyzer_code, patcher.PATCHED_SHOULD_PREFER_CLIPBOARD_TEXT_SOURCE,
                "should_prefer_clipboard_text",
            )
            pandoc_code = replace(
                pandoc_code, patcher.PATCHED_PANDOC_READER_SOURCE, "_convert_html_to_md",
            )
            pandoc_code = replace(
                pandoc_code, patcher.PATCHED_PANDOC_MARKDOWN_SOURCE,
                "convert_html_to_markdown_text",
            )
            update_code, _ = patcher.replace_const(
                update_code, patcher.UPDATE_API_OLD, patcher.UPDATE_API_NEW,
            )
            app_code = patcher.patch_app_version(app_code)

        else:
            replacements = {}
            regions = types.ModuleType(patcher.MARKDOWN_REGIONS_MODULE)
            exec(load(patcher.MARKDOWN_REGIONS_MODULE), regions.__dict__)
            guard = types.ModuleType(patcher.CLIPBOARD_GUARD_MODULE)
            exec(load(patcher.CLIPBOARD_GUARD_MODULE), guard.__dict__)
            cls.enterClassContext(patch.dict(sys.modules, {
                patcher.MARKDOWN_REGIONS_MODULE: regions,
                patcher.CLIPBOARD_GUARD_MODULE: guard,
            }))
        cls.enterClassContext(patch.dict(sys.modules, {
            "win32clipboard": types.SimpleNamespace(GetClipboardSequenceNumber=lambda: 1),
        }))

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

        clipboard = types.ModuleType("pastemd.utils.clipboard")
        clipboard.get_clipboard_text = lambda: ""
        utils = types.ModuleType("pastemd.utils.markdown_utils")
        exec(load(utils.__name__), utils.__dict__)
        analyzer = {"__package__": "pastemd.utils"}
        with patch.dict(sys.modules, {
            clipboard.__name__: clipboard, utils.__name__: utils,
            logging_module.__name__: logging_module,
        }):
            exec(analyzer_code, analyzer)
        cls.analyzer = analyzer
        cls.reader = find_function(workflow_code, "_read_clipboard")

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
        # Execute the real class definition so positional and keyword-only
        # defaults are created by the EXE's own MAKE_FUNCTION instructions.
        paths_module = types.ModuleType("pastemd.config.paths")
        app_sys = types.SimpleNamespace(_MEIPASS=str(ROOT / "_internal"))
        paths_module.resource_path = types.FunctionType(
            find_function(load("pastemd.config.paths"), "resource_path"), dict(os=os, sys=app_sys),
        )
        errors_module = types.ModuleType("pastemd.core.errors")
        errors_module.PandocError = RuntimeError
        pandoc_namespace = {
            "__name__": "pastemd.integrations.pandoc",
            "__package__": "pastemd.integrations",
        }
        with patch.dict(sys.modules, {
            "pastemd.utils.html_formatter": formatter,
            "pastemd.utils.logging": logging_module,
            "pastemd.config.paths": paths_module,
            "pastemd.core.errors": errors_module,
        }):
            exec(pandoc_code, pandoc_namespace)
        pandoc_class = pandoc_namespace["PandocIntegration"]
        cls.pandoc_self = pandoc_class(str(cls.pandoc))
        cls.pandoc_convert = staticmethod(pandoc_class._convert_html_to_md)
        cls.markdown_convert = staticmethod(pandoc_class.convert_html_to_markdown_text)

        generator_namespace = {}
        for name in ("_normalize_filters", "_get_pandoc_filters"):
            generator_namespace[name] = types.FunctionType(
                find_function(generator_code, name), generator_namespace
            )
        cls.generator_convert = staticmethod(types.FunctionType(
            find_function(generator_code, "convert_html_to_markdown_text"),
            generator_namespace,
        ))
        cls.generator_self = types.SimpleNamespace(
            _ensure_pandoc_integration=lambda: None,
            _pandoc_integration=cls.pandoc_self,
        )
        cls.workflow_execute = staticmethod(types.FunctionType(
            find_function(workflow_code, "execute"),
            {"ClipboardError": type("ClipboardError", (Exception,), {}), "t": lambda key: key},
        ))
        office_name = "pastemd.app.workflows.office_omml.office_omml_base"
        office_code = load(office_name)
        omml_code = load("pastemd.utils.omml")
        if replacements:
            office_code = replacements[office_name]
            omml_code = replacements["pastemd.utils.omml"]
        cls.office_modules = {name: types.ModuleType(name)
                              for name in ("mathml2omml.op_dict", "mathml2omml")}
        omml = {"__package__": "pastemd.utils"}
        with patch.dict(sys.modules, {**cls.office_modules, logging_module.__name__: logging_module}):
            for name, mod in cls.office_modules.items():
                exec(load(name), mod.__dict__)
            exec(omml_code, omml)
        cls.convert_omml = staticmethod(omml["convert_html_mathml_to_omml"])
        cls.office_execute = staticmethod(types.FunctionType(
            find_function(office_code, "execute"), dict(
                omml, extract_html_body=formatter.extract_html_body, t=lambda key, **kwargs: key,
                ClipboardError=type("ClipboardError", (Exception,), {}), PandocError=RuntimeError,
            ),
        ))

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

    def convert(self, markup, config=None):
        config = {} if config is None else config
        with patch.dict(sys.modules, {"pastemd.utils.html_formatter": self.formatter}):
            preprocessed = self.html_process(None, markup, config)
        markdown = self.generator_convert(self.generator_self, preprocessed, config)
        result = self.markdown_process(None, markdown, config)
        self.assertNotIn("MDPASTETEX", result)
        self.assertNotIn("MDPASTELITERAL", result)
        self.assertNotIn("RENDERED_FALLBACK_MUST_NOT_LEAK", result)
        return result

    def read_formats(self, markup, plaintext):
        reader = types.FunctionType(self.reader, dict(
            self.analyzer, get_clipboard_html=lambda config: markup,
            get_clipboard_text=lambda: plaintext, is_clipboard_empty=lambda: not plaintext,
            ClipboardError=RuntimeError,
        ))
        return reader(types.SimpleNamespace(config={}, _log=lambda message: None))

    def test_formula_only_selection_uses_original_tex(self):
        markup = '<span data-math-source="$x_1$">fallback</span>'
        self.assertEqual(self.read_formats(markup, r"\(x_1\)"), ("html", markup))
        self.assertEqual(self.convert(markup).strip(), "$x_1$")
        self.assertEqual(self.read_formats("<span>**标题**</span>", "**标题**")[0], "markdown")

    def test_fences_preserve_first_line_and_internal_blank_lines(self):
        for opening, closing in (("```", "```"), ("```text", "```"), ("```python", "```"),
                                 ("~~~~typescript", "~~~~"), ("````c++", "`````")):
            for nl in ("\n", "\r\n"):
                with self.subTest(opening=opening, nl=nl):
                    body = ["DEAP", "", "", '    print("~~hello~~")', r"\[1\] $ x $"]
                    src = nl.join([opening, "", "  ", *body, "", closing])
                    result = self.markdown_process(None, src, {})
                    self.assertEqual(result, nl.join([opening, *body, closing]))

    def test_adjacent_fences_and_inline_examples_are_not_joined(self):
        first = "```python\nDEAP\n```"
        second = "```python\nfrom pymoo import NSGA2\n```"
        self.assertEqual(self.markdown_process(None, first + "\n" + second, {}),
                         first + "\n\n" + second)
        example = '``` id="n" test ```'
        self.assertEqual(self.markdown_process(None, example, {}), example)

    def test_quote_and_list_fences_trim_only_the_edges(self):
        quote = "> ```python\n>\n> x = 1\n>\n> print(x)\n>\n> ```"
        self.assertEqual(self.markdown_process(None, quote, {}),
                         "> ```python\n> x = 1\n>\n> print(x)\n> ```")
        nested = "- 示例\n\n    ```python\n\n    first()\n\n    second()\n\n    ```"
        self.assertEqual(self.markdown_process(None, nested, {}),
                         "- 示例\n\n    ```python\n    first()\n\n    second()\n    ```")
        literal = "    ```\n\n    literal\n\n    ```"
        self.assertEqual(self.markdown_process(None, literal, {}), literal)

    def test_html_cleanup_respects_pre_and_inline_code(self):
        markup = (
            '<pre><code class="language-python"><span>from pymoo import NSGA2</span>'
            '<br>print("~~hello~~")<br># ```foo bar<br># [x] $x$</code></pre>'
            r'<p><code>\[x\]</code> <code>$x$</code> <code>~~a~~</code> ~~正文~~</p>'
        )
        result = self.convert(markup, {"convert_standard_latex_delimiters": True})
        self.assertIn('```python\nfrom pymoo import NSGA2\nprint("~~hello~~")\n'
                      '# ```foo bar\n# [x] $x$\n```', result)
        self.assertIn(r'`\[x\]` `$x$` `~~a~~` ~~正文~~', result)

    def test_bracketed_prose_and_adjacent_formulas(self):
        result = self.convert(
            '<p>参见[图1]、[A,B] 和 [2025a]。<span data-math-source="x">x</span>'
            '<span data-math-source="y">y</span></p>',
            {"convert_standard_latex_delimiters": True},
        )
        self.assertEqual(result.strip(), "参见[图1]、[A,B] 和 [2025a]。$x$ $y$")

    def test_editor_code_rows_keep_first_line_indentation_and_blank_lines(self):
        markup = (
            "<pre><div>Python</div><button>运行</button>"
            '<div class="cm-content"><div class="cm-line"><span>from pymoo</span> import NSGA2</div>'
            '<div class="cm-line"><br></div><div class="cm-line">algorithm = NSGA2(</div>'
            '<div class="cm-line">&nbsp;&nbsp;&nbsp;&nbsp;pop_size=100</div>'
            '<div class="cm-line">)</div></div></pre>'
        )
        self.assertEqual(self.read_formats(markup, "from pymoo import NSGA2")[0], "html")
        self.assertEqual(self.convert(markup).strip(),
                         "```python\nfrom pymoo import NSGA2\n\nalgorithm = NSGA2(\n"
                         "    pop_size=100\n)\n```")

    def test_single_editor_line_and_other_content_survive(self):
        markup = (
            '<p>示例</p><div class="cm-editor" data-language="python">'
            '<div class="cm-gutters">1</div><div class="cm-content">'
            '<div class="cm-line">DEAP</div></div></div><p>下一段</p>'
        )
        self.assertEqual(self.convert(markup).strip(), "示例\n\n```python\nDEAP\n```\n\n下一段")

    def test_toolbar_and_data_language_not_mixed_into_first_code_line(self):
        markup = ('<pre data-language="Python"><button>复制</button><code class="hljs">'
                  'from pymoo import NSGA2\nprint("复制")</code></pre>')
        self.assertEqual(self.convert(markup).strip(),
                         '```python\nfrom pymoo import NSGA2\nprint("复制")\n```')

    def test_fence_cleanup_does_not_depend_on_latex_support(self):
        src = "```python\r\n\r\n$x$ and $y$\r\n\r\n```"
        cfg = {"latex_support": False, "normalize_markdown": False}
        self.assertEqual(self.markdown_process(None, src, cfg), "```python\r\n$x$ and $y$\r\n```")
        self.assertEqual(self.markdown_process(None, r"\(x\)", cfg), r"\(x\)")

    def test_nested_list_formulas_and_citations_are_restored(self):
        markup = (
            '<ol><li><p>第一行</p><p>后面<span data-math-source="x">y</span></p>'
            '<ul><li>二层<ul><li><span data-math-source="y">z</span> [1]</li></ul></li></ul>'
            '</li></ol>'
        )
        result = self.convert(markup)
        self.assertIn("后面$x$", result)
        self.assertIn("$y$ [1]", result)

    def test_table_row_with_inline_code_keeps_its_cell_boundaries(self):
        src = "| `model` and $q(z|x)$ | $p(x|z)$ |"
        result = self.markdown_process(None, src, {})
        self.assertEqual(result, r"| `model` and $q(z\vert{}x)$ | $p(x\vert{}z)$ |")
        src = "| `$a|b$` | $5 | $10 |"
        self.assertEqual(self.markdown_process(None, src, {}), src)

    def test_dollar_spacing_between_expressions_and_currency(self):
        for text in ("$x$ and $y$", "价格 $5 and $10, $x$ and $y$.",
                     "ab $a\n\nbb $b$", r"原价 \$5，结果 $x_1$。", "$5$ 或 $5 + 2$"):
            with self.subTest(text=text):
                self.assertEqual(self.markdown_process(None, text, {}), text)
        self.assertEqual(self.markdown_process(None, "$ x $ and $ y $", {}), "$x$ and $y$")
        self.assertEqual(self.markdown_process(None, r"原料总价 $5。下式为 $\frac_1N$。", {}),
                         r"原料总价 $5。下式为 $\frac{1}{N}$。")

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

    def test_word_docx_math_or_source_modes_with_bundled_lua(self):
        tex = r"\frac{1}{2}"
        md = self.convert("<p>分数" + self.rendered(tex, False) + "，见[1]。</p>")
        for keep in (False, True):
            with self.subTest(keep=keep):
                data = self.pandoc_self.convert_to_docx_bytes(md, Keep_original_formula=keep)
                with zipfile.ZipFile(io.BytesIO(data)) as archive:
                    document = ElementTree.fromstring(archive.read("word/document.xml"))
                text = "".join(document.itertext())
                self.assertIn("见[1]", text)
                self.assertNotIn("MDPASTE", text)
                self.assertEqual(tex in text, keep)
                self.assertEqual(len(document.findall(".//{*}f")), 0 if keep else 1)

    def test_office_html_restores_tokens_before_mathml_without_printing_tex(self):
        captured, messages, output = [], [], io.StringIO()
        markup = "<p>计算" + self.rendered(r"\frac{1}{2}", False) + "，见[1]。</p>"
        workflow = types.SimpleNamespace(
            config={}, app_name="OneNote", _log=messages.append,
            _read_clipboard=lambda: ("html", markup, False, 0),
            html_preprocessor=types.SimpleNamespace(process=lambda x, cfg: self.html_process(None, x, cfg)),
            markdown_preprocessor=types.SimpleNamespace(
                process=lambda x, cfg: self.markdown_process(None, x, cfg)
            ),
            doc_generator=types.SimpleNamespace(
                convert_html_to_markdown_text=lambda x, cfg: self.generator_convert(self.generator_self, x, cfg),
                convert_markdown_to_html_text=lambda x, cfg: self.pandoc_self.convert_markdown_to_html_text(x),
            ),
            _convert_html_mathml_to_omml=self.convert_omml,
            placer=types.SimpleNamespace(
                place=lambda **values: captured.append(values) or types.SimpleNamespace(success=True)
            ),
            _notify_success=lambda message: None, _notify_error=messages.append,
        )
        modules = {**self.office_modules, "pastemd.utils.html_formatter": self.formatter}
        with patch.dict(sys.modules, modules), contextlib.redirect_stdout(output):
            self.office_execute(workflow)
        self.assertEqual(messages, ["Clipboard content type: html"])
        self.assertEqual(len(captured), 1)
        self.assertIn(r"$\frac{1}{2}$", captured[0]["content"])
        office = captured[0]["html"]
        self.assertIn("<m:f>", office)
        self.assertIn("见[1]", office)
        self.assertNotIn("MDPASTE", office)
        self.assertNotIn(r"12\frac", office)
        self.assertEqual(output.getvalue(), "")

    def test_powerpoint_preserves_table_math_and_converts_other_nodes_once(self):
        data = self.pandoc_self.convert_markdown_to_html_text(r"下标 $x_1$。")
        body = self.formatter.extract_html_body(data)
        table = "<table><tr><td>" + body + "</td></tr></table>"
        with patch.dict(sys.modules, self.office_modules):
            result = self.convert_omml(table + body, skip_table_mathml=True)
        self.assertTrue(result.startswith(table))
        self.assertEqual(result.count("<m:sSub>"), 1)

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

    def test_attached_display_math_does_not_swallow_prose_or_table_rows(self):
        config = {"convert_standard_latex_delimiters": True}
        samples = {
            r"上文\[x+y\]下文": "上文\n$$\nx+y\n$$\n下文",
            "$$a$$ text $$b$$": "$$\na\n$$\ntext\n$$\nb\n$$",
            "$$a$$$$b$$": "$$\na\n$$\n\n$$\nb\n$$",
            r"| x | \[a|b\] |": r"| x | $a\vert{}b$ |",
            "| y | $$q(z|x)$$ |": r"| y | $q(z\vert{}x)$ |",
        }
        for src, expected in samples.items():
            with self.subTest(src=src):
                self.assertEqual(self.markdown_process(None, src, config), expected)
                self.assertEqual(self.markdown_process(None, expected, config), expected)

    def test_split_integral_keeps_differential_inside_display(self):
        body = (r"\bar{\varepsilon}^{p}" + "\n=\n" + r"\int" + "\n"
                + r"\sqrt{\frac{2}{3}\mathbf{D}^{p}:\mathbf{D}^{p}}")
        src = "$$\n$$\n" + body + "\n$$\n,dt\n$$"
        expected = "$$\n" + body + "\n" + r"\,dt" + "\n$$"
        self.assertEqual(self.markdown_process(None, src, {}), expected)

    def test_stress_matrix_emphasis_damage_and_original_tex_are_distinct(self):
        src = r"""[
\boldsymbol{\sigma}=
\begin{bmatrix}
\sigma_*x & \\tau*_{xy} & \tau_*{xz}\\*
*\\tau*_{xy} & \sigma_*y & \\tau*_{yz}\
\tau_*{xz} & \\tau*_{yz} & \sigma_z
\end{bmatrix}
]"""
        expected = r"""$$
\boldsymbol{\sigma}=
\begin{bmatrix}
\sigma_x & \tau_{xy} & \tau_{xz}\\
\tau_{xy} & \sigma_y & \tau_{yz}\\
\tau_{xz} & \tau_{yz} & \sigma_z
\end{bmatrix}
$$"""
        self.assertEqual(self.markdown_process(None, src, {}), expected)
        self.assertEqual(self.markdown_process(None, expected, {}), expected)
        literal = "```latex\n" + src + "\n```"
        self.assertEqual(self.markdown_process(None, literal, {}), literal)
        untouched = r"\begin{bmatrix}\sigma_* & a\\*b & c\end{bmatrix}"
        self.assertIn(untouched, self.convert(self.rendered(untouched)))

    def test_squared_differences_inside_fraction_have_no_nested_dollars(self):
        src = r"""$$
\sigma_{\mathrm{VM}}=\sqrt{\frac{
$\sigma_1-\sigma_2$^2+
$\sigma_2-\sigma_3$^2+
$\sigma_3-\sigma_1$^2
}{2}}
$$"""
        result = self.markdown_process(None, src, {})
        self.assertEqual(result.count("$"), 4)
        for a, b in ((1, 2), (2, 3), (3, 1)):
            self.assertIn(rf"(\sigma_{a}-\sigma_{b})^2", result)

    def test_valid_fraction_with_grouped_numerator_is_not_rewritten(self):
        tex = r"\frac{{a}{b}}{c}"
        result = self.markdown_process(None, "$$\n" + tex + "\n$$", {})
        self.assertIn(tex, result)

    def test_update_checker_detects_020_as_newer_than_010(self):
        checker = self.version_checker("0.1.10")
        checker._fetch_latest_release = lambda: {
            "tag_name": "v0.1.20",
            "html_url": "https://github.com/yesooner/MDpaste/releases/tag/v0.1.20",
            "body": "Formula conversion fixes",
        }
        update = checker.check_update()
        self.assertTrue(update["has_update"])
        self.assertEqual(update["latest_version"], "0.1.20")
        self.assertEqual(checker.GITHUB_API_URL, patcher.UPDATE_API_NEW)

    def test_embedded_app_version_is_current_release(self):
        namespace = {}
        exec(self.app_code, namespace)
        self.assertEqual(namespace["__version__"], "0.1.20")
        if os.name == "nt" and os.environ.get("MDPASTE_TEST_EMBEDDED_ONLY") == "1":
            import win32api
            for name in ("MdPaste.exe", "MdPaste-portable-launcher.exe"):
                path = str(ROOT / name)
                lang, page = win32api.GetFileVersionInfo(path, r"\VarFileInfo\Translation")[0]
                key = rf"\StringFileInfo\{lang:04x}{page:04x}\ProductVersion"
                self.assertEqual(win32api.GetFileVersionInfo(path, key), namespace["__version__"], name)

    def test_new_release_without_notes_still_offers_update(self):
        checker = self.version_checker("0.1.9")
        checker._fetch_latest_release = lambda: {"tag_name": "V0.1.20", "body": None, "html_url": None}
        update = checker.check_update()
        self.assertTrue(update["has_update"])
        self.assertEqual(update["latest_version"], "0.1.20")
        self.assertEqual(update["release_url"], "https://github.com/yesooner/MDpaste/releases/latest")
        self.assertTrue(update["release_notes"])

    def test_release_check_does_not_treat_an_error_as_current(self):
        checker = self.version_checker("0.1.20")
        for value in (None, [], {}, {"tag_name": "invalid"}, {"tag_name": None}):
            checker._fetch_latest_release = lambda: value
            self.assertIsNone(checker.check_update())
        for tag in ("v0.1.10", "v0.1.20"):
            checker._fetch_latest_release = lambda: {"tag_name": tag, "body": None}
            self.assertFalse(checker.check_update()["has_update"])

    def test_markdown_converter_accepts_default_and_explicit_filters(self):
        for options in ({}, {"custom_filters": None}, {"custom_filters": []}):
            with self.subTest(options=options):
                result = self.markdown_convert(self.pandoc_self, "<p>hello</p>", **options)
                self.assertIn("hello", result)

    def test_configured_lua_filter_is_applied_by_real_pandoc(self):
        with tempfile.TemporaryDirectory(prefix="mdpaste-filter-") as tmp:
            lua_filter = Path(tmp) / "replace.lua"
            lua_filter.write_text(
                'function Str(el) if el.text == "BEFORE" then el.text = "AFTER" end return el end\n',
                encoding="utf-8",
            )
            result = self.generator_convert(
                self.generator_self, "<p>BEFORE</p>",
                {"pandoc_filters_by_conversion": {"html_to_md": [str(lua_filter)]}},
            )
            self.assertIn("AFTER", result)
            self.assertNotIn("BEFORE", result)

    def test_actual_md_workflow_reaches_paste_stage_for_html(self):
        captured = []
        errors = []
        notifications = []
        markup = "<p>示例</p>" + self.rendered(r"\frac{1}{2}")
        workflow = types.SimpleNamespace(
            _read_clipboard=lambda: ("html", markup),
            _log=lambda message: None,
            _build_md_config=lambda: {},
            html_preprocessor=types.SimpleNamespace(
                process=lambda content, config: self.html_process(None, content, config)
            ),
            doc_generator=types.SimpleNamespace(
                convert_html_to_markdown_text=lambda content, config: self.generator_convert(
                    self.generator_self, content, config
                )
            ),
            markdown_preprocessor=types.SimpleNamespace(
                process=lambda content, config: self.markdown_process(None, content, config)
            ),
            placer=types.SimpleNamespace(
                place=lambda *, content, config: (
                    captured.append(content) or types.SimpleNamespace(success=True)
                )
            ),
            _notify_success=notifications.append,
            _notify_error=errors.append,
        )
        with patch.dict(sys.modules, {"pastemd.utils.html_formatter": self.formatter}):
            self.workflow_execute(workflow)
        self.assertEqual(errors, [])
        self.assertEqual(len(notifications), 1)
        self.assertEqual(len(captured), 1)
        self.assertIn("$$\n" + r"\frac{1}{2}" + "\n$$", captured[0])

    def test_citations_and_reference_types_do_not_become_math(self):
        markup = (
            "<p>研究依据[1–4]，材料输入[4,9]。</p>"
            "<p>[1] Author. Article[J]. 2025.</p>"
            "<p>[2] 文档[EB/OL]. 2025[2026-10-14].</p>"
        )
        result = self.convert(markup, {"convert_standard_latex_delimiters": True})
        for value in ("[1–4]", "[4,9]", "[1]", "[J]", "[EB/OL]", "[2026-10-14]"):
            self.assertIn(value, result)
        self.assertNotIn("$$", result)

    def test_citation_in_table_does_not_split_the_row(self):
        markup = (
            "<table><tr><th>试验</th><th>依据</th></tr>"
            "<tr><td>拉伸</td><td>ASTM D3039[5]</td></tr></table>"
        )
        result = self.convert(markup, {"convert_standard_latex_delimiters": True})
        self.assertNotIn("$$", result)
        row = next(line for line in result.splitlines() if "D3039" in line)
        self.assertEqual(row.count("|"), 3)
        self.assertIn("[5]", row)

    def test_mixed_markdown_bold_in_html_is_restored(self):
        result = self.convert("<p>**研究范围：**以RVE为主线。</p>")
        self.assertIn("**研究范围：**", result)
        self.assertNotIn(r"\*\*", result)
        parsed = subprocess.run(
            [str(self.pandoc), "-f", "gfm+tex_math_dollars", "-t", "json"],
            input=result.encode("utf-8"), capture_output=True, check=True,
        )
        self.assertIn(b'"t":"Strong"', parsed.stdout.replace(b" ", b""))

    def test_literal_bold_and_references_inside_code_are_unchanged(self):
        code = '**literal** [1] [J]'
        markup = '<pre><code class="language-python">' + html.escape(code) + '</code></pre>'
        result = self.convert(markup, {"convert_standard_latex_delimiters": True})
        self.assertIn(code, result)

    def test_real_formula_and_citation_can_share_a_paragraph(self):
        tex = r"E_{\mathrm{eff}}=\frac{1}{2}E_0"
        markup = '<p>有效刚度' + self.rendered(tex, False) + '，见[1–4]。</p>'
        result = self.convert(markup, {"convert_standard_latex_delimiters": True})
        self.assertIn('$' + tex + '$', result)
        self.assertIn('[1–4]', result)
        self.assertNotIn('$$', result)

    def test_upload_source_names_are_removed_from_plain_markdown(self):
        label = "user-abcdefghijklmnopqrstuvwx/1…"
        source = "书中讨论双周期。" + label + " " + label + "\n\n下一段。"
        result = self.markdown_process(None, source, {})
        self.assertEqual(result, "书中讨论双周期。\n\n下一段。")

    def test_upload_names_in_html_do_not_remove_web_sources(self):
        label = "user-abcdefghijklmnopqrstuvwx/1…"
        markup = (
            "<p>双周期模型。<span><span><span> " + label + "</span></span></span>"
            '<a href="https://example.test/reference">NASA</a></p>'
        )
        result = self.convert(markup)
        self.assertNotIn(label, result)
        self.assertIn("双周期模型。", result)
        self.assertIn("[NASA](https://example.test/reference)", result)

    def test_upload_paths_inside_code_links_and_images_are_preserved(self):
        label = "user-abcdefghijklmnopqrstuvwx/1.png"
        source = (
            "`" + label + "`\n\n```python\nname = '" + label + "'\n```\n\n"
            "![" + label + "](https://example.test/picture.png)\n\n"
            "[" + label + "](sandbox:/mnt/data/picture.png)"
        )
        result = self.markdown_process(None, source, {})
        self.assertEqual(result.count(label), source.count(label))
        self.assertIn("`" + label + "`", result)
        self.assertIn("name = '" + label + "'", result)
        self.assertIn("![" + label + "](https://example.test/picture.png)", result)
        self.assertIn("[" + label + "](sandbox:/mnt/data/picture.png)", result)

    def test_real_image_and_download_link_survive_html_cleanup(self):
        label = "user-abcdefghijklmnopqrstuvwx/1.png"
        markup = (
            '<p><span>' + label + '</span></p>'
            '<p><img src="https://example.test/picture.png" alt="' + label + '"></p>'
            '<p><a href="sandbox:/mnt/data/picture.png">' + label + '</a></p>'
        )
        result = self.convert(markup)
        self.assertEqual(result.count(label), 2)
        self.assertIn("![" + label + "](https://example.test/picture.png)", result)
        self.assertIn("[" + label + "](sandbox:/mnt/data/picture.png)", result)

    def test_data_math_source_keeps_inline_and_display_formulas(self):
        inline = r"\mathbf C=\mathbf C(x_2,x_3)"
        display = r"\bar q=\frac1l\sum_\gamma l_\gamma q^{(\gamma)}"
        markup = (
            '<p>材料分布<span data-math-source="' + html.escape(inline, quote=True)
            + '" data-math-display="false">BROKEN_INLINE_RENDERING</span>。</p>'
            '<span data-math-source="' + html.escape(display, quote=True)
            + '" data-math-display="true">BROKEN_DISPLAY_RENDERING</span>'
        )
        result = self.convert(markup, {"convert_standard_latex_delimiters": True})
        self.assertIn("$" + inline + "$", result)
        self.assertIn("$$\n" + display + "\n$$", result)
        self.assertNotIn("BROKEN_", result)

    def test_data_math_source_in_a_table_stays_inline(self):
        tex = r"N_\alpha N_\beta N_\gamma"
        markup = (
            '<table><tr><th>模型</th><th>数量</th></tr><tr><td>三周期</td><td>'
            '<span data-math-source="' + html.escape(tex, quote=True)
            + '" data-math-display="false">\\(' + tex + '\\)</span>'
            '</td></tr></table>'
        )
        result = self.convert(markup, {"convert_standard_latex_delimiters": True})
        row = next(line for line in result.splitlines() if "三周期" in line)
        self.assertIn("$" + tex + "$", row)
        self.assertEqual(row.count("|"), 3)
        self.assertNotIn("$$", result)

    def test_display_metadata_on_parent_is_preserved(self):
        for wrapper in ('span class="katex-display"', 'div class="math display"',
                        'mjx-container display="true"'):
            with self.subTest(wrapper=wrapper):
                markup = f'<{wrapper}><span data-math-source="x_1">x</span></{wrapper.split()[0]}>'
                self.assertEqual(self.convert(markup).strip(), "$$\nx_1\n$$")


if __name__ == "__main__":
    unittest.main()
