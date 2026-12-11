import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from qingbai_codex_backup.ui import support as ui
from qingbai_codex_backup.core import archive as c
class CleanupInfoTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='qingbai-cleanup-tests-');self.base=Path(self.tmp.name)
        self.home=self.base/'user'/'.codex';self.home.mkdir(parents=True)
        self.work=self.base/'work';self.identifier='a'*32
    def tearDown(self):self.tmp.cleanup()
    def test_inventory_creates_nothing_and_marks_formal_data_as_protected(self):
        before=list(self.base.rglob('*'));rows=ui.cleanup_inventory(self.work,self.home)
        self.assertEqual(before,list(self.base.rglob('*')))
        self.assertEqual(len(rows),5)
        self.assertIn('禁止清理',rows[0]['advice'])
        self.assertTrue(any('至少保留一份' in row['advice'] for row in rows))
        self.assertFalse(self.work.exists())
    def test_rollback_and_transaction_are_paired_without_reading_the_journal(self):
        old=self.home.with_name('.codex.qingbai-before-'+self.identifier);old.mkdir()
        journal=self.home.with_name('.codex.qingbai-transaction-'+self.identifier);journal.write_text('not parsed or repaired by inventory')
        secret=old/'data.bin';secret.write_bytes(b'private data not read by inventory')
        before={str(path):(path.read_bytes(),path.stat().st_mtime_ns) for path in (journal,secret)}
        with patch.object(c,'load',side_effect=AssertionError('journal content must not be read')):
            rows=ui.cleanup_inventory(self.work,self.home)
        oldrow=next(row for row in rows if row['path']==str(old));record=next(row for row in rows if row['path']==str(journal))
        self.assertIn(journal.name,oldrow['advice']);self.assertIn(old.name,record['advice'])
        self.assertEqual(before,{str(path):(path.read_bytes(),path.stat().st_mtime_ns) for path in (journal,secret)})
    def test_unfinished_and_quarantined_copies_require_manual_review(self):
        for kind in ('stage','after'):(self.home.with_name('.codex.qingbai-'+kind+'-'+self.identifier)).mkdir()
        rows=ui.cleanup_inventory(self.work,self.home)
        stage=next(row for row in rows if row['kind']=='迁移暂存副本');self.assertIn('暂不建议清理',stage['advice'])
        after=next(row for row in rows if row['kind']=='回退后另存的新目录');self.assertIn('新增聊天',after['advice'])
    def test_unrelated_names_and_other_users_backups_are_not_classified(self):
        for name in ('.codex.qingbai-before-invalid','.other.qingbai-before-'+self.identifier,'ordinary-folder'):(self.home.parent/name).mkdir()
        self.assertEqual(len(ui.cleanup_inventory(self.work,self.home)),5)
    def test_registered_instance_under_workspace_prevents_blanket_cleanup_advice(self):
        live=self.work/'restored'/'active-instance';live.mkdir(parents=True)
        rows=ui.cleanup_inventory(self.work,self.home,protected=[live])
        restored=next(row for row in rows if row['kind']=='新目录恢复副本');self.assertIn('请勿整体清理',restored['advice'])
    def test_selected_zip_does_not_classify_the_whole_desktop_folder_as_removable(self):
        archive=self.base/'Desktop'/'my-folder'/'selected.zip'
        rows=ui.cleanup_inventory(self.work,self.home,str(archive))
        row=next(row for row in rows if row['kind']=='本次备份 ZIP')
        self.assertEqual(row['path'],str(archive));self.assertIn('不表示整个桌面文件夹可删除',row['advice'])
        self.assertFalse(archive.parent.exists())
    def test_default_success_and_new_directory_success_include_cleanup_entry(self):
        text=ui.friendly_result('迁入默认实例',{'status':'default-restored','rollback_backup':'C:/old-copy','transaction':'C:/transaction'})
        self.assertIn('备份与清理说明',text);self.assertIn('配套保留',text)
        text=ui.friendly_result('恢复',{'status':'ready-for-isolated-app-test','target':'C:/restored'})
        self.assertIn('停用',text);self.assertIn('备份与清理说明',text)
