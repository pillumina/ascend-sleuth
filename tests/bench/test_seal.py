"""eval_bench.seal：总包哈希、篡改必红、重封。"""

import tempfile
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = str(ROOT / "scripts")
if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)

from eval_bench import seal


class SealTest(unittest.TestCase):
    def test_bundle_and_verify(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            (root / "a.md").write_bytes(b"alpha\n")
            (root / "b.md").write_bytes(b"beta\n")
            sealed = seal.seal_files(root, ["b.md", "a.md"])
            self.assertEqual(list(sealed), ["a.md", "b.md"])  # sorted
            self.assertEqual(len(seal.bundle_sha256(sealed)), 64)
            self.assertEqual(seal.verify_seal(root, sealed), [])
            # synthetic bad sample: one byte changed, one file removed
            (root / "a.md").write_bytes(b"alpha!")  # same length, different content
            (root / "b.md").unlink()
            errors = seal.verify_seal(root, sealed)
            self.assertEqual(len(errors), 2)
            self.assertTrue(any("mismatch" in e and "a.md" in e for e in errors))
            self.assertTrue(any("missing" in e and "b.md" in e for e in errors))
            resealed = seal.seal_files(root, ["a.md"])
            self.assertEqual(seal.verify_seal(root, resealed), [])


if __name__ == "__main__":
    unittest.main()
