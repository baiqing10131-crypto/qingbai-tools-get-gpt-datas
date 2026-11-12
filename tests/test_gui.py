import unittest,tempfile,sys
from pathlib import Path
from unittest.mock import patch
import portable_start
import tkinter as tk
import codex_data as c
import gui

class ProfileSelectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(prefix='qingbai-profile-ui-')
        self.base=Path(self.tmp.name)
        self.base_patch=patch.object(gui,'BASE',self.base);self.base_patch.start()
        self.root=tk.Tk();self.root.withdraw();self.app=gui.App(self.root)
    def tearDown(self):
        self.root.destroy();self.base_patch.stop();self.tmp.cleanup()
    def bundle(self,name,profiles):
        path=self.base/name;path.mkdir()
        c.save(path/'manifest.json',{'format':c.FORMAT,'status':'complete','profiles':[{'id':pid,'source_home':home} for pid,home in profiles]})
        return path
    def test_single_profile_auto_selected(self):
        p=self.bundle('one',[('profile-001','C:/source')]);self.app.use_bundle({'bundle':str(p)})
        self.assertEqual(self.app.options()[2],'profile-001')
    def test_multiple_profiles_require_explicit_selection(self):
        p=self.bundle('many',[('profile-001','C:/default'),('profile-002','D:/instance')]);self.app.use_bundle({'bundle':str(p)})
        with self.assertRaises(c.DataError):self.app.options()
        self.app.select_profile('profile-002')
        self.assertEqual(self.app.options()[2],'profile-002')
        self.assertEqual(len(self.app.buttons),7)
    def test_switching_bundle_does_not_reuse_other_source_choice(self):
        profiles=[('profile-001','C:/one'),('profile-002','D:/two')]
        a=self.bundle('a',profiles);b=self.bundle('b',profiles)
        self.app.use_bundle({'bundle':str(a)});self.app.select_profile('profile-002')
        self.app.use_bundle({'bundle':str(b)})
        with self.assertRaises(c.DataError):self.app.options()
    def test_conflict_status_is_not_misreported_as_account_failure(self):
        self.app.preview_finished({'can_restore':False,'unresolved_assignment_conflicts':[{'thread_id':'t'}],'account_state':{'message':'account ready'}})
        self.assertIn('项目归属',self.app.status.get())
        self.assertNotIn('account ready',self.app.status.get())

if __name__=='__main__':unittest.main()
