"""eval_bench.parse：围栏、括号兜底、枚举校验。"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = str(ROOT / "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from eval_bench import parse


class ParseTest(unittest.TestCase):
    def test_whole_fenced_and_balanced(self):
        self.assertEqual(parse.parse_whole('{"a": 1}'), {"a": 1})
        self.assertIsNone(parse.parse_whole("not json"))
        self.assertEqual(parse.first_fenced_json('x ```json\n{"a": 1}\n``` y ```\n{"b": 2}\n```'), {"a": 1})
        self.assertEqual(parse.last_fenced_json('x ```json\n{"a": 1}\n``` y ```\n{"b": 2}\n```'), {"b": 2})
        self.assertEqual(parse.last_fenced_json('```json\n{bad}\n``` tail ```\n{"ok": true}\n```'), {"ok": True})
        self.assertIsNone(parse.first_fenced_json("```json\n{bad}\n```"))

    def test_extract_last_json_object_handles_strings_and_nesting(self):
        text = 'analysis {"x": "a } b"} more {"n": {"m": 2}} end'
        self.assertEqual(parse.extract_last_json_object(text), {"n": {"m": 2}})
        self.assertIsNone(parse.extract_last_json_object("no braces"))

    def test_parse_enum(self):
        self.assertEqual(parse.parse_enum({"k": "A"}, "k", ("A", "B")), "A")
        with self.assertRaises(ValueError):
            parse.parse_enum({"k": "Z"}, "k", ("A", "B"))
        with self.assertRaises(ValueError):
            parse.parse_enum({}, "k", ("A",))


if __name__ == "__main__":
    unittest.main()
