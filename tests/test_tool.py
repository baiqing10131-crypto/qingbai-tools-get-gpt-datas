import contextlib
import hashlib
import json
import os
import io
import builtins
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from qingbai_codex_backup.core import archive as c
@contextlib.contextmanager
def write_db(path):
    with contextlib.closing(sqlite3.connect(path)) as db:
        with db:
            yield db

ROOT_ID='11111111-1111-1111-1111-111111111111'
CHILD_ID='22222222-2222-2222-2222-222222222222'

class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='qingbai-codex-tests-')
        self.base=Path(self.tmp.name)
        self.home=self.base/'source';self.home.mkdir()
        self.bundle=self.base/'bundle'
        self.target=self.base/'restore'
        self.account=self.base/'account-state.json'
        c.save(self.account,{c.SCOPE:{'owner':'target-personal-owner','inactive':{}}})
        self.make_source()
    def tearDown(self):
        # Only remove the exact synthetic temp directory this test created.
        target=c.Path(self.tmp.name).resolve()
        assert target.name.startswith('qingbai-codex-tests-')
        assert target.parent==c.Path(tempfile.gettempdir()).resolve()
        if self.tmp._finalizer.detach():
            self.tmp._rmtree(os.fspath(target),ignore_errors=False)
    def make_source(self):
        from compression import zstd
        folder=self.home/'sessions/2026/01/01';folder.mkdir(parents=True)
        root=folder/f'rollout-2026-01-01T00-00-00-{ROOT_ID}.jsonl'
        root_bytes=(json.dumps({'type':'session_meta','payload':{'id':ROOT_ID,'session_id':ROOT_ID,'history_mode':'paginated'}})+'\n'+json.dumps({'type':'event_msg','payload':{'text':'保留原始聊天内容'}})+'\n').encode()
        root.write_bytes(root_bytes)
        child=folder/f'rollout-2026-01-01T00-01-00-{ROOT_ID}_{CHILD_ID}.jsonl'
        child_bytes=(json.dumps({'type':'session_meta','payload':{'id':ROOT_ID,'session_id':ROOT_ID,'history_mode':'paginated','history_base':{'thread_id':ROOT_ID,'end_ordinal_exclusive':2,'end_byte_offset':len(root_bytes)}}})+'\n').encode()
        with zstd.open(str(child)+'.zst','wb') as f:f.write(child_bytes)
        with write_db(self.home/c.STATE) as db:
            db.executescript('''
            CREATE TABLE projects(id TEXT PRIMARY KEY,name TEXT,metadata TEXT,position INTEGER,created_at_ms INTEGER,updated_at_ms INTEGER);
            CREATE TABLE project_roots(project_id TEXT REFERENCES projects(id),position INTEGER,path TEXT,PRIMARY KEY(project_id,position));
            CREATE TABLE threads(id TEXT PRIMARY KEY,rollout_path TEXT,source TEXT,thread_source TEXT,archived INTEGER,project_id TEXT REFERENCES projects(id),cwd TEXT,history_mode TEXT);
            CREATE TABLE remote_control_enrollments(id TEXT);
            ''')
            db.execute('INSERT INTO projects VALUES (?,?,?,?,?,?)',('p1','Personal',json.dumps({'codex.localProjectId':'legacy1'}),0,1,1))
            db.execute('INSERT INTO projects VALUES (?,?,?,?,?,?)',('p2','Other account',json.dumps({'codex.localProjectId':'legacy2','codex.chatGptBacking':'old-cloud-link'}),1,1,1))
            db.execute('INSERT INTO project_roots VALUES (?,?,?)',('p1',0,str(self.base/'repo1')))
            db.execute('INSERT INTO project_roots VALUES (?,?,?)',('p2',0,str(self.base/'repo2')))
            db.execute('INSERT INTO threads VALUES (?,?,?,?,?,?,?,?)',(ROOT_ID,str(child),'vscode','user',0,None,str(self.base/'repo2'),'paginated'))
            db.execute('INSERT INTO remote_control_enrollments VALUES (?)',('do-not-activate',))
        with write_db(self.home/c.HISTORY) as db:
            db.executescript('''
            CREATE TABLE thread_history_projection_state(thread_id TEXT PRIMARY KEY,next_rollout_byte_offset INTEGER,next_rollout_ordinal INTEGER);
            CREATE TABLE thread_turns(thread_id TEXT,turn_id TEXT);
            CREATE TABLE thread_items(thread_id TEXT,item_id TEXT,item_json TEXT);
            CREATE TABLE thread_realtime_items(thread_id TEXT,item_id TEXT);
            ''')
            db.executemany('INSERT INTO thread_history_projection_state VALUES (?,?,?)',[(ROOT_ID,len(root_bytes),2),(CHILD_ID,len(child_bytes),3)])
            db.execute('INSERT INTO thread_turns VALUES (?,?)',(ROOT_ID,'turn'))
            db.execute('INSERT INTO thread_items VALUES (?,?,?)',(ROOT_ID,'item',json.dumps({'text':'真实分页历史'})))
        gs={c.SCOPE:{'owner':'source-owner','inactive':{'old-owner':{'globals':{'thread-project-assignments':{ROOT_ID:{'projectId':'legacy2','projectKind':'local'}}},'atoms':{}}}},'local-projects':{'legacy1':{'id':'legacy1'}},'thread-project-assignments':{},'queued-follow-ups':{'never':'execute'}}
        c.save(self.home/c.GLOBAL,gs)
        (self.home/'auth.json').write_text('DO-NOT-EXPORT-TOKEN')
        (self.home/'secrets').mkdir();(self.home/'secrets/private').write_text('DO-NOT-EXPORT')
    def backup(self):
        with contextlib.redirect_stdout(__import__('io').StringIO()):return c.export([self.home],self.bundle)
    def test_restore_statistics_use_database_and_verify_completed_copy(self):
        with write_db(self.home/c.STATE) as db:db.execute('UPDATE threads SET archived=1')
        self.backup()
        manifest=c.load(self.bundle/'manifest.json');manifest['profiles'][0]['scan']['main_chats']=999
        c.save(self.bundle/'manifest.json',manifest)
        before=c.restore_preview(self.bundle,self.target,account_state=self.account)[0]
        self.assertEqual(before['conversation_statistics'],{'projects':2,'threads':1,'main_chats':1,'main_active':0,'main_archived':1,'internal_threads':0})
        self.assertFalse(self.target.exists())
        after=c.restore(self.bundle,self.target,account_state=self.account)
        self.assertEqual(before['conversation_statistics'],after['conversation_statistics'])
        self.assertTrue(after['statistics_verified']);self.assertGreater(after['restored_files'],0)
        self.assertEqual(after['backup_manifest_sha256'],c.digest(self.bundle/'manifest.json'))
    def sidebar_source(self):
        gs=c.load(self.home/c.GLOBAL)
        gs.setdefault('electron-persisted-atom-state',{})['sidebar-custom-sections-v3']={'source-slot':{'sections':[{'id':'custom-one','name':'资料分组','itemKeys':['codex:project:legacy2'],'hostSectionIds':{'local':'native-section'}}],'collapsedSectionIds':[],'sectionOrder':['custom:custom-one']}}
        c.save(self.home/c.GLOBAL,gs)
        with write_db(self.home/c.STATE) as db:
            db.execute('CREATE TABLE thread_sections(id TEXT PRIMARY KEY,name TEXT,appearance TEXT)')
            db.execute('INSERT INTO thread_sections VALUES (?,?,NULL)',('native-section','资料分组'))
    def test_sidebar_members_survive_owner_scoped_restore_and_history_is_unchanged(self):
        self.sidebar_source()
        owner='f'*64
        c.save(self.account,{c.CONTENT_OWNER:owner,'electron-owner-atoms:'+owner:{'chatgpt-sidebar-state-v2':{'target-slot':{}}}})
        self.backup();plan=c.restore(self.bundle,self.target,account_state=self.account)
        self.assertEqual(plan['sidebar_items'],1)
        gs=c.load(self.target/c.GLOBAL)
        group=gs['electron-owner-atoms:'+owner]['sidebar-custom-sections-v3']['target-slot']['sections'][0]
        self.assertEqual(group['itemKeys'],['codex:project:legacy2'])
        self.assertNotIn('sidebar-custom-sections-v3',gs['electron-persisted-atom-state'])
        self.assertEqual(c.digest(self.bundle/'profiles/profile-001'/c.HISTORY),c.digest(self.target/c.HISTORY))
    def test_local_thread_sidebar_membership_is_registered_in_restored_database(self):
        self.sidebar_source()
        gs=c.load(self.home/c.GLOBAL)
        gs['electron-persisted-atom-state']['sidebar-custom-sections-v3']['source-slot']['sections'][0]['itemKeys']=['codex:thread:local:'+ROOT_ID]
        c.save(self.home/c.GLOBAL,gs)
        with write_db(self.home/c.STATE) as db:
            db.execute('ALTER TABLE threads ADD COLUMN thread_section_id TEXT REFERENCES thread_sections(id)')
            db.execute('ALTER TABLE threads ADD COLUMN section_position INTEGER')
        c.save(self.account,{c.SCOPE:{'owner':'target-owner'},'electron-persisted-atom-state':{'chatgpt-sidebar-state-v2':{'target-slot':{}}}})
        self.backup();plan=c.restore(self.bundle,self.target,account_state=self.account)
        self.assertEqual(len(plan['sidebar_thread_memberships']),1)
        with contextlib.closing(c.ro(self.target/c.STATE)) as db:
            self.assertEqual(db.execute('SELECT thread_section_id,section_position FROM threads WHERE id=?',(ROOT_ID,)).fetchone(),('native-section',0))
        with contextlib.closing(c.ro(self.home/c.STATE)) as db:
            self.assertIsNone(db.execute('SELECT thread_section_id FROM threads WHERE id=?',(ROOT_ID,)).fetchone()[0])
    def test_sidebar_missing_target_account_slot_stops_before_writing(self):
        self.sidebar_source();self.backup()
        plan=c.restore_preview(self.bundle,self.target,account_state=self.account)[0]
        self.assertFalse(plan['can_restore']);self.assertFalse(plan['sidebar_account_ready'])
        with self.assertRaises(c.DataError):c.restore(self.bundle,self.target,account_state=self.account)
        self.assertFalse(self.target.exists())
    def test_roundtrip_preserves_history_and_merges_account_projects(self):
        original={str(p.relative_to(self.home)):(c.digest(p),p.stat().st_mtime_ns) for p in self.home.rglob('*') if p.is_file()}
        self.backup()
        self.assertFalse((self.bundle/'profiles/profile-001/auth.json').exists())
        self.assertFalse((self.bundle/'profiles/profile-001/secrets').exists())
        plan=c.restore(self.bundle,self.target,account_state=self.account)
        self.assertEqual(plan['projects'],2)
        gs=c.load(self.target/c.GLOBAL)
        self.assertEqual(gs[c.SCOPE]['owner'],'target-personal-owner')
        self.assertEqual(gs['thread-project-assignments'][ROOT_ID]['projectId'],'legacy2')
        self.assertNotIn('queued-follow-ups',gs)
        with contextlib.closing(c.ro(self.target/c.STATE)) as db:
            rollout,project=db.execute('select rollout_path,project_id from threads').fetchone()
            self.assertTrue(rollout.startswith(str(self.target)))
            self.assertEqual(project,'p2')
            self.assertNotIn('codex.chatGptBacking',json.loads(db.execute("select metadata from projects where id='p2'").fetchone()[0]))
            self.assertEqual(db.execute('select count(*) from remote_control_enrollments').fetchone()[0],0)
        self.assertEqual(c.digest(self.bundle/'profiles/profile-001'/c.HISTORY),c.digest(self.target/c.HISTORY))
        for p in (self.home/'sessions').rglob('*'):
            if p.is_file():self.assertEqual(c.digest(p),c.digest(self.target/p.relative_to(self.home)))
        self.assertEqual(original,{str(p.relative_to(self.home)):(c.digest(p),p.stat().st_mtime_ns) for p in self.home.rglob('*') if p.is_file()})
    def test_hash_tamper_aborts_before_target_creation(self):
        self.backup();p=self.bundle/'profiles/profile-001'/c.HISTORY
        with p.open('ab') as f:f.write(b'tamper')
        with self.assertRaisesRegex(c.DataError,'Checksum'):c.restore(self.bundle,self.target,account_state=self.account)
        self.assertFalse(self.target.exists())
    def test_existing_target_never_overwritten(self):
        self.backup();self.target.mkdir();sentinel=self.target/'keep';sentinel.write_text('original')
        with self.assertRaisesRegex(c.DataError,'must not exist'):c.restore(self.bundle,self.target,account_state=self.account)
        self.assertEqual(sentinel.read_text(),'original')
    def test_live_or_source_target_blocked(self):
        self.backup()
        for target in [self.home,self.home/'nested',self.base,Path.home()/'.codex',Path.home()/'.codex/new']:
            with self.subTest(target=target),self.assertRaises(c.DataError):c.restore_preview(self.bundle,target,account_state=self.account)
    def test_failure_keeps_original_and_no_complete_target(self):
        self.backup();before=c.digest(self.home/c.STATE)
        with patch.object(c.shutil,'copytree',side_effect=OSError('simulated disk full')):
            with self.assertRaisesRegex(OSError,'disk full'):c.restore(self.bundle,self.target,account_state=self.account)
        self.assertFalse(self.target.exists());self.assertEqual(c.digest(self.home/c.STATE),before)
        self.assertTrue(list(self.base.glob('restore.partial-*/FAILED.json')))
    def test_missing_physical_ancestor_is_rejected(self):
        for p in (self.home/'sessions').rglob('*'+ROOT_ID+'.jsonl'):p.unlink()
        with self.assertRaisesRegex(c.DataError,'Missing history ancestor'):self.backup()
        self.assertFalse(self.bundle.exists())
    def test_projection_past_end_is_rejected(self):
        with write_db(self.home/c.HISTORY) as db:db.execute('update thread_history_projection_state set next_rollout_byte_offset=999999')
        with self.assertRaisesRegex(c.DataError,'Projection exceeds|projection extends'):self.backup()
    def test_paginated_database_missing_is_rejected(self):
        (self.home/c.HISTORY).unlink()
        with self.assertRaisesRegex(c.DataError,'required but missing'):self.backup()
    def test_zip_traversal_and_case_collision_rejected(self):
        with self.assertRaises(c.DataError):c.safe_relative('evil'+chr(92)+'escape')
        for names in [['../escape'],['profiles/a','profiles/A'],['C:/escape'],['CON']]:
            archive=self.base/('bad'+str(len(list(self.base.glob('bad*'))))+'.zip')
            with zipfile.ZipFile(archive,'w') as z:
                for n in names:z.writestr(n,'bad')
            with self.assertRaises(c.DataError):c.unpack(archive,self.base/'extracted')
            self.assertFalse((self.base/'escape').exists())
    def test_unpack_creates_missing_parent_directories(self):
        self.backup();archive=self.base/'backup.zip';c.pack(self.bundle,archive)
        restored=self.base/'fresh portable folder'/'exports'/'unpacked-01'
        self.assertFalse(restored.parent.exists())
        c.unpack(archive,restored)
        self.assertEqual(c.load(self.bundle/'manifest.json'),c.load(restored/'manifest.json'))
    def test_pack_unpack_roundtrip(self):
        self.backup();archive=self.base/'backup.zip';c.pack(self.bundle,archive)
        restored=self.base/'unpacked';c.unpack(archive,restored)
        self.assertEqual(c.load(self.bundle/'manifest.json'),c.load(restored/'manifest.json'))
        self.assertEqual(c.verify(self.bundle)['database_counts'],c.verify(restored)['database_counts'])
    def test_windows_extended_path_portability(self):
        self.assertEqual(c.logical_relative(r'\\?\C:\Users\user\.codex\sessions\x.jsonl',r'C:\Users\user\.codex'),'sessions/x.jsonl')
        self.assertEqual(c.rebase_path(r'\\?\C:\old\sub',[(r'C:\old',str(self.base/'new'))]),str(self.base/'new/sub'))
    def test_explicit_zst_rollout_path_is_supported(self):
        with write_db(self.home/c.STATE) as db:
            db.execute("UPDATE threads SET rollout_path=rollout_path||'.zst'")
        self.backup()
        result=c.deep_verify(self.bundle)
        self.assertEqual(result['profile-001']['dependency_edges'],1)
    def test_source_wal_data_included(self):
        with contextlib.closing(sqlite3.connect(self.home/c.STATE)) as writer:
            writer.execute('PRAGMA journal_mode=WAL')
            writer.execute("UPDATE projects SET name='committed WAL update' WHERE id='p1'")
            writer.commit()
            self.backup()
            with contextlib.closing(c.ro(self.bundle/'profiles/profile-001'/c.STATE)) as db:
                self.assertEqual(db.execute("SELECT name FROM projects WHERE id='p1'").fetchone()[0],'committed WAL update')
    def test_zip_checksum_tamper_rejected(self):
        self.backup();archive=self.base/'backup.zip';c.pack(self.bundle,archive)
        bad=self.base/'tampered.zip'
        with zipfile.ZipFile(archive) as source,zipfile.ZipFile(bad,'w') as dest:
            for name in source.namelist():
                data=source.read(name)
                dest.writestr(name,data+b'x' if name.endswith(c.HISTORY) else data)
        with self.assertRaisesRegex(c.DataError,'ZIP checksum'):c.verify_zip(bad)
    def test_unknown_database_version_aborts(self):
        (self.home/'state_6.sqlite').write_bytes(b'future')
        with self.assertRaisesRegex(c.DataError,'Unrecognized database version'):self.backup()
        self.assertFalse(self.bundle.exists())

    @unittest.skipUnless(os.name == 'nt', 'Windows long paths')
    def test_long_path_prefix_keeps_metadata_and_uri_readable(self):
        from qingbai_codex_backup.system.fs_paths import Path as FsPath, filesystem_path, display_path
        plain = str(self.base/'中文路径 with spaces')
        self.assertTrue(os.fspath(FsPath(plain)).startswith(chr(92)*2+'?'+chr(92)))
        self.assertFalse(str(FsPath(plain).resolve()).startswith(chr(92)*2+'?'+chr(92)))
        self.assertNotIn('%3F',FsPath(plain).resolve().as_uri())
        self.assertEqual(display_path(filesystem_path(plain)),plain)
        unc = chr(92)*2+'server'+chr(92)+'share'+chr(92)+'目录'
        self.assertEqual(display_path(filesystem_path(unc)),unc)

    @unittest.skipUnless(os.name == 'nt', 'Windows long paths')
    def test_unpack_verify_restore_with_legacy_path_limit(self):
        # Model the other PC's MAX_PATH policy without changing registry settings.
        asset = c.Path(self.home)/'visualizations'/('深层附件_'+'x'*80)/('nested_'+'y'*80)/('folder_'+'z'*80)/'contents.txt'
        asset.parent.mkdir(parents=True);asset.write_text('preserved long attachment',encoding='utf-8')
        self.backup();archive=self.base/'backup.zip';c.pack(self.bundle,archive)
        deep=self.base/('测试电脑_'+'a'*90)/('用户桌面_'+'b'*90)/('portable_'+'c'*70)
        output=deep/'exports/unpacked'
        target=deep/'restored-copy'
        self.assertGreater(len(str(output)),300)
        native_io, native_open, native_scan, native_mkdir = io.open,builtins.open,os.scandir,os.mkdir
        native_connect=sqlite3.connect
        def guarded_sqlite(filename,*args,**kwargs):
            from urllib.parse import unquote,urlsplit
            value=os.fsdecode(filename)
            if value.startswith('file:'):
                decoded=unquote(urlsplit(value).path)
                if len(decoded)>=248 and not decoded.startswith(chr(92)*2+'?'+chr(92)):
                    raise sqlite3.OperationalError('simulated Windows SQLite MAX_PATH')
            return native_connect(filename,*args,**kwargs)
        def guarded(function):
            def call(path,*args,**kwargs):
                if not isinstance(path,int):
                    text=os.fsdecode(path)
                    if len(text)>=248 and not text.startswith(chr(92)*2+'?'+chr(92)):
                        raise FileNotFoundError(2,'simulated Windows MAX_PATH',text)
                return function(path,*args,**kwargs)
            return call
        with patch('io.open',guarded(native_io)),patch('builtins.open',guarded(native_open)),patch('os.scandir',guarded(native_scan)),patch('os.mkdir',guarded(native_mkdir)),patch('sqlite3.connect',guarded_sqlite):
            with self.assertRaisesRegex(FileNotFoundError,'MAX_PATH'):
                io.open(str(output/'plain-open-would-fail'),'wb')
            c.unpack(archive,output)
            c.verify(output)
            c.deep_verify(output)
            result=c.restore(output,target,account_state=self.account)
            self.assertEqual(result['projects'],2)
        restored=c.Path(target)/asset.relative_to(c.Path(self.home))
        self.assertEqual(restored.read_text(encoding='utf-8'),'preserved long attachment')
        self.assertEqual(c.digest(output/'profiles/profile-001'/c.HISTORY),c.digest(c.Path(target)/c.HISTORY))

    def test_preview_missing_account_file_reports_exact_path(self):
        self.backup();missing=self.base/'other-instance/.codex-global-state.json'
        plan,_,_=c.restore_preview(self.bundle,self.target,account_state=missing)
        self.assertFalse(plan['can_restore'])
        self.assertEqual(plan['account_state']['reason'],'file_missing')
        self.assertEqual(plan['account_state']['path'],str(missing))
        self.assertFalse(self.target.exists())
    def test_auth_file_is_not_read_for_preview(self):
        self.backup();auth=self.base/'auth.json';auth.write_text('not-readable-as-json')
        plan,_,_=c.restore_preview(self.bundle,self.target,account_state=auth)
        self.assertEqual(plan['account_state']['reason'],'selected_auth_file')
        self.assertFalse(plan['can_restore'])
    def test_backup_account_view_cannot_be_used_as_target(self):
        self.backup()
        plan,_,_=c.restore_preview(self.bundle,self.target,account_state=self.bundle/'profiles/profile-001'/c.GLOBAL)
        self.assertEqual(plan['account_state']['reason'],'selected_backup_file')
        self.assertFalse(plan['can_restore'])
    def test_native_owner_value_layout_roundtrip(self):
        self.backup();owner='a'*64
        state=self.base/'new-native-state.json'
        c.save(state,{c.CONTENT_OWNER:owner,'electron-owner-atoms:'+owner:{'private-target-atom':'not-copied'}})
        plan,globals_,_=c.restore_preview(self.bundle,self.target,account_state=state)
        self.assertTrue(plan['can_restore'])
        self.assertEqual(plan['account_state']['layout'],'owner-values')
        self.assertEqual(globals_[c.CONTENT_OWNER],owner)
        self.assertNotIn(c.SCOPE,globals_)
        key=c.OWNER_VALUE_PREFIX+'app-server-projects-migration-by-host:'+owner
        self.assertIn(key,globals_)
        self.assertNotIn('app-server-projects-migration-by-host',globals_)
        self.assertEqual(len(globals_['local-projects']),2)
        self.assertNotIn('electron-owner-atoms:'+owner,globals_)
        c.restore(self.bundle,self.target,account_state=state)
        self.assertEqual(c.load(self.target/c.GLOBAL),globals_)
    def test_conflicting_native_owners_block_restore(self):
        self.backup();state=self.base/'conflict-state.json'
        c.save(state,{c.CONTENT_OWNER:'a'*64,c.SCOPE:{'owner':'b'*64,'inactive':{}}})
        plan,_,_=c.restore_preview(self.bundle,self.target,account_state=state)
        self.assertFalse(plan['can_restore'])
        self.assertEqual(plan['account_state']['reason'],'owner_conflict')
        with self.assertRaises(c.DataError):c.restore(self.bundle,self.target,account_state=state)
        self.assertFalse(self.target.exists())
    def test_signed_out_owner_is_not_a_target_account(self):
        self.backup();state=self.base/'signed-out-state.json'
        c.save(state,{c.CONTENT_OWNER:'signed-out'})
        plan,_,_=c.restore_preview(self.bundle,self.target,account_state=state)
        self.assertFalse(plan['can_restore'])
        self.assertEqual(plan['account_state']['reason'],'signed_out')
    def test_unknown_owner_format_does_not_guess_from_archives(self):
        self.backup();state=self.base/'unknown-state.json'
        c.save(state,{c.CONTENT_OWNER:'unknown-format','electron-owner-atoms:'+'b'*64:{}})
        plan,_,_=c.restore_preview(self.bundle,self.target,account_state=state)
        self.assertFalse(plan['can_restore'])
        self.assertEqual(plan['account_state']['reason'],'owner_missing')
    def test_readonly_database_connection_stays_readonly(self):
        before=c.digest(self.home/c.STATE)
        with contextlib.closing(c.ro(self.home/c.STATE)) as db:
            with self.assertRaises(sqlite3.OperationalError):
                db.execute('DELETE FROM threads')
        self.assertEqual(c.digest(self.home/c.STATE),before)
    def configure_saved_view_conflict(self):
        with write_db(self.home/c.STATE) as db:
            db.execute('UPDATE threads SET project_id=?',('p1',))
        gs=c.load(self.home/c.GLOBAL)
        old=gs[c.SCOPE]['inactive']
        gs[c.SCOPE]['inactive']={'database-owner':{'globals':{'thread-project-assignments':{ROOT_ID:{'projectId':'legacy1','projectKind':'local'}}},'atoms':{}},**old}
        c.save(self.home/c.GLOBAL,gs)
    def test_saved_view_and_unique_workspace_override_stale_database(self):
        self.configure_saved_view_conflict();self.backup()
        plan,globals_,assignments=c.restore_preview(self.bundle,self.target,account_state=self.account)
        self.assertTrue(plan['can_restore'])
        self.assertEqual(assignments[ROOT_ID],'p2')
        self.assertEqual(plan['assignment_conflicts'],1)
        self.assertEqual(plan['resolved_assignment_conflicts'][0]['chosen_project_id'],'p2')
        self.assertEqual(plan['unresolved_assignment_conflicts'],[])
        c.restore(self.bundle,self.target,account_state=self.account)
        with contextlib.closing(c.ro(self.target/c.STATE)) as db:
            self.assertEqual(db.execute('SELECT project_id FROM threads').fetchone()[0],'p2')
        self.assertEqual(c.digest(self.bundle/'profiles/profile-001'/c.HISTORY),c.digest(self.target/c.HISTORY))
    def test_current_explicit_view_wins_over_workspace_hint(self):
        self.configure_saved_view_conflict()
        gs=c.load(self.home/c.GLOBAL)
        gs['thread-project-assignments']={ROOT_ID:{'projectId':'legacy1','projectKind':'local'}}
        c.save(self.home/c.GLOBAL,gs);self.backup()
        plan,_,assignments=c.restore_preview(self.bundle,self.target,account_state=self.account)
        self.assertEqual(assignments[ROOT_ID],'p1')
        self.assertEqual(plan['resolved_assignment_conflicts'][0]['evidence'],'current_account_view')
    def test_ambiguous_project_roots_stop_restore_without_writing(self):
        self.configure_saved_view_conflict()
        with write_db(self.home/c.STATE) as db:
            db.execute('UPDATE project_roots SET path=? WHERE project_id=?',(str(self.base/'repo2'),'p1'))
        self.backup();before=c.digest(self.home/c.STATE)
        plan,_,_=c.restore_preview(self.bundle,self.target,account_state=self.account)
        self.assertFalse(plan['can_restore'])
        self.assertEqual(len(plan['unresolved_assignment_conflicts']),1)
        with self.assertRaises(c.DataError):c.restore(self.bundle,self.target,account_state=self.account)
        self.assertFalse(self.target.exists());self.assertEqual(before,c.digest(self.home/c.STATE))
    def test_most_specific_project_root_resolves_shared_parent(self):
        self.configure_saved_view_conflict()
        with write_db(self.home/c.STATE) as db:
            db.execute('UPDATE project_roots SET path=? WHERE project_id=?',(str(self.base),'p1'))
        self.backup()
        plan,_,assignments=c.restore_preview(self.bundle,self.target,account_state=self.account)
        self.assertTrue(plan['can_restore']);self.assertEqual(assignments[ROOT_ID],'p2')
    def test_conflict_without_matching_workspace_does_not_guess(self):
        self.configure_saved_view_conflict()
        with write_db(self.home/c.STATE) as db:db.execute('UPDATE threads SET cwd=?',(str(self.base/'elsewhere'),))
        self.backup();plan,_,_=c.restore_preview(self.bundle,self.target,account_state=self.account)
        self.assertFalse(plan['can_restore']);self.assertEqual(len(plan['unresolved_assignment_conflicts']),1)
    def test_sibling_prefix_is_not_a_workspace_match(self):
        self.configure_saved_view_conflict()
        with write_db(self.home/c.STATE) as db:db.execute('UPDATE threads SET cwd=?',(str(self.base/'repo2-sibling'),))
        self.backup();plan,_,_=c.restore_preview(self.bundle,self.target,account_state=self.account)
        self.assertFalse(plan['can_restore'])
    def test_discover_reads_cockpit_user_data_dir_and_deduplicates(self):
        user=self.base/'mock-user';default=user/'.codex';default.mkdir(parents=True);(default/c.STATE).touch()
        config=user/'.antigravity_cockpit/codex_instances.json';config.parent.mkdir()
        c.save(config,{'instances':[{'userDataDir':str(self.home)},{'dataDir':str(self.home)}]})
        with patch.object(c.Path,'home',return_value=c.Path(user)),patch.dict(os.environ,{'CODEX_HOME':''}):
            homes=c.discover()
        self.assertEqual(homes,[c.Path(default).resolve(),c.Path(self.home).resolve()])
    def test_multi_home_backup_restores_only_selected_profile(self):
        second=self.base/'second-home'
        c.shutil.copytree(self.home,second)
        with write_db(second/c.STATE) as db:
            rows=db.execute('SELECT id,rollout_path FROM threads').fetchall()
            for tid,path in rows:
                db.execute('UPDATE threads SET rollout_path=? WHERE id=?',(str(second/Path(path).relative_to(self.home)),tid))
            db.execute('UPDATE projects SET name=? WHERE id=?',('Selected second profile','p2'))
        with contextlib.redirect_stdout(io.StringIO()):c.export([self.home,second],self.bundle)
        with self.assertRaises(c.DataError):c.restore_preview(self.bundle,self.target,account_state=self.account)
        c.restore(self.bundle,self.target,profile_id='profile-002',account_state=self.account)
        with contextlib.closing(c.ro(self.target/c.STATE)) as db:
            self.assertEqual(db.execute('SELECT name FROM projects WHERE id=?',('p2',)).fetchone()[0],'Selected second profile')
        self.assertFalse((self.target/'auth.json').exists())
    def test_missing_target_account_view_fails_closed(self):
        self.backup();empty=self.base/'empty.json';c.save(empty,{})
        plan,_,_=c.restore_preview(self.bundle,self.target,account_state=empty)
        self.assertEqual(plan['projects'],2)
        self.assertFalse(plan['can_restore'])
        self.assertEqual(plan['account_state']['reason'],'owner_missing')
        with self.assertRaises(c.DataError):c.restore(self.bundle,self.target,account_state=empty)
        self.assertFalse(self.target.exists())

if __name__=='__main__':unittest.main()
