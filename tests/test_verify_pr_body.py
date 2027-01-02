"""verify_pr_body 的门与护栏：模板结构、本机路径拦截、禁用词、内部代号、标题、长度、段长与破折号 WARN、--strict-style。

为什么值得单测：这是 pr-template CI 每个 PR 都跑的门，三类回归都会静默失效——
模板锚点改坏则所有 PR 一起变红；路径形态写宽会把规则讨论误拦（外部贡献者受挫）、
写窄则真实泄漏放行；禁用词词表改动要保证「收题面」一类复合词不子串误伤。
"""

import contextlib
import io
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import verify_pr_body as vpb  # noqa: E402

TEMPLATE_DIR = ROOT / ".github" / "PULL_REQUEST_TEMPLATE"

# 最小合法 methodology 正文：正反例的共同底座（识别 + 必含区块都能过）
MINIMAL_BODY = """## 背景与动机

- 触发：评审反馈第一屏读不出动机
- 不做的代价：评审要打开全文才能判断
- 做完的变化：第一屏可判定

## 变更内容

- 对象：脚本

## 设计原则

- 本变更服务哪条设计原则：不新增

## 回归测试

- 无对照：纯文档改动

## 影响与风险

- 回退：revert 本 PR 即可
"""

# 新版 methodology 正文：3 节自然结构（与旧 5 节并存）
NEW_MINIMAL_BODY = """## 背景与改动

评审第一屏读不出改动目的，这次把模板压成三节并补上标题校验。

## 审阅提示

先看 scripts/verify_pr_body.py；这次没改知识类模板的业务区块。

## 验证

python3 scripts/verify_pr_body.py --self-check 通过。
"""


def run(text: str, strict: bool = False, title=None):
    lines, code = vpb.verify_body(text, strict_style=strict, title=title)
    return "\n".join(lines), code


class TemplateStructureTest(unittest.TestCase):
    def test_all_five_templates_pass_verification(self):
        for name in vpb.TEMPLATE_NAMES:
            with self.subTest(name=name):
                text = (TEMPLATE_DIR / f"{name}.md").read_text(encoding="utf-8")
                self.assertEqual(vpb.detect_template(text), name)
                out, code = run(text, strict=True)
                self.assertEqual(code, 0, out)
                self.assertIn("关键区块齐全", out)

    def test_required_sections_and_aliases_unchanged(self):
        # 向后兼容的锚点：在途 PR 与旧 body 依赖这三张表，改坏即全量变红
        self.assertEqual(vpb.REQUIRED_SECTIONS, {
            "knowledge_intake": ["背景与动机", "初筛结论", "脱敏自查", "完整性"],
            "knowledge_modification": ["背景与动机", "触发条件", "变更依据", "双签", "影响与回退"],
            "reference": ["背景与动机", "变更类型", "词条清单", "来源与验证状态", "查重与归类"],
            "methodology": ["背景与动机", "变更内容", "设计原则", "回归测试", "影响与风险"],
            "structure": ["背景与动机", "变更类型", "依据", "迁移检查单", "双签"],
        })
        self.assertEqual(vpb.SECTION_ALIASES, {
            "初筛结论": "预分诊结论",
            "触发条件": "触发条款",
            "设计原则": "原则追溯",
            "回归测试": "回归检查",
            "影响与风险": "影响面与合入风险",
            "查重与归类": "聚类检查",
            "迁移检查单": "迁移完整性检查单",
        })
        self.assertEqual(vpb.TEMPLATE_HINTS, {
            "knowledge_intake": ["初筛结论", "预分诊结论", "new_pattern", "covered_by", "variant_of"],
            "knowledge_modification": ["触发条件", "触发条款", "变更依据", "双签"],
            "reference": ["词条清单", "查重与归类", "聚类检查", "来源与验证状态"],
            "methodology": ["设计原则", "原则追溯", "回归测试", "回归检查", "影响与风险", "影响面",
                            "背景与改动", "审阅提示"],
            "structure": ["迁移检查单", "迁移完整性检查单", "路由与结构", "triage-tree"],
        })

    def test_alternate_methodology_sections_accept_new_and_old(self):
        self.assertEqual(vpb.ALTERNATE_REQUIRED_SECTIONS, {
            "methodology": ["背景与改动", "审阅提示", "验证"],
        })
        for label, body in (("旧 5 节", MINIMAL_BODY), ("新 3 节", NEW_MINIMAL_BODY)):
            with self.subTest(body=label):
                self.assertEqual(vpb.detect_template(body), "methodology")
                out, code = run(body, strict=True)
                self.assertEqual(code, 0, out)
                self.assertIn("关键区块齐全", out)

    def test_missing_new_methodology_section_reports_new_anchor(self):
        body = "\n".join(l for l in NEW_MINIMAL_BODY.splitlines() if l != "## 审阅提示")
        out, code = run(body)
        self.assertEqual(code, 1)
        self.assertIn("审阅提示", out)

    def test_missing_first_section_fails_with_pointer(self):
        body = "\n".join(l for l in MINIMAL_BODY.splitlines() if l != "## 背景与动机")
        out, code = run(body)
        self.assertEqual(code, 1)
        self.assertIn("背景与动机", out)

    def test_alias_section_name_still_accepted(self):
        body = (
            "## 背景与动机\n- 触发：旧 PR\n\n## 预分诊结论\n- 分类：new_pattern\n\n"
            "## 脱敏自查\n- [ ] 无\n\n## 完整性\n- [ ] 无\n"
        )
        self.assertEqual(vpb.detect_template(body), "knowledge_intake")
        _, code = run(body)
        self.assertEqual(code, 0)

    def test_empty_body_fails(self):
        out, code = run("   \n")
        self.assertEqual(code, 1)
        self.assertIn("为空", out)

    def test_unrecognized_body_fails(self):
        out, code = run("随手写的说明，没有模板结构。")
        self.assertEqual(code, 1)
        self.assertIn("未识别出 PR 模板", out)


class LocalPathGuardTest(unittest.TestCase):
    def test_local_path_forms_are_blocked(self):
        fragments = {
            "/Users/<名>/": "日志在 /Users/alice/work/logs/app.log，已裁剪后贴进对话",
            "/home/<名>/": "输出落在 /home/deploy/logs/run.out",
            "C:\\Users\\<名>\\": "缓冲写在 C:\\Users\\alice\\AppData\\Local\\tmp",
            "/.orca/": "会话记录在 /.orca/bots/x 下",
            "proposals/tasks/": "任务记录在 proposals/tasks/2027-01-01.md",
        }
        for label, fragment in fragments.items():
            with self.subTest(path=label):
                out, code = run(MINIMAL_BODY + "\n" + fragment + "\n")
                self.assertEqual(code, 1, out)
                self.assertIn("本机路径", out)

    def test_path_in_inline_code_is_still_blocked(self):
        out, code = run(MINIMAL_BODY + "\n- 任务记录在 `proposals/tasks/2027-01-01.md`\n")
        self.assertEqual(code, 1, out)
        self.assertIn("本机路径", out)

    def test_rule_discussion_is_not_blocked(self):
        for fragment in (
            "- 本机路径不要写进正文，写仓库内相对路径。",
            "- 不要写 /Users 开头的路径，也不要写以 /.orca 打头的目录。",
            "- 记录用 `python3 scripts/shared_dir.py proposals-tasks` 取，不进 git。",
        ):
            with self.subTest(fragment=fragment):
                out, code = run(MINIMAL_BODY + "\n" + fragment + "\n")
                self.assertEqual(code, 0, out)


class BannedWordGuardTest(unittest.TestCase):
    WARN_BODY = MINIMAL_BODY + "\n- 改前用夹具 11 个，改后统一叫固定回归样例\n"

    def test_banned_word_warns_but_passes_by_default(self):
        out, code = run(self.WARN_BODY)
        self.assertEqual(code, 0, out)
        self.assertIn("[WARN]", out)
        self.assertIn("夹具", out)
        self.assertIn("固定回归样例", out)  # 建议替换的词出现在输出里

    def test_strict_style_fails_on_banned_word(self):
        out, code = run(self.WARN_BODY, strict=True)
        self.assertEqual(code, 1, out)
        self.assertIn("[WARN]", out)

    def test_word_list_size_and_error_prone_substring(self):
        # 32 个禁用词 = 原 21 个 + 本仓高频公文/AI 味词；「收题」不进表，防「收题面」子串误报
        self.assertEqual(len(vpb.BANNED_WORDS), 32)
        self.assertNotIn("收题", vpb.BANNED_WORDS)
        out, code = run(MINIMAL_BODY + "\n- 从 stdin 收题面原文再解析。\n", strict=True)
        self.assertEqual(code, 0, out)
        self.assertNotIn("[WARN]", out)

    def test_new_banned_words_warn_and_fail_strict(self):
        for word in ("钉住", "翻转", "闭环", "落盘", "透传", "基元", "入队",
                     "心智负担", "机械配套", "原样搬出", "失去区分力"):
            with self.subTest(word=word):
                body = MINIMAL_BODY + f"\n- 这里写了{word}这个说法。\n"
                out, code = run(body)
                self.assertEqual(code, 0, out)
                self.assertIn("[WARN]", out)
                self.assertIn(word, out)
                _, code_strict = run(body, strict=True)
                self.assertEqual(code_strict, 1, out)

    def test_compound_word_not_misreported(self):
        out, code = run(MINIMAL_BODY + "\n- 请求先进入队列，再解析收题面原文。\n", strict=True)
        self.assertEqual(code, 0, out)
        self.assertNotIn("[WARN]", out)

    def test_banned_word_inside_fence_or_inline_code_is_skipped(self):
        fenced = MINIMAL_BODY + "\n```\n固定样例目录 eval/golden/*.fixture.yaml（夹具清单）\n```\n"
        out, code = run(fenced, strict=True)
        self.assertEqual(code, 0, out)
        self.assertNotIn("[WARN]", out)
        inline = MINIMAL_BODY + "\n- 词表原文：`夹具 → 固定回归样例`\n"
        out, code = run(inline, strict=True)
        self.assertEqual(code, 0, out)
        self.assertNotIn("[WARN]", out)
        new_fenced = MINIMAL_BODY + "\n```\n结果落盘，P0 与 B1 都要处理\n```\n"
        out, code = run(new_fenced, strict=True)
        self.assertEqual(code, 0, out)
        self.assertNotIn("[WARN]", out)
        new_inline = MINIMAL_BODY + "\n- 词表原文：`落盘 → 写入文件`，规则 `B1`\n"
        out, code = run(new_inline, strict=True)
        self.assertEqual(code, 0, out)
        self.assertNotIn("[WARN]", out)

    def test_clean_body_stays_clean_under_strict(self):
        out, code = run(MINIMAL_BODY, strict=True)
        self.assertEqual(code, 0, out)
        self.assertNotIn("[WARN]", out)


class InternalCodenameGuardTest(unittest.TestCase):
    def test_codenames_warn_by_default_and_fail_strict(self):
        fragments = {
            "B1": "\n- 先做 B1 的实现。\n",
            "B2": "\n- 先做B2的实现。\n",
            "B3": "\n- 先做 B3 的实现。\n",
            "P0": "\n- 处理 P0 的关键项。\n",
            "P12": "\n- 按 P12 的方案落地。\n",
            "档 A": "\n- 这是档 A 的改动。\n",
            "档A": "\n- 这是档A的改动。\n",
            "批次 1": "\n- 批次 1 再加一项检查。\n",
            "Top 1": "\n- Top 1 风险项先处理。\n",
        }
        for label, fragment in fragments.items():
            with self.subTest(codename=label):
                out, code = run(MINIMAL_BODY + fragment)
                self.assertEqual(code, 0, out)
                self.assertIn("[WARN]", out)
                self.assertIn("内部代号", out)
                _, code_strict = run(MINIMAL_BODY + fragment, strict=True)
                self.assertEqual(code_strict, 1, out)

    def test_non_codenames_do_not_warn(self):
        for text in ("B4", "B12", "AB1C", "P13", "P90", "档位", "批次", "文档 A", "A 档案"):
            with self.subTest(text=text):
                body = MINIMAL_BODY + f"\n- 说明 {text} 这项。\n"
                out, code = run(body, strict=True)
                self.assertEqual(code, 0, out)
                self.assertNotIn("[WARN]", out)

    def test_codenames_in_fence_or_inline_code_are_skipped(self):
        fenced = MINIMAL_BODY + "\n```\nB1 P0 批次 1\n```\n"
        out, code = run(fenced, strict=True)
        self.assertEqual(code, 0, out)
        self.assertNotIn("[WARN]", out)
        inline = MINIMAL_BODY + "\n- 规则里的 `B1` 与 `P0` 是原值。\n"
        out, code = run(inline, strict=True)
        self.assertEqual(code, 0, out)
        self.assertNotIn("[WARN]", out)


class TitleGuardTest(unittest.TestCase):
    GOOD_TITLE = "fix(eval): 诊断超时没输出时改用生成的报告文件"

    def test_short_plain_title_passes_even_under_strict(self):
        out, code = run(NEW_MINIMAL_BODY, strict=True, title=self.GOOD_TITLE)
        self.assertEqual(code, 0, out)
        self.assertNotIn("[WARN]", out)

    def test_bad_titles_warn_by_default_and_fail_strict(self):
        bad_titles = {
            "超过 35 字": "feat(scope): " + "长" * 36,
            "含 + 拼接": "feat(scope): 新增 A + B 两项检查",
            "含内部代号": "feat(scope): 处理 P0 的问题",
            "含 2 个顿号": "feat(scope): 新增甲、乙、丙三项检查",
        }
        for label, title in bad_titles.items():
            with self.subTest(case=label):
                out, code = run(NEW_MINIMAL_BODY, title=title)
                self.assertEqual(code, 0, out)
                self.assertIn("[WARN]", out)
                self.assertIn("PR 标题风格", out)
                out_strict, code_strict = run(NEW_MINIMAL_BODY, strict=True, title=title)
                self.assertEqual(code_strict, 1, out_strict)

    def test_title_length_boundary_after_prefix_is_35(self):
        out, code = run(NEW_MINIMAL_BODY, strict=True, title="feat(scope): " + "长" * 35)
        self.assertEqual(code, 0, out)
        self.assertNotIn("[WARN]", out)
        out, code = run(NEW_MINIMAL_BODY, strict=True, title="feat(scope): " + "长" * 36)
        self.assertEqual(code, 1, out)
        self.assertIn("超过 35 字", out)


class ProseLengthAndDashGuardTest(unittest.TestCase):
    def test_long_prose_warns_by_default_and_fails_strict(self):
        body = MINIMAL_BODY + "\n" + "甲" * 2100 + "\n"
        out, code = run(body)
        self.assertEqual(code, 0, out)
        self.assertIn("[WARN]", out)
        self.assertIn("2,000 字", out)
        _, code_strict = run(body, strict=True)
        self.assertEqual(code_strict, 1, out)

    def test_details_table_and_code_fence_are_excluded_from_prose_count(self):
        bulky = (
            "<details>\n<summary>折叠输出</summary>\n\n" + "乙" * 2500 + "\n</details>\n\n"
            + "| 项 | 值 |\n|---|---|\n| 表格 | " + "丙" * 2500 + " |\n\n"
            + "```\n" + "丁" * 2500 + "\n```\n"
        )
        body = MINIMAL_BODY + "\n" + bulky
        out, code = run(body, strict=True)
        self.assertEqual(code, 0, out)
        self.assertNotIn("[WARN]", out)

    def test_more_than_three_em_dashes_warns_and_fails_strict(self):
        body = MINIMAL_BODY + "\n- 甲——乙——丙——丁——戊\n"
        out, code = run(body)
        self.assertEqual(code, 0, out)
        self.assertIn("[WARN]", out)
        self.assertIn("破折号", out)
        _, code_strict = run(body, strict=True)
        self.assertEqual(code_strict, 1, out)

    def test_three_em_dashes_pass_even_under_strict(self):
        body = MINIMAL_BODY + "\n- 甲——乙——丙——丁，这里还能通过。\n"
        out, code = run(body, strict=True)
        self.assertEqual(code, 0, out)
        self.assertNotIn("[WARN]", out)


class ParagraphLengthGuardTest(unittest.TestCase):
    def test_220_char_paragraph_passes_and_221_warns(self):
        body_220 = MINIMAL_BODY + "\n" + "甲" * 220 + "\n"
        out, code = run(body_220, strict=True)
        self.assertEqual(code, 0, out)
        self.assertNotIn("[WARN]", out)
        body_221 = MINIMAL_BODY + "\n" + "甲" * 221 + "\n"
        out, code = run(body_221)
        self.assertEqual(code, 0, out)
        self.assertIn("[WARN]", out)
        self.assertIn("普通散文段", out)
        self.assertIn("221 字", out)
        out_strict, code_strict = run(body_221, strict=True)
        self.assertEqual(code_strict, 1, out_strict)

    def test_consecutive_plain_lines_join_into_one_paragraph(self):
        body_220 = MINIMAL_BODY + "\n" + "甲" * 110 + "\n" + "乙" * 110 + "\n"
        out, code = run(body_220, strict=True)
        self.assertEqual(code, 0, out)
        self.assertNotIn("[WARN]", out)
        body_221 = MINIMAL_BODY + "\n" + "甲" * 111 + "\n" + "乙" * 110 + "\n"
        out, code = run(body_221, strict=True)
        self.assertEqual(code, 1, out)
        self.assertIn("普通散文段", out)

    def test_long_list_item_quote_heading_and_table_are_exempt(self):
        long = "甲" * 260
        blocks = {
            "列表项": "- " + long,
            "有序列表项": "1. " + long,
            "引用行": "> " + long,
            "标题行": "### " + long,
            "表格行": "| " + long + " |",
        }
        for label, block in blocks.items():
            with self.subTest(kind=label):
                body = MINIMAL_BODY + "\n" + block + "\n"
                out, code = run(body, strict=True)
                self.assertEqual(code, 0, out)
                self.assertNotIn("[WARN]", out)

    def test_long_paragraph_inside_details_comment_or_fence_is_exempt(self):
        long = "甲" * 260
        blocks = {
            "折叠块": "<details>\n<summary>长段</summary>\n\n" + long + "\n</details>",
            "HTML 注释": "<!--\n" + long + "\n-->",
            "代码围栏": "```\n" + long + "\n```",
        }
        for label, block in blocks.items():
            with self.subTest(kind=label):
                body = MINIMAL_BODY + "\n" + block + "\n"
                out, code = run(body, strict=True)
                self.assertEqual(code, 0, out)
                self.assertNotIn("[WARN]", out)

    def test_inline_code_is_not_counted_in_paragraph_length(self):
        body = MINIMAL_BODY + "\n" + "甲" * 215 + "`" + "x" * 80 + "`" + "\n"
        out, code = run(body, strict=True)
        self.assertEqual(code, 0, out)
        self.assertNotIn("[WARN]", out)


class SelfCheckTest(unittest.TestCase):
    def test_self_check_runs_green(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = vpb.run_self_check()
        self.assertEqual(code, 0, buf.getvalue())
        self.assertIn("自检全部通过", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
