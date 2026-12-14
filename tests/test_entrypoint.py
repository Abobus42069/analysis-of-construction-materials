import contextlib
import io
import unittest
from unittest.mock import patch

import parser


class SourceSelectionTests(unittest.TestCase):
    def test_domlenta_is_dispatched_with_its_own_flags(self):
        with patch("materials_pipeline.cli.main", return_value=0) as run:
            self.assertEqual(
                parser.main(["--source", "domlenta", "--text", "category.txt", "--limit", "3"]), 0
            )
            run.assert_called_once_with(["retailer-page", "--text", "category.txt", "--limit", "3"])

    def test_normative_is_dispatched_and_error_code_preserved(self):
        with patch("materials_pipeline.cli.main", return_value=2) as run:
            self.assertEqual(parser.main(["--source", "normative", "--match", "30244"]), 2)
            run.assert_called_once_with(["normative-page", "--match", "30244"])

    def test_default_help_explains_sources(self):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), self.assertRaises(SystemExit) as exc:
            parser.main(["--help"])
        self.assertEqual(exc.exception.code, 0)
        self.assertIn("--source", output.getvalue())
        self.assertIn("domlenta", output.getvalue())

    def test_unknown_source_is_rejected(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exc:
            parser.main(["--source", "unknown"])
        self.assertEqual(exc.exception.code, 2)
