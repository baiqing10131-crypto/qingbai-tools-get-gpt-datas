"""Launch the GUI with the private runtime, or perform an offline startup check."""
import argparse
import ctypes
import json
import os
from pathlib import Path
import sys
import traceback
from qingbai_codex_backup.system import diagnostics as diag
BASE = Path(__file__).resolve().parents[1]
RUNTIME = Path(sys.executable).resolve().parent
sys.dont_write_bytecode = True
# Pin Tcl/Tk to this interpreter; ignore settings inherited from other software.
os.environ['TCL_LIBRARY'] = str(RUNTIME/'tcl'/'tcl8.6')
os.environ['TK_LIBRARY'] = str(RUNTIME/'tcl'/'tk8.6')

def self_test():
    import hashlib
    import sqlite3
    import tempfile
    import tkinter as tk
    from compression import zstd
    from qingbai_codex_backup.core import archive as core
    from qingbai_codex_backup.ui.app import App
    text = '清柏便携运行环境校验'.encode('utf-8')
    assert zstd.decompress(zstd.compress(text)) == text
    with sqlite3.connect(':memory:') as db:
        assert db.execute('SELECT 1').fetchone()[0] == 1
    db.close()
    root = tk.Tk()
    try:
        root.withdraw()
        app = App(root,settings_path=BASE/'validation'/'selftest-unused-settings.json',workspace_dir=BASE/'validation'/'selftest-work',auto_discover=False)
        root.update_idletasks()
        assert len(app.pages.tabs()) == 3
        assert root._qingbai_icon_images[-1].width()==64
        assert (BASE/'assets/app.ico').is_file()
        assert str(app.restore_button.cget('state')) == 'disabled'
        assert root.title() == '清柏 · Codex 本地记录备份'
        tcl_path = Path(root.tk.eval('info library')).resolve()
        assert tcl_path.is_relative_to(RUNTIME), 'Tcl escaped private runtime'
        tk_path = Path(root.tk.eval('set tk_library')).resolve()
        assert tk_path.is_relative_to(RUNTIME), 'Tk escaped private runtime'
    finally:
        root.destroy()
    root_path = BASE.resolve()
    for path in sys.path:
        resolved = Path(path).resolve()
        assert resolved.is_relative_to(RUNTIME) or resolved == root_path, 'Unexpected import path: '+path
    return {'status':'passed','python':sys.version.split()[0], 'tool_version':core.VERSION,
            'executable':str(Path(sys.executable).resolve()),'app_directory':str(BASE),
            'isolated':bool(sys.flags.isolated),'import_paths':sys.path,
            'tcl_library':str(tcl_path),'tk_library':str(tk_path),
            'gui_actions':len(app.buttons),'workflow_pages':3,'zstandard_roundtrip':True,'sqlite':sqlite3.sqlite_version,
            'live_codex_read_or_write':False}

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--self-test',action='store_true')
    parser.add_argument('--report')
    parser.add_argument('--bundle')
    parser.add_argument('--target')
    parser.add_argument('--account-state')
    parser.add_argument('--profile')
    parser.add_argument('--workspace',help='Use a workspace for this launch without changing saved settings')
    args=parser.parse_args()
    if args.self_test:
        result=self_test()
        data=json.dumps(result,ensure_ascii=False,indent=2)+'\n'
        if args.report:
            path=Path(args.report)
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_text(data,encoding='utf-8')
        if sys.stdout is not None:
            print(data)
        return
    import tkinter as tk
    from qingbai_codex_backup.ui.app import App
    root=tk.Tk()
    app=App(root,workspace_dir=args.workspace)
    if args.bundle:app.use_bundle({'bundle':args.bundle})
    if args.profile:app.select_profile(args.profile)
    if args.target:app.target.set(args.target)
    if args.account_state:app.account.set(args.account_state)
    root.mainloop()

def run():
    try:
        main()
    except Exception:
        detail=traceback.format_exc()
        try:
            if diag.log_path() is None:diag.configure()
            diag.exception('startup.failed',sys.exception())
        except OSError:
            pass
        if '--self-test' in sys.argv:
            if sys.stderr is not None:print(detail,file=sys.stderr)
        else:
            ctypes.windll.user32.MessageBoxW(None,'工具未能启动。详细日志：'+str(diag.log_path())+'\n\n'+diag.clean(detail),'清柏 Codex 备份工具',0x10)
        raise SystemExit(1)


if __name__ == '__main__':run()
