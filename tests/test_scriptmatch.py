import unittest

from deckhand import scriptmatch as M


def item(name, kind="changes PC"):
    return {"name": name, "kind": kind}


REC = [item("Get-XSetupRecorderDiag.ps1", "read-only"), item("Invoke-XSetupRecorderCancel.ps1"),
       item("Invoke-XSetupRecorderRejoin.ps1"), item("Invoke-XSetupRecorderStop.ps1")]


class ScriptMatchTests(unittest.TestCase):
    def pick(self, items, want, remembered=""):
        return M.choose(M.matches(items, want), want, remembered)

    def test_main_diag_script_wins_over_actions(self):
        it, why = self.pick(REC, "setuprecorder")
        self.assertEqual(it["name"], "Get-XSetupRecorderDiag.ps1")
        self.assertEqual(why, "main script")

    def test_action_by_its_word(self):
        self.assertEqual(self.pick(REC, "setuprecorderstop")[0]["name"], "Invoke-XSetupRecorderStop.ps1")
        self.assertEqual(self.pick(REC, "recorder-rejoin")[0]["name"], "Invoke-XSetupRecorderRejoin.ps1")
        self.assertEqual(self.pick(REC, "Setup Recorder Cancel")[0]["name"], "Invoke-XSetupRecorderCancel.ps1")

    def test_main_rule_without_diag_word(self):
        items = [item("Get-Wifi.ps1", "read-only"), item("Invoke-WifiReset.ps1")]
        self.assertEqual(self.pick(items, "wifi")[0]["name"], "Get-Wifi.ps1")

    def test_only_read_only_one(self):
        items = [item("Get-PrinterQueue.ps1", "read-only"), item("Invoke-PrinterPurge.ps1")]
        it, why = self.pick(items, "printer")
        self.assertEqual((it["name"], why), ("Get-PrinterQueue.ps1", "the only read-only one"))

    def test_exact_name_with_or_without_extension(self):
        items = [item("fix.ps1", "-"), item("Invoke-Fix.ps1")]
        self.assertEqual(self.pick(items, "fix")[0]["name"], "fix.ps1")
        self.assertEqual(self.pick(items, "invoke-fix.ps1")[0]["name"], "Invoke-Fix.ps1")

    def test_ambiguous_then_remembered(self):
        items = [item("Invoke-PrinterReset.ps1"), item("Invoke-PrinterPurge.ps1")]
        self.assertEqual(self.pick(items, "printer"), (None, ""))
        it, why = self.pick(items, "printer", "Invoke-PrinterReset.ps1")
        self.assertEqual(it["name"], "Invoke-PrinterReset.ps1")
        self.assertIn("last pick", why)
        self.assertEqual(self.pick(items, "printer", "Gone.ps1"), (None, ""))   # a remembered script that is gone is ignored

    def test_two_main_scripts_fall_to_read_only(self):
        items = [item("Get-VpnDiag.ps1", "read-only"), item("Repair-Vpn.ps1"), item("Invoke-VpnStop.ps1")]
        self.assertEqual(self.pick(items, "vpn")[0]["name"], "Get-VpnDiag.ps1")

    def test_order_and_suggest(self):
        self.assertEqual(M.ordered(M.matches(REC, "recorder"), "recorder")[0]["name"], "Get-XSetupRecorderDiag.ps1")
        self.assertIn("Get-XSetupRecorderDiag.ps1", M.suggest(REC, "setuprecordr"))
        self.assertEqual(M.matches(REC, "  "), [])

    def test_picks_file(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = M.Picks(d)
            self.assertEqual(p.get("x"), "")
            p.put("Setup-Recorder", "A.ps1")
            self.assertEqual(M.Picks(d).get("setuprecorder"), "A.ps1")


if __name__ == "__main__":
    unittest.main()
