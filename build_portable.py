"""Backward-compatible entry point; implementation lives in tools/build_portable.py."""
import sys
from tools import build_portable as implementation
if __name__=='__main__':implementation.main()
else:sys.modules[__name__]=implementation
