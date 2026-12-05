"""Fail if an iCloud-style numbered copy ("name 2.py") of a real file is tracked in the project.

Only copies that sit next to a file with the plain name are flagged, so legitimate names such as
"Chapter 2.txt" are not affected.
"""
import re, subprocess, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
COPY = re.compile(r"^(?P<base>.+) (?P<n>[2-9])(?P<ext>\.[A-Za-z0-9]+)$")


def tracked_files():
    out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True)
    return out.stdout.splitlines() if out.returncode == 0 else None


class StrayCopyTests(unittest.TestCase):
    def test_no_tracked_numbered_copies_beside_a_real_file(self):
        files = tracked_files()
        if files is None:
            self.skipTest("not a git checkout")
        names = set(files)
        strays = []
        for name in names:
            folder, _, leaf = name.rpartition("/")
            match = COPY.match(leaf)
            if match and (folder + "/" if folder else "") + match["base"] + match["ext"] in names:
                strays.append(name)
        self.assertEqual(sorted(strays), [], "Numbered copies of existing files are tracked; review and remove them")

    def test_rule_does_not_flag_legitimate_names(self):
        self.assertIsNone(COPY.match("Chapter.txt"))
        self.assertTrue(COPY.match("Chapter 2.txt"))  # matched, but only flagged if "Chapter.txt" also exists


if __name__ == "__main__":
    unittest.main()
