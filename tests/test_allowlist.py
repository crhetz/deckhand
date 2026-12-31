"""The read-only allow-list (3.0): its data file, PowerShell through PowerShell's own parser, the shell reader,
and the fallback without PowerShell."""
import re
import unittest
from unittest import mock

from deckhand import allowlist, lint, psparse, readonly

HAVE_PS = psparse.exe() is not None


class DataFileTests(unittest.TestCase):
    def setUp(self):
        self.d = allowlist.data()

    def test_every_pattern_compiles(self):
        def walk(x):
            if isinstance(x, dict):
                for k, v in x.items():
                    if k in ("only", "first", "need", "deny", "raw_deny") or k.endswith("_args") and isinstance(v, dict):
                        pass
                    walk(v)
            elif isinstance(x, list):
                for v in x:
                    walk(v)
            elif isinstance(x, str) and (x.startswith("^") or x.endswith("$")):
                re.compile(x)
        walk(self.d)
        re.compile(self.d["ps"]["member_deny"])

    def test_nothing_that_changes_a_pc_is_listed(self):
        ps = self.d["ps"]
        names = {c.lower() for c in ps["cmdlets"]} | {v.lower() for v in ps["aliases"].values()}
        for bad in ("Remove-Item", "Set-Content", "Out-File", "Export-Csv", "Tee-Object", "New-Item", "Set-ItemProperty", "Copy-Item",
                    "Move-Item", "Invoke-Expression", "Invoke-Command", "Start-Process", "Add-Type", "Format-Volume", "Stop-Service",
                    "Restart-Computer", "Import-Module", "Set-Alias", "Register-ScheduledTask", "Start-Job"):
            self.assertNotIn(bad.lower(), names, bad)
        verbs = {v.lower() for v in ps["verbs"]}
        for bad in ("set", "remove", "new", "start", "stop", "format", "invoke", "add", "clear", "copy", "move", "install", "out", "export"):
            self.assertNotIn(bad, verbs)
        methods = {m.lower() for m in ps["methods"]}
        for bad in ("delete", "kill", "terminate", "moveto", "copyto", "put", "create", "start", "stop", "clear", "setvalue", "open",
                    "writealltext", "invokemethod", "reboot", "win32shutdown", "shellexecute", "run", "exec", "setaccesscontrol"):
            self.assertNotIn(bad, methods)
        self.assertFalse({"delete", "writealltext", "appendalltext", "copy", "move", "create", "open", "replace", "encrypt"}
                         & {m.lower() for m in ps["static"]["io.file"]})
        for bad in ("cmd", "powershell", "pwsh", "rundll32", "msiexec", "regsvr32", "mshta", "wscript", "cscript", "bitsadmin", "takeown"):
            self.assertNotIn(bad, ps["native"])
        self.assertEqual(ps["native"]["reg"], {"first": ["^query$"]})
        for bad in ("rm", "mv", "cp", "tee", "touch", "chmod", "chown", "kill", "killall", "open", "osascript", "sudo", "python3", "bash", "sh"):
            self.assertNotIn(bad, self.d["sh"]["native"])
            self.assertNotIn(bad, self.d["sh"]["builtins"])

    def test_member_deny_catches_changing_names_not_properties(self):
        rx = re.compile(self.d["ps"]["member_deny"], re.I)
        for bad in ("Delete", "Kill", "Terminate", "SetValue", "RemoveAll", "StartService", "InvokeMethod", "Win32ShutdownTracker", "CopyTo"):
            self.assertTrue(rx.match(bad), bad)
        for ok in ("Name", "Status", "Value", "HotFixID", "KeyProtectorType", "PSChildName", "FullName", "Length"):
            self.assertFalse(rx.match(ok), ok)


@unittest.skipUnless(HAVE_PS, "no PowerShell on this computer")
class PowerShellTests(unittest.TestCase):
    def reasons(self, code):
        return allowlist.check_ps(psparse.parse("# read-only\n" + code + "\n"))

    def test_changes_are_caught(self):
        for code in ("Format-Volume -DriveLetter D", "Get-ChildItem C:\\x | % Delete", "(Get-Process).ForEach('Kill')",
                     "(Get-Item C:\\x).Attributes = 'Hidden'", "${C:\\x.txt} = 'a'", "Get-Process | Out-File C:\\x.txt",
                     "$c = Get-Command Remove-Item; & $c C:\\x", "[IO.File]::WriteAllText('C:\\x', 'y')",
                     "[IO.File]::Open('C:\\x', 'Create', 'Write')", "Invoke-RestMethod -Method Post -Uri https://example.test",
                     "Invoke-WebRequest https://example.test -OutFile C:\\x", "$s = New-Object -ComObject WScript.Shell; $s.Run('x')",
                     "Add-Type -TypeDefinition 'public class A {}'", "Invoke-CimMethod -ClassName Win32_Process -MethodName Create",
                     "reg add HKLM\\Software\\X /v a /d 1", "sc.exe stop Spooler", "& 'C:\\Temp\\dsregcmd.exe' /status",
                     "Get-ChildItem > C:\\out.txt", "$m = 'Delete'; $f.$m()", "& ([scriptblock]::Create('Remove-Item x'))",
                     "Test-ComputerSecureChannel -Repair", "New-PSDrive -Name Z -PSProvider FileSystem -Root \\\\s\\x -Persist",
                     "cmd /c dir", "Import-Module X", "Set-Alias g Remove-Item; g C:\\x", "iex 'Remove-Item x'",
                     "$svc = Get-Service Spooler; $svc.Stop()", "$fs = [IO.File]::OpenRead('x'); $fs.CopyTo($out)",
                     "netsh advfirewall set allprofiles state off", "certutil -urlcache -f https://example.test x.exe",
                     "$k = (Get-Item HKLM:\\SOFTWARE).OpenSubKey('X', $true); $k.SetValue('a', 1)", "dism /online /disable-feature /featurename:X"):
            self.assertTrue(self.reasons(code), code)

    def test_reads_pass(self):
        code = "\n".join([
            "function Out-Check($s, $c, $d) { Write-Output ('  {0,-4}  {1}  {2}' -f $s, $c, $d) }",
            "function Try-Do([string]$n, [scriptblock]$sb) { try { & $sb } catch { Write-Output $n } }",
            "Try-Do 'svc' { Get-Service Spooler | Select-Object Name, Status }",
            "$os = Get-CimInstance Win32_OperatingSystem; $os.Caption.Trim()",
            "Get-HotFix | ForEach-Object HotFixID | Sort-Object",
            "$o = Invoke-CimMethod -InputObject $p -MethodName GetOwner",
            "$fs = [IO.File]::Open($Path, 'Open', 'Read', 'ReadWrite, Delete'); $ms = New-Object IO.MemoryStream; $fs.CopyTo($ms)",
            "$sw = [Diagnostics.Stopwatch]::StartNew(); $sw.Stop()",
            "$ds = & \"$env:SystemRoot\\System32\\dsregcmd.exe\" /status",
            "dsregcmd /status | Select-String AzureAdJoined", "w32tm /query /status", "whoami /groups",
            "Get-WinEvent -FilterHashtable @{ LogName = 'System' } -MaxEvents 5 2>$null | Out-Null",
            "$l = [System.Collections.Generic.List[string]]::new(); $l.Add('x')",
            "Invoke-RestMethod https://example.test/health", "[math]::Round(1.5)",
            "Write-Output 'RESULT: PASS  1 pass, 0 fail, 0 warn'"])
        self.assertEqual(self.reasons(code), [])

    def test_parse_errors_are_not_read_only(self):
        self.assertTrue(any("can't parse" in r for r in self.reasons("Get-Item (")))

    def test_check_full_says_how(self):
        ok, why, how = readonly.check_full("# read-only\nGet-Service\n", "ps1")
        self.assertTrue(ok, why)
        self.assertIn("parser", how)


class NoPowerShellTests(unittest.TestCase):
    def test_without_powershell_nothing_counts_as_read_only(self):
        with mock.patch.object(psparse, "exe", lambda: None):
            ok, why, how = readonly.check_full("# read-only\nGet-Service\n", "ps1")
            self.assertFalse(ok)
            self.assertEqual(why, [readonly.NO_PS])
            self.assertIn("text rules only", how)
            for code in ("Invoke-RestMethod https://example.test/x -Method DELETE", "wipe.exe --all"):   # the text rules alone let these through
                self.assertFalse(readonly.check_full("# read-only\n%s\n" % code, "ps1")[0], code)
            self.assertTrue(readonly.check_full("# read-only\nuptime\n", "sh")[0], "shell scripts don't need PowerShell")
            self.assertFalse(readonly.check_full("# read-only\nRemove-Item x\n", "ps1")[0])
            r = lint.lint("# Get-AcmeDiag.ps1 - read-only\nWrite-Output 'RESULT: PASS'\n", "Get-AcmeDiag.ps1")
            self.assertIn(("INFO", "checked with"), [(s, c) for s, c, _ in r.checks])

    def test_parser_failure_is_not_read_only(self):
        def boom(text):
            raise RuntimeError("PowerShell's parser failed: x")
        with mock.patch.object(psparse, "parse", boom):
            ok, why, _ = readonly.check_full("# read-only\nGet-Service\n", "ps1")
            self.assertFalse(ok)
            self.assertIn("parser failed", why[-1])


class ShellTests(unittest.TestCase):
    def reasons(self, code):
        return allowlist.check_sh("#!/bin/sh\n# read-only\n" + code + "\n")

    def test_changes_are_caught(self):
        for code in ("rm -rf /tmp/x", "ls | xargs rm", "env FOO=1 rm x", "x=$(rm -f /tmp/y)", "echo `rm -f /tmp/y`",
                     "if true; then rm -f /tmp/y; fi", "cat <<EOF\n$(rm -f /tmp/z)\nEOF", "cat > /etc/x <<EOF\nhi\nEOF",
                     "/tmp/defaults read x", "$CMD x", "awk 'BEGIN { system(\"rm x\") }'", "sed -i '' s/a/b/ /etc/hosts",
                     "find /tmp -delete", "defaults write com.x a 1", "launchctl load x.plist", "diskutil eraseDisk APFS X disk2",
                     "curl -o /tmp/x https://example.test", "curl -X POST https://example.test", "sudo ls", "sh -c 'ls'",
                     "date 010100002030", "sort -o /etc/hosts /etc/hosts", "uniq a b", "tee /tmp/x", "echo hi >> /tmp/f",
                     "sysctl -w kern.x=1", "nvram boot-args=-v", "xattr -d com.apple.quarantine /Applications/X.app",
                     "security delete-generic-password -s x", "eval \"$x\"", ". /tmp/x.sh", "source /tmp/x.sh", "osascript -e 'beep'"):
            self.assertTrue(self.reasons(code), code)

    def test_reads_pass(self):
        code = "\n".join([
            "check() { printf '  %-4s  %s  %s\\n' \"$1\" \"$2\" \"$3\"; }",
            "v=$(sw_vers -productVersion)", "if command -v jq >/dev/null 2>&1; then echo ok; fi",
            "curl -s https://example.test | head -n 1", "find /Applications -maxdepth 1 -name '*.app'", "sed -n 1p /etc/hosts",
            "case \"$v\" in\n  14.*|15.*) check PASS macOS \"$v\" ;;\n  *) check FAIL macOS \"$v\" ;;\nesac",
            "defaults read /Library/Preferences/com.apple.loginwindow 2>/dev/null", "profiles show -type configuration | grep -c x",
            "cat <<'EOF'\n$(this is data)\nEOF", "for f in /tmp/*; do stat -f %m \"$f\"; done", "launchctl print system | grep -q x",
            "diskutil apfs list", "echo \"RESULT: PASS  1 pass, 0 fail, 0 warn\" >&2", "exit 0"])
        self.assertEqual(self.reasons(code), [])

    def test_line_numbers(self):
        self.assertEqual(allowlist.check_sh("# read-only\nls\nrm x\n"), ["line 3: runs rm, which is not on the read-only list"])


class ParserCrash(unittest.TestCase):
    """PowerShell that dies while starting: asked once more, then the script does not count as read-only."""
    def run_with(self, *answers):
        from unittest import mock
        from types import SimpleNamespace as R
        from deckhand import psparse
        crash = R(returncode=0, stdout="\nAn error has occurred that was not properly handled.", stderr="Unhandled exception.")
        good = R(returncode=0, stdout='{"ps": "7", "commands": []}', stderr="")
        with mock.patch.object(psparse, "exe", return_value="pwsh"), mock.patch.object(psparse, "_cache", {}), \
                mock.patch.object(psparse.subprocess, "run", side_effect=[{"crash": crash, "good": good}[a] for a in answers]):
            return readonly.check("# read-only\n", "ps1")

    def test_one_crash_is_tried_again(self):
        self.assertEqual(self.run_with("crash", "good"), (True, []))

    def test_two_crashes_are_not_read_only(self):
        ok, why = self.run_with("crash", "crash")
        self.assertFalse(ok)
        self.assertIn("not JSON", " ".join(why))


if __name__ == "__main__":
    unittest.main()
