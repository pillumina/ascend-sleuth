"""slicing：两步确定性归一化（标准值 / 别名 / 正则、版本号与空白剥离、unmapped 保留、结果确定）与四套旧包的只读映射。

只读 `eval/bench/*/manifest.json` 与 `expert-qa-v1/<split>/tasks.json` 核对字段名与位置，不改任何文件，不调模型。
"""

from __future__ import annotations

import json
import sys
import unittest
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = str(ROOT / "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from eval_bench import slicing  # noqa: E402

BENCH = ROOT / "eval" / "bench"
PACK_DIRS = {
    "inference-v1": BENCH / "inference-v1",
    "pr-lookup-v1": BENCH / "pr-lookup-v1",
    "field-scene-v1": BENCH / "field-scene-v1",
    "expert-qa-v1": BENCH / "expert-qa-v1",
}
# 四套旧包逐题清单里真实存在的切片字段：{包: {切片字段: 原生键}}。
NATIVE_FIELDS = {
    "inference-v1": {"sleuth_category": "category", "root_cause_axis": "root_cause_axis"},
    "pr-lookup-v1": {"domain": "domain"},
    "field-scene-v1": {"slice": "slice"},
    "expert-qa-v1": {"domain": "domain"},
}


def _entries(dataset: str) -> list[dict]:
    split = "dev"
    rel, key = slicing.case_list_path(dataset, split)
    payload = json.loads((PACK_DIRS[dataset] / rel).read_text(encoding="utf-8"))
    entries = payload.get(key) if key is not None else payload
    return [e for e in entries if isinstance(e, dict)]


class PreprocessTest(unittest.TestCase):
    def test_collapses_whitespace_lowercases_and_strips_trailing_version(self) -> None:
        self.assertEqual(slicing.preprocess("  VLLM-Ascend   0.13 "), "vllm-ascend")
        self.assertEqual(slicing.preprocess("CANN\n\t8.1.RC1"), "cann")
        self.assertEqual(slicing.preprocess("torch 2.1.0+cpu"), "torch")
        self.assertEqual(slicing.preprocess("vLLM v0.9.0rc1.dev0531"), "vllm")

    def test_bare_number_without_dot_is_not_a_version(self) -> None:
        # `node 1`、`rank 0` 的尾数不是版本号；`910b` 没有空白分隔，也不剥。
        self.assertEqual(slicing.preprocess("node 1"), "node 1")
        self.assertEqual(slicing.preprocess("rank 0"), "rank 0")
        self.assertEqual(slicing.preprocess("910B"), "910b")

    def test_none_and_non_string_inputs(self) -> None:
        self.assertEqual(slicing.preprocess(None), "")
        self.assertEqual(slicing.preprocess(1024), "1024")
        self.assertEqual(slicing.preprocess("   "), "")


class NormalizeTest(unittest.TestCase):
    def test_exact_standard_value_hits(self) -> None:
        self.assertEqual(slicing.normalize("precision", "sleuth_category"), "precision")
        self.assertEqual(slicing.normalize(" Interrupt", "sleuth_category"), "interrupt")  # 预处理后精确匹配
        # 版本号剥掉后直接命中标准值：`vllm-ascend 0.13` → `vllm-ascend`
        self.assertEqual(slicing.normalize("vllm-ascend 0.13", "stack"), "vllm-ascend")
        self.assertEqual(slicing.normalize("MindSpeed-LLM", "stack"), "mindspeed-llm")

    def test_standard_value_keeps_native_casing(self) -> None:
        # expert-qa-v1 的 domain 原生写法带大写；匹配在预处理后的小写文本上做，返回的是标准值的原生写法。
        self.assertEqual(slicing.normalize("d1_tools_ops_profiling", "expert_qa_domain"), "D1_tools_ops_profiling")
        self.assertEqual(slicing.normalize("D6_real_issues_traps_triage", "expert_qa_domain"), "D6_real_issues_traps_triage")

    def test_alias_hits(self) -> None:
        self.assertEqual(slicing.normalize("8 卡单机", "scale"), "single-node")
        self.assertEqual(slicing.normalize(" Atlas   800T A2 ", "hardware"), "atlas-800t-a2")
        self.assertEqual(slicing.normalize("vllm ascend", "stack"), "vllm-ascend")

    def test_regex_rule_hits(self) -> None:
        self.assertEqual(slicing.normalize("1024 卡集群", "scale"), "large-cluster")
        self.assertEqual(slicing.normalize("1024p", "scale"), "large-cluster")
        self.assertEqual(slicing.normalize("单机 8 卡", "scale"), "single-node")

    def test_order_is_exact_then_alias_then_rule(self) -> None:
        vocab = slicing.Vocabulary(
            standard=("alpha", "beta"),
            aliases={"b": "beta"},
            rules=((r"b", "alpha"),),
        )
        self.assertEqual(slicing.normalize("beta", vocab), "beta")  # 标准值优先于正则
        self.assertEqual(slicing.normalize("B", vocab), "beta")  # 别名优先于正则（预处理后是 b）
        self.assertEqual(slicing.normalize("abc", vocab), "alpha")  # 轮到正则

    def test_first_matching_rule_wins(self) -> None:
        vocab = slicing.Vocabulary(standard=("x", "y"), rules=((r"a.*b", "x"), (r"ab", "y")))
        self.assertEqual(slicing.normalize("ab", vocab), "x")

    def test_unmapped_keeps_original_text(self) -> None:
        label = slicing.normalize("64 卡集群", "scale")
        self.assertEqual(label, "unmapped:64 卡集群")
        self.assertTrue(slicing.is_unmapped(label))
        # 原文只折叠空白、保留大小写
        self.assertEqual(slicing.normalize("  2048   Nodes ", "scale"), "unmapped:2048 Nodes")
        self.assertEqual(slicing.normalize(None, "scale"), "unmapped:")
        self.assertEqual(slicing.normalize("", "scale"), "unmapped:")
        self.assertFalse(slicing.is_unmapped("large-cluster"))
        self.assertFalse(slicing.is_unmapped(None))

    def test_same_input_gives_same_result_regardless_of_order(self) -> None:
        inputs = ["1024p", "vllm-ascend 0.13", "64 卡集群", "interrupt", None, "MindSpeed-LLM", "8 卡单机"]
        vocabs = ["scale", "stack", "sleuth_category", "root_cause_axis", "expert_qa_domain"]
        first = {(v, repr(x)): slicing.normalize(x, v) for v in vocabs for x in inputs}
        for _ in range(3):
            again = {(v, repr(x)): slicing.normalize(x, v) for v in reversed(vocabs) for x in reversed(inputs)}
            self.assertEqual(again, first)

    def test_vocabulary_table_rejects_dangling_alias_or_rule(self) -> None:
        with self.assertRaises(ValueError):
            slicing.Vocabulary(standard=("a",), aliases={"b": "zzz"})
        with self.assertRaises(ValueError):
            slicing.Vocabulary(standard=("a",), rules=((r"x", "zzz"),))
        with self.assertRaises(ValueError):
            slicing.Vocabulary(standard=("a",), aliases={"A ": "a"})  # 别名要写成预处理后的形态
        with self.assertRaises(ValueError):
            slicing.Vocabulary(standard=("a",), aliases={"a": "a"})  # 与标准值重复的别名
        with self.assertRaises(ValueError):
            slicing.Vocabulary(standard=("a", "A"))  # 小写后重复的标准值

    def test_registered_vocabularies_are_consistent(self) -> None:
        for name, vocab in slicing.VOCABULARIES.items():
            with self.subTest(vocabulary=name):
                self.assertTrue(vocab.standard)
                self.assertEqual(len(set(vocab.standard)), len(vocab.standard))
                for alias, target in vocab.aliases.items():
                    self.assertEqual(alias, alias.strip().lower())
                    self.assertIn(target, vocab.standard)
                for _pattern, target in vocab.rules:
                    self.assertIn(target, vocab.standard)


class ReadOnlyPackMappingTest(unittest.TestCase):
    """四套旧包：登记的字段名与位置、投影出来的值都在词表里、不补造原生没有的键。"""

    def test_registered_sources_match_the_packs_on_disk(self) -> None:
        for dataset, fields in NATIVE_FIELDS.items():
            with self.subTest(dataset=dataset):
                source = slicing.PACK_SLICE_SOURCES[dataset]
                self.assertEqual(dict(source.fields), fields)
                rel, key = slicing.case_list_path(dataset, "dev")
                self.assertTrue((PACK_DIRS[dataset] / rel).is_file(), rel)
                payload = json.loads((PACK_DIRS[dataset] / rel).read_text(encoding="utf-8"))
                entries = payload.get(key) if key is not None else payload
                self.assertTrue(entries)
                self.assertIn(source.id_key, entries[0])
                for native_key in fields.values():
                    self.assertIn(native_key, entries[0], f"{dataset}: 原生键 {native_key} 不在逐题清单里")

    def test_projection_uses_only_native_fields_and_values_are_standard(self) -> None:
        for dataset, fields in NATIVE_FIELDS.items():
            with self.subTest(dataset=dataset):
                entries = _entries(dataset)
                projected = slicing.project_pack_slices(dataset, entries)
                self.assertEqual(len(projected), len(entries))
                for entry in entries:
                    cid = str(entry[slicing.PACK_SLICE_SOURCES[dataset].id_key])
                    values = projected[cid]
                    self.assertEqual(set(values), set(fields), f"{dataset}/{cid}: 投影出的字段集合不对")
                    for field_name, native_key in fields.items():
                        self.assertEqual(values[field_name], entry[native_key])
                        self.assertEqual(slicing.normalize(values[field_name], slicing.vocabulary_for(dataset, field_name)), values[field_name])
                # 旧包没有 scale 与局点标签：投影里不出现
                self.assertNotIn("scale", {k for values in projected.values() for k in values})

    def test_inference_summary_rollup_matches_projected_category_counts(self) -> None:
        manifest = json.loads((PACK_DIRS["inference-v1"] / "manifest.json").read_text(encoding="utf-8"))
        projected = slicing.project_pack_slices("inference-v1", manifest["cases"])
        counts = Counter(values["sleuth_category"] for values in projected.values())
        self.assertEqual(dict(counts), manifest["summary"]["by_sleuth_category"])
        axes = Counter(values["root_cause_axis"] for values in projected.values())
        self.assertEqual(dict(axes), manifest["summary"]["by_root_cause_axis"])

    def test_expert_qa_domains_cover_both_splits(self) -> None:
        for split in ("dev", "ood"):
            rel, _key = slicing.case_list_path("expert-qa-v1", split)
            tasks_list = json.loads((PACK_DIRS["expert-qa-v1"] / rel).read_text(encoding="utf-8"))
            projected = slicing.project_pack_slices("expert-qa-v1", tasks_list)
            self.assertEqual(len(projected), 48, split)
            self.assertEqual({v["domain"] for v in projected.values()}, set(slicing.VOCABULARIES["expert_qa_domain"].standard))

    def test_projection_skips_malformed_entries_and_missing_keys_are_not_fabricated(self) -> None:
        entries = [
            {"id": "a", "category": "interrupt", "root_cause_axis": "ops"},
            {"id": "b", "root_cause_axis": "pd"},  # 原生缺 category：不补造
            "not a mapping",
            {"root_cause_axis": "pd"},  # 没有题号
        ]
        projected = slicing.project_pack_slices("inference-v1", entries)
        self.assertEqual(projected, {"a": {"sleuth_category": "interrupt", "root_cause_axis": "ops"}, "b": {"root_cause_axis": "pd"}})


class GroupBySliceTest(unittest.TestCase):
    def test_buckets_follow_vocabulary_order_and_unmapped_is_listed(self) -> None:
        slices = {
            "c1": {"scale": "1024 卡集群"},
            "c2": {"scale": "8 卡单机"},
            "c3": {"scale": "64 卡集群"},
            "c4": {},
            "c5": {"scale": "1024p"},
        }
        grouped = slicing.group_by_slice(slices, "scale", "scale")
        self.assertEqual(list(grouped.buckets), ["single-node", "large-cluster"])  # 词表顺序，不是出现顺序
        self.assertEqual(grouped.buckets, {"single-node": ["c2"], "large-cluster": ["c1", "c5"]})
        self.assertEqual(grouped.unmapped_values, ["unmapped:", "unmapped:64 卡集群"])  # 去重、排序
        self.assertEqual(grouped.field_name, "scale")
        self.assertEqual(grouped.vocabulary, "scale")

    def test_pack_fields_group_into_standard_values(self) -> None:
        projected = slicing.project_pack_slices("field-scene-v1", _entries("field-scene-v1"))
        grouped = slicing.group_by_slice(projected, "slice", slicing.vocabulary_for("field-scene-v1", "slice"))
        self.assertEqual({k: len(v) for k, v in grouped.buckets.items()}, {"log_noise": 6, "midway_correction": 4, "restricted_site": 4})
        self.assertEqual(grouped.unmapped_values, [])


if __name__ == "__main__":
    unittest.main()
