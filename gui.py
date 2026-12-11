"""Backward-compatible GUI entry point; implementation lives in the package."""
import sys
from qingbai_codex_backup.ui import app as implementation
if __name__=='__main__':
    from qingbai_codex_backup.launcher import run
    raise SystemExit(run())
else:sys.modules[__name__]=implementation
