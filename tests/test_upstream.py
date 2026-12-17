"""Telling an upstream download outage apart from a real fleetctl dry-run error (gitops/upstream.py)."""
import unittest

from deckhand.gitops import upstream

URL = "https://dl.example.org/win64/Tool-5.0.1-x64.msi"
REAL = """[+] downloading software package - Tool ...
Error: could not download software package Tool
Error: applying software installers for fleet "Test": performing request for URL "%s": Get "%s": EOF
""" % (URL, URL)


class Classify(unittest.TestCase):
    def test_eof_is_an_outage(self):
        f = upstream.classify(REAL)
        self.assertEqual((f.package, f.url, f.cause), ("Tool", URL, "EOF"))

    def test_other_network_causes(self):
        for cause in ("read tcp 10.0.0.1:5->1.2.3.4:443: read: connection reset by peer", "unexpected EOF",
                      "dial tcp: lookup dl.example.org: no such host", "context deadline exceeded (Client.Timeout exceeded)",
                      "net/http: TLS handshake timeout", "unexpected status code: 503 Service Unavailable"):
            with self.subTest(cause=cause):
                self.assertIsNotNone(upstream.classify(REAL.replace(": EOF", ": " + cause)))

    def test_404_is_a_real_error(self):
        self.assertIsNone(upstream.classify(REAL.replace(": EOF", ": unexpected status code: 404 Not Found")))

    def test_another_error_blocks(self):
        self.assertIsNone(upstream.classify(REAL + "Error: label \"x\" not found\n"))
        self.assertIsNone(upstream.classify("Error: policy p: invalid query\n"))
        self.assertIsNone(upstream.classify("[+] all fine\n"))

    def test_two_failed_downloads_block(self):
        self.assertIsNone(upstream.classify(REAL + REAL))

    def test_url_line_alone_still_names_the_file(self):
        f = upstream.classify(REAL.splitlines()[2] + "\n")
        self.assertEqual(f.package, "Tool-5.0.1-x64.msi")


class MentionedInChange(unittest.TestCase):
    F = upstream.DownloadFailure("Tool", URL, "EOF")

    def test_change_touching_the_package(self):
        diff = "--- a/fleets/test.yml\n+++ b/fleets/test.yml\n@@\n-  - slug: tool/windows\n+  # - slug: tool/windows\n"
        self.assertEqual(upstream.mentioned_in_change(diff, {}, self.F), ["fleets/test.yml"])

    def test_context_lines_do_not_count(self):
        diff = "--- a/fleets/test.yml\n+++ b/fleets/test.yml\n@@\n   - slug: tool/windows\n+  - slug: other/windows\n"
        self.assertEqual(upstream.mentioned_in_change(diff, {}, self.F), [])

    def test_new_file_naming_the_url(self):
        self.assertEqual(upstream.mentioned_in_change("", {"x.yml": "url: %s\n" % URL, "y.ps1": "nope"}, self.F), ["x.yml"])


class Probe(unittest.TestCase):
    def test_closed_port_says_still_failing(self):
        self.assertTrue(upstream.probe("http://127.0.0.1:9/x.msi", timeout=3).startswith("still failing"))


if __name__ == "__main__":
    unittest.main()
