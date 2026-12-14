import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class ExampleTests(unittest.TestCase):
    def test_offline_example_runs_without_previous_outputs(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory)
            result = subprocess.run(
                [
                    sys.executable,
                    "-X",
                    "utf8",
                    "-B",
                    str(root / "parser.py"),
                    "--source",
                    "domlenta",
                    "--text",
                    str(root / "examples/domlenta_category.txt"),
                    "--root",
                    str(target / "corpus"),
                    "--out",
                    str(target / "listings.json"),
                ],
                cwd=root,
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads((target / "listings.json").read_text(encoding="utf-8"))
            self.assertEqual(len(report["listings"]), 3)
            self.assertTrue(
                all(row["matching_status"] == "unmatched" for row in report["listings"])
            )
            self.assertTrue(all(row["city"] is None for row in report["listings"]))
