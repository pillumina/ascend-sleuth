# -*- coding: utf-8 -*-
"""plugins_sync.py 的判定：状态汇总、待重启标记、生效归类与执行结果。

只测模块函数并用桩替换子进程 / 探活；不碰本机真实 DSH profile，不写真实仓库 .local。
"""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import plugins_sync  # noqa: E402


def _report(packages, cli_command="/opt/dsh", web=None, profile="web", prefix=None):
    return {
        "profile": profile,
        "cli": {"command": cli_command, "prefixArgs": prefix or []},
        "webTarget": web,
        "packages": packages,
    }


def _pkg(name="dsh-sleuth-panels", kind="未登记", bundle=False, dependency=None, override=None,
         installed=None, local="1.0.0", error=None, missing=None):
    item = {
        "name": name, "kind": kind, "bundle": bundle, "dependency": dependency,
        "override": override, "generation": None, "installedVersion": installed,
        "error": error,
    }
    if error is None:
        item["repo"] = {"name": name, "dir": f"/repo/{name}", "version": local, "missing": missing or []}
    return item


class BuildStatusTest(unittest.TestCase):
    def test_mixed_packages_summary_and_counts(self):
        packages = [
            _pkg("a", kind="link", bundle=True, dependency="link:/repo/a"),
            _pkg("b", kind="快照", bundle=True, installed="0.9.0", local="1.0.0"),
            _pkg("c"),
            _pkg("d", kind="快照", bundle=False, installed="1.0.0", local="1.0.0"),
            _pkg("e", error="package.json 不存在"),
        ]
        status = plugins_sync.build_status_from_report(_report(packages), Path("/repo"))
        self.assertEqual("ok", status["state"])
        self.assertEqual(5, status["total"])
        self.assertEqual(1, status["ready"])
        self.assertEqual(3, status["pending_count"])
        self.assertEqual(1, len(status["blocked"]))
        self.assertEqual("cli", status["channel"])
        self.assertTrue(status["can_apply"])
        self.assertIn("1/5 已就绪", status["summary"])
        self.assertIn("1 个待装", status["summary"])
        self.assertIn("1 个版本落后", status["summary"])
        self.assertIn("1 个待补登记", status["summary"])
        self.assertIn("1 个无法自动处理", status["summary"])
        states = {p["name"]: p["state"] for p in status["packages"]}
        self.assertEqual({"a": "keep", "b": "sync", "c": "install", "d": "enable", "e": "blocked"}, states)

    def test_all_latest_summary(self):
        status = plugins_sync.build_status_from_report(
            _report([_pkg("a", kind="link", bundle=True, dependency="link:/repo/a")]), Path("/repo"))
        self.assertEqual("已装 1/1，全部最新", status["summary"])
        self.assertEqual(0, status["pending_count"])
        self.assertFalse(status["can_apply"])

    def test_no_channel_blocks_apply_with_reason(self):
        status = plugins_sync.build_status_from_report(
            _report([_pkg("a")], cli_command=None, web=None), Path("/repo"))
        self.assertEqual("none", status["channel"])
        self.assertFalse(status["can_apply"])
        self.assertIn("DSH 命令行", status["apply_block_reason"])

    def test_http_channel_can_apply(self):
        status = plugins_sync.build_status_from_report(
            _report([_pkg("a")], cli_command=None, web={"base": "http://127.0.0.1:1"}), Path("/repo"))
        self.assertEqual("http", status["channel"])
        self.assertTrue(status["can_apply"])


class CollectStatusTest(unittest.TestCase):
    def test_no_node(self):
        with mock.patch("plugins_sync.shutil.which", return_value=None):
            status = plugins_sync.collect_status(Path("/repo"), None)
        self.assertEqual("no-node", status["state"])
        self.assertIn("Node", status["summary"])

    def test_undetectable_dsh_keeps_short_reason(self):
        detail = "定不到当前 profile（/x/profiles 下有：a、b）"
        with mock.patch.object(plugins_sync, "read_plugin_status", return_value=(2, None, detail)):
            status = plugins_sync.collect_status(Path("/repo"), "node")
        self.assertEqual("no-dsh", status["state"])
        self.assertEqual("定不到当前 profile", status["reason"])
        self.assertEqual(detail, status["detail"])
        self.assertEqual("无法检查：定不到当前 profile", status["summary"])

    def test_status_failed(self):
        with mock.patch.object(plugins_sync, "read_plugin_status", return_value=(1, None, "boom")):
            status = plugins_sync.collect_status(Path("/repo"), "node")
        self.assertEqual("status-failed", status["state"])
        self.assertEqual("boom", status["reason"])

    def test_ok_attaches_restart_pending_by_host_start(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            marker = repo / ".local" / "m.json"
            plugins_sync.write_restart_pending(repo, ["a"], marker_path=marker, now_ms=2000)
            pkg = _pkg("a", kind="link", bundle=True, dependency=f"link:{repo}/a")
            pkg["repo"]["dir"] = str(repo / "a")
            report = _report([pkg])
            with mock.patch.object(plugins_sync, "read_plugin_status", return_value=(0, report, "")):
                pending = plugins_sync.collect_status(repo, "node", host_start_ms=1000, marker_path=marker)
                stale = plugins_sync.collect_status(repo, "node", host_start_ms=3000, marker_path=marker)
        self.assertTrue(pending["restart_pending"]["active"])
        self.assertEqual(["a"], pending["restart_pending"]["packages"])
        self.assertFalse(stale["restart_pending"]["active"])


class RestartPendingMarkerTest(unittest.TestCase):
    def test_write_merges_with_existing_active_packages(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            marker = repo / ".local" / "m.json"
            first = plugins_sync.write_restart_pending(repo, ["a"], marker_path=marker, now_ms=1000)
            second = plugins_sync.write_restart_pending(repo, ["b", "a"], marker_path=marker, now_ms=2000)
            self.assertEqual(["a"], first["packages"])
            self.assertEqual(["a", "b"], second["packages"])
            self.assertEqual(2000, second["written_at_ms"])
            self.assertFalse(plugins_sync.read_restart_pending(repo, 2500, marker)["active"])

    def test_write_ignores_stale_marker_from_previous_process(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            marker = repo / ".local" / "m.json"
            plugins_sync.write_restart_pending(repo, ["old"], marker_path=marker, now_ms=1000)
            merged = plugins_sync.write_restart_pending(
                repo, ["new"], marker_path=marker, now_ms=2000, host_start_ms=1500)
        self.assertEqual(["new"], merged["packages"])

    def test_invalid_marker_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            marker = repo / "m.json"
            marker.write_text("not json", encoding="utf-8")
            self.assertFalse(plugins_sync.read_restart_pending(repo, None, marker)["active"])
            marker.write_text('{"written_at_ms": 10, "packages": []}', encoding="utf-8")
            self.assertFalse(plugins_sync.read_restart_pending(repo, None, marker)["active"])

    def test_marker_without_host_start_is_active(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            marker = repo / "m.json"
            plugins_sync.write_restart_pending(repo, ["a"], marker_path=marker, now_ms=1000)
            info = plugins_sync.read_restart_pending(repo, None, marker)
        self.assertTrue(info["active"])
        self.assertIn("DSH Desktop", info["message"])


class ClassifyRestartTest(unittest.TestCase):
    def test_http_outputs(self):
        cases = [
            ("安装结果：stage=install changed=true application=restart-required",
             plugins_sync.RESTART_NEED),
            ("版本不一致：换装。\n装好了：changed=true application=applied", plugins_sync.RESTART_NEED),
            ("已装，使能结果：changed=false application=applied", plugins_sync.RESTART_REFRESH),
            ("已是最新（x 1.0.0）：快照安装，版本一致，不用重装。", plugins_sync.RESTART_REFRESH),
            ("没有可识别的状态行", plugins_sync.RESTART_UNKNOWN),
        ]
        for text, want in cases:
            with self.subTest(text=text[:18]):
                kind, _ = plugins_sync.classify_restart(
                    {"name": "x", "route": plugins_sync.CHANNEL_HTTP}, {}, _report([]), 0, text)
                self.assertEqual(want, kind)

    def test_failed_task_is_none(self):
        kind, _ = plugins_sync.classify_restart(
            {"name": "x", "route": plugins_sync.CHANNEL_HTTP}, {}, _report([]), 1, "changed=true")
        self.assertEqual("none", kind)

    def test_cli_new_install_probe_405_needs_restart(self):
        entry = {"name": "dsh-sleuth-panels", "action": "install", "kind": "未登记"}
        report = _report([], web={"base": "http://127.0.0.1:9"})
        with mock.patch.object(plugins_sync, "probing_route", return_value=(False, "探活回 405，宿主半还没加载")) as probe:
            kind, why = plugins_sync.classify_restart({"name": "dsh-sleuth-panels", "route": "cli"}, entry, report, 0, "")
        self.assertEqual(plugins_sync.RESTART_NEED, kind)
        self.assertIn("405", why)
        probe.assert_called_once_with("http://127.0.0.1:9", "dsh-sleuth-panels")

    def test_cli_new_install_probe_401_refresh_only(self):
        entry = {"name": "dsh-sleuth-panels", "action": "install", "kind": "未登记"}
        report = _report([], web={"base": "http://127.0.0.1:9"})
        with mock.patch.object(plugins_sync, "probing_route", return_value=(True, "探活回 401，宿主半已在加载")):
            kind, _ = plugins_sync.classify_restart({"name": "dsh-sleuth-panels", "route": "cli"}, entry, report, 0, "")
        self.assertEqual(plugins_sync.RESTART_REFRESH, kind)

    def test_cli_without_probe_is_unknown(self):
        entry = {"name": "dsh-sleuth-panels", "action": "install", "kind": "未登记"}
        with mock.patch.object(plugins_sync, "probing_route", return_value=(None, "没有可用的探活地址")):
            kind, why = plugins_sync.classify_restart({"name": "dsh-sleuth-panels", "route": "cli"}, entry, _report([]), 0, "")
        self.assertEqual(plugins_sync.RESTART_UNKNOWN, kind)
        self.assertIn("无法确认新插件", why)

    def test_cli_existing_link_probe_401_is_still_unknown(self):
        entry = {"name": "dsh-sleuth-panels", "action": "install", "kind": "link"}
        with mock.patch.object(plugins_sync, "probing_route", return_value=(True, "探活回 401，宿主半已在加载")):
            kind, why = plugins_sync.classify_restart({"name": "dsh-sleuth-panels", "route": "cli"}, entry, _report([]), 0, "")
        self.assertEqual(plugins_sync.RESTART_UNKNOWN, kind)
        self.assertIn("无法确认宿主", why)


class BuildRestartPlanTest(unittest.TestCase):
    def test_groups_only_successful_actions(self):
        actions = [
            {"name": "a", "ok": True, "restart": plugins_sync.RESTART_NEED},
            {"name": "b", "ok": True, "restart": plugins_sync.RESTART_REFRESH},
            {"name": "c", "ok": True, "restart": plugins_sync.RESTART_UNKNOWN},
            {"name": "d", "ok": False, "restart": plugins_sync.RESTART_NEED},
            {"name": "a", "ok": True, "restart": plugins_sync.RESTART_NEED},
        ]
        plan = plugins_sync.build_restart_plan(actions)
        self.assertEqual(["a"], plan["need_restart"])
        self.assertEqual(["b"], plan["refresh_only"])
        self.assertEqual(["c"], plan["unknown"])
        self.assertIn("需完全退出并重开 DSH Desktop 生效：a", plan["message"])
        self.assertIn("刷新页面即可：b", plan["message"])
        self.assertIn("没变再完全退出并重开 DSH Desktop：c", plan["message"])


class ApplyPluginsTest(unittest.TestCase):
    def _link_self(self, repo, name="dsh-sleuth-panels"):
        # 真实 layout：仓库根 / <repo>，包目录 <repo>/dsh-plugins/<name>
        directory = Path(repo) / "dsh-plugins" / name
        item = _pkg(name, kind="link", bundle=True, dependency=f"link:{directory}")
        item["repo"]["dir"] = str(directory)
        return item

    def _stale(self):
        return _pkg("dsh-sleuth-panels", kind="快照", bundle=True, installed="0.9.0", local="1.0.0")

    def test_noop_when_all_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            report = _report([self._link_self(repo)])
            runner = mock.Mock()
            with mock.patch.object(plugins_sync, "read_plugin_status", return_value=(0, report, "")):
                result = plugins_sync.apply_plugins(repo, "node", runner=runner)
        self.assertEqual("noop", result["state"])
        self.assertEqual([], result["actions"])
        self.assertEqual(0, runner.call_count)

    def test_no_node_early(self):
        with mock.patch("plugins_sync.shutil.which", return_value=None):
            result = plugins_sync.apply_plugins(Path("/repo"), None)
        self.assertEqual("no-node", result["state"])
        self.assertEqual([], result["actions"])

    def test_no_channel_early(self):
        report = _report([_pkg("a")], cli_command=None, web=None)
        with mock.patch.object(plugins_sync, "read_plugin_status", return_value=(0, report, "")):
            result = plugins_sync.apply_plugins(Path("/repo"), "node")
        self.assertEqual("no-channel", result["state"])
        self.assertIn("DSH 命令行", result["message"])

    def test_http_reinstall_required_restart_writes_marker(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)
            marker = repo / ".local" / "pending.json"
            before = _report([self._stale()], cli_command=None, web={"base": "http://127.0.0.1:9"})
            after = _report([_pkg("dsh-sleuth-panels", kind="快照", bundle=True, installed="1.0.0", local="1.0.0")],
                            cli_command=None, web={"base": "http://127.0.0.1:9"})
            runner = mock.Mock(return_value=(0, "版本不一致：换装。\n装好了：changed=true application=restart-required"))
            with mock.patch.object(plugins_sync, "read_plugin_status", side_effect=[(0, before, ""), (0, after, "")]):
                result = plugins_sync.apply_plugins(
                    repo, "node", host_start_ms=1000, write_marker=True,
                    marker_path=marker, runner=runner, now_ms=2000,
                )
            self.assertEqual("done", result["state"])
            self.assertEqual(1, runner.call_count)
            self.assertEqual("http", result["actions"][0]["route"])
            self.assertEqual("need", result["actions"][0]["restart"])
            self.assertEqual(["dsh-sleuth-panels"], result["restart"]["need_restart"])
            self.assertTrue(result["status"]["restart_pending"]["active"])
            self.assertTrue(marker.is_file())
            self.assertFalse(plugins_sync.read_restart_pending(repo, 3000, marker)["active"])
            self.assertIn("重开 DSH Desktop", result["message"])

    def test_cli_only_stale_snapshot_is_deferred(self):
        report = _report([self._stale()])
        with mock.patch.object(plugins_sync, "read_plugin_status", return_value=(0, report, "")):
            result = plugins_sync.apply_plugins(Path("/repo"), "node", runner=mock.Mock())
        self.assertEqual("done", result["state"])
        self.assertEqual([], result["actions"])
        self.assertEqual(["dsh-sleuth-panels"], [d["name"] for d in result["deferred"]])

    def test_failed_task_is_partial_and_not_verify_failed(self):
        report = _report([_pkg("dsh-sleuth-panels")])
        runner = mock.Mock(return_value=(1, "pnpm 拉取失败"))
        with mock.patch.object(plugins_sync, "read_plugin_status", side_effect=[(0, report, ""), (0, report, "")]):
            result = plugins_sync.apply_plugins(Path("/repo"), "node", runner=runner)
        self.assertEqual("partial", result["state"])
        self.assertEqual(["dsh-sleuth-panels"], result["failed"])
        self.assertEqual([], result["verify_failed"])
        self.assertEqual("none", result["actions"][0]["restart"])

    def test_still_missing_after_ok_is_verify_failed(self):
        report = _report([_pkg("dsh-sleuth-panels")])
        runner = mock.Mock(return_value=(0, "ok"))
        with mock.patch.object(plugins_sync, "read_plugin_status", side_effect=[(0, report, ""), (0, report, "")]):
            result = plugins_sync.apply_plugins(Path("/repo"), "node", runner=runner)
        self.assertEqual("partial", result["state"])
        self.assertEqual([], result["failed"])
        self.assertEqual(["dsh-sleuth-panels"], result["verify_failed"])

    def test_cli_new_install_without_probe_is_unknown_not_restart(self):
        report = _report([_pkg("dsh-sleuth-panels")], web=None)
        after = _report([self._link_self(Path("/repo"))], web=None)
        runner = mock.Mock(return_value=(0, "added"))
        with mock.patch.object(plugins_sync, "read_plugin_status", side_effect=[(0, report, ""), (0, after, "")]):
            result = plugins_sync.apply_plugins(Path("/repo"), "node", runner=runner)
        self.assertEqual("done", result["state"])
        self.assertEqual("cli", result["actions"][0]["route"])
        self.assertEqual("unknown", result["actions"][0]["restart"])
        self.assertEqual(["dsh-sleuth-panels"], result["restart"]["unknown"])
        self.assertIn("刷新页面", result["message"])



class WebTargetNormalizeTest(unittest.TestCase):
    def test_unreachable_web_target_is_dropped(self):
        report = _report([], cli_command=None, web={"base": "http://127.0.0.1:43129"})
        with mock.patch.object(plugins_sync, "address_reachable", return_value=False):
            out = plugins_sync.normalize_web_target(report)
        self.assertIsNone(out["webTarget"])
        self.assertEqual("http://127.0.0.1:43129", out["webTargetStaleBase"])
        self.assertIsNotNone(report["webTarget"])

    def test_reachable_web_target_is_kept(self):
        report = _report([], cli_command=None, web={"base": "http://127.0.0.1:64041"})
        with mock.patch.object(plugins_sync, "address_reachable", return_value=True):
            out = plugins_sync.normalize_web_target(report)
        self.assertIsNotNone(out["webTarget"])
        self.assertNotIn("webTargetStaleBase", out)

    def test_read_plugin_status_normalizes_web_target(self):
        report = _report([], cli_command=None, web={"base": "http://127.0.0.1:43129"})
        proc = mock.Mock(returncode=0, stdout=json.dumps(report), stderr="")
        with mock.patch.object(plugins_sync.subprocess, "run", return_value=proc), \
                mock.patch.object(plugins_sync, "address_reachable", return_value=False):
            rc, out, detail = plugins_sync.read_plugin_status("node", Path("/repo"))
        self.assertEqual(0, rc)
        self.assertEqual("", detail)
        self.assertIsNone(out["webTarget"])
        self.assertEqual("http://127.0.0.1:43129", out["webTargetStaleBase"])


class CliEnvTest(unittest.TestCase):
    def test_cli_task_carries_dsh_home_from_report(self):
        report = _report([_pkg("a")], cli_command="/opt/dsh")
        report["dshHome"] = "/Users/x/.dsh"
        plan = plugins_sync.plan_plugins(report, Path("/repo"))
        tasks, _, _ = plugins_sync.build_plugin_tasks(plan, report, plugins_sync.CHANNEL_CLI, "node")
        self.assertEqual({"DSH_HOME": "/Users/x/.dsh"}, tasks[0]["env"])

    def test_execute_task_merges_env_for_child(self):
        seen = {}

        def fake_run(cmd, **kwargs):
            seen["env"] = kwargs.get("env") or {}
            return mock.Mock(returncode=0, stdout="ok", stderr="")

        with mock.patch.object(plugins_sync.subprocess, "run", side_effect=fake_run):
            code, text = plugins_sync.execute_plugin_task(
                {"command": "dsh", "args": ["plugin"], "shell": False,
                 "env": {"DSH_HOME": "/Users/x/.dsh"}},
                Path("/repo"),
            )
        self.assertEqual(0, code)
        self.assertEqual("ok", text)
        self.assertEqual("/Users/x/.dsh", seen["env"].get("DSH_HOME"))
        self.assertIn("PATH", seen["env"])

    def test_apply_passes_dsh_home_to_cli_task(self):
        report = _report([_pkg("dsh-sleuth-panels")], web=None)
        report["dshHome"] = "/Users/x/.dsh"
        after = _report([_pkg("dsh-sleuth-panels", kind="link", bundle=True,
                             dependency="link:/repo/dsh-sleuth-panels")], web=None)
        runner = mock.Mock(return_value=(0, "added"))
        with mock.patch.object(plugins_sync, "read_plugin_status", side_effect=[(0, report, ""), (0, after, ""), ]):
            plugins_sync.apply_plugins(Path("/repo"), "node", runner=runner)
        task = runner.call_args[0][0]
        self.assertEqual({"DSH_HOME": "/Users/x/.dsh"}, task["env"])


if __name__ == "__main__":
    unittest.main()
