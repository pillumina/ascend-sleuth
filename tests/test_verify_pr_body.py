"""verify_pr_body 的门与护栏：模板结构、本机路径拦截、禁用词 WARN、--strict-style。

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


def run(text: str, strict: bool = False):
    lines, code = vpb.verify_body(text, strict_style=strict)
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
            "methodology": ["设计原则", "原则追溯", "回归测试", "回归检查", "影响与风险", "影响面"],
            "structure": ["迁移检查单", "迁移完整性检查单", "路由与结构", "triage-tree"],
        })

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
        # 21 个高确定性禁用词 = terminology.md §3.1 去掉「收题」（复合词「收题面」子串误报）
        self.assertEqual(len(vpb.BANNED_WORDS), 21)
        self.assertNotIn("收题", vpb.BANNED_WORDS)
        out, code = run(MINIMAL_BODY + "\n- 从 stdin 收题面原文再解析。\n", strict=True)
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

    def test_clean_body_stays_clean_under_strict(self):
        out, code = run(MINIMAL_BODY, strict=True)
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
