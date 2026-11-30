"""fetch_issues 的 GitCode 后端：字段归一、分页合并、CLI 未就绪时如实报错。

护三条静默失效：number 不转整数会让下游按字符串比号；labels 不取 name 会让过滤
永远不命中；CLI 缺失时回退到空结果会让「没拉到」看起来像「没有 issue」。
"""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import fetch_issues as F  # noqa: E402


class SlimGitcodeTest(unittest.TestCase):
    def test_maps_fields_to_github_shape(self):
        got = F.slim_gitcode({
            "number": "10351", "title": "x", "comments": 2,
            "finished_at": "2026-11-27T06:01:42+08:00",
            "labels": [{"name": "bug-report"}, "triaged"],
        })
        self.assertEqual(got["number"], 10351)
        self.assertEqual(got["closed_at"], "2026-11-27T06:01:42+08:00")
        self.assertEqual(got["labels"], ["bug-report", "triaged"])
        self.assertIsNone(got["state_reason"])

    def test_closed_at_prefers_explicit_field(self):
        got = F.slim_gitcode({"number": 1, "closed_at": "a", "finished_at": "b"})
        self.assertEqual(got["closed_at"], "a")


class PickByNumberTest(unittest.TestCase):
    """--issues：人已经挑好编号时的直取，输出要与池拉取同一份缓存形状。"""

    def _run(self, argv, one):
        buf = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "picked.json"
            with mock.patch.object(sys, "argv", ["fetch_issues.py"] + argv + ["--output", str(out)]), \
                 mock.patch.object(F, "gh_api_one", side_effect=one), \
                 contextlib.redirect_stdout(buf):
                F.main()
            return out, json.loads(out.read_text(encoding="utf-8")), buf.getvalue()

    def test_fetches_each_number_once_and_slims(self):
        calls = []

        def one(url):
            calls.append(url)
            number = int(url.rsplit("/", 1)[1])
            return {"number": number, "title": "t" + str(number), "comments": 1,
                    "closed_at": None, "state_reason": None,
                    "labels": [{"name": "bug"}]}

        out, doc, stdout = self._run(["--issues", "7,7,9"], one)
        self.assertEqual(calls, ["repos/vllm-project/vllm-ascend/issues/7",
                                 "repos/vllm-project/vllm-ascend/issues/9"])
        self.assertEqual([x["number"] for x in doc], [7, 9])
        self.assertEqual(doc[0]["labels"], ["bug"])
        self.assertIn("2 条 issue", stdout)

    def test_pull_request_numbers_are_skipped(self):
        def one(url):
            number = int(url.rsplit("/", 1)[1])
            item = {"number": number, "title": "pr", "comments": 0, "labels": []}
            if number == 8:
                item["pull_request"] = {"url": "x"}
            return item

        _out, doc, stdout = self._run(["--issues", "7,8"], one)
        self.assertEqual([x["number"] for x in doc], [7])
        self.assertIn("跳过 PR 编号 [8]", stdout)

    def test_missing_number_fails_loudly(self):
        def one(url):
            raise SystemExit("gh api 取 ... 失败（exit 1）：Not Found")

        with self.assertRaises(SystemExit) as ctx:
            self._run(["--issues", "404"], one)
        self.assertIn("Not Found", str(ctx.exception))

    def test_empty_issues_errors_instead_of_falling_back_to_pool(self):
        with mock.patch.object(sys, "argv", ["fetch_issues.py", "--issues", "",
                                             "--output", "x.json"]), \
             mock.patch.object(F, "gh_api_one") as one, \
             mock.patch.object(F, "gh_api") as pool:
            with self.assertRaises(SystemExit) as ctx:
                F.main()
        self.assertEqual(ctx.exception.code, 2)
        one.assert_not_called()
        pool.assert_not_called()

    def test_issues_cannot_combine_with_since(self):
        with mock.patch.object(sys, "argv", ["fetch_issues.py", "--issues", "7",
                                             "--since", "2026-01-01T00:00:00Z",
                                             "--output", "x.json"]):
            with self.assertRaises(SystemExit) as ctx:
                F.main()
        self.assertEqual(ctx.exception.code, 2)

    def test_gitcode_host_uses_single_fetch(self):
        def one(path):
            return {"number": "7", "title": "t", "comments": 1,
                    "labels": [{"name": "bug"}]}

        buf = io.StringIO()
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "picked.json"
            with mock.patch.object(sys, "argv", ["fetch_issues.py", "--host", "gitcode",
                                                 "--issues", "7", "--output", str(out)]), \
                 mock.patch.object(F, "gitcode_one", side_effect=one), \
                 contextlib.redirect_stdout(buf):
                F.main()
            doc = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(doc[0]["number"], 7)   # 字符串编号要转成整数
        self.assertEqual(doc[0]["labels"], ["bug"])

    def test_issues_cannot_combine_with_pool_filters(self):
        with mock.patch.object(sys, "argv", ["fetch_issues.py", "--issues", "7",
                                             "--labels", "triaged", "--output", "x.json"]):
            with self.assertRaises(SystemExit) as ctx:
                F.main()
        self.assertEqual(ctx.exception.code, 2)


class SingleFetchErrorsTest(unittest.TestCase):
    """单条取回的错误分支：404、非 JSON、GitCode 未登录、返回不是对象。"""

    def _proc(self, stdout="", stderr="", code=0):
        return mock.Mock(returncode=code, stdout=stdout, stderr=stderr)

    def test_gh_api_one_404_names_the_number(self):
        with mock.patch.object(F.subprocess, "run",
                               return_value=self._proc(stderr="gh: Not Found", code=1)):
            with self.assertRaises(SystemExit) as ctx:
                F.gh_api_one("repos/a/b/issues/404")
        self.assertIn("Not Found", str(ctx.exception))
        self.assertIn("repos/a/b/issues/404", str(ctx.exception))

    def test_gh_api_one_non_json_raises(self):
        with mock.patch.object(F.subprocess, "run", return_value=self._proc(stdout="not json")):
            with self.assertRaises(SystemExit) as ctx:
                F.gh_api_one("repos/a/b/issues/7")
        self.assertIn("不是 JSON", str(ctx.exception))

    def test_gitcode_one_auth_failure_points_to_login(self):
        with mock.patch.object(F, "_gitcode_bin", return_value="gitcode"), \
             mock.patch.object(F.subprocess, "run", return_value=self._proc(code=4)):
            with self.assertRaises(SystemExit) as ctx:
                F.gitcode_one("repos/a/b/issues/7")
        self.assertIn("未登录", str(ctx.exception))

    def test_gitcode_one_non_object_raises(self):
        with mock.patch.object(F, "_gitcode_bin", return_value="gitcode"), \
             mock.patch.object(F.subprocess, "run", return_value=self._proc(stdout="[]")):
            with self.assertRaises(SystemExit) as ctx:
                F.gitcode_one("repos/a/b/issues/7")
        self.assertIn("不是对象", str(ctx.exception))


class GitcodePagingTest(unittest.TestCase):
    def _proc(self, payload, code=0):
        return mock.Mock(returncode=code, stdout=json.dumps(payload), stderr="")

    def test_pages_until_short_page(self):
        first = [{"number": str(i)} for i in range(100)]
        second = [{"number": "100"}]
        calls = []

        def fake_run(cmd, **kwargs):
            calls.append(cmd)
            return self._proc(first if len(calls) == 1 else second)

        with mock.patch.object(F, "_gitcode_bin", return_value="gitcode"), \
             mock.patch.object(F.subprocess, "run", side_effect=fake_run):
            items = F.gitcode_api("repos/cann/ops-nn/issues?state=closed")
        self.assertEqual(len(items), 101)
        self.assertIn("page=1", calls[0][2])
        self.assertIn("page=2", calls[1][2])
        self.assertTrue(all("per_page=100" in c[2] for c in calls))

    def test_cli_auth_failure_points_to_login(self):
        with mock.patch.object(F, "_gitcode_bin", return_value="gitcode"), \
             mock.patch.object(F.subprocess, "run", return_value=self._proc({}, code=4)):
            with self.assertRaises(SystemExit) as ctx:
                F.gitcode_api("repos/cann/ops-nn/issues")
        msg = str(ctx.exception)
        self.assertIn("GitCode CLI 调用失败", msg)
        self.assertIn("未登录", msg)

    def test_cli_not_found_does_not_blame_login(self):
        with mock.patch.object(F, "_gitcode_bin", return_value="gitcode"), \
             mock.patch.object(F.subprocess, "run", return_value=self._proc({}, code=3)):
            with self.assertRaises(SystemExit) as ctx:
                F.gitcode_api("repos/cann/ops-nn/issues")
        msg = str(ctx.exception)
        self.assertIn("不存在", msg)
        self.assertNotIn("未登录", msg)

    def test_missing_cli_raises_with_fix(self):
        with mock.patch.object(F.shutil, "which", return_value=None):
            with self.assertRaises(SystemExit) as ctx:
                F._gitcode_bin()
        self.assertIn("atomgit-cli", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
