import tempfile, unittest
from pathlib import Path

from process_lfbi_manifest import load_netscape_cookies


class CookieFileTests(unittest.TestCase):
    def test_http_only_session_cookies_are_kept_and_comments_are_skipped(self):
        lines = [
            "# Netscape HTTP Cookie File",
            "# a comment that mentions #HttpOnly_ inside",
            "learn.example.org\tFALSE\t/\tTRUE\t0\tordinary\tabc",
            "#HttpOnly_learn.example.org\tFALSE\t/\tTRUE\t0\tMoodleSession\tsecret-session",
            "",
            "malformed\tline",
        ]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "cookies.txt"
            path.write_text("\n".join(lines) + "\n")
            jar = load_netscape_cookies(path)
        values = {c.name: (c.value, c.domain) for c in jar}
        self.assertEqual(values["ordinary"], ("abc", "learn.example.org"))
        self.assertEqual(values["MoodleSession"], ("secret-session", "learn.example.org"))
        self.assertEqual(len(values), 2)


if __name__ == "__main__":
    unittest.main()
