"""Unified package command entry point."""
import argparse
import sys


def main(argv=None):
    argv=list(sys.argv[1:] if argv is None else argv)
    parser=argparse.ArgumentParser(description='Qingbai Codex Backup: GUI and offline data commands')
    parser.add_argument('command',choices=('gui','data','default','repair'),nargs='?',default='gui')
    options=parser.parse_args(argv[:1])
    remaining=argv[1:] if argv else []
    original=sys.argv
    try:
        sys.argv=[original[0],*remaining]
        if options.command=='data':
            from .core.archive import cli
            return cli()
        if options.command=='default':
            from .core.default_restore import main as execute
            return execute()
        if options.command=='repair':
            from .core.local_repair import main as execute
            return execute()
        from .launcher import run
        return run()
    finally:sys.argv=original


if __name__=='__main__':raise SystemExit(main())
