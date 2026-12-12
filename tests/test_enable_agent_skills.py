"""enable_agent_skills 的状态判定与目录副本处置。

为什么值得测：这个脚本是 Windows 上 clone 之后唯一还要人手跑一次的动作，判错状态有两个
后果。把目录副本当正常放过，skill 内容静默过期；把可用的链接判成异常，使用者被要求删一个
能用的目录。目录副本与 junction 在 `PSIsContainer`、`is_dir()` 下同形，所以判定（inspect）
与处置（`--fix-copy` 的外来内容闸门）各钉两条。
"""

import contextlib
import io
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import enable_agent_skills as EAS  # noqa: E402


class EnableAgentSkillsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.skills = self.root / "skills"
        (self.skills / "diagnose").mkdir(parents=True)
        (self.skills / "diagnose" / "SKILL.md").write_text("x", encoding="utf-8")
        self.link = self.root / ".dsh" / "skills"
        self.saved = (EAS.REPO_DIR, EAS.SKILLS_DIR, EAS.AGENTS)
        EAS.REPO_DIR = self.root
        EAS.SKILLS_DIR = self.skills
        EAS.AGENTS = [("DeepSeek Harness", ".dsh", "dsh")]

    def tearDown(self):
        EAS.REPO_DIR, EAS.SKILLS_DIR, EAS.AGENTS = self.saved
        self.tmp.cleanup()

    def run_main(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = EAS.main(list(args))
        return code, out.getvalue()

    def make_copy(self):
        shutil.copytree(self.skills, self.link)

    def test_missing_is_created_and_verified(self):
        code, out = self.run_main()
        self.assertEqual(code, 0, out)
        self.assertTrue(EAS.points_to(self.link, self.skills), out)

    def test_plain_text_residual_is_rebuilt(self):
        self.link.parent.mkdir(parents=True)
        self.link.write_text("../skills", encoding="utf-8")
        code, out = self.run_main()
        self.assertEqual(code, 0, out)
        self.assertTrue(EAS.is_reparse_point(self.link), out)
        self.assertTrue(EAS.points_to(self.link, self.skills), out)

    def test_copy_is_reported_as_stale_not_broken(self):
        self.make_copy()
        code, out = self.run_main("--check")
        self.assertEqual(code, 1, out)
        self.assertIn("目录副本", out)
        self.assertNotIn("❌ 不存在", out)
        # --check 不写盘：副本原样留着
        self.assertFalse(EAS.is_reparse_point(self.link))
        self.assertEqual(code, 1)

    def test_fix_copy_replaces_pure_copy(self):
        self.make_copy()
        code, out = self.run_main("--fix-copy")
        self.assertEqual(code, 0, out)
        self.assertTrue(EAS.is_reparse_point(self.link), out)
        self.assertTrue(EAS.points_to(self.link, self.skills), out)

    def test_fix_copy_refuses_when_foreign_content_present(self):
        self.make_copy()
        (self.link / "mine.txt").write_text("keep", encoding="utf-8")
        code, out = self.run_main("--fix-copy")
        self.assertEqual(code, 1, out)
        self.assertIn("mine.txt", out)
        self.assertTrue((self.link / "mine.txt").is_file(), out)

    def test_check_passes_on_good_link(self):
        self.run_main()
        code, out = self.run_main("--check")
        self.assertEqual(code, 0, out)
        self.assertIn("✅ 正常", out)


class AgentRegistryTest(unittest.TestCase):
    """真实名单的钉子：agent 漏配目录或命令时，这里先红。

    名单里的目录名同时是 `--agents` 的取值，两处对不上时使用者照着文档敲名字会得到
    「不认识的名字」。名单改动必须同步改这两处。链接走相对路径：仓库整体挪位置也不失效。
    """

    def test_minimax_code_is_registered(self):
        entry = next((a for a in EAS.AGENTS if a[1] == ".minimax"), None)
        self.assertIsNotNone(entry, EAS.AGENTS)
        self.assertEqual(entry[0], "MiniMax Code")
        self.assertEqual(entry[2], "mcode")

    def test_minimax_code_link_is_created_by_name(self):
        # 用真实名单跑：`--agents minimax` 要能被认出来，也要落在 `.minimax` 上。
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skills = root / "skills"
            (skills / "diagnose").mkdir(parents=True)
            (skills / "diagnose" / "SKILL.md").write_text("x", encoding="utf-8")
            saved = (EAS.REPO_DIR, EAS.SKILLS_DIR)
            EAS.REPO_DIR = root
            EAS.SKILLS_DIR = skills
            try:
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    code = EAS.main(["--agents", "minimax"])
            finally:
                EAS.REPO_DIR, EAS.SKILLS_DIR = saved
            self.assertEqual(code, 0, out.getvalue())
            link = root / ".minimax" / "skills"
            self.assertTrue(EAS.points_to(link, skills), out.getvalue())
            if os.name != "nt":  # Windows 上是 junction，没有链接目标可读
                self.assertEqual(os.readlink(link), "../skills", "链接必须是相对路径")

    def test_agents_option_accepts_every_registered_name(self):
        # `--agents` 的取值就是名单里的目录名去掉点。派生方式改坏（例如从 label 派生）时，
        # 这里会看到「不认识的名字」。跑在带 skills/ 的临时仓库里：脚本找不到 skills/ 会提前
        # 退出，那条路径下断言会空转。
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skills = root / "skills"
            skills.mkdir()
            saved = (EAS.REPO_DIR, EAS.SKILLS_DIR)
            EAS.REPO_DIR = root
            EAS.SKILLS_DIR = skills
            try:
                for _label, conf_dir, _cmd in EAS.AGENTS:
                    name = conf_dir.lstrip(".")
                    with self.subTest(name=name):
                        out = io.StringIO()
                        with contextlib.redirect_stdout(out):
                            EAS.main(["--agents", name, "--check"])
                        text = out.getvalue()
                        self.assertNotIn("不认识的名字", text)
                        self.assertNotIn("错误：", text)
            finally:
                EAS.REPO_DIR, EAS.SKILLS_DIR = saved

    def test_relocated_data_dir_counts_as_installed(self):
        # MiniMax Code 的数据目录可改址：改址后 ~/.minimax 不存在，
        # 检测要按环境变量指向的目录判，不能漏检。
        home_var = "HOME" if os.name != "nt" else "USERPROFILE"
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            data = Path(tmp) / "data"
            home.mkdir()
            data.mkdir()
            saved = {
                key: os.environ.get(key)
                for key in (home_var, "MINIMAX_DATA_DIR", "__MAVIS_PARENT_DATA_DIR")
            }
            os.environ[home_var] = str(home)
            os.environ["MINIMAX_DATA_DIR"] = str(data)
            # 另一个数据目录变量也要屏蔽：它由父进程提示，读到它时负向断言不成立。
            os.environ.pop("__MAVIS_PARENT_DATA_DIR", None)
            try:
                self.assertTrue(EAS.detected(".minimax", "mcode"))
                os.environ.pop("MINIMAX_DATA_DIR")
                self.assertFalse(EAS.detected(".minimax", "mcode"))
            finally:
                for key, value in saved.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value


if __name__ == "__main__":
    unittest.main()
