import contextlib
import ctypes as ct
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import uuid
from qingbai_codex_backup.system import process_control as p
CURRENT={'pid':os.getpid(),'name':'python','path':r'C:\test\python.exe','created':1,'session':2,'owner':'S-1-test'}
RECORD={**CURRENT,'pid':424242,'name':'chatgpt','path':r'C:\test\ChatGPT.exe','created':100}


class ShutdownSafetyTests(unittest.TestCase):
    def test_force_requires_confirmation_before_any_native_call(self):
        with patch.object(p,'api') as api,patch.object(p,'terminate_checked') as stop:
            with self.assertRaises(p.ProcessControlError):p.force_exit([RECORD])
            api.assert_not_called();stop.assert_not_called()
    def test_auxiliary_self_other_users_and_other_sessions_are_never_targets(self):
        values=[{**RECORD,'name':'codex-chrome-native-host','path':r'C:\test\codex-chrome-native-host.exe'},
                {**RECORD,'name':'codex-windows-sandbox-service','path':r'C:\test\codex-windows-sandbox-service.exe'},
                {**RECORD,'name':'chrome','path':r'C:\test\chrome.exe'},
                {**RECORD,'pid':os.getpid()},{**RECORD,'owner':'another-user'},{**RECORD,'session':99},
                {**RECORD,'created':None},{**RECORD,'path':'relative.exe'},{**RECORD,'path':r'C:\test\Other.exe'}]
        for value in values:
            with patch.object(p,'identity',return_value=CURRENT),patch.object(p,'terminate_checked') as stop:
                with self.assertRaises(p.ProcessControlError):p.force_exit([value],confirm=True)
                stop.assert_not_called()
    def test_process_identity_change_skips_termination_on_the_open_handle(self):
        win=SimpleNamespace(open=lambda *args:123,close=lambda *args:None,terminate=__import__('unittest.mock',fromlist=['Mock']).Mock())
        with patch.object(p,'identity',return_value=CURRENT),patch.object(p,'api',return_value=win),patch.object(p,'identity_from_handle',return_value={**RECORD,'created':101}):
            self.assertEqual(p.terminate_checked(RECORD),'identity-changed');win.terminate.assert_not_called()
    def test_normal_exit_never_forces_and_remaining_are_reported(self):
        with patch.object(p,'list_clients',return_value=([RECORD],[])),patch.object(p,'close_windows',return_value=(1,[])),patch.object(p,'wait_clients',return_value=([RECORD],[])),patch.object(p,'terminate_checked') as stop:
            result=p.request_exit();self.assertEqual(result['status'],'clients-still-running');self.assertFalse(result['forced']);stop.assert_not_called()
    def test_newly_started_process_is_not_added_to_the_approved_kill_list(self):
        new={**RECORD,'pid':424243,'created':101}
        with patch.object(p,'identity',return_value=CURRENT),patch.object(p,'terminate_checked',return_value='terminated') as stop,patch.object(p,'wait_clients',return_value=([new],[])):
            result=p.force_exit([RECORD],confirm=True)
            stop.assert_called_once_with(RECORD);self.assertEqual(result['remaining'],[new])
    def test_auxiliary_headers_are_not_opened_or_treated_as_blockers(self):
        headers=[{'pid':111,'name':'codex-chrome-native-host'},{'pid':112,'name':'codex-windows-sandbox-service'},{'pid':RECORD['pid'],'name':'chatgpt'}]
        def identity(pid):
            if pid==os.getpid():return CURRENT
            if pid==RECORD['pid']:return RECORD
            raise AssertionError('excluded process was queried')
        with patch.object(p,'process_headers',return_value=headers),patch.object(p,'identity',side_effect=identity):
            self.assertEqual(p.list_clients(),([RECORD],[]))
    def test_unknown_related_name_is_reported_for_manual_handling(self):
        with patch.object(p,'process_headers',return_value=[{'pid':1,'name':'codex-future-helper'}]),patch.object(p,'identity',return_value=CURRENT):
            clients,blocked=p.list_clients();self.assertFalse(clients);self.assertIn('手动',blocked[0]['reason'])
    def test_permission_denial_is_reported_without_elevating_or_retrying_force(self):
        error=PermissionError('denied');error.winerror=5
        with patch.object(p,'identity',return_value=CURRENT),patch.object(p,'terminate_checked',side_effect=error) as stop,patch.object(p,'wait_clients',return_value=([RECORD],[])):
            result=p.force_exit([RECORD],confirm=True)
            stop.assert_called_once();self.assertIn('权限不足',result['force_errors'][0]['reason'])


@unittest.skipUnless(os.name=='nt','Windows isolated-process integration')
class NativeShutdownTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp=tempfile.TemporaryDirectory(prefix='qingbai-process-tests-');cls.base=Path(cls.tmp.name)
        runtime=Path(sys.executable).parent
        cls.exe=cls.base/'ChatGPT.exe';shutil.copyfile(sys.executable,cls.exe)
        for name in ('python314.dll','python3.dll','vcruntime140.dll','vcruntime140_1.dll'):
            if (runtime/name).exists():shutil.copyfile(runtime/name,cls.base/name)
        (cls.base/'python314._pth').write_text(str(runtime/'Lib')+'\n'+str(runtime/'DLLs')+'\n',encoding='utf-8')
        cls.script=cls.base/'synthetic_window.py'
        cls.script.write_text("""import ctypes as c
from ctypes import wintypes as w
import os,sys
from pathlib import Path
k=c.WinDLL('kernel32');u=c.WinDLL('user32')
proc=c.WINFUNCTYPE(c.c_ssize_t,w.HWND,w.UINT,w.WPARAM,w.LPARAM)
u.DefWindowProcW.restype=c.c_ssize_t;u.DefWindowProcW.argtypes=[w.HWND,w.UINT,w.WPARAM,w.LPARAM]
u.DestroyWindow.argtypes=[w.HWND]
u.DispatchMessageW.argtypes=[c.POINTER(w.MSG)];u.DispatchMessageW.restype=c.c_ssize_t
@proc
def callback(hwnd,msg,wp,lp):
    if msg==0x10:
        if sys.argv[2]=='graceful':u.DestroyWindow(hwnd)
        return 0
    if msg==2:u.PostQuitMessage(0);return 0
    return u.DefWindowProcW(hwnd,msg,wp,lp)
class WndClass(c.Structure):
    _fields_=[('style',w.UINT),('proc',proc),('cls_extra',c.c_int),('wnd_extra',c.c_int),('instance',w.HINSTANCE),('icon',w.HICON),('cursor',w.HANDLE),('background',w.HBRUSH),('menu',w.LPCWSTR),('name',w.LPCWSTR)]
k.GetModuleHandleW.restype=w.HMODULE
wc=WndClass();wc.proc=callback;wc.instance=k.GetModuleHandleW(None);wc.name='QingbaiIsolatedWindow'+str(os.getpid())
u.RegisterClassW.argtypes=[c.POINTER(WndClass)];assert u.RegisterClassW(c.byref(wc))
u.CreateWindowExW.argtypes=[w.DWORD,w.LPCWSTR,w.LPCWSTR,w.DWORD,c.c_int,c.c_int,c.c_int,c.c_int,w.HWND,w.HMENU,w.HINSTANCE,w.LPVOID];u.CreateWindowExW.restype=w.HWND
hwnd=u.CreateWindowExW(0,wc.name,'Isolated shutdown regression',0xcf0000,0,0,100,100,None,None,wc.instance,None)
assert hwnd
Path(sys.argv[1]).write_text('ready')
msg=w.MSG()
while u.GetMessageW(c.byref(msg),None,0,0)>0:u.TranslateMessage(c.byref(msg));u.DispatchMessageW(c.byref(msg))
""",encoding='utf-8')
    @classmethod
    def tearDownClass(cls):cls.tmp.cleanup()
    @contextlib.contextmanager
    def child(self,mode):
        ready=self.base/('ready-'+uuid.uuid4().hex)
        process=subprocess.Popen([str(self.exe),str(self.script),str(ready),mode],cwd=self.base,stdout=subprocess.PIPE,stderr=subprocess.PIPE,creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            deadline=time.monotonic()+8
            while not ready.exists() and process.poll() is None and time.monotonic()<deadline:time.sleep(.02)
            if not ready.exists():
                if process.poll() is None:process.terminate()
                _,error=process.communicate(timeout=5);self.fail('isolated child startup failed: '+error.decode('utf-8',errors='replace'))
            record=p.identity(process.pid);self.assertIsNotNone(record)
            def only_test_process():
                current=p.identity(process.pid)
                return ([current] if current else []),[]
            # Only the child created by this test is ever exposed to shutdown code.
            with patch.object(p,'list_clients',side_effect=only_test_process):yield process,record
        finally:
            if process.poll() is None:process.terminate()
            process.communicate(timeout=5)
    def test_normal_close_reaches_a_real_hidden_test_window(self):
        with self.child('graceful') as (process,record):
            result=p.request_exit(timeout=3);self.assertEqual(result['status'],'clients-closed');self.assertFalse(result['forced']);self.assertEqual(process.wait(timeout=3),0)
    def test_confirmed_force_terminates_only_the_unresponsive_test_child(self):
        with self.child('stubborn') as (process,record):
            result=p.request_exit(timeout=.1);self.assertEqual(result['status'],'clients-still-running');self.assertIsNone(process.poll())
            result=p.force_exit(result['remaining'],confirm=True,timeout=3)
            self.assertEqual(result['status'],'clients-closed');self.assertEqual(len(result['terminated']),1);process.wait(timeout=3)
    def test_mismatched_creation_time_never_terminates_the_test_child(self):
        with self.child('stubborn') as (process,record):
            self.assertEqual(p.terminate_checked({**record,'created':record['created']+1}),'identity-changed')
            self.assertIsNone(process.poll())
