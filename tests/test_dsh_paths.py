"""_dsh_paths 的口径回归：DSH 两层产物（正文 / 用量缓存）的路径只在这里拼接。

值得单测的失效都不报错：候选根顺序错了、平台数据根把没有 `sessions/` 的应用目录也收进来、
无 home 的环境拿不到占位路径——这些只会表现为「本次没记」，与业务失败在输出上不可区分。
不依赖真实 `~/.dsh`：`Path.home()` 钉到临时目录，环境变量用 patch 模拟（按
docs/spec/test-portability.md 的 R7）。
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import _dsh_paths as dp  # noqa: E402

UUID_A = "41b83c2c-a23d-46c0-91d0-ef717f5d3611"
UUID_B = "79ddff11-219d-4fa7-a68f-76144ebacdca"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name) / "home"
        self.home.mkdir()
        # Path.home() 钉到临时目录：测试不读真实的 ~/.dsh 与平台数据根。
        patcher = mock.patch("pathlib.Path.home", return_value=self.home)
        patcher.start()
        self.addCleanup(patcher.stop)

    def platform_base(self) -> Path:
        """harness_homes() 在当前平台会扫的那份数据根，落在临时目录里。

        三个平台的取法不同（darwin 走 home 下的 Application Support，Windows 走 APPDATA，
        其余走 XDG_DATA_HOME），按 `sys.platform` 给出对应的那个——用例在三个平台都跑，
        各自只建自己平台会读的目录。
        """
        if sys.platform == "darwin":
            return self.home / "Library" / "Application Support"
        if sys.platform.startswith("win"):
            base = Path(self.tmp.name) / "appdata"
            env = {"APPDATA": str(base)}
        else:
            base = Path(self.tmp.name) / "xdg"
            env = {"XDG_DATA_HOME": str(base)}
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        return base

    def without_dsh_home(self):
        """在 patch.dict 作用域里清掉 DSH_HOME（退出时恢复，不动调用方的真实环境）。"""
        patcher = mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("DSH_HOME", None)


class SessionsRootTest(unittest.TestCase):
    def test_content_layer_root(self):
        self.assertEqual(dp.sessions_root(Path("h")), Path("h") / "sessions")


class HarnessHomesTest(Base):
    """候选根的优先级与去重：DSH_HOME → ~/.dsh → 平台数据根（只收有 sessions/ 的）。"""

    def test_priority_env_then_home_then_platform_root(self):
        base = self.platform_base()
        good = base / "dsh-desktop" / "harness" / "sessions"
        good.mkdir(parents=True)
        (base / "other-app" / "harness").mkdir(parents=True)      # 没有 sessions/，不收
        env_home = Path(self.tmp.name) / "env-dsh"
        with mock.patch.dict(os.environ, {"DSH_HOME": str(env_home)}):
            homes = dp.harness_homes()
        self.assertEqual(homes, [env_home, self.home / ".dsh",
                                 base / "dsh-desktop" / "harness"],
                         "环境变量第一、~/.dsh 次之，平台数据根只收 sessions/ 存在的应用")

    def test_home_dot_dsh_comes_first_without_env(self):
        base = self.platform_base()
        good = base / "dsh-desktop" / "harness" / "sessions"
        good.mkdir(parents=True)
        self.without_dsh_home()
        homes = dp.harness_homes()
        self.assertEqual(homes[0], self.home / ".dsh")
        self.assertIn(base / "dsh-desktop" / "harness", homes)

    def test_duplicate_candidates_dedup(self):
        """DSH_HOME 与 ~/.dsh 指向同一路径时只留一个（按 resolve 后的路径判重）。"""
        self.platform_base()
        with mock.patch.dict(os.environ, {"DSH_HOME": str(self.home / ".dsh")}):
            homes = dp.harness_homes()
        self.assertEqual(homes.count(self.home / ".dsh"), 1, "重复候选去重")


class SessionAliasesTest(unittest.TestCase):
    """会话目录两种写法都要能解析；会拼路径的形状一律拒绝。"""

    def test_bare_and_prefixed_forms(self):
        self.assertEqual(dp._session_aliases(UUID_A), [UUID_A, "session-" + UUID_A])
        self.assertEqual(dp._session_aliases("session-" + UUID_A),
                         ["session-" + UUID_A, UUID_A],
                         "带前缀的 id 原样优先，另一种写法兜底")

    def test_unsafe_shapes_are_rejected(self):
        for sid in ("", "a/b", "a\\b", "..", "../x", "a..b", "session-../x"):
            self.assertEqual(dp._session_aliases(sid), [], sid)


class FindSessionLogTest(Base):
    def test_hits_both_filename_shapes_and_takes_latest(self):
        """`session.v4.jsonl.zstd` 与 `session.jsonl` 两种文件名都命中，取 mtime 最新的。"""
        root = Path(self.tmp.name) / "sessions"
        d = root / "ws" / UUID_A
        d.mkdir(parents=True)
        zstd = d / "session.v4.jsonl.zstd"
        plain = d / "session.jsonl"
        zstd.write_text("zstd-frame", encoding="utf-8")
        plain.write_text("plain-jsonl", encoding="utf-8")
        os.utime(zstd, (1000, 1000))
        os.utime(plain, (2000, 2000))
        path, why = dp.find_session_log(UUID_A, root)
        self.assertIsNone(why)
        self.assertEqual(path, plain, "取最新的那份")
        os.utime(zstd, (3000, 3000))
        path, why = dp.find_session_log(UUID_A, root)
        self.assertIsNone(why)
        self.assertEqual(path, zstd)

    def test_prefixed_id_finds_bare_dir_and_vice_versa(self):
        root = Path(self.tmp.name) / "sessions"
        bare = root / "ws" / UUID_A
        prefixed = root / "ws" / ("session-" + UUID_B)
        bare.mkdir(parents=True)
        prefixed.mkdir(parents=True)
        (bare / "session.v4.jsonl.zstd").write_text("x", encoding="utf-8")
        (prefixed / "session.v4.jsonl.zstd").write_text("x", encoding="utf-8")
        path, why = dp.find_session_log("session-" + UUID_A, root)
        self.assertIsNone(why)
        self.assertEqual(path.parent, bare)
        path, why = dp.find_session_log(UUID_B, root)
        self.assertIsNone(why)
        self.assertEqual(path.parent, prefixed)

    def test_invalid_id_returns_none_with_reason(self):
        path, why = dp.find_session_log("a/b", Path(self.tmp.name))
        self.assertIsNone(path)
        self.assertIn("a/b", why)

    def test_default_lookup_walks_dsh_home(self):
        """不传根时按 DSH_HOME 找（面板调子进程传不出根的那条路径）。"""
        home = Path(self.tmp.name) / "dsh-home"
        d = home / "sessions" / "ws" / "sid-env"
        d.mkdir(parents=True)
        (d / "session.v4.jsonl.zstd").write_text("x", encoding="utf-8")
        with mock.patch.dict(os.environ, {"DSH_HOME": str(home)}):
            path, why = dp.find_session_log("sid-env")
        self.assertIsNone(why)
        self.assertEqual(path, d / "session.v4.jsonl.zstd")


class ProjcacheRootTest(Base):
    """用量缓存层根：DSH_HOME → ~/.dsh → 无 home 占位；显式根原样用。"""

    def test_env_home_is_used(self):
        env_home = Path(self.tmp.name) / "env-dsh"
        with mock.patch.dict(os.environ, {"DSH_HOME": str(env_home)}):
            self.assertEqual(dp.projcache_sessions_root(),
                             env_home / "storages" / "session_projcache" / "sessions")

    def test_home_dot_dsh_without_env(self):
        self.without_dsh_home()
        self.assertEqual(dp.projcache_sessions_root(),
                         self.home / ".dsh" / "storages" / "session_projcache" / "sessions")

    def test_placeholder_without_home(self):
        """无 home（CI/容器）给占位路径：模拟手法是让 Path.home() 抛 RuntimeError，
        与 expanduser 拿不到 home 时的真实失败形态一致；不改调用方的真实 HOME 环境变量。"""
        self.without_dsh_home()
        with mock.patch("pathlib.Path.home", side_effect=RuntimeError("no home")):
            self.assertEqual(dp.projcache_sessions_root(), Path(".dsh-sessions-unavailable"))

    def test_explicit_root_is_used_as_is(self):
        root = Path(self.tmp.name) / "cache-sessions"
        self.assertEqual(dp.projcache_sessions_root(root), root,
                         "显式根按 read_session(root=…) 的注入口径直接当 sessions 目录用")


class UsageCachePathTest(Base):
    def test_valid_uuid_gets_canonical_path(self):
        expected = (self.home / "storages" / "session_projcache" / "sessions"
                    / (UUID_A + ".json"))
        with mock.patch.dict(os.environ, {"DSH_HOME": str(self.home)}):
            self.assertEqual(dp.usage_cache_path(UUID_A), expected)
            self.assertEqual(dp.usage_cache_path("session-" + UUID_A), expected,
                             "`session-<uuid>` 剥前缀后给同一路径")

    def test_invalid_shape_returns_none(self):
        for sid in ("", "a/b", "a\\b", "..", "session-../x"):
            self.assertIsNone(dp.usage_cache_path(sid), sid)

    def test_placeholder_home_composes_with_the_basename(self):
        self.without_dsh_home()
        with mock.patch("pathlib.Path.home", side_effect=RuntimeError("no home")):
            self.assertEqual(dp.usage_cache_path(UUID_A),
                             Path(".dsh-sessions-unavailable") / (UUID_A + ".json"))


if __name__ == "__main__":
    unittest.main()
