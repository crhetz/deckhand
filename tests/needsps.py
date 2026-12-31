"""For tests where a .ps1 has to pass the read-only check: only PowerShell's own parser can say so."""
import unittest

from deckhand import psparse

needs_powershell = unittest.skipUnless(psparse.exe(), "needs PowerShell (pwsh)")
