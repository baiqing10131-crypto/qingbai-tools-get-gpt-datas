"""Backward-compatible entry point; implementation lives in qingbai_codex_backup/core/archive.py."""
import sys
from qingbai_codex_backup.core import archive as implementation
if __name__=='__main__':raise SystemExit(implementation.cli())
else:sys.modules[__name__]=implementation
