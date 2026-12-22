# -*- coding: utf-8 -*-
"""install.py 的判定：更新怎么判、DSH 插件怎么规划与跳过、退出码怎么归一、下一步说了什么。

只测判定函数与桩住子进程的跳过 / 失败分支，不起真实 DSH、不改本机 profile。
install.py 的其余部分是子进程编排（git / enable / doctor），那几步各自有自己的检查与测试。
"""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import install  # noqa: E402


class DecideUpdateTest(unittest.TestCase):
    def test_no_update_wins_over_everything(self):
        self.assertEqual(install.UPDATE_SKIP, install.decide_update(True, True, True, True))

    def test_not_a_git_checkout(self):
        self.assertEqual(install.UPDATE_NOT_GIT, install.decide_update(False, False, False, False))

    def test_dirty_worktree_blocks_pull(self):
        self.assertEqual(install.UPDATE_DIRTY, install.decide_update(False, True, True, True))

    def test_no_upstream_blocks_pull(self):
        self.assertEqual(install.UPDATE_NO_UPSTREAM, install.decide_update(False, True, False, False))

    def test_clean_checkout_with_upstream_pulls(self):
        self.assertEqual(install.UPDATE_PULL, install.decide_update(False, True, False, True))


class SummarizeTest(unittest.TestCase):
    def test_all_green_is_success_without_findings(self):
        code, findings = install.summarize(0, 0, 0, False)
        self.assertEqual(0, code)
        self.assertEqual([], findings)

    def test_doctor_blocked_is_a_finding(self):
        code, findings = install.summarize(0, 0, 2, False)
        self.assertEqual(1, code)
        self.assertEqual(1, len(findings))

    def test_doctor_skipped_is_not_a_finding(self):
        code, findings = install.summarize(0, 0, None, False)
        self.assertEqual(0, code)
        self.assertEqual([], findings)

    def test_doctor_not_in_checkout_is_a_finding(self):
        code, findings = install.summarize(0, 0, 3, False)
        self.assertEqual(1, code)
        self.assertEqual(1, len(findings))

    def test_unknown_doctor_code_is_a_finding(self):
        code, findings = install.summarize(0, 0, 7, False)
        self.assertEqual(1, code)
        self.assertEqual(1, len(findings))

    def test_failed_update_is_a_finding_even_when_the_rest_is_green(self):
        code, findings = install.summarize(0, 0, 0, True)
        self.assertEqual(1, code)
        self.assertEqual(1, len(findings))

    def test_enable_and_check_failures_are_separate_findings(self):
        code, findings = install.summarize(1, 1, 0, False)
        self.assertEqual(1, code)
        self.assertEqual(2, len(findings))


class HeadlineTest(unittest.TestCase):
    def test_findings_take_precedence(self):
        self.assertIn("1 项", install.headline(0, ["x"]))

    def test_skipped_doctor_is_not_reported_as_clean(self):
        line = install.headline(None, [])
        self.assertIn("--no-doctor", line)

    def test_clean_run_with_doctor(self):
        line = install.headline(0, [])
        self.assertIn("体检无阻断项", line)


class ParseLinkedAgentsTest(unittest.TestCase):
    def test_reads_ok_lines_in_order_and_ignores_skipped(self):
        text = (
            "[DeepSeek Harness] ✅ 正常：/x/.dsh/skills -> ../skills（symlink）\n"
            "[Claude Code] ✅ 正常：/x/.claude/skills -> ../skills（symlink）\n"
            "[跳过] Cursor：~/.cursor 不存在、PATH 上没有 cursor\n"
        )
        self.assertEqual(
            ["DeepSeek Harness", "Claude Code"], install.parse_linked_agents(text),
        )

    def test_no_ok_lines_gives_empty_list(self):
        self.assertEqual([], install.parse_linked_agents("[跳过] Cursor：没有装\n"))

    def test_same_agent_is_not_listed_twice(self):
        text = "[Codex] ✅ 正常：a\n[Codex] ✅ 正常：b\n"
        self.assertEqual(["Codex"], install.parse_linked_agents(text))


class NextStepsTest(unittest.TestCase):
    def test_says_where_to_open_the_agent_and_how_to_diagnose(self):
        repo = Path("somewhere") / "ascend-sleuth"
        steps = install.next_steps(repo, [])
        joined = "\n".join(steps)
        self.assertIn(str(repo), joined)
        self.assertIn("/diagnose", joined)
        self.assertIn("不是全局安装", joined)

    def test_gives_one_open_hint_per_linked_agent(self):
        steps = install.next_steps(Path("x"), ["Claude Code", "DeepSeek Harness"])
        joined = "\n".join(steps)
        self.assertIn("Claude Code", joined)
        self.assertIn("claude", joined)
        self.assertIn("DSH", joined)

    def test_unknown_agent_label_gets_no_hint(self):
        steps = install.next_steps(Path("x"), ["Not An Agent"])
        self.assertFalse(any("Not An Agent" in line for line in steps))


class PlanPluginsTest(unittest.TestCase):
    """逐包动作的判定：与 skills/preload-panel 的快检口径一致。"""

    def _pkg(self, name="dsh-sleuth-panels", kind="未登记", bundle=False, dependency=None,
             override=None, installed=None, local="1.0.0", error=None, missing=None,
             directory=None, with_repo=True):
        item = {
            "name": name, "kind": kind, "bundle": bundle, "dependency": dependency,
            "override": override, "generation": None, "installedVersion": installed,
            "error": error,
        }
        if with_repo:
            item["repo"] = {
                "name": name,
                "dir": directory if directory is not None else f"/repo/{name}",
                "version": local, "missing": missing or [],
            }
        return item

    def _one(self, pkg, repo_dir=Path("/repo")):
        plan = install.plan_plugins({"profile": "web", "packages": [pkg]}, repo_dir)
        self.assertEqual(1, len(plan))
        return plan[0]

    def test_missing_package_is_installed(self):
        self.assertEqual(install.PLUGIN_INSTALL, self._one(self._pkg())["action"])

    def test_unregistered_but_bundle_present_is_reinstalled(self):
        entry = self._one(self._pkg(bundle=True))
        self.assertEqual(install.PLUGIN_INSTALL, entry["action"])
        self.assertIn("登记不完整", entry["reason"])

    def test_complete_link_to_this_checkout_is_kept(self):
        entry = self._one(self._pkg(kind="link", bundle=True, dependency="link:/repo"))
        self.assertEqual(install.PLUGIN_KEEP, entry["action"])

    def test_link_to_another_checkout_is_reinstalled(self):
        entry = self._one(self._pkg(kind="link", bundle=True, dependency="link:/elsewhere"))
        self.assertEqual(install.PLUGIN_INSTALL, entry["action"])
        self.assertIn("别的目录", entry["reason"])

    def test_incomplete_link_is_reinstalled(self):
        entry = self._one(self._pkg(kind="link", bundle=False, dependency="link:/repo"))
        self.assertEqual(install.PLUGIN_INSTALL, entry["action"])
        self.assertIn("登记不完整", entry["reason"])

    def test_snapshot_same_version_is_kept(self):
        entry = self._one(self._pkg(kind="快照", bundle=True, installed="1.0.0", local="1.0.0"))
        self.assertEqual(install.PLUGIN_KEEP, entry["action"])

    def test_snapshot_override_version_used_when_generation_missing(self):
        override = "link:../.generations/live/dsh-sleuth-panels+1.2.3+abc123/node_modules/dsh-sleuth-panels"
        entry = self._one(self._pkg(kind="快照", bundle=True, override=override, local="1.2.3"))
        self.assertEqual("1.2.3", entry["installed_version"])
        self.assertEqual(install.PLUGIN_KEEP, entry["action"])

    def test_snapshot_older_version_needs_sync(self):
        entry = self._one(self._pkg(kind="快照", bundle=True, installed="0.9.0", local="1.0.0"))
        self.assertEqual(install.PLUGIN_SYNC, entry["action"])

    def test_snapshot_missing_bundle_only_needs_enable(self):
        entry = self._one(self._pkg(kind="快照", bundle=False, installed="1.0.0", local="1.0.0"))
        self.assertEqual(install.PLUGIN_ENABLE, entry["action"])

    def test_version_kind_older_version_needs_sync(self):
        entry = self._one(self._pkg(kind="版本", bundle=True, dependency="0.9.0", installed="0.9.0", local="1.0.0"))
        self.assertEqual(install.PLUGIN_SYNC, entry["action"])

    def test_unreadable_profile_is_blocked(self):
        entry = self._one(self._pkg(error="package.json 不存在", with_repo=False))
        self.assertEqual(install.PLUGIN_BLOCKED, entry["action"])
        self.assertIn("package.json", entry["reason"])

    def test_missing_artifacts_are_blocked(self):
        entry = self._one(self._pkg(missing=["lib/client.js"]))
        self.assertEqual(install.PLUGIN_BLOCKED, entry["action"])
        self.assertIn("lib/client.js", entry["reason"])

    def test_snapshot_without_repo_version_is_blocked(self):
        entry = self._one(self._pkg(kind="快照", bundle=True, installed="1.0.0", local=None))
        self.assertEqual(install.PLUGIN_BLOCKED, entry["action"])


class PluginChannelTest(unittest.TestCase):
    def test_cli_wins_over_web(self):
        report = {"cli": {"command": "/opt/dsh", "prefixArgs": []}, "webTarget": {"base": "http://127.0.0.1:1"}}
        self.assertEqual(install.CHANNEL_CLI, install.plugin_channel(report))

    def test_web_target_used_when_no_cli(self):
        report = {"cli": {"command": None, "prefixArgs": []}, "webTarget": {"base": "http://127.0.0.1:1"}}
        self.assertEqual(install.CHANNEL_HTTP, install.plugin_channel(report))

    def test_no_channel(self):
        report = {"cli": {"command": None, "prefixArgs": []}, "webTarget": None}
        self.assertEqual(install.CHANNEL_NONE, install.plugin_channel(report))


class BuildPluginTasksTest(unittest.TestCase):
    def _report(self, cli_command="/opt/dsh", prefix=None, web=None):
        return {
            "profile": "web",
            "cli": {"command": cli_command, "prefixArgs": prefix or []},
            "webTarget": web,
        }

    def _entry(self, action, name="dsh-sleuth-panels", directory="/repo/dsh-sleuth-panels"):
        return {"name": name, "action": action, "package_dir": directory, "reason": None}

    def test_install_uses_bundled_cli_with_prefix_args(self):
        tasks, deferred, blocked = install.build_plugin_tasks(
            [self._entry(install.PLUGIN_INSTALL)],
            self._report(cli_command="/usr/bin/node", prefix=["/opt/dsh.js"]),
            install.CHANNEL_CLI, "node",
        )
        self.assertEqual([], deferred)
        self.assertEqual([], blocked)
        self.assertEqual(1, len(tasks))
        self.assertEqual(install.CHANNEL_CLI, tasks[0]["route"])
        self.assertEqual(
            ["/opt/dsh.js", "plugin", "--profile", "web", "add", "/repo/dsh-sleuth-panels"],
            tasks[0]["args"],
        )

    def test_install_falls_back_to_panel_install_without_cli(self):
        tasks, _, _ = install.build_plugin_tasks(
            [self._entry(install.PLUGIN_INSTALL)],
            self._report(cli_command=None, web={"base": "http://127.0.0.1:1"}),
            install.CHANNEL_HTTP, "/usr/bin/node",
        )
        self.assertEqual(install.CHANNEL_HTTP, tasks[0]["route"])
        self.assertEqual("/usr/bin/node", tasks[0]["command"])
        self.assertEqual("--spec", tasks[0]["args"][1])
        self.assertTrue(tasks[0]["args"][0].endswith("panel_install.js"))
        self.assertEqual("/repo/dsh-sleuth-panels", tasks[0]["args"][2])

    def test_stale_snapshot_uses_http_even_when_cli_exists(self):
        tasks, deferred, _ = install.build_plugin_tasks(
            [self._entry(install.PLUGIN_SYNC, name="dsh-sleuth-panels")],
            self._report(cli_command="/opt/dsh", web={"base": "http://127.0.0.1:1"}),
            install.CHANNEL_CLI, "/usr/bin/node",
        )
        self.assertEqual([], deferred)
        self.assertEqual(install.CHANNEL_HTTP, tasks[0]["route"])

    def test_stale_snapshot_with_cli_only_is_deferred(self):
        tasks, deferred, _ = install.build_plugin_tasks(
            [self._entry(install.PLUGIN_SYNC)],
            self._report(cli_command="/opt/dsh", web=None),
            install.CHANNEL_CLI, "/usr/bin/node",
        )
        self.assertEqual([], tasks)
        self.assertEqual(["dsh-sleuth-panels"], [one["name"] for one in deferred])

    def test_keep_is_not_tasked_and_blocked_is_reported(self):
        tasks, deferred, blocked = install.build_plugin_tasks(
            [
                self._entry(install.PLUGIN_KEEP),
                {**self._entry(install.PLUGIN_BLOCKED, name="dsh-sleuth-copilot"), "reason": "仓库产物缺"},
            ],
            self._report(), install.CHANNEL_CLI, "/usr/bin/node",
        )
        self.assertEqual([], tasks)
        self.assertEqual([], deferred)
        self.assertEqual(["dsh-sleuth-copilot"], [one["name"] for one in blocked])

    def test_windows_cmd_shim_needs_shell(self):
        self.assertTrue(install.needs_cmd_shell("C:/DSH/dsh.cmd", "nt"))
        self.assertTrue(install.needs_cmd_shell("C:/DSH/dsh.BAT", "nt"))
        self.assertFalse(install.needs_cmd_shell("C:/DSH/dsh.exe", "nt"))
        self.assertFalse(install.needs_cmd_shell("/opt/dsh", "posix"))


class DescribePluginStatusTest(unittest.TestCase):
    def test_renders_each_state(self):
        repo_dir = Path("/repo")
        cases = [
            ({"name": "a", "error": None, "kind": "未登记", "bundle": False,
              "repo": {"dir": "/repo/a", "version": "1.0.0", "missing": []}, "installedVersion": None}, "未装"),
            ({"name": "b", "error": None, "kind": "快照", "bundle": True,
              "repo": {"dir": "/repo/b", "version": "1.2.0", "missing": []}, "installedVersion": "1.0.0"}, "落后"),
            ({"name": "c", "error": None, "kind": "link", "bundle": True, "dependency": "link:/repo",
              "repo": {"dir": "/repo/c", "version": "1.0.0", "missing": []}, "installedVersion": None}, "指向本仓"),
        ]
        for status, want in cases:
            with self.subTest(name=status["name"]):
                self.assertIn(want, install.describe_package_status(status, repo_dir))


class RunPluginStepTest(unittest.TestCase):
    """跳过与失败的分界：没条件装不算失败，尝试了却失败或复核不过才算发现。"""

    def _report(self, package, cli_command=None, web=None):
        return {
            "profile": "web",
            "cli": {"command": cli_command, "prefixArgs": []},
            "webTarget": web,
            "packages": [package],
        }

    def _missing(self, name="dsh-sleuth-panels"):
        return {
            "name": name, "error": None, "dependency": None, "override": None,
            "bundle": False, "generation": None, "kind": "未登记", "installedVersion": None,
            "repo": {"name": name, "dir": f"/repo/{name}", "version": "1.0.0", "missing": []},
        }

    def _installed_link(self, name="dsh-sleuth-panels"):
        return {
            "name": name, "error": None, "dependency": "link:" + str(install.REPO_DIR),
            "override": None, "bundle": True, "generation": None, "kind": "link",
            "installedVersion": None,
            "repo": {"name": name, "dir": f"/repo/{name}", "version": "1.0.0", "missing": []},
        }

    def _run(self, node="/usr/bin/node", **patches):
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), mock.patch("shutil.which", return_value=node):
            patcher = mock.patch.multiple(install, **patches) if patches else contextlib.nullcontext()
            with patcher:
                outcome = install.run_plugin_step(False)
        return outcome, buf.getvalue()

    def test_no_plugins_flag_skips_quietly(self):
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            outcome = install.run_plugin_step(True)
        self.assertEqual([], outcome["findings"])
        self.assertEqual([], outcome["next_steps"])
        self.assertIn("--no-plugins", buf.getvalue())

    def test_missing_node_is_a_skip_not_a_finding(self):
        outcome, text = self._run(node=None)
        self.assertEqual([], outcome["findings"])
        self.assertTrue(any("Node" in line for line in outcome["next_steps"]))
        self.assertIn("没有 Node", text)

    def test_undetectable_dsh_is_a_skip_not_a_finding(self):
        outcome, _ = self._run(**{
            "read_plugin_status": mock.Mock(return_value=(2, None, "定不到当前 profile")),
        })
        self.assertEqual([], outcome["findings"])
        joined = "\n".join(outcome["next_steps"])
        self.assertIn("profile", joined)
        self.assertIn("/preload-panel", joined)

    def test_no_channel_is_a_skip_with_remedy(self):
        report = self._report(self._missing())
        outcome, _ = self._run(**{
            "read_plugin_status": mock.Mock(return_value=(0, report, "")),
        })
        self.assertEqual([], outcome["findings"])
        joined = "\n".join(outcome["next_steps"])
        self.assertIn("/preload-panel", joined)
        self.assertIn("插件", joined)

    def test_successful_cli_install_rechecks_and_asks_for_restart(self):
        before = self._report(self._missing(), cli_command="/opt/dsh")
        after = self._report(self._installed_link(), cli_command="/opt/dsh")
        runner = mock.Mock(return_value=(0, "added"))
        outcome, text = self._run(**{
            "read_plugin_status": mock.Mock(side_effect=[(0, before, ""), (0, after, "")]),
            "execute_plugin_task": runner,
        })
        self.assertEqual([], outcome["findings"])
        self.assertEqual(1, runner.call_count)
        task = runner.call_args[0][0]
        self.assertEqual(install.CHANNEL_CLI, task["route"])
        self.assertEqual("add", task["args"][-2])
        self.assertTrue(any("重启 DSH" in line for line in outcome["next_steps"]))
        self.assertIn("装完复核", text)

    def test_failed_install_is_a_finding(self):
        before = self._report(self._missing(), cli_command="/opt/dsh")
        runner = mock.Mock(return_value=(1, "pnpm 拉取失败"))
        outcome, _ = self._run(**{
            "read_plugin_status": mock.Mock(side_effect=[(0, before, ""), (0, before, "")]),
            "execute_plugin_task": runner,
        })
        self.assertTrue(any("安装失败" in line for line in outcome["findings"]))
        self.assertTrue(any("dsh-sleuth-panels" in line for line in outcome["findings"]))

    def test_stale_snapshot_with_cli_only_is_deferred_not_failed(self):
        stale = {
            "name": "dsh-sleuth-panels", "error": None, "dependency": "0.9.0", "override": None,
            "bundle": True, "generation": "0.9.0", "kind": "快照", "installedVersion": "0.9.0",
            "repo": {"name": "dsh-sleuth-panels", "dir": "/repo/dsh-sleuth-panels", "version": "1.0.0", "missing": []},
        }
        report = self._report(stale, cli_command="/opt/dsh")
        runner = mock.Mock()
        outcome, _ = self._run(**{
            "read_plugin_status": mock.Mock(return_value=(0, report, "")),
            "execute_plugin_task": runner,
        })
        self.assertEqual([], outcome["findings"])
        self.assertEqual(0, runner.call_count)
        self.assertTrue(any("运行中的 DSH" in line for line in outcome["next_steps"]))


class SummarizePluginFindingsTest(unittest.TestCase):
    def test_plugin_finding_makes_install_exit_one(self):
        code, findings = install.summarize(0, 0, 0, False, ["DSH 插件安装失败：x"])
        self.assertEqual(1, code)
        self.assertIn("DSH 插件安装失败：x", findings)

    def test_no_plugin_findings_keeps_clean_run(self):
        code, findings = install.summarize(0, 0, 0, False, [])
        self.assertEqual(0, code)
        self.assertEqual([], findings)


class NextStepsPluginTest(unittest.TestCase):
    def test_plugin_steps_are_inserted(self):
        steps = install.next_steps(Path("x"), [], ["重启 DSH 后加载新插件"])
        self.assertIn("重启 DSH 后加载新插件", steps)
        self.assertIn("/diagnose", "\n".join(steps))


class ShellEntryTest(unittest.TestCase):
    """install.sh 的参数与拒绝分支：这些行为没有别的门在钉，只能由用例钉。"""

    @unittest.skipUnless(os.name == "posix", "需要 sh")
    def _run(self, *args):
        return subprocess.run(
            ["sh", str(ROOT / "install.sh"), *args],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
        )

    @unittest.skipUnless(os.name == "posix", "需要 sh")
    def test_help_exits_zero(self):
        proc = self._run("--help")
        self.assertEqual(0, proc.returncode)
        self.assertIn("--dir", proc.stdout)
        self.assertIn("--no-plugins", proc.stdout)

    @unittest.skipUnless(os.name == "posix", "需要 sh")
    def test_unknown_argument_is_usage_error(self):
        proc = self._run("--bogus")
        self.assertEqual(2, proc.returncode)
        self.assertIn("不认识的参数", proc.stderr)

    @unittest.skipUnless(os.name == "posix", "需要 sh")
    def test_missing_value_is_usage_error(self):
        for flag in ("--dir", "--repo", "--ref"):
            with self.subTest(flag=flag):
                proc = self._run(flag)
                self.assertEqual(2, proc.returncode)
                self.assertIn("缺少取值", proc.stderr)

    @unittest.skipUnless(os.name == "posix", "需要 sh")
    def test_empty_value_is_usage_error(self):
        for flag in ("--dir", "--repo", "--ref"):
            with self.subTest(flag=flag):
                proc = self._run(flag, "")
                self.assertEqual(2, proc.returncode)
                self.assertIn("缺少取值", proc.stderr)

    @unittest.skipUnless(os.name == "posix" and shutil.which("git") is not None,
                         "需要 sh 与 git")
    def test_existing_non_checkout_dir_is_left_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            keep = Path(tmp) / "keepme"
            keep.write_text("mine", encoding="utf-8")
            proc = self._run("--dir", tmp)
            self.assertEqual(2, proc.returncode)
            self.assertIn("未改动", proc.stderr)
            self.assertEqual("mine", keep.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
