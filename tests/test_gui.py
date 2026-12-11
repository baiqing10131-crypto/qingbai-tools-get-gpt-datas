import unittest,tempfile,time,json,threading
from pathlib import Path
from unittest.mock import patch
from qingbai_codex_backup import launcher as portable_start
import tkinter as tk
from qingbai_codex_backup.core import archive as c
from qingbai_codex_backup.ui import app as gui
from qingbai_codex_backup.ui import support as ui
class ProfileSelectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='qingbai-profile-ui-');self.base=Path(self.tmp.name)
        self.base_patch=patch.object(gui,'BASE',self.base);self.base_patch.start()
        self.discover_patch=patch.object(c,'discover',return_value=[]);self.discover_patch.start()
        self.home_patch=patch.object(gui.Path,'home',return_value=c.Path(self.base/'fake-user'));self.home_patch.start()
        self.env_patch=patch.dict(gui.os.environ,{'CODEX_HOME':str(self.base/'fake-user'/'.codex')});self.env_patch.start()
        self.root=tk.Tk();self.root.withdraw()
        self.app=gui.App(self.root,settings_path=self.base/'settings.json',workspace_dir=self.base/'work',auto_discover=False)
    def tearDown(self):
        self.root.destroy();self.env_patch.stop();self.home_patch.stop();self.discover_patch.stop();self.base_patch.stop();self.tmp.cleanup()
    def bundle(self,name,profiles):
        path=self.base/name;path.mkdir()
        c.save(path/'manifest.json',{'format':c.FORMAT,'status':'complete','profiles':[{'id':pid,'source_home':home} for pid,home in profiles]})
        return path
    def test_cleanup_window_has_locations_and_guidance_without_delete_actions(self):
        from qingbai_codex_backup.core import default_restore as d
        labels=[self.app.more_menu.entrycget(i,'label') for i in range(self.app.more_menu.index('end')+1)]
        self.assertIn('备份与清理说明',labels)
        fake=self.base/'fake-user'/'.codex';fake.mkdir(parents=True)
        old=fake.with_name('.codex.qingbai-before-'+'a'*32);old.mkdir()
        journal=fake.with_name('.codex.qingbai-transaction-'+'a'*32);journal.write_text('unmodified')
        with patch.object(d,'default_home',return_value=c.Path(fake)),patch.object(self.app,'open_folder') as open_folder:
            self.app.show_cleanup();self.root.update_idletasks()
            self.assertTrue(self.app._cleanup_window.winfo_exists())
            self.assertEqual(len(self.app._cleanup_table.get_children()),7)
            self.assertIn('禁止清理',self.app._cleanup_advice.get())
            def descendants(widget):
                for child in widget.winfo_children():
                    yield child
                    yield from descendants(child)
            buttons=[widget for widget in descendants(self.app._cleanup_window) if isinstance(widget,gui.ttk.Button)]
            names=[str(button.cget('text')) for button in buttons]
            self.assertEqual(set(names),{'打开所在文件夹','复制路径','关闭'})
            next(button for button in buttons if button.cget('text')=='打开所在文件夹').invoke()
            open_folder.assert_called_once_with(c.Path(fake).parent)
            self.app._cleanup_window.destroy()
        self.assertEqual(journal.read_text(),'unmodified');self.assertTrue(old.exists())
    def test_cleanup_does_not_reuse_zip_from_another_backup(self):
        a=self.bundle('backup-a',[('profile-001','C:/one')]);b=self.bundle('backup-b',[('profile-001','C:/two')])
        self.app.use_bundle({'bundle':str(a),'backup_archive_path':str(self.base/'old.zip')})
        self.app._last_zip=str(self.base/'old.zip')
        self.app.use_bundle({'bundle':str(b)})
        rows=self.app.cleanup_rows()
        self.assertFalse(any(row['kind']=='本次备份 ZIP' for row in rows))

    def test_backup_paths_are_labeled_separately_and_preserved_when_mode_changes(self):
        bundle=self.bundle('unpacked-a',[('profile-001',r'C:\Users\original\.codex')])
        archive=self.base/'Desktop'/'chosen-backup.zip'
        self.app.use_bundle({'bundle':str(bundle),'backup_archive_path':str(archive),'backup_directory_kind':'unpacked'})
        self.assertEqual(self.app.backup_archive.get(),str(archive))
        self.assertEqual(self.app.backup_directory_label.get(),'解包目录（校验后）')
        self.assertIn('原始数据来源（备份时）',self.app.profile_single.get())
        from qingbai_codex_backup.core import default_restore as d
        with patch.object(d,'default_home',return_value=self.base/'default'):
            self.app.restore_mode.set('default');self.app.mode_changed()
            self.assertEqual(self.app.backup_archive.get(),str(archive))
            self.assertEqual(self.app.restore_target_hint.get(),'恢复目标：'+str(self.base/'default'))
            self.app.restore_mode.set('new');self.app.mode_changed()
        self.assertEqual(self.app.backup_archive.get(),str(archive))
    def test_selecting_another_directory_never_reuses_previous_zip(self):
        a=self.bundle('a',[('profile-001','C:/original-a')]);b=self.bundle('b',[('profile-001','C:/original-b')])
        archive=str(self.base/'a.zip')
        self.app.use_bundle({'bundle':str(a),'backup_archive_path':archive,'backup_directory_kind':'unpacked'})
        self.app.use_bundle({'bundle':str(b)})
        self.assertEqual(self.app.backup_context()['backup_archive_path'],'')
        self.assertNotIn(archive,self.app.backup_archive.get())
        self.assertEqual(self.app.backup_directory_label.get(),'备份数据目录')
        self.assertIn('original-b',self.app.profile_single.get())
        self.app.bundle.set('')
        self.assertEqual(self.app.backup_context()['backup_data_directory'],'')
        self.assertEqual(self.app.backup_context()['backup_archive_path'],'')
    def test_confirmation_and_friendly_results_include_all_four_paths(self):
        bundle=self.bundle('unpacked',[('profile-001','C:/original-home')]);archive=str(self.base/'Desktop'/'selected.zip')
        self.app.use_bundle({'bundle':str(bundle),'backup_archive_path':archive,'backup_directory_kind':'unpacked'})
        args=self.app.options();plan={'source_home':'C:/original-home','backup_created_at':'2026-11-29T23:57:19+08:00','conversation_statistics':{'main_chats':494}}
        message=self.app.restore_confirmation(plan,args)
        for expected in ['原始数据来源（备份时）：C:/original-home','备份 ZIP：'+archive,'解包目录：'+str(bundle),'恢复目标：'+args[1]]:self.assertIn(expected,message)
        self.assertNotIn('恢复来源：',message)
        result={**plan,**self.app.backup_context(), 'target':args[1]}
        text=ui.friendly_result('恢复预览',result)
        for expected in ('原始数据来源（备份时）','备份 ZIP','解包目录','恢复目标'):self.assertIn(expected,text)
    def test_zip_path_survives_real_unpack_and_preview_without_modifying_original_zip(self):
        from test_tool import ArchiveTests
        fixture=ArchiveTests('test_roundtrip_preserves_history_and_merges_account_projects');fixture.setUp()
        try:
            fixture.backup();archive=self.base/'Desktop'/'selected.zip';archive.parent.mkdir()
            c.pack(fixture.bundle,archive);checksum=c.digest(archive)
            output=self.base/'unpacked-20261130'
            opened=ui.open_backup(archive,output)
            self.assertEqual(opened['backup_archive_path'],str(archive.resolve()))
            self.assertEqual(opened['backup_directory_kind'],'unpacked')
            self.assertIn('解包目录：'+str(output),ui.friendly_result('解包并校验',opened))
            self.app.use_bundle(opened);self.app.account.set(str(fixture.account))
            self.app.preview();self.wait_task()
            self.assertEqual(self.app._preview_result['backup_archive_path'],str(archive.resolve()))
            self.assertEqual(self.app._preview_result['backup_data_directory'],str(output))
            self.assertIn(str(archive),self.app.friendly.get('1.0','end'))
            self.assertIn(str(output),self.app.friendly.get('1.0','end'))
            self.assertEqual(c.digest(archive),checksum)
            self.assertFalse(Path(self.app.target.get()).exists())
        finally:fixture.tearDown()

    def test_timezone_menu_persists_without_losing_workspace(self):
        from qingbai_codex_backup.system import app_time
        labels=[self.app.more_menu.entrycget(i,'label') for i in range(self.app.more_menu.index('end')+1)]
        self.assertIn('显示时区…',labels)
        try:
            ui.write_workspace(self.app.settings_path,self.base/'work')
            self.app.set_timezone('UTC+05:30')
            self.assertEqual(app_time.name(),'UTC+05:30')
            self.assertEqual(ui.read_workspace(self.app.settings_path),self.base/'work')
            self.app.busy=True
            with self.assertRaises(c.DataError):self.app.set_timezone('UTC+08:00')
        finally:self.app.busy=False;app_time.configure()
    def test_single_profile_auto_selected_without_dropdown(self):
        p=self.bundle('one',[('profile-001','C:/source')]);self.app.use_bundle({'bundle':str(p)})
        self.assertEqual(self.app.options()[2],'profile-001')
        self.assertEqual(self.app.profile_choice.winfo_manager(),'')
        self.assertIn('C:/source',self.app.profile_single.get())
    def test_multiple_profiles_require_explicit_selection(self):
        p=self.bundle('many',[('profile-001','C:/default'),('profile-002','D:/instance')]);self.app.use_bundle({'bundle':str(p)})
        with self.assertRaises(c.DataError):self.app.options()
        self.app.select_profile('profile-002');self.assertEqual(self.app.options()[2],'profile-002')
        self.assertEqual(len(self.app.pages.tabs()),3)
    def test_switching_bundle_does_not_reuse_other_source_choice(self):
        profiles=[('profile-001','C:/one'),('profile-002','D:/two')]
        a=self.bundle('a',profiles);b=self.bundle('b',profiles)
        self.app.use_bundle({'bundle':str(a)});self.app.select_profile('profile-002');self.app.use_bundle({'bundle':str(b)})
        with self.assertRaises(c.DataError):self.app.options()
    def test_conflict_status_is_not_misreported_as_account_failure(self):
        self.app.preview_finished({'can_restore':False,'unresolved_assignment_conflicts':[{'thread_id':'t'}],'account_state':{'message':'account ready'}})
        self.assertIn('项目归属',self.app.status.get());self.assertNotIn('account ready',self.app.status.get())
    def test_no_sources_must_not_silently_export_all(self):
        with self.assertRaises(c.DataError):self.app.sources()
        self.app.insert_source({'name':'one','path':str(self.base/'one')});self.app.insert_source({'name':'two','path':str(self.base/'two')})
        self.assertEqual(len(self.app.sources()),2)
        self.app.toggle_iid(self.app.sources_tree.get_children()[0]);self.assertEqual(self.app.sources(),[self.base/'two'])
        self.app.select_sources(False)
        with self.assertRaises(c.DataError):self.app.sources()
    def test_working_outputs_are_independent_of_tool_location(self):
        self.assertEqual(Path(self.app.target.get()).parent,self.base/'work'/'restored')
        self.assertIn(str(self.base/'work'/'archives'),self.app.zip_hint.get())
        self.assertFalse((self.base/'work').exists())
    def test_changing_restore_parameters_invalidates_preview(self):
        p=self.bundle('one',[('profile-001','C:/source')]);self.app.use_bundle({'bundle':str(p)})
        sig=self.app.signature(self.app.options());self.app.preview_finished({'can_restore':True},sig)
        self.assertEqual(str(self.app.restore_button.cget('state')),'normal')
        self.app.target.set(str(self.base/'new-target'))
        self.assertIsNone(self.app._last_preview)
        with patch.object(self.app,'preview') as preview,patch.object(c,'restore') as restore:
            self.app.restore();preview.assert_called_once_with(continue_restore=True);restore.assert_not_called()
    def test_account_view_file_change_requires_new_preview(self):
        p=self.bundle('one',[('profile-001','C:/source')]);self.app.use_bundle({'bundle':str(p)})
        account=self.base/'account.json';c.save(account,{c.SCOPE:{'owner':'first'}});self.app.account.set(str(account))
        self.app.preview_finished({'can_restore':True},self.app.signature(self.app.options()))
        c.save(account,{c.SCOPE:{'owner':'changed-account-identity'}})
        with patch.object(self.app,'preview') as preview,patch.object(c,'restore') as restore:
            self.app.restore();preview.assert_called_once_with(continue_restore=True);restore.assert_not_called()
    def test_copy_path_is_an_auxiliary_text_only_action(self):
        self.assertEqual(self.app.copy_button.cget('text'),'复制路径')
        self.assertEqual(self.app.copy_button.cget('style'),'Toolbutton')
        self.assertIsNot(self.app.copy_button.master,self.app.restore_button.master)
        with patch.object(self.root,'clipboard_clear') as clear,patch.object(self.root,'clipboard_append') as append:
            self.app.copy_target();clear.assert_called_once();append.assert_called_once_with(self.app.target.get())
    def test_sidebar_problem_is_not_shown_as_account_view_failure(self):
        self.app.preview_finished({'can_restore':False,'unresolved_sidebar_conflicts':[{'reason':'conflict'}],'account_state':{'message':'ready'}})
        self.assertIn('侧栏',self.app.status.get())
    def test_backup_icon_is_installed_and_restore_directory_hint_does_not_create_outputs(self):
        self.assertEqual(self.root._qingbai_icon_images[-1].width(),64)
        folder=self.base/'work'/'restored';folder.mkdir(parents=True)
        (folder/'one').mkdir();c.save(folder/'one'/'qingbai-restore-report.json',{'status':'ready-for-isolated-app-test'})
        self.app.refresh_hints();self.assertIn('1 个',self.app.restore_hint.get())
        self.assertFalse(Path(self.app.target.get()).exists())
    def test_default_mode_uses_fixed_home_and_changes_confirmation_flow(self):
        from qingbai_codex_backup.core import default_restore as d
        with patch.object(d,'default_home',return_value=self.base/'default'):
            original=self.app.target.get();self.app.restore_mode.set('default');self.app.mode_changed()
            self.assertEqual(Path(self.app.target.get()),self.base/'default')
            self.assertEqual(Path(self.app.account.get()),self.base/'default'/c.GLOBAL)
            self.assertEqual(self.app.restore_button.cget('text'),'检查并迁入默认实例')
            self.assertEqual(str(self.app.target_editor.cget('state')),'readonly')
            self.app.restore_mode.set('new');self.app.mode_changed();self.assertEqual(self.app.target.get(),original)
    def test_default_restore_declined_confirmation_never_starts_worker(self):
        from qingbai_codex_backup.core import default_restore as d
        p=self.bundle('one',[('profile-001','C:/source')]);self.app.use_bundle({'bundle':str(p)})
        with patch.object(d,'default_home',return_value=self.base/'default'):
            self.app.restore_mode.set('default');self.app.mode_changed()
            self.app.preview_finished({'can_restore':True,'default_preview_marker':'test-marker'},self.app.signature(self.app.options()))
            with patch.object(gui.messagebox,'askyesno',return_value=False),patch.object(d,'apply') as apply:
                self.app.restore();self.assertFalse(self.app.busy);apply.assert_not_called()
    def test_pending_mapping_cannot_be_ignored(self):
        p=self.bundle('one',[('profile-001','C:/source')]);self.app.use_bundle({'bundle':str(p)})
        self.app.mapping_enabled.set(True)
        with self.assertRaises(c.DataError):self.app.options()
        self.app.old_path.set(str(self.base/'old'));self.app.new_path.set(str(self.base/'new'));self.app.add_mapping()
        self.assertEqual(len(self.app.options()[4]),1)
        self.app.old_path.set(str(self.base/'pending'))
        with self.assertRaises(c.DataError):self.app.options()
        self.app.mapping_enabled.set(False);self.assertEqual(self.app.options()[4],[])
    def wait_task(self):
        until=time.monotonic()+20
        while self.app.busy and time.monotonic()<until:self.root.update();time.sleep(.01)
        self.assertFalse(self.app.busy,'worker timed out');self.root.update()
    def test_busy_guard_prevents_second_background_job(self):
        entered=threading.Event();release=threading.Event();calls=[]
        def work():
            calls.append('one');entered.set();release.wait(5);return {'files':1}
        try:
            self.app.task('test',work);self.assertTrue(entered.wait(2))
            self.app.task('second',lambda:calls.append('two'));self.assertEqual(calls,['one'])
        finally:release.set();self.wait_task()
    def test_friendly_results_and_original_details_are_separate(self):
        self.app.task('盘点',lambda:[{'home':'D:/one','projects':2,'main_chats':3,'main_archived':1,'internal_threads':4}]);self.wait_task()
        self.assertIn('主要聊天 3 条',self.app.friendly.get('1.0','end'))
        self.assertIn('"main_chats": 3',self.app.log.get('1.0','end'))
    def test_gui_synthetic_backup_pack_unpack_preview_restore(self):
        from test_tool import ArchiveTests
        fixture=ArchiveTests('test_roundtrip_preserves_history_and_merges_account_projects');fixture.setUp()
        try:
            self.app.insert_source({'name':'synthetic','path':str(fixture.home)})
            self.app.scan();self.wait_task();self.app.export();self.wait_task()
            bundle=Path(self.app.bundle.get());self.assertEqual(bundle.parent,self.base/'work'/'backups')
            self.app.pack();self.wait_task();archive=Path(self.app._last_zip)
            self.app.pack();self.wait_task();self.assertEqual(self.app._last_zip,str(archive))
            self.assertEqual(len(list(archive.parent.glob('*.zip'))),1)
            with patch.object(gui.filedialog,'askopenfilename',return_value=str(archive)):
                self.app.unpack();self.wait_task()
            self.assertEqual(Path(self.app.bundle.get()).parent,self.base/'work'/'unpacked')
            self.app.account.set(str(fixture.account));self.app.preview();self.wait_task()
            self.assertEqual(str(self.app.restore_button.cget('state')),'normal')
            self.app.restore();self.wait_task();target=Path(self.app.target.get())
            self.assertTrue((target/c.STATE).is_file());self.assertFalse((target/'auth.json').exists())
            self.assertEqual(c.load(target/c.GLOBAL)[c.SCOPE]['owner'],'target-personal-owner')
            self.assertIn('Cockpit',self.app.friendly.get('1.0','end'))
        finally:fixture.tearDown()

    def test_one_click_backup_and_restore_automatically_validate(self):
        from test_tool import ArchiveTests
        fixture=ArchiveTests('test_roundtrip_preserves_history_and_merges_account_projects');fixture.setUp()
        try:
            self.app.insert_source({'name':'synthetic','path':str(fixture.home)})
            self.app.backup();self.wait_task()
            self.assertTrue(Path(self.app._last_zip).is_file())
            self.assertTrue(Path(self.app._last_zip+'.sha256').is_file())
            self.assertEqual(self.app.restore_settings.winfo_manager(),'')
            self.app.account.set(str(fixture.account))
            self.app.restore();self.wait_task()
            target=Path(self.app.target.get())
            self.assertTrue((target/c.STATE).is_file())
            self.assertFalse((target/'auth.json').exists())
            records=[json.loads(line) for line in self.app.diagnostic_log.read_text(encoding='utf-8').splitlines()]
            labels=[r.get('label') for r in records if r['event']=='operation.started']
            self.assertIn('备份并生成 ZIP',labels);self.assertIn('检查恢复条件',labels);self.assertIn('恢复到新目录',labels)
        finally:fixture.tearDown()

    def test_failed_automatic_preflight_never_restores(self):
        p=self.bundle('one',[('profile-001','C:/source')]);self.app.use_bundle({'bundle':str(p)})
        with patch.object(c,'restore_preview',return_value=({'can_restore':False,'account_state':{'message':'synthetic conflict'}},{},{})),patch.object(c,'restore') as restore:
            self.app.restore();self.wait_task();restore.assert_not_called()
        self.assertIsNone(self.app._last_preview)

    def test_default_fixed_settings_are_hidden_and_new_mode_recovers_them(self):
        from qingbai_codex_backup.core import default_restore as d
        self.app.restore_settings_visible.set(True);self.app.toggle_restore_settings()
        with patch.object(d,'default_home',return_value=self.base/'default'):
            self.app.restore_mode.set('default');self.app.mode_changed()
            self.assertEqual(self.app.account_box.winfo_manager(),'')
            self.assertEqual(self.app.target_box.winfo_manager(),'')
            self.app.restore_mode.set('new');self.app.mode_changed()
            self.assertEqual(self.app.account_box.winfo_manager(),'pack')
            self.assertEqual(self.app.target_box.winfo_manager(),'pack')

    def test_exit_clients_cancel_force_keeps_every_process_untouched(self):
        process={'pid':12345,'name':'chatgpt','path':'C:/test/ChatGPT.exe','created':123,'session':1,'owner':'test-user'}
        result={'status':'clients-still-running','remaining':[process],'blocked':[],'forced':False}
        self.app._repair_plan={'can_restore':True}
        with patch.object(gui.process_control,'request_exit',return_value=result) as request,patch.object(gui.process_control,'force_exit') as force,patch.object(gui.messagebox,'askyesno',return_value=False) as confirm:
            self.app.exit_clients();self.wait_task()
            request.assert_called_once();force.assert_not_called();confirm.assert_called_once()
            self.assertEqual(confirm.call_args.kwargs['default'],'no')
            self.assertIn('12345',confirm.call_args.args[1]);self.assertIn('丢失',confirm.call_args.args[1])
        self.assertIsNone(self.app._repair_plan);self.assertIn('已取消',self.app.status.get())
    def test_exit_clients_forces_only_after_explicit_confirmation(self):
        process={'pid':12345,'name':'chatgpt','path':'C:/test/ChatGPT.exe','created':123,'session':1,'owner':'test-user'}
        pending={'status':'clients-still-running','remaining':[process],'blocked':[],'forced':False}
        closed={'status':'clients-closed','remaining':[],'blocked':[],'forced':True,'terminated':[process]}
        with patch.object(gui.process_control,'request_exit',return_value=pending),patch.object(gui.process_control,'force_exit',return_value=closed) as force,patch.object(gui.messagebox,'askyesno',return_value=True) as confirm:
            self.app.exit_clients();self.wait_task()
            confirm.assert_called_once();force.assert_called_once_with([process],confirm=True)
        self.assertIn('客户端已退出',self.app.status.get())
        self.assertFalse(Path(self.app.target.get()).exists())
    def test_normal_exit_success_never_asks_to_force(self):
        with patch.object(gui.process_control,'request_exit',return_value={'status':'clients-closed','remaining':[],'blocked':[],'forced':False}),patch.object(gui.process_control,'force_exit') as force,patch.object(gui.messagebox,'askyesno') as confirm:
            self.app.exit_clients();self.wait_task();force.assert_not_called();confirm.assert_not_called()
    def test_force_residuals_are_reported_without_repeated_confirmation(self):
        process={'pid':12345,'name':'chatgpt'}
        with patch.object(gui.messagebox,'askyesno') as confirm:
            self.app.exit_clients_finished({'status':'clients-still-running','remaining':[process],'blocked':[]},offer_force=False)
            confirm.assert_not_called()
    def test_exit_button_is_disabled_while_data_work_is_running(self):
        with patch.object(gui.process_control,'request_exit') as request:
            self.app.busy=True
            try:self.app.exit_clients();request.assert_not_called()
            finally:self.app.busy=False

    def test_repair_page_starts_with_confirmation_disabled(self):
        self.assertEqual(self.app.pages.tab(2,'text'),'修正')
        self.assertEqual(self.app.pages.index(self.app.pages.select()),2)
        self.assertEqual(str(self.app.repair_button.cget('state')),'disabled')
        with patch.object(gui.messagebox,'askyesno') as confirm,patch.object(self.app,'show_error') as error:
            self.app.apply_repair();confirm.assert_not_called();error.assert_called_once()
    def test_gui_repair_exports_current_default_and_requires_final_confirmation(self):
        from test_tool import ArchiveTests
        from qingbai_codex_backup.core import default_restore as d
        fixture=ArchiveTests('test_roundtrip_preserves_history_and_merges_account_projects');fixture.setUp()
        try:
            with patch.object(d,'default_home',return_value=c.Path(fixture.home)),patch.object(d,'running_clients',return_value=[]),patch.object(d,'persistent_path_blockers',return_value=[]):
                original=d.tree(fixture.home)
                self.app.prepare_repair();self.wait_task()
                self.assertIsNotNone(self.app._repair_plan)
                self.assertEqual(str(self.app.repair_button.cget('state')),'normal')
                self.assertEqual(d.tree(fixture.home),original)
                self.assertTrue(Path(self.app._repair_plan['zip']).is_file())
                with patch.object(gui.messagebox,'askyesno',return_value=False):self.app.apply_repair()
                self.assertEqual(d.tree(fixture.home),original)
                self.assertIsNotNone(self.app._repair_plan)
                with patch.object(gui.messagebox,'askyesno',return_value=True):
                    self.app.apply_repair();self.wait_task()
                report=c.load(fixture.home/'qingbai-restore-report.json')
                self.assertEqual(report['status'],'default-repaired')
                self.assertEqual(d.tree(Path(report['rollback_backup']),c.Path(fixture.home)),original)
                self.assertIn('修正完成',self.app.friendly.get('1.0','end'))
                self.assertNotIn('带到目标电脑',self.app.friendly.get('1.0','end'))
                self.assertIsNone(self.app._repair_plan)
                self.assertEqual(str(self.app.repair_button.cget('state')),'disabled')
                d.rollback(report['transaction']);self.assertEqual(d.tree(fixture.home),original)
        finally:fixture.tearDown()

    def test_unique_account_is_selected_but_multiple_accounts_require_choice(self):
        one=self.base/'account-one';two=self.base/'account-two';one.mkdir();two.mkdir()
        c.save(one/c.GLOBAL,{c.SCOPE:{'owner':'first-owner'}})
        c.save(two/c.GLOBAL,{c.SCOPE:{'owner':'second-owner'}})
        choices=[{'name':'one','path':str(one)},{'name':'two','path':str(two)}]
        self.app.account.set(str(self.base/'missing.json'));self.app.refresh_accounts(choices[:1])
        self.assertEqual(Path(self.app.account.get()),one/c.GLOBAL)
        self.app.account.set(str(self.base/'missing.json'));self.app.refresh_accounts(choices)
        self.assertEqual(self.app.account.get(),'')
        self.assertTrue(self.app.restore_settings_visible.get())


class WorkspaceAndArchiveTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='qingbai-ui-model-');self.base=Path(self.tmp.name)
    def tearDown(self):self.tmp.cleanup()
    def test_workspace_is_remembered_across_tool_versions(self):
        settings=self.base/'settings.json';work=self.base/'shared-work'
        ui.write_workspace(settings,work)
        self.assertEqual(ui.read_workspace(settings),work)
        self.assertFalse(work.exists())
    def test_workspace_rejects_live_directory_and_preserves_settings(self):
        settings=self.base/'settings.json';live=self.base/'live'
        ui.write_workspace(settings,self.base/'safe');before=settings.read_bytes()
        with self.assertRaises(c.DataError):ui.write_workspace(settings,live/'sub',[live])
        self.assertEqual(settings.read_bytes(),before)
    def test_registered_restore_under_workspace_does_not_prevent_reusing_workspace(self):
        work=self.base/'work';live=work/'restored'/'registered-instance'
        ui.write_workspace(self.base/'settings.json',work,[live])
        with self.assertRaises(c.DataError):ui.ensure_output_location(live/'nested',[live])
    def test_corrupt_settings_are_preserved(self):
        settings=self.base/'settings.json';settings.write_text('bad-json')
        with self.assertRaises(c.DataError):ui.read_workspace(settings)
        self.assertEqual(settings.read_text(),'bad-json')
    def test_repeated_pack_reuses_verified_zip_and_explicit_copy_preserves_previous(self):
        from test_tool import ArchiveTests
        fixture=ArchiveTests('test_roundtrip_preserves_history_and_merges_account_projects');fixture.setUp()
        try:
            fixture.backup();archives=self.base/'archives'
            first=ui.pack_backup(fixture.bundle,archives);original=c.digest(first['zip'])
            second=ui.pack_backup(fixture.bundle,archives)
            self.assertTrue(second['reused']);self.assertEqual(first['zip'],second['zip'])
            third=ui.pack_backup(fixture.bundle,archives,force=True)
            self.assertNotEqual(first['zip'],third['zip']);self.assertEqual(c.digest(first['zip']),original)
            self.assertEqual(len(list(archives.glob('*.zip'))),2)
            for sidecar in archives.glob('*.zip.sha256'):sidecar.write_text('0'*64+'  wrong.zip')
            with self.assertRaises(c.DataError):ui.pack_backup(fixture.bundle,archives)
        finally:fixture.tearDown()
    def test_parallel_pack_lock_stops_second_attempt(self):
        from test_tool import ArchiveTests
        import hashlib
        fixture=ArchiveTests('test_roundtrip_preserves_history_and_merges_account_projects');fixture.setUp()
        try:
            fixture.backup();archives=self.base/'archives';archives.mkdir()
            identity=hashlib.sha256((fixture.bundle/'manifest.json').read_bytes()).hexdigest()
            lock=archives/('.pack-'+identity+'.lock');lock.write_text('synthetic-existing-task')
            with self.assertRaises(c.DataError):ui.pack_backup(fixture.bundle,archives)
            self.assertEqual(lock.read_text(),'synthetic-existing-task');self.assertFalse(list(archives.glob('*.zip')))
        finally:fixture.tearDown()
    def test_english_core_error_gets_chinese_summary(self):
        self.assertIn('已经存在',ui.friendly_error(c.DataError('Restore target must not exist; choose a NEW empty path')))
        self.assertIn('损坏',ui.friendly_error(__import__('zipfile').BadZipFile('bad ZIP')))
    def test_restore_summary_distinguishes_main_archived_internal_and_assignment_counts(self):
        result={'can_restore':True,'projects':2,'assigned_threads':7,'account_state':{'ready':True},'conversation_statistics':{'main_chats':10,'main_active':8,'main_archived':2,'internal_threads':3,'threads':13},'backup_files':20,'backup_bytes':1024}
        text=ui.friendly_result('恢复预览',result)
        for expected in ('主要聊天：10 条','未归档 8 条','已归档 2 条','内部会话：3 条','全部注册会话：13 条','备份文件：20 个'):self.assertIn(expected,text)
    def test_raw_field_names_do_not_leak_into_friendly_result(self):
        text=ui.friendly_result('预览',{'can_restore':False,'projects':2,'assigned_threads':3,'account_state':{'ready':True},'unresolved_assignment_conflicts':[{'candidate_project_names':['A','B']}]})
        self.assertIn('无法唯一确认',text);self.assertNotIn('can_restore',text);self.assertIn('A / B',text)


if __name__=='__main__':unittest.main()
