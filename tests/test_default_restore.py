import contextlib,json,shutil,unittest,os
from pathlib import Path
from unittest.mock import patch
from qingbai_codex_backup.core import archive as c
from qingbai_codex_backup.core import default_restore as d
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

    def deny_directory(self,folder):
        import errno
        inode=c.Path(folder).lstat().st_ino;original=c.Path.iterdir
        def iterdir(path):
            if path.lstat().st_ino==inode:
                raise PermissionError(errno.EACCES,'synthetic protected old asset',str(path))
            return original(path)
        return patch.object(c.Path,'iterdir',iterdir)

    def test_unreadable_old_asset_is_retained_intact_and_rollback_restores_it(self):
        folder=self.home/'visualizations/protected';folder.mkdir(parents=True)
        payload=folder/'original.txt';payload.write_bytes(b'old private payload')
        inode=payload.stat().st_ino
        with self.deny_directory(folder):
            result=self.apply()
            self.assertEqual(result['unverified_old_assets'],['visualizations/protected'])
            backup=Path(result['rollback_backup'])
            self.assertEqual((backup/'visualizations/protected/original.txt').stat().st_ino,inode)
            self.assertEqual((backup/'visualizations/protected/original.txt').read_bytes(),b'old private payload')
            self.assertFalse((self.home/'visualizations/protected').exists())
            record=c.load(result['transaction'])
            self.assertIn('visualizations/protected',record['before_tree']['opaque_managed'])
            self.assertNotIn('opaque_managed',record['installed_tree'])
            (self.home/'new-work.txt').write_text('keep new work')
            rolled=d.rollback(result['transaction'],preserve_changes=True)
            self.assertEqual((Path(rolled['preserved_after_directory'])/'new-work.txt').read_text(),'keep new work')
        self.assertEqual(payload.stat().st_ino,inode)
        self.assertEqual(payload.read_bytes(),b'old private payload')

    def test_unreadable_old_asset_file_is_not_dropped_from_retained_directory(self):
        file=self.home/'visualizations/protected.bin';file.parent.mkdir(exist_ok=True);file.write_bytes(b'original')
        inode=file.stat().st_ino;digest=c.digest
        def denied(path):
            if c.Path(path).stat().st_ino==inode:raise PermissionError('synthetic file denial')
            return digest(path)
        with patch.object(c,'digest',side_effect=denied):
            result=self.apply();self.assertEqual(result['unverified_old_assets'],['visualizations/protected.bin'])
            d.rollback(result['transaction'])
        self.assertEqual(file.read_bytes(),b'original');self.assertEqual(file.stat().st_ino,inode)

    def test_unreadable_old_settings_still_block_before_switch(self):
        folder=self.home/'plugins/protected';folder.mkdir(parents=True);(folder/'value').write_text('keep')
        with self.deny_directory(folder):
            with self.assertRaises(PermissionError):self.apply()
        self.assertEqual((folder/'value').read_text(),'keep')
        self.assertFalse(list(self.base.glob('default.qingbai-before-*')))
        self.assertFalse(list(self.base.glob('default.qingbai-transaction-*')))

    def test_incoming_stage_must_be_fully_readable(self):
        restore=c.restore;iterdir=c.Path.iterdir
        def prepare(*args,**kwargs):
            result=restore(*args,**kwargs)
            (c.Path(args[1])/'visualizations/incoming-denied').mkdir(parents=True)
            return result
        def denied(path):
            if path.name=='incoming-denied':raise PermissionError('synthetic incoming denial')
            return iterdir(path)
        with patch.object(c,'restore',side_effect=prepare),patch.object(c.Path,'iterdir',denied):
            with self.assertRaises(PermissionError):self.apply()
        self.assertEqual(d.tree(self.home),self.before)
        self.assertFalse(list(self.base.glob('default.qingbai-before-*')))

    def test_unreadable_asset_failure_after_switch_rolls_back_whole_old_directory(self):
        folder=self.home/'visualizations/protected';folder.mkdir(parents=True);(folder/'value').write_text('old')
        for phase in ('before_backup','after_backup','after_install'):
            def fail(name):
                if name==phase:raise RuntimeError('synthetic failure')
            with self.deny_directory(folder),patch.object(d,'checkpoint',side_effect=fail):
                with self.assertRaises(RuntimeError):self.apply()
            self.assertEqual((folder/'value').read_text(),'old')

    def add_latest(self,target=None):
        if os.name!='nt':self.skipTest('Windows directory junction regression')
        import _winapi
        plugin=self.home/'plugins/cache/openai-bundled/chrome'
        version=plugin/'26.1111.21308';version.mkdir(parents=True)
        (version/'plugin.txt').write_text('retained local plugin')
        latest=plugin/'latest'
        _winapi.CreateJunction(str(target or version),str(latest))
        return latest,version

    def test_latest_junction_survives_migration_and_changed_home_rollback(self):
        latest,version=self.add_latest();before=d.tree(self.home)
        result=self.apply()
        self.assertTrue(latest.is_junction())
        self.assertEqual((latest/'plugin.txt').read_text(),'retained local plugin')
        self.assertEqual(result['preserved_links'],1)
        self.assertEqual(result['restored_files'],len(d.tree(self.home)['files'])-1)
        self.assertEqual(d.tree(Path(result['rollback_backup']),self.home),before)
        (version/'plugin.txt').write_text('new local plugin work')
        rolled=d.rollback(result['transaction'],preserve_changes=True)
        self.assertEqual(d.tree(self.home),before)
        self.assertEqual((Path(rolled['preserved_after_directory'])/'plugins/cache/openai-bundled/chrome/26.1111.21308/plugin.txt').read_text(),'new local plugin work')

    def test_latest_junction_crash_between_renames_is_recoverable(self):
        self.add_latest();before=d.tree(self.home)
        def crash(name):
            if name=='after_backup':raise SystemExit('synthetic interruption')
        with patch.object(d,'checkpoint',side_effect=crash):
            with self.assertRaises(SystemExit):self.apply()
        journal=next(self.base.glob('default.qingbai-transaction-*'))
        d.rollback(journal)
        self.assertEqual(d.tree(self.home),before)

    def test_external_junction_is_rejected_without_traversal_or_switch(self):
        outside=self.base/'outside';outside.mkdir();(outside/'private.txt').write_text('external-data')
        self.add_latest(outside)
        with self.assertRaisesRegex(c.DataError,'外部'):self.apply()
        self.assertFalse(list(self.base.glob('default.qingbai-transaction-*')))
        self.assertEqual((outside/'private.txt').read_text(),'external-data')

    def test_self_junction_and_link_chains_are_rejected_before_switch(self):
        import _winapi
        latest,version=self.add_latest()
        _winapi.CreateJunction(str(latest),str(version/'loop'))
        with self.assertRaises(c.DataError):self.apply()
        self.assertFalse(list(self.base.glob('default.qingbai-before-*')))

    def test_long_internal_junction_target_retains_original_location(self):
        if os.name!='nt':self.skipTest('Windows directory junction regression')
        target=c.Path(self.home)/'plugins'/('long-plugin-'+'x'*50)/('version-'+'y'*60)/('assets-'+'z'*60)
        target.mkdir(parents=True);(target/'file.txt').write_text('long-path-content')
        self.add_latest(target)
        before=d.tree(self.home);result=self.apply()
        self.assertEqual(result['preserved_links'],1)
        self.assertEqual(d.tree(Path(result['rollback_backup']),self.home),before)
        d.rollback(result['transaction']);self.assertEqual(d.tree(self.home),before)

    def test_external_skill_reference_is_retained_without_reading_or_copying_target(self):
        if os.name!='nt':self.skipTest('Windows directory junction regression')
        import _winapi
        external=self.base/'external-skill';external.mkdir()
        private=external/'never-read-or-copy.txt';private.write_text('external-library-must-stay-external')
        link=self.home/'skills/qbt-testing';_winapi.CreateJunction(str(external),str(link))
        original_digest=c.digest
        def guarded_digest(path):
            self.assertFalse(Path(path).resolve().is_relative_to(external))
            return original_digest(path)
        with patch.object(c,'digest',side_effect=guarded_digest):
            before=d.tree(self.home);result=self.apply()
            self.assertTrue(link.is_junction());self.assertEqual(result['preserved_external_skill_links'],1)
            private.write_text('independent-external-change')
            d.rollback(result['transaction'])
            self.assertEqual(d.tree(self.home),before)
        self.assertEqual(private.read_text(),'independent-external-change')
        self.assertFalse(any('never-read-or-copy' in name for name in before['files']))


if __name__=='__main__':unittest.main()
