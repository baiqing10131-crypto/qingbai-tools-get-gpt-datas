import contextlib
from copy import deepcopy
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch
from qingbai_codex_backup.core import archive as c
from qingbai_codex_backup.core import default_restore as d
from qingbai_codex_backup.core import local_repair as r
import test_tool as fixture_module


class LocalRepairTests(unittest.TestCase):
    def setUp(self):
        self.fixture=fixture_module.ArchiveTests('test_roundtrip_preserves_history_and_merges_account_projects');self.fixture.setUp()
        self.base=self.fixture.base;self.home=c.Path(self.fixture.home)
        (self.home/'config.toml').write_text('model = "keep-my-model"')
        gs=c.load(self.home/c.GLOBAL);gs['queued-follow-ups']={'keep':'unchanged'}
        gs['electron-persisted-atom-state']={'custom-editor-preference':{'zoom':1.25}}
        gs['future-setting']={'keep':True};c.save(self.home/c.GLOBAL,gs)
        self.patches=[patch.object(d,'default_home',return_value=self.home),patch.object(d,'running_clients',return_value=[]),patch.object(c,'discover',return_value=[]),patch.object(d,'persistent_path_blockers',return_value=[])]
        for p in self.patches:p.start()
        self.before=d.tree(self.home);self.before_globals=c.load(self.home/c.GLOBAL)
        self.before_payload=r.database_payload(self.home/c.STATE,True)
    def tearDown(self):
        for p in reversed(self.patches):p.stop()
        self.fixture.tearDown()
    def prepare(self):
        with contextlib.redirect_stdout(io.StringIO()):return r.prepare(self.base/'repair-backup',self.base/'archives')
    def apply(self,plan):
        with contextlib.redirect_stdout(io.StringIO()):return r.apply(plan,True)
    def test_prepare_exports_exactly_one_home_and_never_changes_source(self):
        plan=self.prepare();self.assertEqual(plan['mode'],'default-home-repair');self.assertTrue(plan['can_restore'])
        self.assertEqual(d.tree(self.home),self.before)
        self.assertEqual(len(c.load(Path(plan['bundle'])/'manifest.json')['profiles']),1)
        self.assertTrue(Path(plan['zip']).is_file());self.assertTrue(Path(plan['zip']+'.sha256').is_file())
        self.assertEqual(plan['target_only_threads'],0)
    def test_missing_confirmation_blocks_write(self):
        plan=self.prepare()
        with self.assertRaises(c.DataError):r.apply(plan)
        self.assertEqual(d.tree(self.home),self.before)
    def test_corrects_inactive_account_project_visibility_and_preserves_functional_data(self):
        plan=self.prepare();result=self.apply(plan)
        self.assertEqual(result['status'],'default-repaired');self.assertTrue(result['repair_payload_verified'])
        gs=c.load(self.home/c.GLOBAL)
        self.assertEqual(gs[c.SCOPE],self.before_globals[c.SCOPE])
        self.assertEqual(gs['future-setting'],self.before_globals['future-setting'])
        self.assertEqual(gs['queued-follow-ups'],self.before_globals['queued-follow-ups'])
        self.assertEqual(gs['electron-persisted-atom-state']['custom-editor-preference'],{'zoom':1.25})
        self.assertEqual(set(gs['local-projects']),{'legacy1','legacy2'})
        self.assertEqual(gs['thread-project-assignments'][fixture_module.ROOT_ID]['projectId'],'legacy2')
        self.assertEqual(r.database_payload(self.home/c.STATE,True),self.before_payload)
        with contextlib.closing(c.ro(self.home/c.STATE)) as db:
            self.assertEqual(db.execute('SELECT project_id FROM threads').fetchone()[0],'p2')
            self.assertEqual(db.execute('SELECT count(*) FROM remote_control_enrollments').fetchone()[0],1)
            self.assertIn('codex.chatGptBacking',json.loads(db.execute("SELECT metadata FROM projects WHERE id='p2'").fetchone()[0]))
        self.assertEqual((self.home/'config.toml').read_text(),'model = "keep-my-model"')
        self.assertEqual((self.home/'auth.json').read_bytes(),(Path(result['rollback_backup'])/'auth.json').read_bytes())
        self.assertEqual(d.tree(Path(result['rollback_backup']),self.home),self.before)
        d.rollback(result['transaction']);self.assertEqual(d.tree(self.home),self.before)
    def test_owner_scoped_sidebar_preserves_other_accounts_and_preferences(self):
        self.fixture.sidebar_source();gs=c.load(self.home/c.GLOBAL)
        sections=deepcopy(gs['electron-persisted-atom-state']['sidebar-custom-sections-v3'])
        owner='f'*64;other='e'*64;gs.pop(c.SCOPE)
        gs[c.CONTENT_OWNER]=owner
        gs['electron-persisted-atom-state'].pop('sidebar-custom-sections-v3')
        gs['electron-owner-atoms:'+owner]={'chatgpt-sidebar-state-v2':{'source-slot':{}},'editor-option':True,'sidebar-custom-sections-v3':sections}
        gs['electron-owner-atoms:'+other]={'future-preference':'keep','sidebar-custom-sections-v3':{}}
        c.save(self.home/c.GLOBAL,gs)
        plan=self.prepare();result=self.apply(plan);actual=c.load(self.home/c.GLOBAL)
        self.assertEqual(actual[c.CONTENT_OWNER],owner)
        self.assertEqual(actual['electron-owner-atoms:'+other],gs['electron-owner-atoms:'+other])
        self.assertTrue(actual['electron-owner-atoms:'+owner]['editor-option'])
        self.assertEqual(actual['electron-owner-atoms:'+owner]['sidebar-custom-sections-v3']['source-slot']['sections'][0]['itemKeys'],['codex:project:legacy2'])
        self.assertEqual(result['sidebar_items'],1)
    def test_full_original_copy_preserves_new_work_when_rolling_back(self):
        result=self.apply(self.prepare());(self.home/'new-work.txt').write_text('keep new work')
        rolled=d.rollback(result['transaction'],preserve_changes=True)
        self.assertEqual(d.tree(self.home),self.before)
        self.assertEqual((Path(rolled['preserved_after_directory'])/'new-work.txt').read_text(),'keep new work')
    def test_changes_after_preview_require_new_backup(self):
        plan=self.prepare();(self.home/'new-local-file').write_text('new data')
        with self.assertRaises(c.DataError):self.apply(plan)
        self.assertEqual((self.home/'new-local-file').read_text(),'new data')
        self.assertFalse(list(self.base.glob('source.qingbai-before-*')))
    def test_modified_history_with_same_counts_is_rejected(self):
        plan=self.prepare()
        with fixture_module.write_db(self.home/c.HISTORY) as db:db.execute('UPDATE thread_items SET item_json=?',(json.dumps({'text':'newer message'}),))
        with self.assertRaises(c.DataError):self.apply(plan)
        self.assertFalse(list(self.base.glob('source.qingbai-before-*')))
    def test_old_snapshot_cannot_be_relabelled_as_a_current_repair(self):
        plan=self.prepare()
        with fixture_module.write_db(self.home/c.HISTORY) as db:db.execute('UPDATE thread_items SET item_json=?',('"new work"',))
        fresh=d.preview(plan['bundle'],repair=True)
        plan['default_preview_marker']=fresh['default_preview_marker'];plan['repair_original_fingerprint']=r.fingerprint(d.tree(self.home))
        with self.assertRaises(c.DataError):self.apply(plan)
        self.assertFalse(list(self.base.glob('source.qingbai-before-*')))
    def test_unknown_database_version_and_missing_fields_stop_before_export(self):
        unknown=self.home/'state_999.sqlite';unknown.write_bytes(b'future version')
        with self.assertRaises(c.DataError):self.prepare()
        self.assertFalse((self.base/'repair-backup').exists());unknown.unlink()
        with fixture_module.write_db(self.home/c.STATE) as db:db.execute('ALTER TABLE project_roots RENAME COLUMN path TO future_path')
        with self.assertRaises(c.DataError):self.prepare()
        self.assertFalse((self.base/'repair-backup').exists())
    def test_unknown_compatible_data_fields_are_preserved(self):
        with fixture_module.write_db(self.home/c.STATE) as db:
            db.execute('ALTER TABLE threads ADD COLUMN future_blob BLOB')
            db.execute('UPDATE threads SET future_blob=?',(b'\x00\xfffuture-content',))
            db.execute('CREATE TABLE future_preferences(id INTEGER PRIMARY KEY,value TEXT)')
            db.execute('INSERT INTO future_preferences VALUES(1,?)',('must remain',))
        before=r.database_payload(self.home/c.STATE,True)
        self.apply(self.prepare());self.assertEqual(r.database_payload(self.home/c.STATE,True),before)
    def test_failure_after_install_restores_the_whole_original_directory(self):
        plan=self.prepare()
        def fail(name):
            if name=='after_install':raise RuntimeError('synthetic failure after switch')
        with patch.object(d,'checkpoint',side_effect=fail):
            with self.assertRaises(RuntimeError):self.apply(plan)
        self.assertEqual(d.tree(self.home),self.before)
    def test_non_display_mutation_in_stage_is_rejected_before_switch(self):
        plan=self.prepare();restore=c.restore
        def tamper(*args,**kwargs):
            result=restore(*args,**kwargs)
            with fixture_module.write_db(Path(args[1])/c.STATE) as db:db.execute('UPDATE threads SET cwd=?',('changed-code-path',))
            return result
        with patch.object(c,'restore',side_effect=tamper):
            with self.assertRaises(c.DataError):self.apply(plan)
        self.assertEqual(d.tree(self.home),self.before)
        self.assertFalse(list(self.base.glob('source.qingbai-before-*')))
    def test_running_client_and_overlapping_outputs_block_export(self):
        with patch.object(d,'running_clients',return_value=['ChatGPT']):
            with self.assertRaises(c.DataError):self.prepare()
        with self.assertRaises(c.DataError):r.prepare(self.home/'nested',self.base/'archives')
        self.assertEqual(d.tree(self.home),self.before)
    def test_unreadable_original_asset_stops_instead_of_silently_omitting_it(self):
        folder=self.home/'visualizations/protected';folder.mkdir(parents=True)
        (folder/'value').write_text('must remain')
        iterdir=c.Path.iterdir
        def denied(path):
            if path==folder:raise PermissionError('synthetic protected asset')
            return iterdir(path)
        with patch.object(c.Path,'iterdir',denied):
            with self.assertRaises(PermissionError):self.prepare()
        self.assertEqual((folder/'value').read_text(),'must remain')
        self.assertFalse((self.base/'repair-backup').exists())
    def test_other_home_or_multiple_profiles_cannot_be_used_for_repair(self):
        plan=self.prepare();manifest=c.load(Path(plan['bundle'])/'manifest.json')
        manifest['profiles'][0]['source_home']=str(self.base/'other')
        c.save(Path(plan['bundle'])/'manifest.json',manifest)
        with self.assertRaises(c.DataError):d.preview(plan['bundle'],repair=True)
        self.assertEqual(d.tree(self.home),self.before)

    def test_repair_cli_prepare_writes_new_plan_and_emits_valid_json_without_replacing_default(self):
        output=self.base/'cli-backup';archives=self.base/'cli-archives';plan=self.base/'cli-plan.json'
        stdout=io.StringIO();stderr=io.StringIO()
        with patch.object(r.diag,'configure'),contextlib.redirect_stdout(stdout),contextlib.redirect_stderr(stderr):
            code=r.main(['prepare','--output',str(output),'--archives',str(archives),'--plan',str(plan)])
        self.assertEqual(code,0)
        result=json.loads(stdout.getvalue());self.assertEqual(result['repair_plan_file'],str(plan))
        self.assertEqual(c.load(plan)['mode'],'default-home-repair')
        self.assertTrue(Path(result['zip']).is_file());self.assertEqual(d.tree(self.home),self.before)
    def test_repair_cli_apply_requires_confirmation_before_reading_plan(self):
        with patch.object(r.diag,'configure'),patch.object(c,'load') as load,contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(r.main(['apply',str(self.base/'missing.json')]),1);load.assert_not_called()
        self.assertEqual(d.tree(self.home),self.before)
    def test_repair_cli_prepare_rejects_existing_or_live_plan_before_export(self):
        existing=self.base/'existing.json';existing.write_text('keep me')
        with patch.object(r.diag,'configure'),patch.object(r,'prepare') as prepare,contextlib.redirect_stderr(io.StringIO()):
            for file in (existing,self.home/'plan.json'):
                self.assertEqual(r.main(['prepare','--output',str(self.base/'new-export'),'--archives',str(self.base/'archives'),'--plan',str(file)]),1)
            prepare.assert_not_called()
        self.assertEqual(existing.read_text(),'keep me');self.assertFalse((self.home/'plan.json').exists())
    def test_repair_cli_confirmed_apply_uses_saved_plan_and_retains_original(self):
        plan=self.prepare();file=self.base/'prepared.json';c.save(file,plan)
        stdout=io.StringIO()
        with patch.object(r.diag,'configure'),contextlib.redirect_stdout(stdout),contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(r.main(['apply',str(file),'--confirm-repair']),0)
        result=json.loads(stdout.getvalue());self.assertEqual(result['status'],'default-repaired')
        self.assertEqual(d.tree(Path(result['rollback_backup']),self.home),self.before)
        d.rollback(result['transaction']);self.assertEqual(d.tree(self.home),self.before)
    def test_repair_cli_rejects_plan_nested_in_backup_or_archive(self):
        with patch.object(r.diag,'configure'),patch.object(r,'prepare') as prepare,contextlib.redirect_stderr(io.StringIO()):
            for parent in ('backup','archives'):
                self.assertEqual(r.main(['prepare','--output',str(self.base/'backup'),'--archives',str(self.base/'archives'),'--plan',str(self.base/parent/'plan.json')]),1)
            prepare.assert_not_called()
