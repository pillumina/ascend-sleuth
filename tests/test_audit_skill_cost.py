"""audit_skill_cost 的 references 统计口径：必须递归，目录不算文件。

为什么值得单测：按需面与重复面此前用非递归 glob 列 references/，diagnose 的
references/steps/ 整层被漏算——审计数字虚低且不报错，「skill 改重了」的信号被吞。
这里钉三件事：①临时目录里嵌套子目录的文件计入字节数与文件数（目录本身不算文件）；
②字节→token 换算按 BYTES_PER_TOKEN 一把尺；③全仓一致性：脚本逐 skill 的 ref 统计
与 rglob 递归实算一致，防止再引入非递归 glob。
"""

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import audit_skill_cost as A  # noqa: E402


def write_skill(root, name, refs):
    """造一个最小 skill：SKILL.md 带 frontmatter，refs 是 {相对路径: 内容}。

    用 write_bytes 写样例，绕开 write_text 的平台换行转换，字节数才能与断言对上。
    """
    skill_dir = root / "skills" / name
    skill_dir.mkdir(parents=True)
    fm = f"---\nname: {name}\ndescription: {name} 的描述\n---\n\n正文，无强制词。\n"
    (skill_dir / "SKILL.md").write_bytes(fm.encode("utf-8"))
    for rel, content in refs.items():
        p = skill_dir / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content.encode("utf-8"))


class RecursiveRefsTest(unittest.TestCase):
    """按需面：嵌套子目录的引用文件计入文件数与字节数，换算按同一把尺。"""

    def test_nested_ref_files_are_counted(self):
        refs = {
            "references/top.md": "a" * 100,
            "references/steps/one.md": "b" * 200,
            "references/steps/deep/two.md": "c" * 50 + "\n" + "这一行必须递归计入。",
        }
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            write_skill(root, "demo", refs)
            # 目录不该算文件：空子目录不进「N 文件」一列。
            (root / "skills" / "demo" / "references" / "empty_dir").mkdir()

            (row,) = A.skill_rows(root)

        self.assertEqual(row["refs"], 3)
        self.assertEqual(row["ref_bytes"], 100 + 200 + 81)
        self.assertEqual(row["modal"], 1, "嵌套文件被读进语料后，强制词才会被数到")
        ondemand = row["body_bytes"] + row["ref_bytes"]
        self.assertEqual(A.tok(ondemand), round(ondemand / A.BYTES_PER_TOKEN))
        self.assertEqual(A.tok(row["ref_bytes"]), round(row["ref_bytes"] / A.BYTES_PER_TOKEN))


class RepoConsistencyTest(unittest.TestCase):
    """全仓一致性：脚本逐 skill 的 ref 统计 == rglob 递归实算（真实仓库上跑）。"""

    def test_repo_ref_stats_match_rglob(self):
        rows = A.skill_rows(ROOT)
        self.assertTrue(rows, "仓库里应当能枚举出 skill")

        total_by_rows = 0
        for r in rows:
            refs_dir = ROOT / Path(r["path"]).parent / "references"
            # 脚本用 glob 模块，隐藏文件不计；实算口径对齐它，而不是 rglob 的全收。
            expected = (
                sorted(p for p in refs_dir.rglob("*")
                       if p.is_file() and not p.name.startswith("."))
                if refs_dir.is_dir() else []
            )
            self.assertEqual(r["refs"], len(expected), msg=r["skill"])
            self.assertEqual(r["ref_bytes"], sum(p.stat().st_size for p in expected),
                             msg=r["skill"])
            total_by_rows += r["ref_bytes"]

        manual_total = 0
        for skill_dir in sorted((ROOT / "skills").iterdir()):
            refs_dir = skill_dir / "references"
            if refs_dir.is_dir():
                manual_total += sum(
                    p.stat().st_size for p in refs_dir.rglob("*")
                    if p.is_file() and not p.name.startswith(".")
                )
        self.assertEqual(total_by_rows, manual_total)


class DuplicateLinesRecursionTest(unittest.TestCase):
    """重复面：藏进 references 子目录的跨 skill 复制行也要被扫出来。"""

    def test_duplicate_in_nested_ref_is_seen(self):
        line = "跨 skill 复制的规则行：诊断输出只给建议，不接管通知与修复的执行。"
        refs = {"references/shared/dup.md": line + "\n"}
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            write_skill(root, "alpha", refs)
            write_skill(root, "beta", refs)

            groups = A.duplicate_lines(root, A.skill_rows(root))

        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["skills"], ["alpha", "beta"])
        # duplicate_lines 的输出把路径归一成 POSIX 形态，这是脚本自己的输出契约。
        self.assertEqual(groups[0]["files"], [
            "skills/alpha/references/shared/dup.md",
            "skills/beta/references/shared/dup.md",
        ])


if __name__ == "__main__":
    unittest.main()
