"""Tests for release.py: the text edits to ccport.py and the tap formula.

The git, GitHub and brew steps are not tested here; they run for real on a release.
Run: python3 -m unittest test_release.py
"""

import unittest
from pathlib import Path

import release

FORMULA = '''class Ccport < Formula
  desc "Continue a Claude Code session in pi or opencode"
  url "https://github.com/ekinertac/ccport/archive/refs/tags/v0.1.0.tar.gz"
  sha256 "09c5620d45f080f9027fa81879249675607d567f3df8fae0d19002657d3a833b"

  test do
    assert_match "ccport #{version}", shell_output("#{bin}/ccport --version")
  end
end
'''


class SetVersion(unittest.TestCase):
    def test_replaces_the_line(self):
        out = release.set_version('"""doc"""\n__version__ = "0.1.0"\nimport os\n', "0.2.0")
        self.assertEqual(out, '"""doc"""\n__version__ = "0.2.0"\nimport os\n')

    def test_works_on_the_real_file(self):
        src = (Path(release.ROOT) / "ccport.py").read_text()
        self.assertIn('__version__ = "9.9.9"', release.set_version(src, "9.9.9"))

    def test_fails_without_the_line(self):
        with self.assertRaises(ValueError):
            release.set_version("import os\n", "0.2.0")


class BumpFormula(unittest.TestCase):
    def test_changes_url_and_sha_only(self):
        out = release.bump_formula(FORMULA, "0.2.0", "a" * 64)
        self.assertIn('  url "https://github.com/ekinertac/ccport/archive/refs/tags/v0.2.0.tar.gz"\n', out)
        self.assertIn(f'  sha256 "{"a" * 64}"\n', out)
        self.assertEqual(out.count("\n"), FORMULA.count("\n"))
        self.assertIn('assert_match "ccport #{version}"', out)
        self.assertIn('desc "Continue a Claude Code session in pi or opencode"', out)

    def test_fails_on_unknown_shape(self):
        with self.assertRaises(ValueError):
            release.bump_formula("class X < Formula\nend\n", "0.2.0", "a" * 64)


if __name__ == "__main__":
    unittest.main()
