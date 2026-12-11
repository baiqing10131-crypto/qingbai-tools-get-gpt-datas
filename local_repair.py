"""Backward-compatible entry point; implementation lives in qingbai_codex_backup/core/local_repair.py."""
import sys
from qingbai_codex_backup.core import local_repair as implementation
if __name__=='__main__':raise SystemExit(implementation.main())
else:sys.modules[__name__]=implementation
