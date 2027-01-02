"""render_review_summary：代号解码的纯函数口径。"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import yaml  # noqa: E402

import render_review_summary as rrs  # noqa: E402


def make_glossary(root: Path, entries):
    (root / "docs").mkdir(parents=True, exist_ok=True)
    (root / "docs" / "glossary.yaml").write_text(
        yaml.safe_dump({"entries": entries}, allow_unicode=True), encoding="utf-8")
    return rrs.Glossary(root)


class GlossaryTest(unittest.TestCase):
    def test_annotate_uses_short_then_meaning(self):
        with tempfile.TemporaryDirectory() as td:
            gl = make_glossary(Path(td), [
                {"token": "EV", "meaning": "证据版本", "short": "版本"},
                {"token": "A2", "meaning": "授权二级"},
            ])
            self.assertEqual(gl.annotate("EV"), "EV〔版本〕")
            self.assertEqual(gl.annotate("A2"), "A2〔授权二级〕")
            self.assertEqual(gl.annotate("ZZ"), "ZZ")


class VariantTest(unittest.TestCase):
    """按文件消歧：同一字面在不同文件里指不同的东西。"""

    def _gl(self, td):
        return make_glossary(Path(td), [
            {"token": "A1", "meaning": "roadmap 事项：frontmatter 结构化",
             "short": "roadmap 事项：frontmatter 结构化",
             "variants": {
                 "docs/spec/design-theory.md": {
                     "short": "公理 A1：代价不对称",
                     "meaning": "设计公理 A1（代价不对称）"},
             }},
        ])

    def test_variant_overrides_entry_for_its_file(self):
        with tempfile.TemporaryDirectory() as td:
            gl = self._gl(td)
            self.assertEqual(gl.annotate("A1", "docs/spec/design-theory.md"),
                             "A1〔公理 A1：代价不对称〕")

    def test_entry_meaning_used_when_no_variant_matches(self):
        with tempfile.TemporaryDirectory() as td:
            gl = self._gl(td)
            self.assertEqual(gl.annotate("A1", "docs/plan/roadmap.md"),
                             "A1〔roadmap 事项：frontmatter 结构化〕")

    def test_no_rel_falls_back_to_entry(self):
        with tempfile.TemporaryDirectory() as td:
            gl = self._gl(td)
            self.assertEqual(gl.annotate("A1"), "A1〔roadmap 事项：frontmatter 结构化〕")

    def test_meaning_uses_variant_for_its_file(self):
        with tempfile.TemporaryDirectory() as td:
            gl = self._gl(td)
            self.assertIn("代价不对称", gl.meaning("A1", "docs/spec/design-theory.md"))
            self.assertIn("frontmatter", gl.meaning("A1", "docs/plan/roadmap.md"))

    def test_trailing_wildcard_matches_under_prefix(self):
        with tempfile.TemporaryDirectory() as td:
            gl = make_glossary(Path(td), [
                {"token": "A1", "meaning": "事项",
                 "variants": {"docs/spec/*": {"short": "公理 A1：代价不对称"}}},
            ])
            self.assertEqual(gl.annotate("A1", "docs/spec/design-theory.md"),
                             "A1〔公理 A1：代价不对称〕")
            self.assertEqual(gl.annotate("A1", "docs/guide/x.md"), "A1〔事项〕")

    def test_exact_path_wins_over_wildcard(self):
        """词表承诺「精确路径优先」——通配符排在前面时也该让路。"""
        with tempfile.TemporaryDirectory() as td:
            gl = make_glossary(Path(td), [
                {"token": "A1", "meaning": "事项",
                 "variants": {
                     "docs/spec/*": {"short": "通配项"},
                     "docs/spec/design-theory.md": {"short": "精确项"},
                 }},
            ])
            self.assertEqual(gl.annotate("A1", "docs/spec/design-theory.md"), "A1〔精确项〕")
            self.assertEqual(gl.annotate("A1", "docs/spec/other.md"), "A1〔通配项〕")

    def test_windows_style_rel_is_normalized(self):
        with tempfile.TemporaryDirectory() as td:
            gl = self._gl(td)
            self.assertEqual(gl.annotate("A1", "docs\\spec\\design-theory.md"),
                             "A1〔公理 A1：代价不对称〕")


class DecodeTextTest(unittest.TestCase):
    def test_decode_passes_rel_to_annotate(self):
        with tempfile.TemporaryDirectory() as td:
            gl = make_glossary(Path(td), [
                {"token": "A1", "meaning": "事项",
                 "variants": {"docs/x.md": {"short": "公理 A1：代价不对称"}}},
            ])
            out, _ = rrs.decode_text("见 A1", set(), gl, "docs/x.md")
            self.assertIn("代价不对称", out)


class SplitCodeSpansTest(unittest.TestCase):
    def test_fenced_and_inline_are_code(self):
        segs = rrs.split_code_spans("a `EV` b ```\nEV\n``` c")
        self.assertEqual([is_code for is_code, _ in segs], [False, True, False, True, False])
        self.assertEqual([chunk for is_code, chunk in segs if is_code], ["`EV`", "```\nEV\n```"])

    def test_empty_text(self):
        self.assertEqual(rrs.split_code_spans(""), [])


class UnknownTokensTest(unittest.TestCase):
    def test_registered_token_and_ev_instance_are_not_unknown(self):
        with tempfile.TemporaryDirectory() as td:
            gl = make_glossary(Path(td), [{"token": "EV", "meaning": "证据版本"}])
            self.assertEqual(rrs.unknown_tokens("EV 已登记", gl), set())
            self.assertEqual(rrs.unknown_tokens("EV-2026-001 是实例", gl), set())

    def test_unregistered_token_is_reported(self):
        with tempfile.TemporaryDirectory() as td:
            gl = make_glossary(Path(td), [{"token": "EV", "meaning": "证据版本"}])
            found = {token for token, _family in rrs.unknown_tokens("A2 还在用", gl)}
            self.assertIn("A2", found)


class OutOfScopeTest(unittest.TestCase):
    def test_scope_mismatch_is_reported_except_exempt_paths(self):
        with tempfile.TemporaryDirectory() as td:
            gl = make_glossary(Path(td), [
                {"token": "P1", "meaning": "流程事项", "scope": ["docs/plan/roadmap.md"]}])
            self.assertEqual(rrs.out_of_scope_tokens("P1", "docs/guide/x.md", gl), {"P1"})
            self.assertEqual(rrs.out_of_scope_tokens("P1", "docs/plan/roadmap.md", gl), set())
            # proposals/ 不再是目录级豁免：既有卡片的引用由调用方按行豁免
            # （全量扫描传 extra_exempt，增量扫描不传——只判新增行）。
            self.assertEqual(rrs.out_of_scope_tokens("P1", "proposals/x.md", gl), {"P1"})
            self.assertEqual(
                rrs.out_of_scope_tokens("P1", "proposals/x.md", gl, extra_exempt=("proposals/",)),
                set())

    def test_platform_suffix_is_not_a_scope_violation(self):
        with tempfile.TemporaryDirectory() as td:
            gl = make_glossary(Path(td), [
                {"token": "A2", "meaning": "事项", "scope": ["docs/plan/roadmap.md"]}])
            self.assertEqual(rrs.out_of_scope_tokens("A2-910B", "docs/guide/x.md", gl), set())


class ScanChangedTest(unittest.TestCase):
    """增量扫描：只判相对基线新增的行，命中即非零退出。"""

    def test_changed_lines_reads_added_lines_with_numbers(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "docs").mkdir()
            (root / "docs" / "a.md").write_text("x\n", encoding="utf-8")
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            subprocess.run(["git", "add", "-A"], cwd=root, check=True)
            subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t",
                            "commit", "-qm", "base"], cwd=root, check=True)
            base = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root,
                                  capture_output=True, text=True, check=True,
                                  encoding="utf-8", errors="replace").stdout.strip()
            (root / "docs" / "a.md").write_text("x\nnew line here\n", encoding="utf-8")
            changed = rrs.changed_lines(base, root)
            self.assertIn("docs/a.md", changed)
            # (新行号, 基线行号或 None)：纯插入的行没有基线对应
            self.assertEqual(changed["docs/a.md"], [(2, None)])


class FenceLineSetTest(unittest.TestCase):
    """代码围栏内的行不判——围栏里的代号是命令/字段名（原值）。"""

    def test_fence_marks_opening_closing_and_content(self):
        text = "before\n```yaml\nsignal: T12\n```\nafter\n"
        self.assertEqual(rrs.fence_line_set(text), {2, 3, 4})

    def test_no_fence_marks_nothing(self):
        self.assertEqual(rrs.fence_line_set("a\nb\n"), set())


class PlatformBareTest(unittest.TestCase):
    """平台代号的放行规则：只放行无歧义的两种写法。"""

    def _gl(self, td):
        return make_glossary(Path(td), [
            {"token": "A2", "meaning": "roadmap 事项", "scope": ["docs/plan/roadmap.md"]}])

    def test_model_number_in_parentheses_is_platform(self):
        with tempfile.TemporaryDirectory() as td:
            gl = self._gl(td)
            for txt in ["A2（910B）产品形态", "A2 (910B) 产品形态"]:
                self.assertEqual(rrs.out_of_scope_tokens(txt, "docs/guide/x.md", gl), set())

    def test_hyphen_suffix_is_platform(self):
        with tempfile.TemporaryDirectory() as td:
            gl = self._gl(td)
            self.assertEqual(rrs.out_of_scope_tokens("A2-910B", "docs/guide/x.md", gl), set())

    def test_bare_and_chinese_followed_forms_still_reported(self):
        """裸 A2 与「后接中文」形式与 roadmap 事项同形，放行会漏——仍要报。"""
        with tempfile.TemporaryDirectory() as td:
            gl = self._gl(td)
            self.assertEqual(rrs.out_of_scope_tokens("A2", "docs/guide/x.md", gl), {"A2"})
            self.assertEqual(
                rrs.out_of_scope_tokens("A2 加载协议子流", "docs/guide/x.md", gl), {"A2"})


class ScanChangedHitTest(unittest.TestCase):
    """增量扫描的两条主路径：命中即红、围栏内不报。"""

    def _repo(self, td, content):
        root = Path(td)
        (root / "docs").mkdir()
        (root / "docs" / "a.md").write_text(content, encoding="utf-8")
        make_glossary(root, [{"token": "P1", "meaning": "流程事项",
                              "scope": ["docs/plan/roadmap.md"]}])
        subprocess.run(["git", "init", "-q"], cwd=root, check=True)
        subprocess.run(["git", "add", "-A"], cwd=root, check=True)
        subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t",
                        "commit", "-qm", "base"], cwd=root, check=True)
        base = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root,
                              capture_output=True, text=True, check=True,
                              encoding="utf-8", errors="replace").stdout.strip()
        return root, base

    def test_out_of_scope_hit_returns_nonzero(self):
        with tempfile.TemporaryDirectory() as td:
            root, base = self._repo(td, "x\n")
            (root / "docs" / "a.md").write_text("x\n新行写了 P1\n", encoding="utf-8")
            code = rrs.cmd_scan_changed(base, ["docs"], root)
            self.assertEqual(code, 1)

    def test_unregistered_known_family_returns_nonzero(self):
        """未登记的**已知族**代号要报（先登记再使用）——T12 这类触发信号族。"""
        with tempfile.TemporaryDirectory() as td:
            root, base = self._repo(td, "x\n")
            (root / "docs" / "a.md").write_text("x\n新行用了 T12\n", encoding="utf-8")
            code = rrs.cmd_scan_changed(base, ["docs"], root)
            self.assertEqual(code, 1)

    def test_unknown_prefix_family_is_not_detected(self):
        """**已知局限**：识别面只覆盖 FAMILY_PATTERNS 列出的族。

        全新前缀（ZQ9 这类）不在其列，"未登记代号"的检查看不见它们——
        写代码的人若引入新族，门不会提醒登记。通用兜底规则试过，误伤 185 处
        （FP8、TP8、W35、R6 这类技术术语与周次编号），不能进 CI。
        这里如实钉住当前行为：这类短码不报。
        """
        with tempfile.TemporaryDirectory() as td:
            root, base = self._repo(td, "x\n")
            (root / "docs" / "a.md").write_text("x\n新行用了 ZQ9\n", encoding="utf-8")
            code = rrs.cmd_scan_changed(base, ["docs"], root)
            self.assertEqual(code, 0)

    def test_inserted_line_has_no_baseline_counterpart(self):
        """插入的行没有基线对应——输出不能说"改动前就有"（那是相反的结论）。"""
        import io
        import contextlib
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "docs").mkdir()
            (root / "docs" / "a.md").write_text(
                "第一行。\n第二行。\n第三行。\n", encoding="utf-8")
            make_glossary(root, [{"token": "P1", "meaning": "流程事项",
                                  "scope": ["docs/plan/roadmap.md"]}])
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            subprocess.run(["git", "add", "-A"], cwd=root, check=True)
            subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t",
                            "commit", "-qm", "base"], cwd=root, check=True)
            base = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root,
                                  capture_output=True, text=True, check=True,
                                  encoding="utf-8", errors="replace").stdout.strip()
            # 在中间插入一行新违规
            (root / "docs" / "a.md").write_text(
                "第一行。\n插入在中间：提到 P1 流程事项。\n第二行。\n第三行。\n",
                encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = rrs.cmd_scan_changed(base, ["docs"], root)
            out = buf.getvalue()
            self.assertEqual(code, 1)
            self.assertIn("本次新增的行", out)
            self.assertNotIn("改动前就有这个字面", out)

    def test_hit_output_shows_the_line_before_the_change(self):
        """门按整行判定：改动前就带着违规代号的行，改它也会命中。

        命中输出必须带上改动前的那一行——否则贡献者只能去改历史行（等于篡改档案）。
        """
        import io
        import contextlib
        with tempfile.TemporaryDirectory() as td:
            root, base = self._repo(td, "x\n")
            (root / "docs" / "a.md").write_text(
                "x\nP1 存量越界引用。\n", encoding="utf-8")
            # 把它提交进基线，再改成"加半句无关文字"
            subprocess.run(["git", "-C", str(root), "add", "-A"], check=True)
            subprocess.run(["git", "-C", str(root), "-c", "user.email=t@t",
                            "-c", "user.name=t", "commit", "-qm", "debt"],
                           check=True)
            base = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"],
                                  capture_output=True, text=True, check=True,
                                  encoding="utf-8", errors="replace").stdout.strip()
            (root / "docs" / "a.md").write_text(
                "x\nP1 存量越界引用。另外补一句说明。\n", encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = rrs.cmd_scan_changed(base, ["docs"], root)
            out = buf.getvalue()
            self.assertEqual(code, 1)
            self.assertIn("改动前", out)
            self.assertIn("P1 存量越界引用。", out)

    def test_unregistered_code_baseline_judgement_is_correct(self):
        """未登记代号：基线那行也有它 → 说"本来就有"，不是恒判"本次引入"。"""
        import io
        import contextlib
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "docs").mkdir()
            (root / "docs" / "a.md").write_text(
                "这一行提到 T13，需要关注。\n", encoding="utf-8")
            make_glossary(root, [{"token": "P1", "meaning": "流程事项",
                                  "scope": ["docs/plan/roadmap.md"]}])
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            subprocess.run(["git", "add", "-A"], cwd=root, check=True)
            subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t",
                            "commit", "-qm", "base"], cwd=root, check=True)
            base = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root,
                                  capture_output=True, text=True, check=True,
                                  encoding="utf-8", errors="replace").stdout.strip()
            (root / "docs" / "a.md").write_text(
                "这一行提到 T13，需要关注。再补一句。\n", encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = rrs.cmd_scan_changed(base, ["docs"], root)
            out = buf.getvalue()
            self.assertEqual(code, 1)
            self.assertIn("本来就有", out)
            self.assertNotIn("是本次改动引入的", out)

    def test_baseline_legal_platform_usage_is_not_treated_as_existing(self):
        """基线那行是合法平台写法（A2-910B / 代码里的 `A2`）→ 不算"本来就有"。"""
        import io
        import contextlib
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "docs").mkdir()
            (root / "docs" / "a.md").write_text(
                "第一行。\n第三行写 `A2` 在代码里。\n", encoding="utf-8")
            make_glossary(root, [{"token": "A2", "meaning": "roadmap 事项",
                                  "scope": ["docs/plan/roadmap.md"]}])
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            subprocess.run(["git", "add", "-A"], cwd=root, check=True)
            subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t",
                            "commit", "-qm", "base"], cwd=root, check=True)
            base = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root,
                                  capture_output=True, text=True, check=True,
                                  encoding="utf-8", errors="replace").stdout.strip()
            (root / "docs" / "a.md").write_text(
                "第一行。\n现在裸写 A2 了。\n", encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = rrs.cmd_scan_changed(base, ["docs"], root)
            out = buf.getvalue()
            self.assertEqual(code, 1)
            self.assertIn("是本次改动引入的", out)

    def test_code_fence_content_not_reported(self):
        with tempfile.TemporaryDirectory() as td:
            root, base = self._repo(td, "x\n")
            (root / "docs" / "a.md").write_text(
                "x\n" + chr(96) * 3 + "yaml\nsignal: P1\n" + chr(96) * 3 + "\n",
                encoding="utf-8")
            code = rrs.cmd_scan_changed(base, ["docs"], root)
            self.assertEqual(code, 0)

    def test_tail_hit_reported_when_later_changed_file_is_shorter(self):
        """命中行在被扫文件的最后一行、后面还有更短的改动文件时不能崩。

        命中输出在逐文件循环之后统一打印；此前输出行借用了循环尾部残留的
        file_lines——它指向**最后一个**被扫文件。前面文件在文件尾命中、
        后面文件更短时，按行号索引就越界，抛 IndexError，整条门崩掉。
        """
        import io
        import contextlib
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "docs").mkdir()
            (root / "docs" / "a.md").write_text("x\n", encoding="utf-8")
            (root / "docs" / "b.md").write_text("x\n", encoding="utf-8")
            make_glossary(root, [{"token": "P1", "meaning": "流程事项",
                                  "scope": ["docs/plan/roadmap.md"]}])
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            subprocess.run(["git", "add", "-A"], cwd=root, check=True)
            subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t",
                            "commit", "-qm", "base"], cwd=root, check=True)
            base = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root,
                                  capture_output=True, text=True, check=True,
                                  encoding="utf-8", errors="replace").stdout.strip()
            # a.md：命中行在文件尾（最后一行）；b.md：也改了、无命中、更短。
            # expand_paths 按字典序展开，a.md 先扫、b.md 最后扫。
            (root / "docs" / "a.md").write_text("x\ny\n尾行提到 P1\n", encoding="utf-8")
            (root / "docs" / "b.md").write_text("z\n", encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = rrs.cmd_scan_changed(base, ["docs"], root)
            out = buf.getvalue()
            self.assertEqual(code, 1)
            self.assertIn("docs/a.md:3", out)
            self.assertIn("尾行提到 P1", out)

    def test_hit_uses_its_own_baseline_counterpart(self):
        """"改动前"的对应行按命中文件自己的基线行号取，不借用别的文件残留的 src。

        与上一条同根：src 也是循环尾部残留变量。最后一个被扫文件更长时
        上一条不崩，但基线行号取错——a.md 的命中去 b.md 的基线行号里找
        "改动前"，找不到就少打判定行，"本来就有"的结论丢失。
        """
        import io
        import contextlib
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "docs").mkdir()
            # a.md 基线 2 行，第 2 行带存量越界引用；b.md 基线 5 行
            (root / "docs" / "a.md").write_text("x\nP1 存量越界引用。\n", encoding="utf-8")
            (root / "docs" / "b.md").write_text("b1\nb2\nb3\nb4\nb5\n", encoding="utf-8")
            make_glossary(root, [{"token": "P1", "meaning": "流程事项",
                                  "scope": ["docs/plan/roadmap.md"]}])
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)
            subprocess.run(["git", "add", "-A"], cwd=root, check=True)
            subprocess.run(["git", "-c", "user.email=t@t", "-c", "user.name=t",
                            "commit", "-qm", "base"], cwd=root, check=True)
            base = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root,
                                  capture_output=True, text=True, check=True,
                                  encoding="utf-8", errors="replace").stdout.strip()
            # a.md：改第 2 行（基线对应行号 2，改前那行也会命中）；b.md：整文件替换、无命中
            (root / "docs" / "a.md").write_text(
                "x\nP1 存量越界引用。另外补一句。\n", encoding="utf-8")
            (root / "docs" / "b.md").write_text("n1\nn2\nn3\nn4\nn5\n", encoding="utf-8")
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                code = rrs.cmd_scan_changed(base, ["docs"], root)
            out = buf.getvalue()
            self.assertEqual(code, 1)
            self.assertIn("本来就有", out)
            self.assertNotIn("是本次改动引入的", out)


class ScopeWildcardTest(unittest.TestCase):
    """scope 的尾部通配：词表里写了通配就得真生效。"""

    def _gl(self, td):
        return make_glossary(Path(td), [
            {"token": "E1", "meaning": "演练断言", "scope": ["proposals/**"]},
            {"token": "P1", "meaning": "流程事项", "scope": ["docs/plan/roadmap.md"]},
        ])

    def test_double_star_matches_whole_subtree(self):
        with tempfile.TemporaryDirectory() as td:
            gl = self._gl(td)
            self.assertFalse(gl.out_of_scope("E1", "proposals/ideas/EV-2026-001.yaml"))
            self.assertFalse(gl.out_of_scope("E1", "proposals/x.md"))

    def test_outside_subtree_is_still_out_of_scope(self):
        with tempfile.TemporaryDirectory() as td:
            gl = self._gl(td)
            self.assertTrue(gl.out_of_scope("E1", "docs/guide/x.md"))
            self.assertTrue(gl.out_of_scope("P1", "docs/guide/x.md"))

    def test_star_alone_means_any_file(self):
        with tempfile.TemporaryDirectory() as td:
            gl = make_glossary(Path(td), [{"token": "T9", "meaning": "信号", "scope": ["*"]}])
            self.assertFalse(gl.out_of_scope("T9", "anywhere/at/all.md"))


class RehearsalAssertionTest(unittest.TestCase):
    """E1–E5、E8 在演练脚本里是断言段，在 roadmap 里是事项——按文件消歧。"""

    def test_variant_in_rehearsal_script(self):
        with tempfile.TemporaryDirectory() as td:
            gl = make_glossary(Path(td), [
                {"token": "E1", "meaning": "roadmap 事项",
                 "variants": {"scripts/rehearse_evolve_loop.py": {"short": "演练断言 E1：取数入口"}}},
            ])
            self.assertEqual(gl.annotate("E1", "scripts/rehearse_evolve_loop.py"),
                             "E1〔演练断言 E1：取数入口〕")
            self.assertEqual(gl.annotate("E1", "docs/plan/roadmap.md"), "E1〔roadmap 事项〕")


class ExpandPathsYamlTest(unittest.TestCase):
    def test_directory_expands_yaml_too(self):
        """EV 卡是 .yaml：只扫 .md 会漏掉 proposals/ideas/ 下的全部卡片。"""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "proposals" / "ideas").mkdir(parents=True)
            (root / "proposals" / "ideas" / "EV-2026-001.yaml").write_text("a", encoding="utf-8")
            (root / "proposals" / "x.md").write_text("b", encoding="utf-8")
            out = rrs.expand_paths(["proposals"], root)
            self.assertIn("proposals/ideas/EV-2026-001.yaml", out)
            self.assertIn("proposals/x.md", out)


class ScanChangedFailClosedTest(unittest.TestCase):
    def test_missing_base_fails_closed(self):
        """取不到基线就退出非零——退化成只报不红的全量扫描是最坏的失败形态。"""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "docs").mkdir()
            (root / "docs" / "a.md").write_text("x\n", encoding="utf-8")
            make_glossary(root, [{"token": "EV", "meaning": "证据版本"}])
            code = rrs.cmd_scan_changed("no-such-base-xyz", ["docs"], root)
            self.assertEqual(code, 1)

class ExpandPathsTest(unittest.TestCase):
    def test_directory_expands_to_posix_relative_markdown(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "docs").mkdir()
            (root / "docs" / "b.md").write_text("b", encoding="utf-8")
            (root / "docs" / "a.md").write_text("a", encoding="utf-8")
            (root / "docs" / "skip.txt").write_text("x", encoding="utf-8")
            out = rrs.expand_paths(["docs"], root)
            self.assertEqual(out, ["docs/a.md", "docs/b.md"])

    def test_file_path_is_normalized(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(rrs.expand_paths(["docs\\x.md"], Path(td)), ["docs/x.md"])


if __name__ == "__main__":
    unittest.main()
