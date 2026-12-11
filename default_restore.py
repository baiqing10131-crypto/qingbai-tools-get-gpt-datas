"""Backward-compatible entry point; implementation lives in qingbai_codex_backup/core/default_restore.py."""
import sys
from qingbai_codex_backup.core import default_restore as implementation
if __name__=='__main__':raise SystemExit(implementation.main())
else:sys.modules[__name__]=implementation
