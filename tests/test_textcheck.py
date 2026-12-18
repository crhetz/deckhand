"""Text check before ship/push: names (private_names) and AI-chat context in PR text and added lines (gitops/textcheck.py)."""
import unittest

from deckhand.gitops import textcheck as tc

RULES = tc.rules(tc.names_of("jd, Smith, jdoe"))


def words(text):
    return [h.word for h in tc.scan_text(text, "x", RULES)]


class Names(unittest.TestCase):
    def test_setting_is_split_and_trimmed(self):
        self.assertEqual(tc.names_of(" jd, Smith,,jd , "), ["jd", "Smith"])
        self.assertEqual(tc.names_of(""), [])

    def test_attributions_are_hits(self):
        for line in ("# 0.6.8 (jd, 2026-12-17): fix", "# jd's test PC", "(jd: keep it small)", "Never red (jd).",
                     "asked by jd", "# Jane SMITH wanted this", "# per jdoe"):
            with self.subTest(line=line):
                self.assertTrue(words(line), line)

    def test_short_name_matches_only_as_written(self):
        self.assertEqual(words("$Server = 'JD-SRV'; DC=JD, user JD\\svc"), [])
        self.assertEqual(words("Ask JD about it"), [])

    def test_hosts_paths_and_labels_are_not_hits(self):
        for line in ("\\\\jd.example.com\\share", "JD\\jdoe2", "- jdoe-test", "labels/jdoe-test.yml", "$jd = 1",
                     "jdx = 2", "@jd", "'jd'", "smith.example.com"):
            with self.subTest(line=line):
                self.assertEqual(words(line), [], line)


class BuiltIn(unittest.TestCase):
    def test_ai_chat_context(self):
        for line in ("# audit: https://claude.ai/artifact/abc123", "see https://chatgpt.com/c/x", "session_01ABCDEFGHIJKL",
                     "# as we discussed, keep it", "(decided in this thread)", "Written with Claude"):
            with self.subTest(line=line):
                self.assertTrue(tc.scan_text(line, "x", tc.rules([])), line)

    def test_ordinary_words_are_fine(self):
        for line in ("Paste it into your ticket or chat.", "Hide the Copilot Chat icon", "[System.Threading.Thread]::Sleep(5)",
                     "claude = 1  # a variable", "as discussed in the README"):
            with self.subTest(line=line):
                self.assertEqual(tc.scan_text(line, "x", tc.rules([])), [], line)


DIFF = """diff --git a/a.ps1 b/a.ps1
--- a/a.ps1
+++ b/a.ps1
@@ -3,0 +4,2 @@ x
+# 0.2 (jd 2026-12-18): faster
+Write-Output ok
@@ -10 +12 @@
-# old jd line, removed
+# neutral
diff --git a/logo.png b/logo.png
Binary files a/logo.png and b/logo.png differ
diff --git a/new.yml b/new.yml
new file mode 100644
--- /dev/null
+++ b/new.yml
@@ -0,0 +1,2 @@
+name: x
+# for Smith
"""


class Diff(unittest.TestCase):
    def test_only_added_lines_with_new_line_numbers(self):
        hits = tc.scan_diff(DIFF, RULES)
        self.assertEqual([(h.where, h.line, h.word) for h in hits], [("a.ps1", 4, "jd"), ("new.yml", 2, "Smith")])

    def test_pr_text(self):
        hits = tc.scan_pr("Setup 0.2 (jd's PC only)", "Line one.\nAs we discussed, faster.", RULES)
        self.assertEqual([(h.where, h.line) for h in hits], [("PR title", 1), ("PR body", 2)])
        self.assertEqual(tc.scan_pr("Setup 0.2 (test PC only)", "Faster.", RULES), [])


if __name__ == "__main__":
    unittest.main()
