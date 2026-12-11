"""User-triggered Windows client shutdown. No wildcard kills or automatic elevation."""
import ctypes as ct
from ctypes import wintypes as w
import os
from pathlib import PureWindowsPath
import time
from types import SimpleNamespace
from qingbai_codex_backup.system import diagnostics as diag
AUXILIARY=frozenset({'codex-chrome-native-host','codex-windows-sandbox-service'})
CLIENTS=frozenset({'chatgpt','codex','cockpit','cockpit-tools','codex-code-mode-host','codex-computer-use-swift'})
QUERY=0x1000;SYNCHRONIZE=0x100000;TERMINATE=1

class ProcessControlError(ValueError):pass


def normalize(name):
    name=str(name).lower()
    return name[:-4] if name.endswith('.exe') else name


def api():
    if os.name!='nt':raise ProcessControlError('退出客户端功能目前仅支持 Windows。')
    if hasattr(api,'cached'):return api.cached
    k=ct.WinDLL('kernel32',use_last_error=True);u=ct.WinDLL('user32',use_last_error=True);a=ct.WinDLL('advapi32',use_last_error=True)
    def bind(dll,name,result,args):
        fn=getattr(dll,name);fn.restype=result;fn.argtypes=args;return fn
    class Entry(ct.Structure):
        _fields_=[('size',w.DWORD),('usage',w.DWORD),('pid',w.DWORD),('heap',ct.c_size_t),('module',w.DWORD),('threads',w.DWORD),('parent',w.DWORD),('priority',w.LONG),('flags',w.DWORD),('name',w.WCHAR*260)]
    callback=ct.WINFUNCTYPE(w.BOOL,w.HWND,w.LPARAM)
    api.cached=SimpleNamespace(
        Entry=Entry,Callback=callback,
        snapshot=bind(k,'CreateToolhelp32Snapshot',w.HANDLE,[w.DWORD,w.DWORD]),
        first=bind(k,'Process32FirstW',w.BOOL,[w.HANDLE,ct.POINTER(Entry)]),
        next=bind(k,'Process32NextW',w.BOOL,[w.HANDLE,ct.POINTER(Entry)]),
        open=bind(k,'OpenProcess',w.HANDLE,[w.DWORD,w.BOOL,w.DWORD]),
        close=bind(k,'CloseHandle',w.BOOL,[w.HANDLE]),
        image=bind(k,'QueryFullProcessImageNameW',w.BOOL,[w.HANDLE,w.DWORD,w.LPWSTR,ct.POINTER(w.DWORD)]),
        times=bind(k,'GetProcessTimes',w.BOOL,[w.HANDLE,*([ct.POINTER(w.FILETIME)]*4)]),
        session=bind(k,'ProcessIdToSessionId',w.BOOL,[w.DWORD,ct.POINTER(w.DWORD)]),
        token=bind(a,'OpenProcessToken',w.BOOL,[w.HANDLE,w.DWORD,ct.POINTER(w.HANDLE)]),
        token_info=bind(a,'GetTokenInformation',w.BOOL,[w.HANDLE,w.DWORD,w.LPVOID,w.DWORD,ct.POINTER(w.DWORD)]),
        sid_string=bind(a,'ConvertSidToStringSidW',w.BOOL,[w.LPVOID,ct.POINTER(w.LPWSTR)]),
        free=bind(k,'LocalFree',w.HANDLE,[w.HANDLE]),
        terminate=bind(k,'TerminateProcess',w.BOOL,[w.HANDLE,w.UINT]),
        wait=bind(k,'WaitForSingleObject',w.DWORD,[w.HANDLE,w.DWORD]),
        windows=bind(u,'EnumWindows',w.BOOL,[callback,w.LPARAM]),
        window_pid=bind(u,'GetWindowThreadProcessId',w.DWORD,[w.HWND,ct.POINTER(w.DWORD)]),
        style=bind(u,'GetWindowLongW',w.LONG,[w.HWND,ct.c_int]),
        post=bind(u,'PostMessageW',w.BOOL,[w.HWND,w.UINT,w.WPARAM,w.LPARAM]))
    return api.cached


def process_headers():
    win=api();handle=win.snapshot(2,0)
    if handle==ct.c_void_p(-1).value:raise ct.WinError(ct.get_last_error())
    try:
        entry=win.Entry();entry.size=ct.sizeof(entry);ok=win.first(handle,ct.byref(entry));items=[]
        while ok:
            items.append({'pid':int(entry.pid),'name':normalize(entry.name)})
            ok=win.next(handle,ct.byref(entry))
        if ct.get_last_error()!=18:raise ct.WinError(ct.get_last_error())
        return items
    finally:win.close(handle)


def identity_from_handle(pid,handle):
    win=api()
    if win.wait(handle,0)==0:return None
    path=ct.create_unicode_buffer(32768);size=w.DWORD(len(path))
    if not win.image(handle,0,path,ct.byref(size)):raise ct.WinError(ct.get_last_error())
    created,ended,kernel,user=[w.FILETIME() for _ in range(4)]
    if not win.times(handle,*map(ct.byref,(created,ended,kernel,user))):raise ct.WinError(ct.get_last_error())
    session=w.DWORD()
    if not win.session(pid,ct.byref(session)):raise ct.WinError(ct.get_last_error())
    token=w.HANDLE()
    if not win.token(handle,8,ct.byref(token)):raise ct.WinError(ct.get_last_error())
    try:
        needed=w.DWORD();win.token_info(token,1,None,0,ct.byref(needed))
        if not needed.value:raise ct.WinError(ct.get_last_error())
        buffer=ct.create_string_buffer(needed.value)
        if not win.token_info(token,1,buffer,len(buffer),ct.byref(needed)):raise ct.WinError(ct.get_last_error())
        sid=ct.cast(buffer,ct.POINTER(ct.c_void_p)).contents.value;text=w.LPWSTR()
        if not win.sid_string(sid,ct.byref(text)):raise ct.WinError(ct.get_last_error())
        try:owner=text.value
        finally:win.free(ct.cast(text,w.HANDLE))
    finally:win.close(token)
    return {'pid':int(pid),'name':normalize(PureWindowsPath(path.value).name),'path':path.value,
            'created':(int(created.dwHighDateTime)<<32)|int(created.dwLowDateTime),'session':int(session.value),'owner':owner}


def identity(pid):
    win=api();handle=win.open(QUERY|SYNCHRONIZE,False,pid)
    if not handle:
        error=ct.get_last_error()
        if error in (87,1168):return None
        raise ct.WinError(error)
    try:return identity_from_handle(pid,handle)
    finally:win.close(handle)


def valid_target(record,current):
    return (isinstance(record,dict) and type(record.get('pid')) is int and record['pid']>0 and record['pid']!=os.getpid()
        and record.get('name') in CLIENTS and record.get('name') not in AUXILIARY
        and record.get('owner')==current['owner'] and record.get('session')==current['session']
        and type(record.get('created')) is int and record['created']>0
        and isinstance(record.get('path'),str) and PureWindowsPath(record['path']).is_absolute()
        and normalize(PureWindowsPath(record['path']).name)==record['name'])


def failure(record,error):
    reason='权限不足，请手动退出该应用，或在同一 Windows 账号下以管理员身份重新打开本工具后重试。' if getattr(error,'winerror',None)==5 else str(error)
    return {'pid':record['pid'],'name':record['name'],'reason':reason}


def list_clients():
    current=identity(os.getpid())
    if current is None:raise ProcessControlError('无法确定工具进程权限，已停止退出操作。')
    clients=[];blocked=[]
    for header in process_headers():
        if header['name'] in AUXILIARY or header['pid']==os.getpid():continue
        if header['name'] not in CLIENTS:
            if any(token in header['name'] for token in ('codex','chatgpt','cockpit')):
                blocked.append({**header,'reason':'未识别的相关进程，请手动检查；工具不会自动结束。'})
            continue
        try:record=identity(header['pid'])
        except OSError as error:blocked.append(failure(header,error));continue
        if record is not None and valid_target(record,current):clients.append(record)
    clients.sort(key=lambda p:(0 if p['name'] in ('cockpit','cockpit-tools') else 1,p['pid']))
    return clients,blocked


def close_windows(records):
    win=api();by_pid={r['pid']:r for r in records};current=identity(os.getpid());errors=[];sent=[]
    @win.Callback
    def visit(hwnd,_):
        try:
            pid=w.DWORD();win.window_pid(hwnd,ct.byref(pid));record=by_pid.get(pid.value)
            if record is not None and valid_target(record,current) and win.style(hwnd,-16)&0x80000:
                if identity(pid.value)!=record:return True
                if win.post(hwnd,0x0010,0,0):sent.append(pid.value)
                else:errors.append(failure(record,ct.WinError(ct.get_last_error())))
        except Exception as error:
            errors.append({'pid':0,'name':'window','reason':str(error)})
        return True
    if not win.windows(visit,0):raise ct.WinError(ct.get_last_error())
    return len(set(sent)),errors


def wait_clients(timeout):
    deadline=time.monotonic()+timeout
    while True:
        remaining,blocked=list_clients()
        if not remaining and not blocked:return remaining,blocked
        if time.monotonic()>=deadline:return remaining,blocked
        time.sleep(.2)


def request_exit(timeout=5):
    records,blocked=list_clients();requested,errors=close_windows(records) if records else (0,[])
    remaining,unavailable=wait_clients(timeout) if records or blocked else ([],[])
    result={'status':'clients-still-running' if remaining or unavailable else 'clients-closed',
            'normal_close_requested':requested,'remaining':remaining,'blocked':unavailable,'close_errors':errors,'forced':False}
    diag.event('clients.normal_exit',requested=requested,remaining=len(remaining),blocked=len(unavailable))
    return result


def terminate_checked(record):
    current=identity(os.getpid())
    if not valid_target(record,current):raise ProcessControlError('进程不在允许结束的范围内，已跳过。')
    win=api();handle=win.open(QUERY|SYNCHRONIZE|TERMINATE,False,record['pid'])
    if not handle:
        error=ct.get_last_error()
        if error in (87,1168):return 'already-exited'
        raise ct.WinError(error)
    try:
        actual=identity_from_handle(record['pid'],handle)
        if actual is None:return 'already-exited'
        if actual!=record:return 'identity-changed'
        if not win.terminate(handle,1):raise ct.WinError(ct.get_last_error())
        win.wait(handle,5000)
        return 'terminated'
    finally:win.close(handle)


def force_exit(records,confirm=False,timeout=5):
    if not confirm:raise ProcessControlError('强制结束必须先由用户明确确认。')
    current=identity(os.getpid())
    if not records or any(not valid_target(record,current) for record in records):
        raise ProcessControlError('待结束的进程清单不完整或超出范围，请重新检查。')
    stopped=[];skipped=[];errors=[]
    for record in records:
        try:
            status=terminate_checked(record)
            (stopped if status=='terminated' else skipped).append({'pid':record['pid'],'name':record['name'],'result':status})
        except (OSError,ProcessControlError) as error:errors.append(failure(record,error))
    remaining,blocked=wait_clients(timeout)
    result={'status':'clients-still-running' if remaining or blocked else 'clients-closed','forced':True,
            'terminated':stopped,'skipped':skipped,'force_errors':errors,'remaining':remaining,'blocked':blocked}
    diag.event('clients.force_exit',terminated=len(stopped),skipped=len(skipped),errors=len(errors),remaining=len(remaining),blocked=len(blocked))
    return result
