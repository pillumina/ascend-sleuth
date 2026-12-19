"""kb_sync 的口径测试：默认配置、fetch、落后计算、改动面、合并四条条件、降级与缓存、
`--check` 模式与提醒检查配置、fetch 被权限拒绝时的只读探测。

为什么不联网：远端一律用本地裸仓。超时与权限拒绝用 mock 掉 `run_git` 的 fetch 调用，
`ls-remote` 仍打在本地裸仓上，避免依赖真实网络。断言打在 JSON 结果字段上，不打私有实现。
"""

from __future__ import annotations

import contextlib
import io
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import kb_sync  # noqa: E402


def git(cwd: Path, *args: str, check: bool = True) -> str:
    proc = subprocess.run(
        ["git", "-c", "user.email=test@example.com", "-c", "user.name=test", *args],
        cwd=str(cwd), capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    if check and proc.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} 失败：{proc.stderr}")
    return (proc.stdout or "").strip()


class RepoCase(unittest.TestCase):
    """一个本地仓库 + 一个本地裸仓（origin），两者用 git 远端连接。"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="kb-sync-")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.repo = self.base / "repo"
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        (self.repo / "knowledge").mkdir()
        (self.repo / "knowledge" / "base.yaml").write_text("cases: []\n", encoding="utf-8")
        (self.repo / "README.md").write_text("x\n", encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "init")
        self.bare = self.base / "origin.git"
        git(self.base, "init", "--bare", "-q", str(self.bare))
        git(self.repo, "remote", "add", "origin", str(self.bare))
        git(self.repo, "push", "-q", "-u", "origin", "main")

    def write_settings(self, sync=None, target=None, identity=None):
        doc = {
            "schema": "ascend-sleuth-settings/1",
            "sync": {"remote": "origin", "branch": "main", "enabled": True, "auto_merge": True},
        }
        if sync:
            doc["sync"].update(sync)
        if identity is not None:
            doc["identity"] = identity
        if target is not None:
            doc["target"] = target
        self.write_settings_doc(doc)

    def write_settings_doc(self, doc: dict):
        path = self.repo / ".local" / "settings.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(doc), encoding="utf-8")

    def upstream(self, files: dict) -> str:
        """在另一个克隆里提交并推送，返回新提交的短 sha；本机 origin ref 保持旧值。"""
        other = self.base / "other"
        if not other.exists():
            git(self.base, "clone", "-q", "-b", "main", str(self.bare), str(other))
        for rel, body in files.items():
            path = other / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body, encoding="utf-8")
        git(other, "add", "-A")
        git(other, "commit", "-qm", "upstream")
        git(other, "push", "-q", "origin", "main")
        return git(other, "rev-parse", "--short", "HEAD")

    def run_cli(self, *args):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = kb_sync.main(["--root", str(self.repo), *args])
        return code, json.loads(out.getvalue())


class ConfiguredCase(RepoCase):
    """写入最小 settings：默认配置本身不再触发联网。"""

    def setUp(self):
        super().setUp()
        self.write_settings()


class ConfigTest(RepoCase):
    def test_missing_settings_uses_defaults(self):
        data, config, problem = kb_sync.load_settings(self.repo)
        self.assertEqual(config, "default")
        self.assertEqual(problem, "")
        self.assertEqual(data["sync"],
                         {"remote": "origin", "branch": "main",
                          "enabled": True, "auto_merge": True,
                          "check_enabled": True, "check_minutes": 30,
                          "check_full_access": True})
        self.assertIsNone(data["target"])

    def test_old_settings_file_gets_default_check_fields(self):
        # 旧配置只有四个 sync 键：读侧补齐，写回时保留（否则 --set-sync 会把它们丢掉）。
        path = self.repo / ".local" / "settings.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "schema": "ascend-sleuth-settings/1",
            "sync": {"remote": "origin", "branch": "main",
                     "enabled": True, "auto_merge": True},
        }), encoding="utf-8")
        data, config, _problem = kb_sync.load_settings(self.repo)
        self.assertEqual(config, "file")
        self.assertTrue(data["sync"]["check_enabled"])
        self.assertEqual(data["sync"]["check_minutes"], 30)
        self.assertTrue(data["sync"]["check_full_access"])
        kb_sync.save_settings(self.repo, data)
        saved = json.loads(path.read_text(encoding="utf-8"))
        self.assertTrue(saved["sync"]["check_enabled"])
        self.assertEqual(saved["sync"]["check_minutes"], 30)
        self.assertTrue(saved["sync"]["check_full_access"])

    def test_check_full_access_accepts_off_and_defaults_on(self):
        # 后台检查的沙箱档位：缺字段（旧配置）按完全权限；手写成 "off" 也算关。
        path = self.repo / ".local" / "settings.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        for raw, expected in (("off", False), ("false", False), ("on", True), (False, False), (True, True)):
            with self.subTest(raw=raw):
                path.write_text(json.dumps({
                    "schema": "ascend-sleuth-settings/1",
                    "sync": {"check_full_access": raw},
                }), encoding="utf-8")
                data, _config, _problem = kb_sync.load_settings(self.repo)
                self.assertEqual(data["sync"]["check_full_access"], expected)
        path.unlink()
        data, _config, _problem = kb_sync.load_settings(self.repo)
        self.assertTrue(data["sync"]["check_full_access"])

    def test_broken_settings_falls_back_without_raising(self):
        path = self.repo / ".local" / "settings.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{not json", encoding="utf-8")
        data, config, problem = kb_sync.load_settings(self.repo)
        self.assertEqual(config, "default")
        self.assertIn("读不出", problem)
        self.assertEqual(data["sync"]["remote"], "origin")
        code, doc = self.run_cli("--show", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(doc["config"], "default")

    def test_save_settings_folds_file_refusal(self):
        # 配置写失败（开锁文件被系统拒绝）折成 SettingsError：面板按 E_SETTINGS 显示路径与原因，
        # 不落成 E_INTERNAL 的裸 PermissionError。
        class RefusedLock:
            def __enter__(self):
                raise PermissionError(13, "Permission denied", "/tmp/r/.local/settings.json.lock")

            def __exit__(self, *exc):
                return False

        with mock.patch.object(kb_sync, "log_lock", return_value=RefusedLock()):
            with self.assertRaises(kb_sync.SettingsError) as ctx:
                kb_sync.save_settings(self.repo, {})
        message = str(ctx.exception)
        self.assertIn("配置写不进去", message)
        self.assertIn("settings.json.lock", message)
        self.assertIn("Permission denied", message)

    def test_missing_settings_syncs_with_defaults(self):
        real = kb_sync.run_git
        calls = []

        def spy(args, cwd, timeout):
            calls.append(list(args))
            return real(args, cwd, timeout)

        with mock.patch.object(kb_sync, "run_git", side_effect=spy):
            code, doc = self.run_cli("--sync", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(doc["config"], "default")
        self.assertEqual(doc["remote"], "origin")
        self.assertTrue(doc["ok"])
        self.assertTrue(any("fetch" in call for call in calls))

    def test_settings_are_read_from_main_checkout(self):
        # worktree 里读 settings 也要落到主检出那一份：这里只验证路径解析与文件位置。
        self.write_settings()
        self.assertEqual(kb_sync.settings_path(self.repo),
                         (self.repo / ".local" / "settings.json").resolve())


class NormalizeSyncTest(unittest.TestCase):
    """sync 段的提醒检查两键：缺省、夹取、类型不对时取默认。"""

    def test_missing_check_fields_use_defaults(self):
        sync = kb_sync.normalize_sync({"remote": "origin", "branch": "main"})
        self.assertTrue(sync["check_enabled"])
        self.assertEqual(sync["check_minutes"], 30)

    def test_check_enabled_false_forms(self):
        for raw in (False, "off", "false", "0"):
            with self.subTest(raw=raw):
                self.assertFalse(kb_sync.normalize_sync({"check_enabled": raw})["check_enabled"])

    def test_check_minutes_clamps_to_bounds(self):
        cases = {1: 5, 4: 5, 5: 5, 15: 15, 45: 45, 720: 720, 721: 720, 100000: 720}
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(
                    kb_sync.normalize_sync({"check_minutes": raw})["check_minutes"], expected)

    def test_check_minutes_non_integer_uses_default(self):
        for raw in ("15", None, True, 15.5, [], {}):
            with self.subTest(raw=raw):
                self.assertEqual(
                    kb_sync.normalize_sync({"check_minutes": raw})["check_minutes"], 30)


class FetchTest(ConfiguredCase):
    def test_fetch_success_and_behind(self):
        upstream = self.upstream({"knowledge/new.yaml": "cases: []\n"})
        code, doc = self.run_cli("--sync", "--json")
        self.assertEqual(code, 0)
        self.assertTrue(doc["ok"])
        self.assertEqual(doc["reason"], "")
        self.assertEqual(doc["remote"], "origin")
        self.assertEqual(doc["branch"], "main")
        self.assertEqual(doc["remote_rev"], upstream)
        self.assertEqual(doc["behind"], 1)
        self.assertEqual(doc["ahead"], 0)
        self.assertEqual(doc["merge"], "none")
        self.assertEqual(doc["config"], "file")

    def test_ahead_counts_local_commits(self):
        (self.repo / "local.txt").write_text("x\n", encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "local")
        code, doc = self.run_cli("--sync", "--json")
        self.assertEqual(code, 0)
        self.assertTrue(doc["ok"])
        self.assertEqual(doc["behind"], 0)
        self.assertEqual(doc["ahead"], 1)

    def test_surface_classification(self):
        self.upstream({
            "knowledge/a.yaml": "cases: []\n",
            "triage-tree.d/interrupt.yaml": "natures: []\n",
            "triage-tree.yaml": "natures: []\n",
            "references/facts.yaml": "items: []\n",
            "skills/demo/SKILL.md": "# demo\n",
            "dsh-plugins/dsh-sleuth-panels/package.json": "{}\n",
            "docs/note.md": "# note\n",
        })
        _code, doc = self.run_cli("--sync", "--json")
        self.assertEqual(doc["surface"], {"knowledge": 1, "routing": 2, "reference": 1,
                                          "methodology": 1, "panel": 1, "other": 1})

    def test_timeout_degrades_to_zero_exit(self):
        self.upstream({"knowledge/a.yaml": "cases: []\n"})
        real = kb_sync.run_git

        def fake(args, cwd, timeout):
            if "fetch" in args:
                raise subprocess.TimeoutExpired("git", timeout)
            return real(args, cwd, timeout)

        with mock.patch.object(kb_sync, "run_git", side_effect=fake):
            code, doc = self.run_cli("--sync", "--json")
        self.assertEqual(code, 0)
        self.assertFalse(doc["ok"])
        self.assertEqual(doc["reason"], "timeout")
        self.assertFalse(doc["skipped"])
        self.assertEqual(doc["fetch_error"], "")
        state = json.loads((self.repo / ".local" / "kb-sync-state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["reason"], "timeout")
        self.assertTrue(state["attempted_at"])

    def test_no_remote_degrades(self):
        git(self.repo, "remote", "remove", "origin")
        code, doc = self.run_cli("--sync", "--json")
        self.assertEqual(code, 0)
        self.assertFalse(doc["ok"])
        self.assertEqual(doc["reason"], "no-remote")

    def test_failure_cache_skips_within_ten_minutes(self):
        state = {"schema": "ascend-sleuth-kb-sync-state/1", "last_ok_at": "",
                 "attempted_at": kb_sync.now_iso(), "reason": "timeout",
                 "remote": "origin", "branch": "main"}
        path = self.repo / ".local" / "kb-sync-state.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state), encoding="utf-8")
        real = kb_sync.run_git
        calls = []

        def spy(args, cwd, timeout):
            calls.append(list(args))
            if "fetch" in args:
                raise AssertionError("10 分钟内不应再 fetch")
            return real(args, cwd, timeout)

        with mock.patch.object(kb_sync, "run_git", side_effect=spy):
            code, doc = self.run_cli("--sync", "--json")
        self.assertEqual(code, 0)
        self.assertTrue(doc["skipped"])
        self.assertEqual(doc["reason"], "timeout")
        self.assertFalse(any("fetch" in call for call in calls))

    def test_offline_survives_unrelated_config_error(self):
        (self.repo / "sleuth.config.yaml").write_text(
            'schema: sleuth-config-v1\nsync:\n  mode: "offline"\n'
            'evolution:\n  pipeline_config: [config/rsi/missing.yaml]\n',
            encoding="utf-8")
        self.assertEqual(kb_sync.deployment_sync_mode(self.repo), "offline")

    def test_offline_declaration_does_not_fetch(self):
        (self.repo / "sleuth.config.yaml").write_text(
            'schema: sleuth-config-v1\nsync:\n  mode: "offline"\n', encoding="utf-8")
        real = kb_sync.run_git
        calls = []

        def spy(args, cwd, timeout):
            calls.append(list(args))
            if "fetch" in args:
                raise AssertionError("offline 不应 fetch")
            return real(args, cwd, timeout)

        with mock.patch.object(kb_sync, "run_git", side_effect=spy):
            code, doc = self.run_cli("--sync", "--json")
        self.assertEqual(code, 0)
        self.assertTrue(doc["offline"])
        self.assertFalse(doc["ok"])
        self.assertEqual(doc["reason"], "offline")
        self.assertFalse(any("fetch" in call for call in calls))

    def test_show_is_read_only_and_does_not_fetch(self):
        local = git(self.repo, "rev-parse", "--short", "HEAD")
        upstream = self.upstream({"knowledge/a.yaml": "cases: []\n"})
        real = kb_sync.run_git
        calls = []

        def spy(args, cwd, timeout):
            calls.append(list(args))
            if "fetch" in args:
                raise AssertionError("--show 不应 fetch")
            return real(args, cwd, timeout)

        with mock.patch.object(kb_sync, "run_git", side_effect=spy):
            code, doc = self.run_cli("--show", "--json")
        self.assertEqual(code, 0)
        # 不 fetch 时本机 origin ref 停在旧值：落后 0，远端 sha 也还是旧的。
        self.assertEqual(doc["behind"], 0)
        self.assertEqual(doc["remote_rev"], local)
        self.assertNotEqual(doc["remote_rev"], upstream)
        self.assertFalse(any("fetch" in call for call in calls))
        self.assertTrue(doc["enabled"])
        self.assertFalse(doc["offline"])
        self.assertTrue(doc["ok"])

    def test_show_reports_disabled_without_fetching(self):
        self.write_settings({"enabled": False})
        real = kb_sync.run_git
        calls = []

        def spy(args, cwd, timeout):
            calls.append(list(args))
            if "fetch" in args:
                raise AssertionError("sync.enabled=false 时 --show 不应 fetch")
            return real(args, cwd, timeout)

        with mock.patch.object(kb_sync, "run_git", side_effect=spy):
            code, doc = self.run_cli("--show", "--json")
        self.assertEqual(code, 0)
        self.assertFalse(doc["enabled"])
        self.assertFalse(doc["offline"])
        self.assertFalse(doc["ok"])
        self.assertEqual(doc["reason"], "disabled")
        self.assertFalse(any("fetch" in call for call in calls))

    def test_show_reports_offline_declaration_without_fetching(self):
        (self.repo / "sleuth.config.yaml").write_text(
            'schema: sleuth-config-v1\nsync:\n  mode: "offline"\n', encoding="utf-8")
        real = kb_sync.run_git
        calls = []

        def spy(args, cwd, timeout):
            calls.append(list(args))
            if "fetch" in args:
                raise AssertionError("offline 时 --show 不应 fetch")
            return real(args, cwd, timeout)

        with mock.patch.object(kb_sync, "run_git", side_effect=spy):
            code, doc = self.run_cli("--show", "--json")
        self.assertEqual(code, 0)
        self.assertTrue(doc["enabled"])
        self.assertTrue(doc["offline"])
        self.assertFalse(doc["ok"])
        self.assertEqual(doc["reason"], "offline")
        self.assertFalse(any("fetch" in call for call in calls))

    def test_same_repo_compares_host_and_path(self):
        self.write_settings()
        _code, doc = self.run_cli("--show", "--json")
        self.assertTrue(doc["same_repo"])
        other = self.base / "other.git"
        git(self.base, "init", "--bare", "-q", str(other))
        git(self.repo, "remote", "add", "mirror", str(other))
        self.write_settings({"remote": "mirror"})
        _code, doc = self.run_cli("--show", "--json")
        self.assertFalse(doc["same_repo"])


class FetchFailureDetailTest(ConfiguredCase):
    """fetch 失败：原因归类、git 原始输出留存、URL 凭据抹除、手动 --force 绕过失败缓存。

    动机是面板上的「同步失败：fetch 失败」：读者看不出是网络、凭据还是别的；而失败缓存
    10 分钟内会挡住手动重试，刚修好网络再点几次也只会拿回同一份缓存。
    """

    def seed_failure(self, reason="network", error="fatal: could not resolve host: github.com",
                     attempted=None):
        state = {"schema": "ascend-sleuth-kb-sync-state/1", "last_ok_at": "",
                 "attempted_at": attempted or kb_sync.now_iso(), "reason": reason,
                 "remote": "origin", "branch": "main", "fetch_error": error}
        path = self.repo / ".local" / "kb-sync-state.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state), encoding="utf-8")

    def fail_fetch(self, stderr, code=128):
        """把 fetch 换成指定退出码与 stderr；其余 git 命令照跑。"""
        real = kb_sync.run_git

        def fake(args, cwd, timeout):
            if "fetch" in args:
                return subprocess.CompletedProcess(args=["git", *args], returncode=code,
                                                   stdout="", stderr=stderr)
            return real(args, cwd, timeout)

        return mock.patch.object(kb_sync, "run_git", side_effect=fake)

    def test_network_failure_keeps_git_line(self):
        stderr = ("fatal: unable to access 'https://github.com/org/repo.git/': "
                  "Failed to connect to 127.0.0.1 port 7897: Connection refused\n")
        with self.fail_fetch(stderr):
            code, doc = self.run_cli("--sync", "--json")
        self.assertEqual(code, 0)
        self.assertFalse(doc["ok"])
        self.assertEqual(doc["reason"], "network")
        self.assertIn("Failed to connect", doc["fetch_error"])
        state = json.loads((self.repo / ".local" / "kb-sync-state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["reason"], "network")
        self.assertIn("Connection refused", state["fetch_error"])

    def test_auth_failure_is_credential(self):
        # 凭据问题不归到 network：那条提示会把读者带去查网络与代理；单独一档，面板才说得出
        # 「拿不到 git 凭据」而不是笼统的 fetch 失败。
        stderr = ("remote: Invalid username or password.\n"
                  "fatal: Authentication failed for 'https://github.com/org/repo.git/'\n")
        with self.fail_fetch(stderr):
            _code, doc = self.run_cli("--sync", "--json")
        self.assertEqual(doc["reason"], "credential")
        self.assertIn("Authentication failed", doc["fetch_error"])

    def test_ssh_host_key_keeps_ssh_line(self):
        # 沙箱读不到 known_hosts 时 ssh 打自己那行，git 再补一句 "Could not read from
        # remote repository"。面板要的是前一句：只取最后一条 fatal 行会只剩后者。
        stderr = ("Host key verification failed.\n"
                  "fatal: Could not read from remote repository.\n\n"
                  "Please make sure you have the correct access rights\n"
                  "and the repository exists.\n")
        with self.fail_fetch(stderr):
            _code, doc = self.run_cli("--sync", "--json")
        self.assertEqual(doc["reason"], "credential")
        self.assertEqual(doc["fetch_error"], "Host key verification failed.")
        state = json.loads((self.repo / ".local" / "kb-sync-state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["reason"], "credential")
        self.assertEqual(state["fetch_error"], "Host key verification failed.")

    def read_source_state(self) -> dict:
        path = self.repo / ".local" / "kb-sync-state.json"
        return json.loads(path.read_text(encoding="utf-8"))

    def test_check_failure_records_source_check(self):
        # 状态文件里记下这次是后台提醒检查发起的：面板据此分辨「后台检查失败」与用户的
        # 「同步失败」，不再把两者混成一条横幅。
        stderr = ("git@example.com: Permission denied (publickey).\n"
                  "fatal: Could not read from remote repository.\n")
        with self.fail_fetch(stderr):
            _code, doc = self.run_cli("--check", "--json")
        self.assertEqual(doc["reason"], "credential")
        self.assertEqual(self.read_source_state()["source"], "check")
        _code, shown = self.run_cli("--show", "--json")
        self.assertEqual(shown["last_reason"], "credential")
        self.assertEqual(shown["last_source"], "check")

    def test_merge_force_failure_records_source_manual(self):
        with self.fail_fetch("fatal: could not resolve host: example.com\n"):
            _code, doc = self.run_cli("--merge", "--json", "--force")
        self.assertEqual(doc["reason"], "network")
        self.assertEqual(self.read_source_state()["source"], "manual")

    def test_sync_failure_records_source_auto(self):
        with self.fail_fetch("fatal: could not resolve host: example.com\n"):
            _code, doc = self.run_cli("--sync", "--json")
        self.assertEqual(doc["reason"], "network")
        self.assertEqual(self.read_source_state()["source"], "auto")

    def test_check_success_records_source_check(self):
        self.upstream({"knowledge/a.yaml": "cases: []\n"})
        _code, doc = self.run_cli("--check", "--json")
        self.assertTrue(doc["ok"])
        state = self.read_source_state()
        self.assertEqual(state["source"], "check")
        self.assertEqual(state["reason"], "")
        _code, shown = self.run_cli("--show", "--json")
        self.assertEqual(shown["last_source"], "check")

    def test_show_human_prints_source(self):
        # 人读输出在有失败记录时给出这次尝试的来源，排查时不必再猜状态文件是谁写的。
        with self.fail_fetch("fatal: could not resolve host: example.com\n"):
            self.run_cli("--sync", "--json")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            kb_sync.main(["--root", str(self.repo), "--show"])
        text = out.getvalue()
        self.assertIn("上次来源  自动同步", text)
        self.assertIn("网络不通", text)

    def test_lock_with_credential_wording_keeps_lock_line(self):
        # 锁冲突的 stderr 里也可能带凭据字样：归类是 lock 时要取锁那一行，不能取末条
        # fatal（凭据行），否则横幅的「原因」与「详情」对不上。
        stderr = ("fatal: cannot lock ref 'refs/remotes/origin/main': Unable to create lock\n"
                  "fatal: Authentication failed for 'https://github.com/org/repo.git/'\n")
        with self.fail_fetch(stderr):
            _code, doc = self.run_cli("--sync", "--json")
        self.assertEqual(doc["reason"], "lock")
        self.assertTrue(doc["fetch_error"].startswith("fatal: cannot lock ref"))
        self.assertNotIn("Authentication failed", doc["fetch_error"])

    def test_control_chars_stripped_from_fetch_error(self):
        # 远端 banner 带 ANSI 颜色序列时不原样进状态文件与面板。
        stderr = "\x1b[31mfatal: could not resolve host: example.com\x1b[0m\n"
        with self.fail_fetch(stderr):
            _code, doc = self.run_cli("--sync", "--json")
        self.assertEqual(doc["reason"], "network")
        self.assertNotIn("\x1b", doc["fetch_error"])
        self.assertNotIn("[31m", doc["fetch_error"])
        self.assertIn("could not resolve host", doc["fetch_error"])

    def test_other_failure_keeps_exit_code_and_line(self):
        stderr = "fatal: couldn't find remote ref main\n"
        with self.fail_fetch(stderr):
            _code, doc = self.run_cli("--sync", "--json")
        self.assertEqual(doc["reason"], "exit-128")
        self.assertIn("couldn't find remote ref", doc["fetch_error"])

    def test_credentials_in_url_are_redacted(self):
        stderr = ("fatal: unable to access 'https://user:secret@example.com/org/repo.git/"
                  "?private_token=abc123': SSL certificate problem\n")
        with self.fail_fetch(stderr):
            _code, doc = self.run_cli("--sync", "--json")
        self.assertNotIn("secret", doc["fetch_error"])
        self.assertNotIn("abc123", doc["fetch_error"])
        self.assertIn("***", doc["fetch_error"])

    def test_human_sync_prints_git_line(self):
        stderr = "fatal: unable to access 'https://github.com/org/repo.git/': " \
                 "Failed to connect to 127.0.0.1 port 7897: Connection refused\n"
        out = io.StringIO()
        with self.fail_fetch(stderr):
            with contextlib.redirect_stdout(out):
                kb_sync.main(["--root", str(self.repo), "--sync"])
        text = out.getvalue()
        self.assertIn("git 原始输出", text)
        self.assertIn("Failed to connect", text)

    def test_skip_message_points_to_force(self):
        self.seed_failure()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            kb_sync.main(["--root", str(self.repo), "--sync"])
        text = out.getvalue()
        self.assertIn("跳过本次 fetch", text)
        self.assertIn("--force", text)

    def test_force_retries_within_window(self):
        self.seed_failure()
        upstream = self.upstream({"knowledge/a.yaml": "cases: []\n"})
        code, doc = self.run_cli("--sync", "--json", "--force")
        self.assertEqual(code, 0)
        self.assertTrue(doc["ok"])
        self.assertFalse(doc["skipped"])
        self.assertEqual(doc["remote_rev"], upstream)
        self.assertEqual(doc["fetch_error"], "")
        state = json.loads((self.repo / ".local" / "kb-sync-state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["reason"], "")
        self.assertEqual(state["fetch_error"], "")

    def test_force_merge_ignores_window(self):
        # 面板「立即同步」走的就是这条：失败窗口还在，也要真的 fetch 并合并。
        self.seed_failure()
        upstream = self.upstream({"knowledge/a.yaml": "cases: []\n"})
        code, doc = self.run_cli("--merge", "--json", "--force")
        self.assertEqual(code, 0)
        self.assertTrue(doc["ok"])
        self.assertEqual(doc["merge"], "ff-only")
        self.assertEqual(doc["local_rev"], upstream)

    def test_force_failure_still_records(self):
        self.seed_failure(error="旧错误")
        with self.fail_fetch("fatal: unable to access 'https://github.com/org/repo.git/': "
                             "Connection reset by peer\n"):
            _code, doc = self.run_cli("--sync", "--json", "--force")
        self.assertFalse(doc["skipped"])
        self.assertEqual(doc["reason"], "network")
        self.assertIn("Connection reset", doc["fetch_error"])
        state = json.loads((self.repo / ".local" / "kb-sync-state.json").read_text(encoding="utf-8"))
        self.assertIn("Connection reset", state["fetch_error"])

    def test_show_reports_last_error(self):
        self.seed_failure(reason="network", error="fatal: could not resolve host: github.com")
        _code, doc = self.run_cli("--show", "--json")
        self.assertEqual(doc["last_reason"], "network")
        self.assertIn("could not resolve host", doc["last_error"])

    def test_proxy_and_tls_lines_count_as_network(self):
        # 代理与 TLS 的常见文案：只认 "connection refused" 一类会漏掉这些。
        samples = {
            "tls": "fatal: unable to access 'https://github.com/org/repo.git/': "
                   "OpenSSL SSL_connect: SSL_ERROR_SYSCALL in connection to github.com:443",
            "empty": "fatal: unable to access 'https://github.com/org/repo.git/': "
                     "Empty reply from server",
            "tunnel": "fatal: unable to access 'https://github.com/org/repo.git/': "
                      "CONNECT tunnel failed, response 502",
        }
        for name, stderr in samples.items():
            with self.subTest(name=name):
                with self.fail_fetch(stderr):
                    _code, doc = self.run_cli("--sync", "--json", "--force")
                self.assertEqual(doc["reason"], "network", doc["fetch_error"])

    def test_lock_needs_lock_wording(self):
        # "blocked" 里的 lock 字样不是 ref 锁；临时文件创建失败也不是；真锁冲突仍归 lock。
        samples = {
            "blocked": "fatal: request blocked by server policy\n",
            "no-space": "fatal: unable to create temporary file: No space left on device\n",
        }
        for name, stderr in samples.items():
            with self.subTest(name=name):
                with self.fail_fetch(stderr):
                    _code, doc = self.run_cli("--sync", "--json", "--force")
                self.assertEqual(doc["reason"], "exit-128", doc["fetch_error"])
        with self.fail_fetch("fatal: cannot lock ref 'refs/remotes/origin/main': "
                             "Unable to create '.../main.lock': File exists.\n"):
            _code, doc = self.run_cli("--sync", "--json", "--force")
        self.assertEqual(doc["reason"], "lock")

    def test_ssl_words_in_host_or_path_are_not_network(self):
        # 主机名 / 路径里带 ssl 字样不等于 TLS 失败：404 仍按退出码报，别把读者带去查网络。
        stderr = "fatal: unable to access 'https://ssl-git.corp.example/org/repo.git/': " \
                 "The requested URL returned error: 404\n"
        with self.fail_fetch(stderr):
            _code, doc = self.run_cli("--sync", "--json", "--force")
        self.assertEqual(doc["reason"], "exit-128")

    def test_certificate_failures_count_as_network(self):
        stderr = "fatal: unable to access 'https://github.com/org/repo.git/': " \
                 "server certificate verification failed. CAfile: none CRLfile: none\n"
        with self.fail_fetch(stderr):
            _code, doc = self.run_cli("--sync", "--json", "--force")
        self.assertEqual(doc["reason"], "network")

    def test_redaction_covers_ssh_and_oauth(self):
        stderr = ("fatal: unable to access "
                  "'ssh://git:token123@example.com/org/repo.git?oauth_token=zzz9': "
                  "Could not resolve hostname\n")
        with self.fail_fetch(stderr):
            _code, doc = self.run_cli("--sync", "--json", "--force")
        self.assertNotIn("token123", doc["fetch_error"])
        self.assertNotIn("zzz9", doc["fetch_error"])
        self.assertIn("***@", doc["fetch_error"])

    def test_redaction_handles_at_in_password(self):
        stderr = ("fatal: unable to access 'https://user:pa@ss@example.com/repo.git': "
                  "Could not resolve host\n")
        with self.fail_fetch(stderr):
            _code, doc = self.run_cli("--sync", "--json", "--force")
        self.assertNotIn("pa@ss", doc["fetch_error"])
        self.assertIn("***@", doc["fetch_error"])

    def test_timeout_keeps_partial_stderr(self):
        real = kb_sync.run_git

        def fake(args, cwd, timeout):
            if "fetch" in args:
                raise subprocess.TimeoutExpired("git", timeout,
                                                stderr="warning: remote is slow\n")
            return real(args, cwd, timeout)

        with mock.patch.object(kb_sync, "run_git", side_effect=fake):
            _code, doc = self.run_cli("--sync", "--json", "--force")
        self.assertEqual(doc["reason"], "timeout")
        self.assertIn("remote is slow", doc["fetch_error"])


# fetch 被权限拒绝时的两种 stderr 形态：写 FETCH_HEAD 被拒，以及 --no-write-fetch-head 之后
# 的写对象被拒。受限档位的实际形态是后者。
PERMISSION_DENIED_STDERR = "fatal: cannot open '.git/FETCH_HEAD': Operation not permitted\n"
OBJECT_WRITE_DENIED_STDERR = (
    "error: insufficient permission for adding an object to repository database .git/objects\n"
    "fatal: failed to write object\n"
    "fatal: unpack-objects failed\n")


class FetchFailureReasonTest(unittest.TestCase):
    """fetch 失败归类的优先级：锁 > 凭据 > 权限拒绝 > 网络。"""

    def reason(self, stderr: str) -> str:
        proc = subprocess.CompletedProcess(args=["git", "fetch"], returncode=128,
                                           stdout="", stderr=stderr)
        return kb_sync.fetch_failure_reason(proc)

    def test_permission_wording_maps_to_permission_denied(self):
        samples = {
            "posix": "fatal: cannot open '.git/FETCH_HEAD': Permission denied\n",
            "windows": "fatal: cannot open '.git/FETCH_HEAD': Access is denied.\n",
            "macos": "fatal: cannot open '.git/FETCH_HEAD': Operation not permitted\n",
        }
        for name, stderr in samples.items():
            with self.subTest(name=name):
                self.assertEqual(self.reason(stderr), "permission-denied")

    def test_object_write_denied_maps_to_permission_denied(self):
        # --no-write-fetch-head 之后 git 不再碰 FETCH_HEAD，权限失败发生在写对象；
        # 只认 FETCH_HEAD 与 permission denied 会漏掉这条路径，探测因此不触发。
        self.assertEqual(self.reason(OBJECT_WRITE_DENIED_STDERR), "permission-denied")

    def test_ssh_publickey_is_credential(self):
        # "Permission denied (publickey)" 是认不出凭据，不是沙箱拒绝；归到权限拒绝会把读者
        # 带去查文件权限。凭据类归类排在权限拒绝之前。
        self.assertEqual(self.reason("git@example.com: Permission denied (publickey).\n"),
                         "credential")

    def test_ssh_host_key_is_credential(self):
        self.assertEqual(self.reason("Host key verification failed.\n"), "credential")

    def test_unclassified_failure_keeps_exit_code(self):
        # 分不出类的失败不编造原因，仍回退出码。
        self.assertEqual(self.reason("fatal: something odd happened\n"), "exit-128")

    def test_lock_wording_wins_over_permission(self):
        self.assertEqual(
            self.reason("fatal: cannot lock ref 'refs/remotes/origin/main': "
                        "Unable to create '.../main.lock': Permission denied\n"),
            "lock")

    def test_network_wording_stays_network(self):
        self.assertEqual(self.reason("fatal: could not resolve host: example.com\n"), "network")


class PermissionDegradedTest(ConfiguredCase):
    """`--check` 的 fetch 被权限拒绝：改用 `git ls-remote` 只读探测，只判远端有没有新提交。

    手动路径（`--merge`）保持失败返回：没有写权限就取不回提交，不能报成可见。
    """

    def deny_fetch(self, stderr=PERMISSION_DENIED_STDERR):
        """把 fetch 换成指定的权限拒绝 stderr，其余 git 命令照跑（ls-remote 走真实本地裸仓）。"""
        real = kb_sync.run_git

        def fake(args, cwd, timeout):
            if "fetch" in args:
                return subprocess.CompletedProcess(args=["git", *args], returncode=128,
                                                   stdout="", stderr=stderr)
            return real(args, cwd, timeout)

        return mock.patch.object(kb_sync, "run_git", side_effect=fake)

    def read_state(self) -> dict:
        path = self.repo / ".local" / "kb-sync-state.json"
        return json.loads(path.read_text(encoding="utf-8"))

    def test_fetch_argv_skips_write_fetch_head(self):
        # 受限档位下写 FETCH_HEAD 会被拒；fetch 不该再写它，全仓没有消费点。
        self.upstream({"knowledge/a.yaml": "cases: []\n"})
        real = kb_sync.run_git
        fetch_calls = []

        def spy(args, cwd, timeout):
            if "fetch" in args:
                fetch_calls.append(list(args))
            return real(args, cwd, timeout)

        with mock.patch.object(kb_sync, "run_git", side_effect=spy):
            code, doc = self.run_cli("--sync", "--json")
        self.assertEqual(code, 0)
        self.assertTrue(doc["ok"])
        self.assertEqual(fetch_calls, [["fetch", "--no-tags", "--no-write-fetch-head",
                                        "origin", "main"]])

    def test_check_degrades_when_upstream_moved(self):
        upstream = self.upstream({"knowledge/new.yaml": "cases: []\n"})
        with self.deny_fetch():
            code, doc = self.run_cli("--check", "--json")
        self.assertEqual(code, 0)
        self.assertTrue(doc["ok"])
        self.assertEqual(doc["reason"], "")
        self.assertFalse(doc["skipped"])
        self.assertEqual(doc["degraded"], "permission-denied")
        self.assertEqual(doc["degraded_error"], PERMISSION_DENIED_STDERR.strip())
        self.assertTrue(doc["update_available"])
        self.assertEqual(doc["behind"], "unknown")
        self.assertEqual(doc["ahead"], "unknown")
        self.assertFalse(doc["surface_known"])
        self.assertEqual(doc["surface"], {key: 0 for key in kb_sync.SURFACE_KEYS})
        # remote_rev 是远端完整 sha 的前 7 位，不是本地远端跟踪 ref 的旧值。
        self.assertEqual(len(doc["remote_rev"]), 7)
        self.assertTrue(upstream.startswith(doc["remote_rev"]))
        self.assertEqual(doc["local_rev"], git(self.repo, "rev-parse", "--short", "HEAD")[:7])
        state = self.read_state()
        self.assertEqual(state["reason"], "")
        self.assertEqual(state["fetch_error"], "")
        self.assertTrue(state["last_ok_at"])
        # 只读探测不写本地：远端跟踪 ref 仍停在本地 HEAD，工作区没有取回提交。
        self.assertEqual(git(self.repo, "rev-parse", "origin/main"),
                         git(self.repo, "rev-parse", "HEAD"))
        self.assertFalse((self.repo / "knowledge" / "new.yaml").exists())

    def test_check_degrades_when_object_write_denied(self):
        # 带 --no-write-fetch-head 后受限档位的实际失败形态：写对象被拒，不再是 FETCH_HEAD。
        upstream = self.upstream({"knowledge/new.yaml": "cases: []\n"})
        with self.deny_fetch(OBJECT_WRITE_DENIED_STDERR):
            code, doc = self.run_cli("--check", "--json")
        self.assertEqual(code, 0)
        self.assertTrue(doc["ok"])
        self.assertEqual(doc["reason"], "")
        self.assertEqual(doc["degraded"], "permission-denied")
        # 原始错误取归类对应的那一行（权限拒绝），不是末条 fatal：末条是 unpack-objects
        # 的收尾句，读不出被拒的是哪一步。
        self.assertEqual(doc["degraded_error"], "fatal: failed to write object")
        self.assertTrue(doc["update_available"])
        self.assertEqual(doc["behind"], "unknown")
        self.assertFalse(doc["surface_known"])
        self.assertTrue(upstream.startswith(doc["remote_rev"]))
        state = self.read_state()
        self.assertEqual(state["reason"], "")
        self.assertEqual(state["fetch_error"], "")
        self.assertTrue(state["last_ok_at"])
        self.assertEqual(git(self.repo, "rev-parse", "origin/main"),
                         git(self.repo, "rev-parse", "HEAD"))

    def test_check_degrades_keeps_behind_after_successful_check(self):
        # 先成功 --check 一次（跟踪 ref 前进、本地未合并），随后 fetch 被拒：远端相对上次
        # fetch 没动，但本地 HEAD 仍落后，探测必须继续提示更新。
        self.upstream({"knowledge/a.yaml": "cases: []\n"})
        self.upstream({"knowledge/b.yaml": "cases: []\n"})
        _code, first = self.run_cli("--check", "--json")
        self.assertEqual(first["behind"], 2)
        with self.deny_fetch():
            _code, doc = self.run_cli("--check", "--json")
        self.assertTrue(doc["ok"])
        self.assertEqual(doc["degraded"], "permission-denied")
        self.assertTrue(doc["update_available"])
        self.assertEqual(doc["behind"], "unknown")

    def test_check_reports_no_update_when_remote_unmoved(self):
        with self.deny_fetch():
            _code, doc = self.run_cli("--check", "--json")
        self.assertTrue(doc["ok"])
        self.assertEqual(doc["degraded"], "permission-denied")
        self.assertFalse(doc["update_available"])
        self.assertEqual(doc["behind"], 0)
        self.assertEqual(doc["remote_rev"], doc["local_rev"])
        self.assertFalse(doc["surface_known"])

    def test_local_ahead_with_remote_unmoved_has_no_update(self):
        # 本地领先、远端没动：远端 sha 是本地 HEAD 的祖先，不能报成远端有新提交。
        (self.repo / "local.txt").write_text("x\n", encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "local")
        with self.deny_fetch():
            _code, doc = self.run_cli("--check", "--json")
        self.assertTrue(doc["ok"])
        self.assertFalse(doc["update_available"])
        self.assertEqual(doc["behind"], 0)
        self.assertNotEqual(doc["local_rev"], doc["remote_rev"])

    def test_check_probe_failure_records_permission_denied(self):
        # ls-remote 也失败时不猜：按 permission-denied 记这次失败，error 留 fetch 原文。
        self.bare.rename(self.base / "origin.gone")
        with self.deny_fetch():
            code, doc = self.run_cli("--check", "--json")
        self.assertEqual(code, 0)
        self.assertFalse(doc["ok"])
        self.assertEqual(doc["reason"], "permission-denied")
        self.assertFalse(doc.get("degraded"))
        self.assertIn("FETCH_HEAD", doc["fetch_error"])
        state = self.read_state()
        self.assertEqual(state["reason"], "permission-denied")
        self.assertIn("FETCH_HEAD", state["fetch_error"])

    def test_merge_permission_denied_stays_failure(self):
        self.upstream({"knowledge/a.yaml": "cases: []\n"})
        with self.deny_fetch():
            code, doc = self.run_cli("--merge", "--json")
        self.assertEqual(code, 0)
        self.assertFalse(doc["ok"])
        self.assertEqual(doc["reason"], "permission-denied")
        self.assertFalse(doc.get("degraded"))
        self.assertEqual(doc["merge"], "none")
        state = self.read_state()
        self.assertEqual(state["reason"], "permission-denied")

    def test_human_check_output_explains_degraded_probe(self):
        self.upstream({"knowledge/new.yaml": "cases: []\n"})
        out = io.StringIO()
        with self.deny_fetch():
            with contextlib.redirect_stdout(out):
                kb_sync.main(["--root", str(self.repo), "--check"])
        text = out.getvalue()
        self.assertIn("只读探测", text)
        self.assertIn("有新提交", text)
        self.assertIn("落后数与改动面未知", text)
        self.assertIn("git 原始输出", text)


class NoWriteFetchHeadFallbackTest(ConfiguredCase):
    """git 2.29 之前不认 `--no-write-fetch-head`：去掉该参数重试一次。"""

    def test_retries_without_flag_once(self):
        upstream = self.upstream({"knowledge/a.yaml": "cases: []\n"})
        real = kb_sync.run_git
        fetch_calls = []

        def fake(args, cwd, timeout):
            if "fetch" in args:
                fetch_calls.append(list(args))
                if len(fetch_calls) == 1:
                    return subprocess.CompletedProcess(
                        args=["git", *args], returncode=129, stdout="",
                        stderr="error: unknown option `no-write-fetch-head'\n")
            return real(args, cwd, timeout)

        with mock.patch.object(kb_sync, "run_git", side_effect=fake):
            code, doc = self.run_cli("--sync", "--json")
        self.assertEqual(code, 0)
        self.assertTrue(doc["ok"])
        self.assertEqual(fetch_calls, [
            ["fetch", "--no-tags", "--no-write-fetch-head", "origin", "main"],
            ["fetch", "--no-tags", "origin", "main"],
        ])
        self.assertTrue(upstream.startswith(doc["remote_rev"]))
        self.assertFalse(doc.get("degraded"))


class MergeTest(ConfiguredCase):
    def test_merges_when_four_conditions_hold(self):
        upstream = self.upstream({"knowledge/a.yaml": "cases: []\n"})
        code, doc = self.run_cli("--merge", "--json")
        self.assertEqual(code, 0)
        self.assertTrue(doc["ok"])
        self.assertEqual(doc["merge"], "ff-only")
        self.assertEqual(doc["behind"], 0)
        self.assertEqual(doc["local_rev"], upstream)
        self.assertEqual(doc["behind_before"], 1)
        self.assertTrue((self.repo / "knowledge" / "a.yaml").is_file())

    def test_ff_only_merge_keeps_incoming_surface(self):
        # 合并后 HEAD..远端恒为 0；surface 要表示本次合并带进来的改动面，不是合并后的差。
        self.upstream({
            "knowledge/a.yaml": "cases: []\n",
            "dsh-plugins/dsh-sleuth-panels/package.json": "{}\n",
        })
        code, doc = self.run_cli("--merge", "--json")
        self.assertEqual(code, 0)
        self.assertEqual(doc["merge"], "ff-only")
        self.assertEqual(doc["surface"]["knowledge"], 1)
        self.assertEqual(doc["surface"]["panel"], 1)

    def test_branch_mismatch_blocks_merge(self):
        self.upstream({"knowledge/a.yaml": "cases: []\n"})
        git(self.repo, "checkout", "-q", "-b", "feature")
        _code, doc = self.run_cli("--merge", "--json")
        self.assertTrue(doc["ok"])
        self.assertEqual(doc["merge"], "none")
        self.assertEqual(doc["reason"], "branch-mismatch")
        self.assertEqual(doc["behind"], 1)

    def test_not_ancestor_blocks_merge(self):
        self.upstream({"knowledge/a.yaml": "cases: []\n"})
        (self.repo / "local.txt").write_text("x\n", encoding="utf-8")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "local")
        _code, doc = self.run_cli("--merge", "--json")
        self.assertTrue(doc["ok"])
        self.assertEqual(doc["merge"], "none")
        self.assertEqual(doc["reason"], "not-ancestor")

    def test_same_patch_in_remote_stops_merge_and_lists_local_commit(self):
        # 本地与远端各有一个内容相同的提交（提交号不同）：必须停止，不写工作区；
        # 把本机那份提交带回去，让面板提示复核是否直接覆盖本地提交。
        (self.repo / "knowledge" / "same.yaml").write_text("cases: []\n", encoding="utf-8")
        git(self.repo, "add", "knowledge/same.yaml")
        git(self.repo, "commit", "-qm", "local same patch")
        local = git(self.repo, "rev-parse", "HEAD")
        self.upstream({"knowledge/same.yaml": "cases: []\n"})
        before = git(self.repo, "rev-parse", "HEAD")
        code, doc = self.run_cli("--merge", "--json")
        self.assertEqual(code, 0)
        self.assertTrue(doc["ok"])
        self.assertEqual(doc["merge"], "none")
        self.assertEqual(doc["reason"], "local-commits-in-remote")
        self.assertEqual(doc["equivalent_local_commits"], [local])
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), before)
        self.assertEqual(doc["behind"], 1)
        self.assertEqual(doc["ahead"], 1)
        self.assertIn("请复核是否直接用远端内容覆盖本地提交", kb_sync.render_sync(doc))

    def test_any_same_patch_among_local_commits_stops_merge(self):
        # 本机领先 2 个提交，只有第一个在远端有同内容：有命中就停止，清单只列命中的。
        (self.repo / "knowledge" / "same.yaml").write_text("cases: []\n", encoding="utf-8")
        git(self.repo, "add", "knowledge/same.yaml")
        git(self.repo, "commit", "-qm", "local content also upstream")
        same = git(self.repo, "rev-parse", "HEAD")
        (self.repo / "local.txt").write_text("x\n", encoding="utf-8")
        git(self.repo, "add", "local.txt")
        git(self.repo, "commit", "-qm", "local only")
        self.upstream({"knowledge/same.yaml": "cases: []\n"})
        _code, doc = self.run_cli("--merge", "--json")
        self.assertTrue(doc["ok"])
        self.assertEqual(doc["merge"], "none")
        self.assertEqual(doc["reason"], "local-commits-in-remote")
        self.assertEqual(doc["equivalent_local_commits"], [same])
        self.assertEqual(doc["ahead"], 2)
        self.assertEqual(doc["behind"], 1)

    def test_dirty_working_tree_blocks_merge(self):
        self.upstream({"knowledge/a.yaml": "cases: []\n"})
        (self.repo / "README.md").write_text("dirty\n", encoding="utf-8")
        _code, doc = self.run_cli("--merge", "--json")
        self.assertTrue(doc["ok"])
        self.assertEqual(doc["merge"], "none")
        self.assertEqual(doc["reason"], "dirty")

    def test_merge_in_progress_blocks_merge(self):
        self.upstream({"knowledge/a.yaml": "cases: []\n"})
        (self.repo / ".git" / "MERGE_HEAD").write_text("0" * 40 + "\n", encoding="utf-8")
        _code, doc = self.run_cli("--merge", "--json")
        self.assertTrue(doc["ok"])
        self.assertEqual(doc["merge"], "none")
        self.assertEqual(doc["reason"], "merge-in-progress")

    def test_linked_worktree_blocks_merge(self):
        self.upstream({"knowledge/a.yaml": "cases: []\n"})
        wt = self.base / "wt"
        git(self.repo, "worktree", "add", "-q", "--detach", str(wt), "main")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = kb_sync.main(["--root", str(wt), "--merge", "--json"])
        doc = json.loads(out.getvalue())
        self.assertEqual(code, 0)
        self.assertTrue(doc["ok"])
        self.assertEqual(doc["merge"], "none")
        self.assertEqual(doc["reason"], "worktree")
        self.assertEqual(doc["behind"], 1)

    def test_same_repo_false_blocks_merge_but_still_fetches(self):
        # 配一个与 origin 不同源的远端（另一条裸仓），先在那里推一个提交。
        fork = self.base / "fork.git"
        git(self.base, "clone", "--bare", "-q", str(self.bare), str(fork))
        fork_work = self.base / "fork-work"
        git(self.base, "clone", "-q", "-b", "main", str(fork), str(fork_work))
        (fork_work / "knowledge" / "fork.yaml").write_text("cases: []\n", encoding="utf-8")
        git(fork_work, "add", "-A")
        git(fork_work, "commit", "-qm", "fork ahead")
        git(fork_work, "push", "-q", "origin", "main")
        git(self.repo, "remote", "add", "fork", str(fork))
        self.write_settings({"remote": "fork"})
        before = git(self.repo, "rev-parse", "HEAD")

        code, doc = self.run_cli("--merge", "--json")
        after = git(self.repo, "rev-parse", "HEAD")
        self.assertEqual(code, 0)
        self.assertTrue(doc["ok"])
        self.assertFalse(doc["same_repo"])
        self.assertEqual(doc["merge"], "none")
        self.assertEqual(doc["reason"], "same-repo")
        self.assertEqual(doc["behind"], 1)
        self.assertEqual(after, before)
        self.assertFalse((self.repo / "knowledge" / "fork.yaml").exists())

    def test_auto_merge_off_skips_merge(self):
        self.write_settings({"auto_merge": False})
        self.upstream({"knowledge/a.yaml": "cases: []\n"})
        result = kb_sync.sync(self.repo, do_merge=True, honor_auto_merge=True)
        self.assertEqual(result["merge"], "none")
        self.assertEqual(result["reason"], "auto-merge-off")
        self.assertEqual(result["behind"], 1)


class CollisionTest(ConfiguredCase):
    """合并前同名文件：上游新增、本机同名的未跟踪文件。

    这一类文件会让 `git merge --ff-only` 整次中止（untracked working tree files would be
    overwritten by merge）。`proposals/signals/` 下的先归档再合并；其余一个文件都不挪。
    """

    SIGNAL = "proposals/signals/ascend-sleuth-abc12345.yaml"

    def write_local(self, rel, body):
        path = self.repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
        return path

    def test_signal_collision_is_archived_then_merged(self):
        self.upstream({self.SIGNAL: "id: abc12345\noccurrences: 2\n"})
        pending = self.write_local(self.SIGNAL, "id: abc12345\noccurrences: 5\n")

        code, doc = self.run_cli("--merge", "--json")

        self.assertEqual(code, 0)
        self.assertTrue(doc["ok"])
        self.assertEqual(doc["merge"], "ff-only")
        self.assertEqual(doc["behind"], 0)
        self.assertEqual(doc["rescued"], [self.SIGNAL])
        archive_dir = Path(doc["archive_dir"])
        self.assertTrue(archive_dir.is_absolute())
        self.assertTrue(str(archive_dir.resolve()).startswith(str(self.repo.resolve())))
        # 本地那份原样留在归档里；合入的是上游那份。
        archived = archive_dir / self.SIGNAL
        self.assertEqual(archived.read_text(encoding="utf-8"),
                         "id: abc12345\noccurrences: 5\n")
        self.assertEqual(pending.read_text(encoding="utf-8"),
                         "id: abc12345\noccurrences: 2\n")

    def test_other_collision_blocks_without_moving_anything(self):
        self.upstream({"knowledge/a.yaml": "cases: []\n"})
        local = self.write_local("knowledge/a.yaml", "cases: local\n")
        before = git(self.repo, "rev-parse", "--short", "HEAD")

        _code, doc = self.run_cli("--merge", "--json")

        self.assertTrue(doc["ok"])
        self.assertEqual(doc["merge"], "none")
        self.assertEqual(doc["reason"], "untracked-collision")
        self.assertEqual(doc["collisions_block"], ["knowledge/a.yaml"])
        self.assertEqual(doc["rescued"], [])
        self.assertEqual(local.read_text(encoding="utf-8"), "cases: local\n")
        self.assertEqual(git(self.repo, "rev-parse", "--short", "HEAD"), before)
        self.assertFalse((self.repo / ".local" / "kb-sync-archive").exists())

    def test_mixed_collision_keeps_signal_file_in_place(self):
        # 只要有一个自动归档目录以外的同名文件，就不动任何文件：半套动作会让用户更难收拾。
        self.upstream({self.SIGNAL: "id: abc12345\n", "knowledge/a.yaml": "cases: []\n"})
        signal = self.write_local(self.SIGNAL, "id: abc12345\noccurrences: 5\n")
        blocked = self.write_local("knowledge/a.yaml", "cases: local\n")

        _code, doc = self.run_cli("--merge", "--json")

        self.assertEqual(doc["reason"], "untracked-collision")
        self.assertTrue(signal.is_file())
        self.assertTrue(blocked.is_file())
        self.assertFalse((self.repo / ".local" / "kb-sync-archive").exists())

    def test_collision_list_over_limit_blocks_without_moving(self):
        files = {f"proposals/signals/s{n:02d}.yaml": f"id: s{n}\n" for n in range(51)}
        self.upstream(files)
        for rel in files:
            self.write_local(rel, "local: 1\n")
        git(self.repo, "fetch", "-q", "origin")

        _code, show = self.run_cli("--show", "--json")
        self.assertTrue(show["collisions_truncated"])
        _code, doc = self.run_cli("--merge", "--json")

        self.assertEqual(doc["reason"], "untracked-collision")
        self.assertEqual(doc["rescued"], [])
        self.assertFalse((self.repo / ".local" / "kb-sync-archive").exists())
        text = kb_sync.render_sync(doc)
        self.assertIn("超过", text)
        self.assertNotIn("移走或提交", text)
        self.assertIn("另有", kb_sync.render_show(show))

    def test_limit_files_are_archived(self):
        files = {f"proposals/signals/s{n:02d}.yaml": f"id: s{n}\n" for n in range(50)}
        self.upstream(files)
        for rel in files:
            self.write_local(rel, "local: 1\n")

        _code, doc = self.run_cli("--merge", "--json")

        self.assertFalse(doc["collisions_truncated"])
        self.assertEqual(doc["merge"], "ff-only")
        self.assertEqual(len(doc["rescued"]), 50)

    def test_empty_directory_is_not_a_collision(self):
        # 空目录 git 自己能替换成文件（实测 rc 0），不该被当成会挡住合并的目录。
        rel = "proposals/signals/empty.yaml"
        self.upstream({rel: "id: x\n"})
        (self.repo / rel).mkdir(parents=True)

        _code, doc = self.run_cli("--merge", "--json")

        self.assertEqual(doc["merge"], "ff-only")
        self.assertEqual(doc["rescued"], [])
        self.assertTrue((self.repo / rel).is_file())

    def test_directory_with_only_ignored_files_is_not_a_collision(self):
        # 目录里的文件全被忽略时，git 能直接替换成文件（实测 rc 0），与「忽略的文件不算」一致。
        (self.repo / ".gitignore").write_text(
            "proposals/signals/x.yaml/ignored.txt\n", encoding="utf-8")
        git(self.repo, "add", ".gitignore")
        git(self.repo, "commit", "-qm", "ignore")
        git(self.repo, "push", "-q", "origin", "main")
        self.upstream({"proposals/signals/x.yaml": "id: x\n"})
        local = self.repo / "proposals/signals/x.yaml"
        local.mkdir(parents=True)
        (local / "ignored.txt").write_text("i\n", encoding="utf-8")

        _code, doc = self.run_cli("--merge", "--json")

        self.assertEqual(doc["merge"], "ff-only")
        self.assertEqual(doc["rescued"], [])
        self.assertTrue((self.repo / "proposals/signals/x.yaml").is_file())

    def test_archive_dest_does_not_retry_when_parent_is_a_file(self):
        # Windows 上 `Path.mkdir(parents=True)` 会从父级抛 FileExistsError；当成重号会无限重试。
        blocked = self.repo / ".local" / "blocked"
        blocked.parent.mkdir(parents=True, exist_ok=True)
        blocked.write_text("x", encoding="utf-8")
        with mock.patch.object(kb_sync, "ARCHIVE_REL", Path(".local") / "blocked"):
            with self.assertRaises(OSError):
                kb_sync._archive_dest(self.repo, "20260101-000000")

    def test_archive_dir_unavailable_stays_failure(self):
        # 归档目录建不出来（`.local/kb-sync-archive` 是个文件）：返回失败，不把异常抛给调用方。
        self.upstream({self.SIGNAL: "id: abc12345\n"})
        self.write_local(self.SIGNAL, "local: 1\n")
        archive = self.repo / ".local" / "kb-sync-archive"
        archive.parent.mkdir(parents=True, exist_ok=True)
        archive.write_text("stray\n", encoding="utf-8")

        _code, doc = self.run_cli("--merge", "--json")

        self.assertEqual(doc["reason"], "untracked-collision")
        self.assertEqual(doc["rescued"], [])
        self.assertTrue(doc["archive_error"])
        self.assertTrue((self.repo / self.SIGNAL).is_file())

    def test_directory_collision_is_reported_not_moved(self):
        # `ls-files --others` 只列目录里的文件，目录本身要按形态单独识别；
        # 目录不自动归档（搬目录等于搬用户的数据），只报出来。
        rel = "proposals/signals/dir-name.yaml"
        self.upstream({rel: "id: x\n"})
        local = self.repo / rel
        local.mkdir(parents=True)
        (local / "inner.txt").write_text("hi\n", encoding="utf-8")
        git(self.repo, "fetch", "-q", "origin")

        _code, show = self.run_cli("--show", "--json")
        self.assertEqual(show["collisions"], [rel])
        self.assertEqual(show["collisions_block"], [rel])
        self.assertEqual(show["collisions_archive"], [])

        _code, doc = self.run_cli("--merge", "--json")
        self.assertEqual(doc["reason"], "untracked-collision")
        self.assertTrue(local.is_dir())

    def test_archive_failure_reports_error_and_moved_files(self):
        files = {f"proposals/signals/s{n}.yaml": f"id: s{n}\n" for n in (0, 1)}
        self.upstream(files)
        for rel in files:
            self.write_local(rel, "local: 1\n")
        real_move = shutil.move
        calls = []

        def flaky(src, dst):
            calls.append(str(src))
            if len(calls) == 2:
                raise OSError("disk full")
            return real_move(src, dst)

        with mock.patch.object(kb_sync.shutil, "move", side_effect=flaky):
            _code, doc = self.run_cli("--merge", "--json")

        self.assertEqual(doc["reason"], "untracked-collision")
        self.assertEqual(len(doc["rescued"]), 1)
        self.assertIn("disk full", doc["archive_error"])
        self.assertTrue((self.repo / "proposals" / "signals" / "s0.yaml").is_file() is False)
        self.assertTrue((self.repo / "proposals" / "signals" / "s1.yaml").is_file())

    def test_archive_then_merge_failure_keeps_rescued_in_result(self):
        self.upstream({self.SIGNAL: "id: abc12345\n"})
        self.write_local(self.SIGNAL, "id: abc12345\noccurrences: 5\n")
        real = kb_sync.run_git

        def fake(args, cwd, timeout):
            if args and args[0] == "merge":
                return subprocess.CompletedProcess(args=["git", *args], returncode=1,
                                                   stdout="", stderr="fatal: merge failed\n")
            return real(args, cwd, timeout)

        with mock.patch.object(kb_sync, "run_git", side_effect=fake):
            _code, doc = self.run_cli("--merge", "--json")

        self.assertEqual(doc["reason"], "not-ff")
        self.assertEqual(doc["rescued"], [self.SIGNAL])
        self.assertIn("已归档", kb_sync.render_sync(doc))

    def test_show_reports_collisions_before_sync(self):
        # 后台提醒检查每 30 分钟 fetch 一次；`--show` 拿它留下的远端 ref 算同名文件，不联网。
        self.upstream({self.SIGNAL: "id: abc12345\n"})
        self.write_local(self.SIGNAL, "id: abc12345\noccurrences: 5\n")
        git(self.repo, "fetch", "-q", "origin")

        _code, doc = self.run_cli("--show", "--json")

        self.assertEqual(doc["behind"], 1)
        self.assertEqual(doc["collisions"], [self.SIGNAL])
        self.assertEqual(doc["collisions_archive"], [self.SIGNAL])
        self.assertEqual(doc["collisions_block"], [])
        self.assertFalse(doc["collisions_truncated"])

    def test_ignored_local_file_is_not_a_collision(self):
        # gitignore 覆盖的文件，git 会直接覆盖、不报错；把它当同名文件归档会改 .gitignore 的语义。
        self.upstream({"knowledge/a.yaml": "cases: []\n"})
        (self.repo / ".gitignore").write_text("knowledge/a.yaml\n", encoding="utf-8")
        git(self.repo, "add", ".gitignore")
        git(self.repo, "commit", "-qm", "ignore local")
        self.write_local("knowledge/a.yaml", "cases: local\n")
        git(self.repo, "fetch", "-q", "origin")

        _code, doc = self.run_cli("--show", "--json")

        self.assertEqual(doc["collisions"], [])
        self.assertEqual(doc["collisions_block"], [])


class CheckModeTest(ConfiguredCase):
    """`--check`：只 fetch、不合并、不看 sync.enabled；离线与失败冷却仍拦。"""

    def seed_failure(self, reason="timeout"):
        state = {"schema": "ascend-sleuth-kb-sync-state/1", "last_ok_at": "",
                 "attempted_at": kb_sync.now_iso(), "reason": reason,
                 "remote": "origin", "branch": "main"}
        path = self.repo / ".local" / "kb-sync-state.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state), encoding="utf-8")

    def test_check_fetches_when_sync_disabled(self):
        self.write_settings({"enabled": False})
        upstream = self.upstream({"knowledge/new.yaml": "cases: []\n"})
        code, doc = self.run_cli("--check", "--json")
        self.assertEqual(code, 0)
        self.assertTrue(doc["ok"])
        self.assertEqual(doc["reason"], "")
        # enabled 仍照实上报，只是不拦这一种模式。
        self.assertFalse(doc["enabled"])
        self.assertEqual(doc["merge"], "none")
        self.assertEqual(doc["remote_rev"], upstream)
        self.assertEqual(doc["behind"], 1)
        self.assertEqual(doc["surface"]["knowledge"], 1)

    def test_check_does_not_merge(self):
        self.upstream({"knowledge/a.yaml": "cases: []\n"})
        before = git(self.repo, "rev-parse", "HEAD")
        _code, doc = self.run_cli("--check", "--json")
        self.assertEqual(doc["merge"], "none")
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), before)
        self.assertFalse((self.repo / "knowledge" / "a.yaml").exists())

    def test_check_is_silent_when_offline(self):
        self.write_settings({"enabled": False})
        (self.repo / "sleuth.config.yaml").write_text(
            'schema: sleuth-config-v1\nsync:\n  mode: "offline"\n', encoding="utf-8")
        real = kb_sync.run_git
        calls = []

        def spy(args, cwd, timeout):
            calls.append(list(args))
            if "fetch" in args:
                raise AssertionError("offline 时 --check 也不应 fetch")
            return real(args, cwd, timeout)

        with mock.patch.object(kb_sync, "run_git", side_effect=spy):
            code, doc = self.run_cli("--check", "--json")
        self.assertEqual(code, 0)
        self.assertTrue(doc["offline"])
        self.assertFalse(doc["ok"])
        self.assertEqual(doc["reason"], "offline")
        self.assertFalse(any("fetch" in call for call in calls))

    def test_check_respects_failure_cooldown(self):
        self.seed_failure()
        self.upstream({"knowledge/a.yaml": "cases: []\n"})
        real = kb_sync.run_git
        calls = []

        def spy(args, cwd, timeout):
            calls.append(list(args))
            if "fetch" in args:
                raise AssertionError("冷却窗口内 --check 不应 fetch")
            return real(args, cwd, timeout)

        with mock.patch.object(kb_sync, "run_git", side_effect=spy):
            code, doc = self.run_cli("--check", "--json")
        self.assertEqual(code, 0)
        self.assertTrue(doc["skipped"])
        self.assertFalse(any("fetch" in call for call in calls))

    def test_check_force_retries_within_cooldown(self):
        self.seed_failure()
        upstream = self.upstream({"knowledge/a.yaml": "cases: []\n"})
        code, doc = self.run_cli("--check", "--json", "--force")
        self.assertEqual(code, 0)
        self.assertTrue(doc["ok"])
        self.assertFalse(doc["skipped"])
        self.assertEqual(doc["remote_rev"], upstream)


class ManualMergeBypassesEnabledTest(ConfiguredCase):
    """手动「立即同步」`--merge --force` 不受 sync.enabled 拦；不带 force 仍按关闭处理。"""

    def test_merge_force_merges_when_sync_disabled(self):
        self.write_settings({"enabled": False})
        upstream = self.upstream({"knowledge/a.yaml": "cases: []\n"})
        code, doc = self.run_cli("--merge", "--json", "--force")
        self.assertEqual(code, 0)
        self.assertTrue(doc["ok"])
        self.assertFalse(doc["enabled"])
        self.assertEqual(doc["merge"], "ff-only")
        self.assertEqual(doc["local_rev"], upstream)
        self.assertTrue((self.repo / "knowledge" / "a.yaml").is_file())

    def test_merge_without_force_stays_disabled(self):
        self.write_settings({"enabled": False})
        self.upstream({"knowledge/a.yaml": "cases: []\n"})
        real = kb_sync.run_git
        calls = []

        def spy(args, cwd, timeout):
            calls.append(list(args))
            if "fetch" in args:
                raise AssertionError("sync.enabled=false 且无 force 时 --merge 不应 fetch")
            return real(args, cwd, timeout)

        with mock.patch.object(kb_sync, "run_git", side_effect=spy):
            code, doc = self.run_cli("--merge", "--json")
        self.assertEqual(code, 0)
        self.assertFalse(doc["ok"])
        self.assertFalse(doc["enabled"])
        self.assertEqual(doc["reason"], "disabled")
        self.assertEqual(doc["merge"], "none")
        self.assertFalse(any("fetch" in call for call in calls))


class IdentityTest(ConfiguredCase):
    """归属仓（identity.remote）：同源比较、显式解析不到拦截、sync.remote 跟随。"""

    def add_remote(self, name: str):
        """把 origin 裸仓复制一份当第二个远端（同历史）。"""
        bare = self.base / f"{name}.git"
        git(self.base, "clone", "--bare", "-q", str(self.bare), str(bare))
        git(self.repo, "remote", "add", name, str(bare))
        return bare

    def push_upstream_to(self, name: str):
        """把 origin 裸仓的最新提交推到第二个远端，保持两仓同历史。"""
        git(self.repo, "fetch", "-q", "origin", "main")
        git(self.repo, "push", "-q", name, "origin/main:refs/heads/main")

    def test_default_identity_is_origin_and_not_explicit(self):
        data, _config, _problem = kb_sync.load_settings(self.repo)
        self.assertEqual(data["identity"], {"remote": "origin", "explicit": False})
        _code, doc = self.run_cli("--show", "--json")
        self.assertEqual(doc["identity_remote"], "origin")
        self.assertFalse(doc["identity_explicit"])
        self.assertTrue(doc["identity_resolved"])
        self.assertEqual(doc["identity_url"], str(self.bare))
        self.assertTrue(doc["same_repo"])

    def test_save_settings_drops_explicit(self):
        path = self.repo / ".local" / "settings.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({
            "schema": "ascend-sleuth-settings/1",
            "sync": {"remote": "origin", "branch": "main"},
            "identity": {"remote": "origin"},
        }), encoding="utf-8")
        data, _config, _problem = kb_sync.load_settings(self.repo)
        self.assertTrue(data["identity"]["explicit"])
        kb_sync.save_settings(self.repo, data)
        saved = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(saved["identity"], {"remote": "origin"})

    def test_sync_remote_follows_identity_when_unset(self):
        self.add_remote("team")
        self.write_settings_doc({
            "schema": "ascend-sleuth-settings/1",
            "sync": {"branch": "main", "enabled": True, "auto_merge": True},
            "identity": {"remote": "team"},
        })
        data, _config, _problem = kb_sync.load_settings(self.repo)
        self.assertEqual(data["sync"]["remote"], "team")
        _code, doc = self.run_cli("--show", "--json")
        self.assertEqual(doc["remote"], "team")
        self.assertEqual(doc["identity_remote"], "team")
        self.assertTrue(doc["same_repo"])

    def test_explicit_sync_remote_wins_over_identity(self):
        self.add_remote("team")
        self.write_settings(sync={"remote": "team"}, identity={"remote": "origin"})
        data, _config, _problem = kb_sync.load_settings(self.repo)
        self.assertEqual(data["sync"]["remote"], "team")

    def test_identity_second_remote_allows_fast_forward(self):
        self.add_remote("team")
        upstream = self.upstream({"knowledge/a.yaml": "cases: []\n"})
        self.push_upstream_to("team")
        self.write_settings(sync={"remote": "team"}, identity={"remote": "team"})
        code, doc = self.run_cli("--merge", "--json")
        self.assertEqual(code, 0)
        self.assertTrue(doc["ok"])
        self.assertTrue(doc["same_repo"])
        self.assertEqual(doc["merge"], "ff-only")
        self.assertEqual(doc["local_rev"], upstream)

    def test_explicit_identity_unresolved_blocks_merge(self):
        self.upstream({"knowledge/a.yaml": "cases: []\n"})
        self.write_settings(identity={"remote": "nowhere"})
        before = git(self.repo, "rev-parse", "HEAD")
        code, doc = self.run_cli("--merge", "--json")
        after = git(self.repo, "rev-parse", "HEAD")
        self.assertEqual(code, 0)
        self.assertTrue(doc["ok"])
        self.assertTrue(doc["identity_explicit"])
        self.assertFalse(doc["identity_resolved"])
        self.assertIsNone(doc["same_repo"])
        self.assertEqual(doc["merge"], "none")
        self.assertEqual(doc["reason"], "identity-unresolved")
        self.assertEqual(doc["behind"], 1)
        self.assertEqual(after, before)
        self.assertFalse((self.repo / "knowledge" / "a.yaml").exists())

    def test_missing_default_origin_does_not_block_merge(self):
        backup = self.base / "backup.git"
        git(self.base, "clone", "--bare", "-q", str(self.bare), str(backup))
        upstream = self.upstream({"knowledge/a.yaml": "cases: []\n"})
        git(self.repo, "fetch", "-q", "origin", "main")
        git(self.repo, "push", "-q", str(backup), "origin/main:refs/heads/main")
        git(self.repo, "remote", "remove", "origin")
        git(self.repo, "remote", "add", "backup", str(backup))
        self.write_settings(sync={"remote": "backup"})
        code, doc = self.run_cli("--merge", "--json")
        self.assertEqual(code, 0)
        self.assertTrue(doc["ok"])
        self.assertFalse(doc["identity_explicit"])
        self.assertFalse(doc["identity_resolved"])
        self.assertIsNone(doc["same_repo"])
        self.assertEqual(doc["merge"], "ff-only")
        self.assertEqual(doc["local_rev"], upstream)

    def test_save_settings_does_not_materialize_default_identity(self):
        # 旧配置没有 identity 段：一次普通写入不应把默认 origin 写成显式声明。
        self.write_settings()
        path = self.repo / ".local" / "settings.json"
        self.assertNotIn("identity", json.loads(path.read_text(encoding="utf-8")))
        data, _config, _problem = kb_sync.load_settings(self.repo)
        kb_sync.save_settings(self.repo, data)
        self.assertNotIn("identity", json.loads(path.read_text(encoding="utf-8")))
        again, _config2, _problem2 = kb_sync.load_settings(self.repo)
        self.assertFalse(again["identity"]["explicit"])

    def test_settings_save_keeps_missing_origin_compatible(self):
        # 默认 origin 不存在、单远端检出：面板保存（写 settings）之后仍应放行合并。
        backup = self.base / "backup.git"
        git(self.base, "clone", "--bare", "-q", str(self.bare), str(backup))
        upstream = self.upstream({"knowledge/a.yaml": "cases: []\n"})
        git(self.repo, "fetch", "-q", "origin", "main")
        git(self.repo, "push", "-q", str(backup), "origin/main:refs/heads/main")
        git(self.repo, "remote", "remove", "origin")
        git(self.repo, "remote", "add", "backup", str(backup))
        self.write_settings(sync={"remote": "backup"})
        data, _config, _problem = kb_sync.load_settings(self.repo)
        kb_sync.save_settings(self.repo, data)
        code, doc = self.run_cli("--merge", "--json")
        self.assertEqual(code, 0)
        self.assertFalse(doc["identity_explicit"])
        self.assertEqual(doc["merge"], "ff-only")
        self.assertEqual(doc["local_rev"], upstream)

    def test_human_show_reports_identity(self):
        self.write_settings(identity={"remote": "origin"})
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            kb_sync.main(["--root", str(self.repo), "--show"])
        text = out.getvalue()
        self.assertIn("归属仓", text)
        self.assertIn("解析：是", text)
        self.assertIn("同源：是", text)

    def test_human_show_marks_default_identity(self):
        self.write_settings()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            kb_sync.main(["--root", str(self.repo), "--show"])
        self.assertIn("origin（默认）", out.getvalue())


class CliTest(RepoCase):
    def test_bad_timeout_is_arg_error(self):
        proc = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "kb_sync.py"),
             "--root", str(self.repo), "--show", "--timeout", "0"],
            capture_output=True, text=True, encoding="utf-8", timeout=60,
        )
        self.assertEqual(proc.returncode, 2)

    def test_human_show_reports_config_and_ref(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = kb_sync.main(["--root", str(self.repo), "--show"])
        self.assertEqual(code, 0)
        text = out.getvalue()
        self.assertIn("知识库同步", text)
        self.assertIn("同步状态  可同步", text)
        self.assertIn("origin/main", text)
        self.assertIn("本机 HEAD", text)


class PanelCacheCase(RepoCase):
    """--show 落盘上次读数、--cached 读回时间：面板「进页先标刷新中」的数据面。"""

    def test_show_writes_panel_cache(self):
        code, doc = self.run_cli("--show", "--json")
        self.assertEqual(code, 0)
        path = kb_sync.panel_cache_path(self.repo)
        self.assertTrue(path.is_file())
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
        self.assertEqual(raw["schema"], kb_sync.SCHEMA_PANEL_CACHE)
        self.assertTrue(raw["at"])
        self.assertTrue(raw["result"])

    def test_cached_reports_written_at(self):
        self.run_cli("--show", "--json")
        code, doc = self.run_cli("--cached", "--json")
        self.assertEqual(code, 0)
        self.assertTrue(doc["cached"])
        self.assertTrue(doc["cached_at"])

    def test_cached_without_cache_says_not_cached(self):
        code, doc = self.run_cli("--cached", "--json")
        self.assertEqual(code, 0)
        self.assertFalse(doc["cached"])
        self.assertEqual(doc["cached_at"], "")

    def test_cached_tolerates_corrupt_cache(self):
        path = kb_sync.panel_cache_path(self.repo)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("not-json{", encoding="utf-8")
        code, doc = self.run_cli("--cached", "--json")
        self.assertEqual(code, 0)
        self.assertFalse(doc["cached"])

    def test_cached_does_not_run_git(self):
        self.run_cli("--show", "--json")

        def spy(args, cwd, timeout):
            raise AssertionError("--cached 不应跑 git")

        with mock.patch.object(kb_sync, "run_git", side_effect=spy):
            code, doc = self.run_cli("--cached", "--json")
        self.assertEqual(code, 0)
        self.assertTrue(doc["cached"])


if __name__ == "__main__":
    unittest.main()


class ModuleAliasTest(unittest.TestCase):
    def test_library_module_shares_the_public_namespace(self):
        import _kb_sync as lib
        import kb_sync
        self.assertIs(kb_sync, lib)
