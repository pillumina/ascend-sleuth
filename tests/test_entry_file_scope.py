"""词条判定按层内相对路径算，不看检出目录的祖先（`verify_references.is_entry_file`）。

这条用例护住的失效形态：检出目录的某一级祖先带 `_` 前缀（如 `C:\\_work\\ascend-sleuth`）
时，按绝对路径 parts 判会把该层里**每条**词条当成生成物。实测的后果是整层 id 都不存在：
references 校验报 95 处假悬挂、草稿闸门报 17 处假悬挂，词条计数归零（面板读到 0 条）。
消费方 `verify_case_draft.load_reference_index` / `is_generated_view` 用同一套路径口径，
同一组用例一并盖住。
"""

import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import verify_references as vr  # noqa: E402
import verify_case_draft as vcd  # noqa: E402


class EntryFileTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        # 祖先目录带 `_` 前缀：绝对路径里会出现这一级
        self.base = Path(self._tmp.name) / "_checkout"
        self.refs = self.base / "references"
        (self.refs / "errors").mkdir(parents=True)
        (self.refs / "_procedure-index").mkdir()
        (self.refs / "tools" / "_archive").mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    def _write(self, path: Path, doc: dict) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(yaml.safe_dump(doc, allow_unicode=True), encoding="utf-8")
        return path

    def test_entry_under_underscore_ancestor_is_entry(self):
        p = self._write(self.refs / "errors" / "driver.yaml", {"id": "driver"})
        self.assertTrue(vr.is_entry_file(p, self.refs))

    def test_count_entries_ignores_ancestor(self):
        self._write(self.refs / "errors" / "driver.yaml", {"id": "driver"})
        self._write(self.refs / "errors" / "_code-gaps.yaml", {"code_gaps": []})
        self._write(self.refs / "_procedure-index" / "interrupt.yaml", {"entries": []})
        self.assertEqual(vr.count_entries(self.refs), 1)

    def test_generated_shard_dir_skipped(self):
        p = self._write(self.refs / "_procedure-index" / "interrupt.yaml", {"entries": []})
        self.assertFalse(vr.is_entry_file(p, self.refs))

    def test_underscore_file_skipped(self):
        p = self._write(self.refs / "_types.yaml", {"types": {}})
        self.assertFalse(vr.is_entry_file(p, self.refs))

    def test_archived_entry_under_underscore_ancestor(self):
        p = self._write(self.refs / "tools" / "_archive" / "t-old.yaml", {"id": "t-old"})
        self.assertFalse(vr.is_entry_file(p, self.refs))
        self.assertTrue(vr.is_archived_entry(p, self.refs))

    def test_case_ref_links_scanned_under_underscore_ancestor(self):
        # knowledge/ 侧同一个判据：悬挂引用必须在祖先带 `_` 时照样报出来
        self._write(self.base / "knowledge" / "frameworks" / "case-1.yaml", {
            "cases": [{
                "id": "c1",
                "ref_knowledge": [{"ref": "missing-ref", "role": "signature-source"}],
            }],
        })
        counts, errors = vr.check_case_ref_links(self.base, {"known-ref"})
        self.assertEqual(counts.get("missing-ref"), 1)
        self.assertTrue(any("missing-ref" in e and "悬挂引用" in e for e in errors), errors)

    def test_path_outside_root_raises(self):
        # 传错层根是调用方 bug：不静默当成「非词条」，当场抛
        loose = self._write(Path(self._tmp.name) / "loose.yaml", {"id": "loose"})
        with self.assertRaises(ValueError):
            vr.is_entry_file(loose, self.refs)

    def test_case_draft_ref_index_under_underscore_ancestor(self):
        # 草稿校验的 ref_knowledge 索引：祖先带 `_` 时词条仍在索引里，
        # 生成物分片里的 id（有 id/type 字段的选择器行）仍不进
        self._write(self.refs / "errors" / "driver.yaml", {"id": "driver", "type": "error-code"})
        self._write(self.refs / "_procedure-index" / "interrupt.yaml",
                    {"id": "shard-row", "type": "methodology"})
        index = vcd.load_reference_index(self.base)
        self.assertIn("driver", index)
        self.assertNotIn("shard-row", index)

    def test_archived_name_ancestor_keeps_entry_active(self):
        # 祖先目录名恰为 `_archive` 时，现役词条不能被判成归档词条（旧写法会）
        deep = Path(self._tmp.name) / "_archive" / "repo"
        refs = deep / "references"
        p = self._write(refs / "tools" / "tool-x.yaml", {"id": "tool-x"})
        self.assertTrue(vr.is_entry_file(p, refs))
        self.assertFalse(vr.is_archived_entry(p, refs))

    def test_archived_entry_outside_root_raises(self):
        loose = self._write(Path(self._tmp.name) / "loose.yaml", {"id": "loose"})
        with self.assertRaises(ValueError):
            vr.is_archived_entry(loose, self.refs)

    def test_knowledge_index_view_under_underscore_ancestor(self):
        # 知识检索视图按 knowledge/ 内的 `_index*` 目录判：祖先叫 `_index-work` 不算视图，
        # 否则 --all 会把整层知识文件滤掉、以「无目标文件（跳过）」退出 0
        kb = Path(self._tmp.name) / "_index-work" / "repo" / "knowledge"
        case = self._write(kb / "inference" / "case-1.yaml", {"cases": []})
        self.assertFalse(vcd.is_generated_view(case, kb))
        view = self._write(kb / "_index" / "x.yaml", {"rows": []})
        self.assertTrue(vcd.is_generated_view(view, kb))

    def test_outside_knowledge_is_never_a_view(self):
        # 库外文件是调用方点名要看的那一个：所在目录叫 `_index*` 也不按视图吞掉
        kb = self.base / "knowledge"
        loose = self._write(Path(self._tmp.name) / "_index-drafts" / "draft.yaml", {"cases": []})
        self.assertFalse(vcd.is_generated_view(loose, kb))


if __name__ == "__main__":
    unittest.main()
