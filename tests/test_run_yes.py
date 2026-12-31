"""deckhand run asks [y/N] unless the script passes the read-only check, and says which on the card and
in the log. --yes never skips a question, it only insists on read-only. Other commands always ask."""
import unittest

import test_commands as base
from test_commands import PC, ident
from deckhand import readonly
from needsps import needs_powershell

RUN = ("POST", "/api/v1/fleet/scripts/run/sync")
OTHER = dict(PC, id=9, display_name="PC-0003", hostname="pc-0003", hardware_serial="SER999", status="online")
SCRIPTS3 = ("GET", "/api/v1/fleet/scripts?fleet_id=3&per_page=500")

READ_ONLY = """# Get-DiskDiag.ps1 - READ-ONLY. Disk free space. Changes nothing.
function Write-Head([string]$t) { Write-Output "== $t" }
Write-Head 'disk'
$d = Get-PSDrive C
Write-Output ("PASS  free  {0} GB" -f [int]($d.Free / 1GB))
Get-Service | Out-Null
Write-Output 'RESULT: PASS  1 pass, 0 fail, 0 warn'
"""
CHANGES = "# Fix-Thing.ps1 - read-only (it says)\nWrite-Output hi\nRemove-Item C:\\Temp\\x -Force\n"


class RunYesTests(unittest.TestCase):
    tearDown, deckhand, posts, script = base.CommandTests.tearDown, base.CommandTests.deckhand, base.CommandTests.posts, base.CommandTests.script

    def setUp(self):
        base.CommandTests.setUp(self)
        self.fake.routes[ident(OTHER)] = (200, {"host": OTHER})
        self.fake.routes[RUN] = (200, {"output": "PASS  free  12 GB\nRESULT: PASS  1 pass, 0 fail, 0 warn\n", "exit_code": 0})

    def runs(self):
        return [b["host_id"] for p, b in self.posts() if p.endswith("/run/sync")]

    @needs_powershell
    def test_read_only_file_runs_without_a_question_or_a_terminal(self):
        f = self.script("Get-DiskDiag.ps1", READ_ONLY)
        rc, _, err = self.deckhand("run", "PC-0001", f, "--yes")   # answers=None: no terminal
        self.assertEqual(rc, 0, err)
        self.assertIn("Run Get-DiskDiag.ps1 on PC-0001", err)       # the card still shows
        self.assertIn("Read-only: running without a question", err)
        self.assertNotIn("[y/N]", err)
        self.assertEqual(self.runs(), [7])
        log = next(self.logs.glob("run-PC-0001-*.txt")).read_text()
        self.assertIn("not asked: the script passed", log)

    @needs_powershell
    def test_quiet_still_shows_the_card_and_the_skip(self):
        f = self.script("Get-DiskDiag.ps1", READ_ONLY)
        rc, _, err = self.deckhand("-q", "run", "PC-0001", f)
        self.assertEqual(rc, 0, err)
        self.assertIn("Run Get-DiskDiag.ps1 on PC-0001", err)
        self.assertIn("Read-only: running", err)

    def test_a_script_that_changes_the_pc_is_refused_with_reasons(self):
        f = self.script("Fix-Thing.ps1", CHANGES)
        rc, _, err = self.deckhand("run", "PC-0001", f, "--yes", answers=["y"])
        self.assertEqual(rc, 2)
        self.assertIn("--yes is only for read-only scripts", err)
        self.assertIn("line 3: Remove-Item", err)
        self.assertNotIn("Run Fix-Thing.ps1 on", err)              # stopped before the card
        self.assertEqual(self.runs(), [])

    def test_no_read_only_comment_is_refused(self):
        f = self.script("Get-Thing.ps1", "Write-Output hi\n")
        rc, _, err = self.deckhand("run", "PC-0001", f, "--yes")
        self.assertEqual(rc, 2)
        self.assertIn("no comment in it says read-only", err)
        self.assertEqual(self.runs(), [])

    @needs_powershell
    def test_read_only_needs_no_yes_and_no_terminal(self):
        f = self.script("Get-DiskDiag.ps1", READ_ONLY)
        for host, ids in (("PC-0001", [7]), ("PC-0001,PC-0003", [7, 9])):
            self.fake.requests.clear()
            rc, _, err = self.deckhand("run", host, f)
            self.assertEqual(rc, 0, err)
            self.assertIn("read-only, runs without a question", err)
            self.assertNotIn("[y/N]", err)
            self.assertEqual(sorted(self.runs()), ids)

    def test_a_change_asks_and_says_why(self):
        f = self.script("Fix-Thing.ps1", CHANGES)
        for host, ids in (("PC-0001", [7]), ("PC-0001,PC-0003", [7, 9])):
            self.fake.requests.clear()
            rc, _, err = self.deckhand("run", host, f, answers=[""])
            self.assertIn("may change the PC: line 3: Remove-Item", err)
            self.assertIn("[y/N]", err)
            self.assertIn("Stopped. Nothing ran.", err)
            self.assertEqual(self.runs(), [])
            rc, _, err = self.deckhand("run", host, f, answers=["y"])
            self.assertEqual(rc, 0, err)
            self.assertEqual(sorted(self.runs()), ids)
        self.assertIn("asked first: yes", next(self.logs.glob("run-PC-0003-*.txt")).read_text())

    def test_a_change_without_a_terminal_is_refused(self):
        f = self.script("Fix-Thing.ps1", CHANGES)
        rc, _, err = self.deckhand("run", "PC-0001", f)
        self.assertEqual(rc, 1)
        self.assertIn("no terminal", err)
        self.assertEqual(self.runs(), [])

    def test_dry_run_of_a_read_only_script_sends_nothing(self):
        f = self.script("Get-DiskDiag.ps1", READ_ONLY)
        rc, _, err = self.deckhand("run", "PC-0001", f, "--dry-run")
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.runs(), [])

    @needs_powershell
    def test_library_script_that_cannot_be_checked_asks(self):
        self.fake.routes[SCRIPTS3] = (200, {"scripts": [{"id": 11, "name": "Get-DiskDiag.ps1"}]})
        big = READ_ONLY + ("# padding\n" * 1100)
        for answer, why in (((403, {"message": "no"}), "could not be read"), ((200, {"not": "text"}), "could not be checked"), ((200, big), "10,000")):
            self.fake.routes[("GET", "/api/v1/fleet/scripts/11?alt=media")] = answer
            self.fake.requests.clear()
            rc, _, err = self.deckhand("run", "PC-0001", "--saved", "Get-DiskDiag.ps1", "--no-log", answers=[""])
            self.assertIn(why, err)
            self.assertIn("[y/N]", err)
            self.assertEqual(self.runs(), [])
            self.assertEqual(self.deckhand("run", "PC-0001", "--saved", "Get-DiskDiag.ps1", "--yes")[0], 2)

    @needs_powershell
    def test_several_hosts_each_log_records_the_skip(self):
        f = self.script("Get-DiskDiag.ps1", READ_ONLY)
        rc, _, err = self.deckhand("run", "PC-0001,PC-0003", f)
        self.assertEqual(rc, 0, err)
        self.assertIn("Run Get-DiskDiag.ps1 on 2 hosts", err)
        self.assertEqual(err.count("Read-only: running"), 1)
        self.assertEqual(sorted(self.runs()), [7, 9])
        for name in ("PC-0001", "PC-0003"):
            self.assertIn("not asked: the script passed", next(self.logs.glob("run-%s-*.txt" % name)).read_text())

    @needs_powershell
    def test_library_script_is_downloaded_and_checked(self):
        self.fake.routes[SCRIPTS3] = (200, {"scripts": [{"id": 11, "name": "Get-DiskDiag.ps1"}, {"id": 12, "name": "fix.ps1"}]})
        self.fake.routes[("GET", "/api/v1/fleet/scripts/11?alt=media")] = (200, READ_ONLY)
        self.fake.routes[("GET", "/api/v1/fleet/scripts/12?alt=media")] = (200, CHANGES)
        rc, _, err = self.deckhand("run", "PC-0001", "--saved", "Get-DiskDiag.ps1", "--yes", "--no-log")
        self.assertEqual(rc, 0, err)
        # a read-only library script is sent as that passed the check, not by name: an edit in Fleet after the check can't run unchecked
        self.assertEqual(self.posts()[-1][1], {"host_id": 7, "script_contents": READ_ONLY})
        self.fake.requests.clear()
        rc, _, err = self.deckhand("run", "PC-0001", "--saved", "fix.ps1", "--yes")
        self.assertEqual(rc, 2)
        self.assertIn("Remove-Item", err)
        self.assertEqual(self.runs(), [])

    def test_library_script_that_changes_runs_by_name_after_the_question(self):
        self.fake.routes[SCRIPTS3] = (200, {"scripts": [{"id": 11, "name": "Get-DiskDiag.ps1"}]})
        self.fake.routes[("GET", "/api/v1/fleet/scripts/11?alt=media")] = (200, CHANGES)
        rc, _, err = self.deckhand("run", "PC-0001", "--saved", "Get-DiskDiag.ps1", "--no-log", answers=["y"])
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.posts()[-1][1], {"host_id": 7, "script_name": "Get-DiskDiag.ps1", "fleet_id": 3})

    @needs_powershell
    def test_library_script_too_big_to_send_refuses_yes(self):
        big = READ_ONLY + ("# padding\n" * 1100)
        self.fake.routes[SCRIPTS3] = (200, {"scripts": [{"id": 11, "name": "Get-BigDiag.ps1"}]})
        self.fake.routes[("GET", "/api/v1/fleet/scripts/11?alt=media")] = (200, big)
        rc, _, err = self.deckhand("run", "PC-0001", "--saved", "Get-BigDiag.ps1", "--yes", "--no-log")
        self.assertEqual(rc, 2, err)
        self.assertIn("10,000", err)
        self.assertEqual(self.runs(), [])

    def test_list_with_yes_is_a_usage_error(self):
        self.assertEqual(self.deckhand("run", "--list", "--yes")[0], 2)

    def test_other_commands_that_change_a_pc_have_no_yes(self):
        for args in (("cancel", "PC-0001", "--yes"), ("cancel", "PC-0001", "-y"), ("install", "PC-0001", "x", "--yes")):
            rc, _, err = self.deckhand(*args, answers=["y"])
            self.assertEqual(rc, 2, (args, err))
            self.assertEqual(self.posts(), [])
            self.assertEqual([r for r in self.fake.requests if r[0] == "DELETE"], [])

    @needs_powershell
    def test_list_kind_column_uses_the_same_rule(self):
        (self.diag / "Get-DiskDiag.ps1").write_text(READ_ONLY)
        (self.diag / "Fix-Thing.ps1").write_text(CHANGES)
        rc, out, err = self.deckhand("run", "--list")
        self.assertEqual(rc, 0, err)
        rows = {ln.split()[0]: ln for ln in out.splitlines() if ln.strip().endswith(".ps1") or ".ps1" in ln}
        self.assertIn("read-only", rows["Get-DiskDiag.ps1"])
        self.assertIn("changes PC", rows["Fix-Thing.ps1"])


class ReadOnlyRuleTests(unittest.TestCase):
    def ro(self, text, kind="ps1"):
        return readonly.check(text, kind)

    @needs_powershell
    def test_needs_the_comment(self):
        self.assertEqual(self.ro("Get-Service\n"), (False, ["no comment in it says read-only"]))
        self.assertTrue(self.ro("<#\n Read-only.\n#>\nGet-Service\n")[0])

    @needs_powershell
    def test_words_in_comments_and_strings_do_not_count(self):
        text = "# read-only; never Remove-Item\nWrite-Output 'would Remove-Item and reg add'\n$s = @\"\nSet-Content x\n\"@\n"
        self.assertTrue(self.ro(text)[0], self.ro(text)[1])

    def test_changing_powershell(self):
        for code, why in (("Set-ItemProperty HKLM:\\x -Name a -Value 1", "Set-ItemProperty"),
                          ("'x' | Out-File C:\\t.txt", "Out-File"),
                          ("[IO.File]::WriteAllText('a', 'b')", ".NET file write"),
                          ("reg add HKLM\\x /f", "reg add/delete"),
                          ("schtasks /create /tn x", "schtasks change"),
                          ("Get-Date > C:\\t.txt", "redirect to a file"),
                          ("Invoke-CimMethod -ClassName Win32_Process -MethodName Create", "Invoke-CimMethod"),
                          ("Register-ScheduledTask -TaskName x", "Register-ScheduledTask")):
            ok, why_ = self.ro("# read-only\n" + code + "\n")
            self.assertFalse(ok, code)
            self.assertTrue(any(why in w for w in why_), (code, why_))

    @needs_powershell
    def test_harmless_powershell(self):
        text = ("# read-only\nSet-StrictMode -Version Latest\n$o = New-Object System.Collections.ArrayList\n"
                "Start-Sleep 1\nGet-Process | Out-Null\nGet-Item x 2>$null\n"
                "(Invoke-CimMethod -InputObject $p -MethodName GetOwner).User\nFormat-List | Out-String\n"
                "function Add-Row($x) { $o.Add($x) | Out-Null }\nAdd-Row 1\n$cdp.Format($false)\n")
        self.assertTrue(self.ro(text)[0], self.ro(text)[1])

    def test_powershell_that_used_to_pass(self):
        """2.6.0: aliases, code run from text, cmd /c, nested PowerShell, & on a quoted command,
        .NET/WMI methods, Tee-Object, and one Get method no longer clearing another call."""
        for code in ("iex 'Remove-Item C:\\x'", "& 'Remove-Item' C:\\x", "& \"$env:SystemRoot\\System32\\shutdown.exe\" /r",
                     "$c = 'x'; Invoke-Expression $c", "[scriptblock]::Create($t).Invoke()",
                     "ri C:\\x -Force", "del C:\\x", "rd /s /q C:\\x", "kill -Name explorer", "Get-Process x | spps",
                     "cmd /c del C:\\x", "powershell -enc ZQBjAGgAbwA=", "pwsh -Command Stop-Computer",
                     "(Get-Item C:\\x).Delete()", "$p.Kill()", "Get-Process | Tee-Object C:\\x.txt",
                     "Invoke-CimMethod -ClassName Win32_OperatingSystem -MethodName GetX; Invoke-CimMethod -MethodName Reboot"):
            self.assertFalse(self.ro("# read-only\n" + code + "\n")[0], code)

    @needs_powershell
    def test_powershell_that_stays_read_only(self):
        text = ("# read-only\n$sw = [Diagnostics.Stopwatch]::StartNew(); $sw.Stop()\n$row = @{ Start = 1; Name = 2 }\n"
                "$sb = { Get-Service }\n& $sb\n$ds = & \"$env:SystemRoot\\System32\\dsregcmd.exe\" /status\n"
                "$ms = New-Object IO.MemoryStream; $fs.CopyTo($ms)\n")
        self.assertTrue(self.ro(text)[0], self.ro(text)[1])

    def test_shell_that_used_to_pass(self):
        for code in ("bash -c 'rm -rf /tmp/x'", "find /tmp -name x -delete", "ls | xargs rm", "sed -i '' s/a/b/ /etc/hosts",
                     "osascript -e 'beep'", "eval \"$cmd\"", "x=$(rm -f /tmp/y)", "if true; then rm -f /tmp/y; fi",
                     "python3 -c 'print(1)'", "curl -o /tmp/x https://example.test", "wget https://example.test",
                     "diskutil eraseDisk APFS X disk2", "security delete-generic-password -s x"):
            self.assertFalse(self.ro("# read-only\n%s\n" % code, "sh")[0], code)

    def test_shell_that_stays_read_only(self):
        text = ("#!/bin/sh\n# read-only\nx=$(sw_vers -productVersion)\nif command -v jq >/dev/null; then echo ok; fi\n"
                "curl -s https://example.test | head\nfind /Applications -maxdepth 1 -name '*.app'\nsed -n 1p /etc/hosts\n")
        self.assertTrue(self.ro(text, "sh")[0], self.ro(text, "sh")[1])

    def test_shell(self):
        self.assertTrue(self.ro("#!/bin/sh\n# read-only\nsw_vers 2>/dev/null\necho \"$# args\" >&2\n", "sh")[0])
        for code in ("rm -rf /tmp/x", "defaults write com.x a 1", "launchctl load x.plist", "echo hi > /tmp/f", "sudo touch /x"):
            self.assertFalse(self.ro("# read-only\n%s\n" % code, "sh")[0], code)


if __name__ == "__main__":
    unittest.main()
