import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]


class PackageEntryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='qingbai-package-tests-')
        self.base=Path(self.temp.name);self.env=dict(os.environ)
        self.env['LOCALAPPDATA']=str(self.base/'appdata');self.env['PYTHONUTF8']='1'
    def tearDown(self):self.temp.cleanup()
    def run_cli(self,args):
        result=subprocess.run([sys.executable,'-B',*args],cwd=ROOT,env=self.env,capture_output=True,encoding='utf-8',timeout=25)
        self.assertEqual(result.returncode,0,result.stderr)
        return result.stdout
    def test_old_import_names_alias_the_canonical_modules(self):
        for old,new in [('codex_data','qingbai_codex_backup.core.archive'),('default_restore','qingbai_codex_backup.core.default_restore'),
                        ('local_repair','qingbai_codex_backup.core.local_repair'),('gui','qingbai_codex_backup.ui.app'),
                        ('portable_start','qingbai_codex_backup.launcher'),('build_portable','tools.build_portable')]:
            self.assertIs(importlib.import_module(old),importlib.import_module(new))
        from qingbai_codex_backup.core import archive,default_restore,local_repair
        self.assertIs(default_restore.c,archive);self.assertIs(local_repair.c,archive)
    def test_old_cli_entry_points_still_accept_the_same_arguments(self):
        for args,expected in [(['codex_data.py','--help'],'export'),(['default_restore.py','--help'],'--confirm-replace'),
                              (['local_repair.py','apply','--help'],'--confirm-repair'),(['build_portable.py','--help'],'--package')]:
            self.assertIn(expected,self.run_cli(args))
    def test_package_dispatch_routes_help_to_the_requested_command(self):
        for args,expected in [(['--help'],'gui'),(['data','--help'],'export'),(['default','--help'],'--confirm-replace'),
                              (['repair','prepare','--help'],'--archives'),(['repair','apply','--help'],'--confirm-repair')]:
            self.assertIn(expected,self.run_cli(['-m','qingbai_codex_backup',*args]))
    def test_legacy_gui_launcher_and_module_launcher_both_pass_offline_selftest(self):
        for index,args in enumerate([['portable_start.py'],['-m','qingbai_codex_backup','gui']]):
            report=self.base/f'selftest-{index}.json'
            self.run_cli([*args,'--self-test','--report',str(report)])
            result=json.loads(report.read_text('utf-8'))
            self.assertEqual(result['status'],'passed');self.assertEqual(result['workflow_pages'],3)
            self.assertEqual(result['app_directory'],str(ROOT));self.assertFalse(result['live_codex_read_or_write'])
    def test_builder_includes_package_resources_without_source_data_directories(self):
        from tools import build_portable as builder
        for name in ('qingbai_codex_backup','tools','assets','.agents'):
            self.assertIn(name,builder.APP_DIRECTORIES)
        for name in ('validation','dist','exports','restore-tests','github-project','logs'):
            self.assertNotIn(name,builder.APP_DIRECTORIES)
        self.assertEqual(builder.BASE,ROOT)
        self.assertTrue((ROOT/'assets/app.ico').is_file())

    def test_core_and_cli_do_not_require_the_ui_package(self):
        script = """
import sys
from qingbai_codex_backup.core import archive, default_restore, local_repair, workspace
from qingbai_codex_backup.__main__ import main
for args in (['data', '--help'], ['default', '--help'], ['repair', '--help']):
    try:
        main(args)
    except SystemExit as error:
        assert error.code == 0
assert not any(name == 'qingbai_codex_backup.ui' or name.startswith('qingbai_codex_backup.ui.') for name in sys.modules)
assert 'tkinter' not in sys.modules
"""
        self.run_cli(['-c',script])
