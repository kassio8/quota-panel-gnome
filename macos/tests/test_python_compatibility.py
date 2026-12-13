# SPDX-License-Identifier: GPL-2.0-or-later
"""Static grammar check for the minimum Python version declared by macOS."""

import ast
import unittest
from pathlib import Path


MACOS_ROOT = Path(__file__).parents[1]


class PythonCompatibilityTests(unittest.TestCase):
    def test_production_and_test_sources_parse_with_python_39_grammar(self):
        sources = list((MACOS_ROOT / "quota_panel").glob("*.py"))
        sources.extend((MACOS_ROOT / "tests").glob("*.py"))
        sources.extend((MACOS_ROOT / "build").glob("*.py"))
        sources.append(MACOS_ROOT / "build" / "QuotaPanel.spec")
        failures = []
        for path in sorted(sources):
            try:
                ast.parse(path.read_text(encoding="utf-8"), filename=str(path), feature_version=(3, 9))
            except SyntaxError as error:
                failures.append(f"{path.relative_to(MACOS_ROOT.parent)}:{error.lineno}: {error.msg}")
        self.assertEqual(failures, [], "Incompatibilidade gramatical com Python 3.9:\n" + "\n".join(failures))


if __name__ == "__main__":
    unittest.main()
