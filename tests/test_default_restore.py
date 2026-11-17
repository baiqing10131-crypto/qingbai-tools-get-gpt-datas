import contextlib,json,shutil,unittest,os
from pathlib import Path
from unittest.mock import patch
import codex_data as c
import default_restore as d
import test_tool as fixture_module


class DefaultRestoreTests(unittest.TestCase):
    def setUp(self):
        self.fixture=fixture_module.ArchiveTests('test_roundtrip_preserves_history_and_merges_account_projects');self.fixture.setUp()
        self.base=self.fixture.base;self.home=self.base/'default';shutil.copytree(self.fixture.home,self.home)
        c.save(self.home/c.GLOBAL,{c.SCOPE:{'owner':'destination-owner','inactive':{}}})
        (self.home/'config.toml').write_text('model = "keep-my-model"')
        (self.home/'skills').mkdir();(self.home/'skills'/'local.txt').write_text('keep-skills')
        self.fixture.backup()
        self.patches=[patch.object(d,'default_home',return_value=c.Path(self.home)),patch.object(d,'running_clients',return_value=[]),patch.object(c,'discover',return_value=[]),patch.object(d,'persistent_path_blockers',return_value=[])]
        for p in self.patches:p.start()
        self.before=d.tree(self.home)
    def tearDown(self):
        for p in reversed(self.patches):p.stop()
        self.fixture.tearDown()
    def apply(self):return d.apply(self.fixture.bundle,confirm_replace=True)
    def test_preview_is_read_only_and_reports_default_only_threads(self):
        before=list(self.base.iterdir());plan=d.preview(self.fixture.bundle)
        self.assertTrue(plan['can_restore']);self.assertEqual(plan['mode'],'default-home-replacement')
        self.assertEqual(before,list(self.base.iterdir()));self.assertEqual(d.tree(self.home),self.before)
    def test_missing_confirmation_never_writes(self):
        with self.assertRaises(c.DataError):d.apply(self.fixture.bundle)
        self.assertEqual(d.tree(self.home),self.before)
    def test_running_client_blocks_every_write(self):
        with patch.object(d,'running_clients',return_value=['Codex']):
            self.assertFalse(d.preview(self.fixture.bundle)['can_restore'])
            with self.assertRaises(c.DataError):self.apply()
        self.assertEqual(d.tree(self.home),self.before)
    def test_success_preserves_login_settings_and_supports_exact_rollback(self):
        result=self.apply();self.assertEqual(result['status'],'default-restored')
        self.assertEqual((self.home/'auth.json').read_bytes(),(Path(result['rollback_backup'])/'auth.json').read_bytes())
        self.assertEqual((self.home/'config.toml').read_text(),'model = "keep-my-model"')
        self.assertEqual((self.home/'skills/local.txt').read_text(),'keep-skills')
        self.assertEqual(c.load(self.home/c.GLOBAL)[c.SCOPE]['owner'],'destination-owner')
        with contextlib.closing(c.ro(self.home/c.STATE)) as db:
            self.assertTrue(all(str(p).startswith(str(self.home)) for (p,) in db.execute('select rollout_path from threads')))
        globals_=c.load(self.home/c.GLOBAL)
        self.assertIn('local:'+str(self.home),globals_['app-server-project-id-by-legacy-project-id-by-host'])
        rollback=d.rollback(result['transaction']);self.assertEqual(rollback['status'],'default-rolled-back')
        self.assertEqual(d.tree(self.home),self.before);self.assertTrue(Path(rollback['preserved_after_directory']).exists())
    def test_account_or_history_changed_after_preview_is_blocked(self):
        preview=d.preview(self.fixture.bundle);(self.home/c.GLOBAL).write_text(json.dumps({c.SCOPE:{'owner':'another-owner'}}))
        with self.assertRaises(c.DataError):d.apply(self.fixture.bundle,confirm_replace=True,expected_preview=preview['default_preview_marker'])
        self.assertFalse(list(self.base.glob('default.qingbai-before-*')))
    def test_failures_before_and_after_switch_restore_original_bytes(self):
        for phase in ('before_backup','after_backup','after_install'):
            def fail(name):
                if name==phase:raise RuntimeError('synthetic failure '+name)
            with patch.object(d,'checkpoint',side_effect=fail):
                with self.assertRaises(RuntimeError):self.apply()
            self.assertEqual(d.tree(self.home),self.before)
    def test_interrupted_between_renames_can_be_recovered_from_journal(self):
        def crash(name):
            if name=='after_backup':raise SystemExit('synthetic power interruption')
        with patch.object(d,'checkpoint',side_effect=crash):
            with self.assertRaises(SystemExit):self.apply()
        self.assertFalse(self.home.exists());journal=next(self.base.glob('default.qingbai-transaction-*'))
        d.rollback(journal);self.assertEqual(d.tree(self.home),self.before)
    def test_user_changes_after_install_prevent_rollback_overwrite(self):
        result=self.apply();(self.home/'new-work.txt').write_text('new user work')
        with self.assertRaises(c.DataError):d.rollback(result['transaction'])
        self.assertEqual((self.home/'new-work.txt').read_text(),'new user work');self.assertTrue(Path(result['rollback_backup']).is_dir())
    def test_explicit_rollback_preserves_new_user_work_in_separate_directory(self):
        result=self.apply();(self.home/'new-work.txt').write_text('new work must survive')
        rolled=d.rollback(result['transaction'],preserve_changes=True)
        self.assertEqual(d.tree(self.home),self.before)
        self.assertEqual((Path(rolled['preserved_after_directory'])/'new-work.txt').read_text(),'new work must survive')
    def test_persistent_override_blocks_default_migration(self):
        with patch.object(d,'persistent_path_blockers',return_value=['CODEX_HOME points elsewhere']):
            self.assertFalse(d.preview(self.fixture.bundle)['can_restore'])
            with self.assertRaises(c.DataError):self.apply()
        self.assertEqual(d.tree(self.home),self.before)
    def test_modified_rollback_copy_is_not_used(self):
        result=self.apply();(Path(result['rollback_backup'])/'auth.json').write_text('modified')
        with self.assertRaises(c.DataError):d.rollback(result['transaction'])
        self.assertTrue(self.home.exists())
    def test_links_are_rejected_before_data_changes(self):
        with patch.object(c.Path,'is_symlink',return_value=True):
            with self.assertRaises(c.DataError):self.apply()
        self.assertEqual(d.tree(self.home),self.before)
    def test_disk_full_preflight_preserves_default(self):
        with patch.object(d.shutil,'disk_usage',return_value=__import__('collections').namedtuple('Disk','total used free')(100,100,0)):
            with self.assertRaises(c.DataError):self.apply()
        self.assertEqual(d.tree(self.home),self.before)
    def test_old_wal_and_shm_do_not_enter_installed_database(self):
        # No database calls while fake WAL is present; insert after the native restore stage is ready.
        original_restore=c.restore
        def stage(*args,**kwargs):
            result=original_restore(*args,**kwargs)
            # Assert classification used for every copied extra.
            self.assertTrue(d.managed(c.STATE+'-wal'));self.assertTrue(d.managed(c.HISTORY+'-shm'))
            return result
        with patch.object(c,'restore',side_effect=stage):result=self.apply()
        self.assertFalse((self.home/(c.STATE+'-wal')).exists())
        d.rollback(result['transaction']);self.assertEqual(d.tree(self.home),self.before)
    def test_unknown_path_is_not_opened_as_transaction(self):
        with patch.object(c,'load') as load:
            with self.assertRaises(c.DataError):d.rollback(self.home/'auth.json')
            load.assert_not_called()
    def test_process_appearing_between_renames_rolls_back_only_when_safe(self):
        original=d.require_closed;calls=[]
        def check():
            calls.append(1)
            if len(calls)==3:raise c.DataError('simulated client launch')
        with patch.object(d,'require_closed',side_effect=check):
            with self.assertRaises(c.DataError):self.apply()
        self.assertEqual(d.tree(self.home),self.before)
    def test_foreign_journal_is_rejected(self):
        result=self.apply();j=Path(result['transaction']);record=c.load(j);record['home']=str(self.base/'unrelated');c.save(j,record)
        with self.assertRaises(c.DataError):d.rollback(j)
        self.assertTrue(self.home.exists())


if __name__=='__main__':unittest.main()
