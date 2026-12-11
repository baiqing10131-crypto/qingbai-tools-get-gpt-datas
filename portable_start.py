"""Backward-compatible entry point; implementation lives in qingbai_codex_backup/launcher.py."""
import sys
from qingbai_codex_backup import launcher as implementation
if __name__=='__main__':raise SystemExit(implementation.run())
else:sys.modules[__name__]=implementation
