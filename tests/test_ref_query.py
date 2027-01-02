# -*- coding: utf-8 -*-
"""ref_query / build_ref_lookup_index 的用户可观测行为。

覆盖：动态扫描（虚构错误族文件可查到）、精确键一对多且不受 --top 截断、错误码规范化、
BM25 分页与 JSON 结构、list 全量、show 分段、索引缺失退出码 2、坏文件容错。
断言只钉命令行入口的 stdout/stderr/退出码与 JSON 字段，不绑内部函数。
"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD = ROOT / "scripts" / "build_ref_lookup_index.py"
QUERY = ROOT / "scripts" / "ref_query.py"


def run_build(*args):
    return subprocess.run(
        [sys.executable, str(BUILD), *args], cwd=str(ROOT),
        capture_output=True, text=True, encoding="utf-8", check=False,
    )


def run_query(*args):
    return subprocess.run(
        [sys.executable, str(QUERY), *args], cwd=str(ROOT),
        capture_output=True, text=True, encoding="utf-8", check=False,
    )


def write_text(path: Path, text: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


TYPES_YAML = """types:
  error-code:
    kind: table
    schema_required: [errors]
  fault-pattern:
    kind: table
    schema_required: [patterns]
  tool:
    kind: fact
    schema_required: [tool_name, invocation]
  platform-fact:
    kind: fact
    schema_required: [claim, evidence]
  software-fact:
    kind: fact
    schema_required: [claim, evidence]
  command-side-effect:
    kind: fact
    schema_required: [command, side_effects]
  env-var-table:
    kind: table
    schema_required: [variables]
  compat-matrix:
    kind: table
    schema_required: [matrix, layer, component]
  methodology:
    kind: flow
    schema_required: [flow]
"""

DOMAINS_YAML = """domains:
  - name: software
    default: true
  - name: hardware
    knowledge_roots:
      - knowledge/hardware/
"""


def entry(id_, type_, title, summary, content, platforms=None, categories=None):
    extra = ""
    if platforms is not None or categories is not None:
        ap = []
        if platforms is not None:
            ap.append("  platforms: " + repr(platforms))
        if categories is not None:
            ap.append("  categories: " + repr(categories))
        extra = "applies_to:\n" + "\n".join(ap) + "\n"
    return f"""id: {id_}
type: {type_}
title: {title!r}
summary: {summary!r}
sources:
  - type: official-doc
    url: https://example.invalid/{id_}
    version: test
    fetched_at: '2026-01-01'
status: active
last_verified: '2026-01-01'
{extra}content:
{content}"""


def make_temp_repo(tmp: Path) -> Path:
    root = tmp / "repo"
    refs = root / "references"
    write_text(root / "domains.yaml", DOMAINS_YAML)
    write_text(refs / "_types.yaml", TYPES_YAML)

    # 虚构错误族文件：脚本未写死任何族文件名，它也必须被扫进索引。
    write_text(refs / "errors" / "custom-x.yaml", entry(
        "custom-x-error-codes", "error-code", "虚构错误族", "虚构错误族演示", """  errors:
    - code: '777001'
      meaning: 虚构码
    - code: '0xABC001'
      meaning: 虚构十六进制码
"""))
    # 同一码（含前导零写法）出现在两个词条里：一对多，且规范化后应合并到同一查找键。
    for name, cid in (("dup-a.yaml", "dup-errors-a"), ("dup-b.yaml", "dup-errors-b")):
        write_text(refs / "errors" / name, entry(
            cid, "error-code", f"重复码 {cid}", "重复码演示", """  errors:
    - code: '0999001'
      meaning: 重复码
"""))
    # 两个 command-side-effect 词条含同一命令：--cmd 应两条都出。
    for name, cid in (("cmd-a.yaml", "cmd-side-effect-a"), ("cmd-b.yaml", "cmd-side-effect-b")):
        write_text(refs / "command-side-effects" / name, entry(
            cid, "command-side-effect", f"命令副作用 {cid}", "同命令演示", """  command: demo-cmd --strict
  side_effects:
    - 演示副作用
"""))
    write_text(refs / "tools" / "tool-a.yaml", entry(
        "demo-tool", "tool", "演示工具", "演示工具用法", """  tool_name: demo-tool（演示工具）
  invocation: demo-tool --help
  commands:
    run: demo-tool run
  pitfalls:
    - 演示坑
""", platforms=["A3-910C"], categories=["interrupt"]))
    write_text(refs / "tools" / "tool-other-platform.yaml", entry(
        "other-platform-tool", "tool", "另一平台工具", "平台过滤演示", """  tool_name: other-tool
  invocation: other-tool --help
""", platforms=["A2-910B"], categories=["interrupt"]))
    write_text(refs / "env-vars" / "env-a.yaml", entry(
        "demo-env-table", "env-var-table", "演示环境变量", "环境变量表演示", """  variables:
    - name: DEMO_ENV_FLAG
      description: 演示变量
""", platforms=["cross"]))
    write_text(refs / "fault-patterns" / "demo-fp.yaml", entry(
        "demo-fp", "fault-pattern", "演示故障模式", "故障模式演示", """  patterns:
    - pattern: 演示故障签名
      cause: 演示根因
      fix: 演示修法
""", categories=["precision"]))
    write_text(refs / "compat-matrices" / "demo-compat.yaml", entry(
        "demo-compat", "compat-matrix", "演示兼容矩阵", "兼容矩阵演示", """  layer: adapter
  component: demo-component
  matrix:
    - version: '1.2.3'
      demo-component: '2.0.0'
"""))
    # 20 条 methodology：覆盖 BM25 摘要卡 + 速览区 + 翻页 + 平台过滤。
    for i in range(1, 21):
        platforms = None
        if i == 20:
            platforms = ["A2-910B"]
        elif i == 19:
            platforms = ["cross"]
        write_text(refs / "methodologies" / f"meth-{i:02d}.yaml", entry(
            f"meth-{i:02d}", "methodology", f"量化精度排查方法 {i:02d}",
            f"量化 精度 排查 演示摘要 {i:02d}", f"""  flow:
    - step: 1
      name: 第一步
      action: 查量化精度
      check: 验证结果
    - step: 2
      name: 第二步
      action: 继续排查
      check: 复核
  verified_by_testing: true
  test_scenarios:
    - 不应出现在 flow 段里的其它段内容
""", platforms=platforms, categories=["precision"]))
    write_text(refs / "errors" / "_code-gaps.yaml", """code_gaps:
- code: '888888'
  belongs_to: demo
  seen_in:
  - references/fault-patterns/demo-fp.yaml
  note: 跳板演示
no_home:
- code: '888889'
  seen_scene: 演示场景
  next: 补进错误表
""")
    return root


class TempFixtureTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="ref-lookup-")
        self.root = make_temp_repo(Path(self.tmp.name))
        p = run_build("--root", str(self.root))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.index = self.root / "references" / "_lookup-index.yaml"
        self.assertTrue(self.index.exists())

    def tearDown(self):
        self.tmp.cleanup()

    # 生成器：动态扫描
    def test_fictional_error_family_is_indexed_without_hardcoding(self):
        p = run_query("lookup", "--root", str(self.root), "--code", "777001")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("custom-x-error-codes", p.stdout)
        self.assertIn("references/errors/custom-x.yaml", p.stdout)

    def test_generated_index_contains_catalog_and_exact_keys(self):
        text = self.index.read_text(encoding="utf-8")
        self.assertIn("catalog:", text)
        self.assertIn("error_codes:", text)
        self.assertIn("custom-x-error-codes", text)
        self.assertNotRegex(text.split("catalog:")[0], r"\d{4}-\d{2}-\d{2}")

    # 精确键一对多 + --top 不截断
    def test_exact_keys_are_one_to_many_and_not_capped_by_top(self):
        p = run_query("lookup", "--root", str(self.root),
                      "--code", "999001", "--cmd", "demo-cmd --strict",
                      "--top", "1", "--json")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        import json
        data = json.loads(p.stdout)
        self.assertEqual(len(data["exact"]["error_codes"]["999001"]), 2)
        self.assertEqual(len(data["exact"]["commands"]["demo-cmd --strict"]), 2)
        ids = {r["id"] for r in data["exact"]["error_codes"]["999001"]}
        self.assertEqual(ids, {"dup-errors-a", "dup-errors-b"})
        human = run_query("lookup", "--root", str(self.root),
                          "--code", "999001", "--cmd", "demo-cmd --strict", "--top", "1")
        self.assertEqual(human.returncode, 0)
        self.assertIn("dup-errors-a", human.stdout)
        self.assertIn("dup-errors-b", human.stdout)
        self.assertIn("cmd-side-effect-a", human.stdout)
        self.assertIn("cmd-side-effect-b", human.stdout)

    def test_structured_subcommands_and_component_are_indexed(self):
        p = run_query("lookup", "--root", str(self.root),
                      "--cmd", "demo-tool run", "--component", "demo-component", "--json")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        import json
        data = json.loads(p.stdout)
        self.assertIn("demo-tool", [r["id"] for r in data["exact"]["commands"]["demo-tool run"]])
        self.assertIn("demo-compat", [r["id"] for r in data["exact"]["compat"]["demo-component"]])

    def test_error_code_normalization_and_gap_hint(self):
        p = run_query("lookup", "--root", str(self.root), "--code", "0xABC001", "--json")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        import json
        data = json.loads(p.stdout)
        self.assertIn("ABC001", data["exact"]["error_codes"])
        miss = run_query("lookup", "--root", str(self.root), "--code", "888888")
        self.assertEqual(miss.returncode, 1)
        self.assertIn("demo-fp", miss.stdout)
        self.assertIn("_code-gaps.yaml", miss.stdout)

    # BM25
    def test_bm25_cards_preview_distribution_and_offset(self):
        p = run_query("lookup", "--root", str(self.root), "--q", "量化 精度")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        out = p.stdout
        self.assertIn("摘要卡", out)
        self.assertIn("速览", out)
        self.assertIn("命中 20 条", out)
        self.assertIn("类型分布", out)
        self.assertIn("methodology 20", out)
        self.assertIn("下一页：--offset 5", out)
        first_card_line = next(line for line in out.splitlines() if line.startswith("#1 "))
        self.assertIn("meth-", first_card_line)
        self.assertIn("file: references/methodologies/", out)

        p2 = run_query("lookup", "--root", str(self.root), "--q", "量化 精度", "--offset", "5")
        self.assertEqual(p2.returncode, 0)
        self.assertIn("摘要卡（第 6–10 条）", p2.stdout)
        self.assertIn("下一页：--offset 10", p2.stdout)
        # 窗口确实后移：offset 5 的第一张卡不是 offset 0 的第一张卡。
        card0 = next(line for line in out.splitlines() if line.startswith("#1 "))
        card5 = next(line for line in p2.stdout.splitlines() if line.startswith("#6 "))
        self.assertNotEqual(card0.split()[1], card5.split()[1])

    def test_bm25_json_shape_and_platform_filter(self):
        p = run_query("lookup", "--root", str(self.root), "--q", "量化 精度",
                      "--platform", "A3-910C", "--json")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        import json
        data = json.loads(p.stdout)
        for key in ("mode", "query", "exact", "misses", "search"):
            self.assertIn(key, data)
        search = data["search"]
        for key in ("q", "total", "type_distribution", "offset", "top",
                    "preview_tail", "cards", "preview", "next_offset"):
            self.assertIn(key, search)
        # 20 条里第 20 条平台是 A2-910B：A3-910C 过滤后剩 19 条（含 cross 与未填）。
        self.assertEqual(search["total"], 19)
        card = search["cards"][0]
        for key in ("rank", "id", "type", "title", "summary", "file", "score"):
            self.assertIn(key, card)
        self.assertEqual(len(search["cards"]), 5)
        self.assertEqual(len(search["preview"]), 10)
        self.assertEqual(search["next_offset"], 5)
        self.assertEqual(search["type_distribution"].get("methodology"), 19)
        self.assertNotIn("meth-20", [c["id"] for c in search["cards"]])

    def test_bm25_title_identifier_platform_weighting_finds_tool(self):
        p = run_query("lookup", "--root", str(self.root), "--q", "demo-tool",
                      "--platform", "A3-910C", "--json")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        import json
        data = json.loads(p.stdout)
        self.assertEqual(data["search"]["cards"][0]["id"], "demo-tool")
        filtered = run_query("lookup", "--root", str(self.root), "--q", "其他平台",
                             "--platform", "A3-910C", "--json")
        # A2-910B 词条不过滤保留；未指定平台的词条也不被过滤。
        self.assertEqual(filtered.returncode, 1)

    # list
    def test_list_type_returns_all_matching_entries_as_pipe_rows(self):
        p = run_query("list", "--root", str(self.root), "--type", "methodology")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        lines = [ln for ln in p.stdout.splitlines() if ln.strip()]
        self.assertEqual(len(lines), 20)
        self.assertTrue(all(ln.count(" | ") == 2 for ln in lines))
        self.assertTrue(any(ln.startswith("meth-01 | ") for ln in lines))

    def test_list_without_type_prints_available_types_header(self):
        p = run_query("list", "--root", str(self.root))
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        first = p.stdout.splitlines()[0]
        self.assertIn("可用类型", first)
        self.assertIn("methodology", first)
        self.assertIn("error-code", first)

    # show
    def test_show_section_outputs_only_that_section(self):
        p = run_query("show", "meth-01", "--root", str(self.root), "--section", "flow")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("查量化精度", p.stdout)
        self.assertNotIn("不应出现在 flow 段里的其它段内容", p.stdout)
        self.assertNotIn("verified_by_testing", p.stdout)
        q = run_query("show", "demo-tool", "--root", str(self.root),
                      "--section", "pitfalls", "--json")
        self.assertEqual(q.returncode, 0, q.stdout + q.stderr)
        import json
        data = json.loads(q.stdout)
        self.assertEqual(data["section"], "pitfalls")
        self.assertEqual(data["data"], ["演示坑"])
        missing = run_query("show", "no-such-id", "--root", str(self.root))
        self.assertEqual(missing.returncode, 1)
        no_section = run_query("show", "demo-tool", "--root", str(self.root),
                               "--section", "flow")
        self.assertEqual(no_section.returncode, 1)
        full = run_query("show", "demo-tool", "--root", str(self.root))
        self.assertEqual(full.returncode, 0)
        self.assertIn("demo-tool（演示工具）", full.stdout)


class IndexMissingAndCorruptTest(unittest.TestCase):
    def test_missing_index_exits_2_with_rebuild_hint(self):
        with tempfile.TemporaryDirectory(prefix="ref-lookup-missing-") as tmp:
            root = make_temp_repo(Path(tmp))
            p = run_query("lookup", "--root", str(root), "--code", "777001")
            self.assertEqual(p.returncode, 2)
            self.assertIn("rebuild_generated.py", p.stdout + p.stderr)
            # 未命中与索引缺失必须不同形：不能静默返回 0/1 当作 0 命中。
            self.assertNotEqual(p.returncode, 1)

    def test_corrupt_yaml_is_skipped_with_warning_and_other_entries_indexed(self):
        with tempfile.TemporaryDirectory(prefix="ref-lookup-corrupt-") as tmp:
            root = make_temp_repo(Path(tmp))
            write_text(root / "references" / "errors" / "broken.yaml",
                       "id: broken\ntype: error-code\ntitle: [未闭合\n")
            p = run_build("--root", str(root))
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            self.assertEqual(p.stderr.count("告警"), 1)
            self.assertIn("跳过 1 个文件", p.stdout)
            q = run_query("lookup", "--root", str(root), "--code", "777001")
            self.assertEqual(q.returncode, 0)
            self.assertIn("custom-x-error-codes", q.stdout)

    def test_all_files_unreadable_fails(self):
        with tempfile.TemporaryDirectory(prefix="ref-lookup-empty-") as tmp:
            root = Path(tmp) / "repo"
            write_text(root / "domains.yaml", DOMAINS_YAML)
            write_text(root / "references" / "_types.yaml", TYPES_YAML)
            write_text(root / "references" / "errors" / "bad.yaml", "::: not yaml [\n")
            p = run_build("--root", str(root))
            self.assertNotEqual(p.returncode, 0)
            self.assertIn("跳过 1 个文件", p.stdout + p.stderr)


class RealRepoTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not (ROOT / "references" / "_lookup-index.yaml").exists():
            p = run_build("--root", str(ROOT))
            assert p.returncode == 0, p.stdout + p.stderr

    def test_real_repo_error_codes_normalized_and_found(self):
        for code in ("0x5010B001", "507903", "161002", "103900"):
            p = run_query("lookup", "--root", str(ROOT), "--code", code, "--json")
            self.assertEqual(p.returncode, 0, f"{code}: {p.stdout} {p.stderr}")
            import json
            data = json.loads(p.stdout)
            self.assertTrue(data["exact"].get("error_codes"), code)

    def test_real_repo_list_methodology_matches_directory_scan(self):
        methods = ROOT / "references" / "methodologies"
        expected = [p for p in sorted(methods.glob("*.yaml")) if not p.name.startswith("_")]
        p = run_query("list", "--root", str(ROOT), "--type", "methodology", "--json")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        import json
        data = json.loads(p.stdout)
        self.assertEqual(data["count"], len(expected))
        self.assertEqual(len(data["entries"]), len(expected))
        for rec in data["entries"]:
            self.assertEqual(rec["type"], "methodology")

    def test_real_repo_show_and_lookup_smoke(self):
        p = run_query("lookup", "--root", str(ROOT), "--code", "0x5010B001",
                      "--code", "507903", "--json")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        import json
        data = json.loads(p.stdout)
        self.assertIn("5010B001", data["exact"]["error_codes"])
        self.assertIn("507903", data["exact"]["error_codes"])
        showed = run_query("show", "cann-runtime-error-codes", "--root", str(ROOT),
                           "--section", "errors", "--json")
        self.assertEqual(showed.returncode, 0, showed.stdout + showed.stderr)
        payload = json.loads(showed.stdout)
        self.assertEqual(payload["section"], "errors")
        self.assertTrue(payload["data"])


if __name__ == "__main__":
    unittest.main()
