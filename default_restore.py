"""Offline default-home replacement. No deletion, no credential import, journaled rollback."""
import argparse
import contextlib
import ctypes
import json
import os
import re
import shutil
import subprocess
import uuid
from fs_paths import Path
import codex_data as c

FORMAT='qingbai-default-transaction-v1'
DATA={*c.ASSETS,c.STATE,c.HISTORY,c.GLOBAL,'session_index.jsonl','qingbai-restore-report.json'}


def default_home():return Path.home()/'.codex'

def verified_home():
    path=default_home();no_link(path);return path.resolve()


def running_clients():
    if os.name!='nt':raise c.DataError('默认实例迁移目前只支持 Windows。')
    command="$ErrorActionPreference='Stop'; @(Get-Process | Where-Object {$_.ProcessName -match '(?i)codex|chatgpt|cockpit' -and $_.ProcessName -ne 'codex-windows-sandbox-service'} | ForEach-Object {$_.ProcessName}) | ConvertTo-Json -Compress"
    result=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',command],capture_output=True,timeout=25,creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:raise c.DataError('无法可靠检查客户端是否退出，暂不修改默认实例。')
    text=result.stdout.decode('utf-8-sig').strip()
    if not text:return []
    value=json.loads(text)
    return value if isinstance(value,list) else [value]


def require_closed():
    clients=running_clients()
    if clients:raise c.DataError('请先完全退出 Codex／ChatGPT 客户端和 Cockpit，再操作默认实例。仍在运行：'+', '.join(clients))


def no_link(path):
    path=Path(path)
    for p in (path,*path.parents):
        if p.is_symlink() or (hasattr(p,'is_junction') and p.is_junction()):raise c.DataError('默认实例迁移暂不支持链接或目录联接，请先核对路径：'+str(p))


def tree(path):
    path=Path(path);no_link(path)
    result={'dirs':[],'files':{}}
    def walk(root):
        for p in sorted(root.iterdir()):
            no_link(p);rel=p.relative_to(path).as_posix()
            if p.is_dir():result['dirs'].append(rel);walk(p)
            elif p.is_file():
                before=p.stat();digest=c.digest(p);after=p.stat()
                if (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):raise c.DataError('目录中的文件仍在变化，请退出客户端后重试。')
                result['files'][rel]={'bytes':after.st_size,'sha256':digest}
            else:raise c.DataError('存在不支持的文件类型：'+str(p))
    walk(path);return result


def atomic_save(path,value):
    path=Path(path);stage=path.with_name(path.name+'.tmp-'+uuid.uuid4().hex[:8])
    with stage.open('x',encoding='utf-8') as f:
        json.dump(value,f,ensure_ascii=False,indent=2);f.flush();os.fsync(f.fileno())
    stage.replace(path)


def pid_alive(pid):
    if os.name=='nt':
        kernel=ctypes.windll.kernel32;kernel.OpenProcess.restype=ctypes.c_void_p
        handle=kernel.OpenProcess(0x1000,False,pid)
        if not handle:return kernel.GetLastError()!=87
        kernel.CloseHandle.argtypes=[ctypes.c_void_p];kernel.CloseHandle(handle);return True
    try:os.kill(pid,0);return True
    except ProcessLookupError:return False
    except PermissionError:return True


@contextlib.contextmanager
def locked(home):
    path=home.with_name(home.name+'.qingbai.lock');no_link(path)
    if path.exists():
        old=c.load(path)
        if old.get('format')!='qingbai-default-lock-v1' or not isinstance(old.get('pid'),int) or pid_alive(old['pid']):raise c.DataError('另一个默认实例操作可能仍在进行，已停止。')
        path.rename(path.with_name(path.name+'.stale-'+uuid.uuid4().hex))
    with path.open('x',encoding='utf-8') as f:
        json.dump({'format':'qingbai-default-lock-v1','pid':os.getpid()},f);f.flush();os.fsync(f.fileno())
    try:yield
    finally:path.unlink(missing_ok=True)


def paths(home,identifier):
    prefix=home.name+'.qingbai-'
    return {key:home.with_name(prefix+name+'-'+identifier) for key,name in [('stage','stage'),('backup','before'),('quarantine','after'),('journal','transaction')]}


def persistent_path_blockers(home):
    if os.name!='nt':return []
    import winreg
    issues=[]
    for name in ('CODEX_HOME','CODEX_SQLITE_HOME'):
        effective=None
        for hive,key in ((winreg.HKEY_LOCAL_MACHINE,r'SYSTEM\CurrentControlSet\Control\Session Manager\Environment'),(winreg.HKEY_CURRENT_USER,'Environment')):
            try:
                with winreg.OpenKey(hive,key) as handle:
                    value=winreg.QueryValueEx(handle,name)[0]
                    if value:effective=value
            except FileNotFoundError:pass
        if effective and Path(os.path.expandvars(str(effective))).expanduser().resolve()!=home:
            issues.append(name+' 的持久化设置指向其他目录，直接启动客户端可能仍读取旧实例。请先处理该设置后再迁入默认实例。')
    return issues


def preview(bundle,profile_id=None,mappings=()):
    home=verified_home()
    if not home.is_dir():raise c.DataError('默认实例目录不存在。请先直接打开官方客户端，正常登录目标个人账号，然后完全退出。')
    if c.within(bundle,home) or c.within(home,bundle):raise c.DataError('备份目录必须与默认实例分开保存。')
    temporary=paths(home,uuid.uuid4().hex)['stage']
    plan=c.restore_preview(bundle,temporary,profile_id,home/c.GLOBAL,mappings)[0]
    manifest=c.load(Path(bundle)/'manifest.json');source=Path(bundle)/'profiles'/plan['profile']
    with contextlib.closing(c.ro(source/c.STATE)) as db:source_ids={r[0] for r in db.execute('select id from threads')}
    destination_statistics=None;only=0
    if (home/c.STATE).is_file():
        c.check_source_layout(home)
        destination_statistics=c.conversation_statistics(home)
        with contextlib.closing(c.ro(home/c.STATE)) as db:only=len({r[0] for r in db.execute('select id from threads')}-source_ids)
    clients=running_clients();blockers=persistent_path_blockers(home)
    marker=None
    if not clients:
        import hashlib
        marker=hashlib.sha256(json.dumps([plan['backup_manifest_sha256'],[(name,c.digest(home/name)) for name in (c.STATE,c.HISTORY,c.GLOBAL) if (home/name).is_file()]]).encode()).hexdigest()
    plan.update(default_blockers=blockers,default_preview_marker=marker,mode='default-home-replacement',target=str(home),default_statistics=destination_statistics,
                target_only_threads=only,running_clients=clients,
                can_restore=plan['can_restore'] and not clients and not blockers,
                default_notice='以所选备份替换默认实例的记录，不自动合并。默认目录的全部旧文件会原样保留为同盘回退副本；其登录、配置、技能和插件复制到新默认目录。旧目录中同一聊天也可能有更新消息，请核对备份时间。')
    return plan


def managed(name):
    return name in DATA or name.startswith(c.GLOBAL) or name in {c.STATE+'-wal',c.STATE+'-shm',c.HISTORY+'-wal',c.HISTORY+'-shm'}


def relocate(stage,home):
    with contextlib.closing(c.database_connection(stage/c.STATE)) as db:
        for tid,path in db.execute('select id,rollout_path from threads').fetchall():
            relative=c.logical_relative(path,str(stage))
            db.execute('update threads set rollout_path=? where id=?',(str(home/relative),tid))
        db.commit()
    def rewrite(value):
        if isinstance(value,str):
            if value=='local:'+str(stage):return 'local:'+str(home)
            if value==str(stage):return str(home)
            return value
        if isinstance(value,list):return [rewrite(v) for v in value]
        if isinstance(value,dict):return {rewrite(k):rewrite(v) for k,v in value.items()}
        return value
    c.save(stage/c.GLOBAL,rewrite(c.load(stage/c.GLOBAL)))
    c.check_databases(stage,str(home))


def checkpoint(_name):pass


def apply(bundle,profile_id=None,mappings=(),confirm_replace=False,expected_preview=None):
    if not confirm_replace:raise c.DataError('写入默认实例必须明确确认替换，并先完成预览。')
    home=verified_home();require_closed()
    with locked(home):
        plan=preview(bundle,profile_id,mappings)
        if not plan['can_restore']:
            if plan.get('default_blockers'):raise c.DataError('；'.join(plan['default_blockers']))
            if plan.get('unresolved_assignment_conflicts') or plan.get('unresolved_sidebar_conflicts'):raise c.DataError('项目或侧栏归属存在冲突，请先处理预览提示。')
            raise c.DataError(plan.get('sidebar_message') or plan['account_state'].get('message') or '恢复条件未满足。')
        if expected_preview is not None and expected_preview!=plan['default_preview_marker']:raise c.DataError('默认实例或备份在预览后发生变化，请重新预览。')
        baseline=tree(home);identifier=uuid.uuid4().hex;p=paths(home,identifier)
        needed=plan['backup_bytes']+sum(v['bytes'] for k,v in baseline['files'].items() if not managed(k.split('/')[0]))
        if shutil.disk_usage(home.parent).free<needed+64*1024**2:raise c.DataError('默认实例所在磁盘空间不足，尚未修改数据。')
        record={'format':FORMAT,'id':identifier,'home':str(home),'phase':'preparing','before_tree':baseline,'created_at':c.stamp(),**{k:str(v) for k,v in p.items() if k!='journal'}}
        atomic_save(p['journal'],record)
        try:
            c.restore(bundle,p['stage'],plan['profile'],home/c.GLOBAL,mappings)
            for item in home.iterdir():
                if managed(item.name):continue
                if item.is_dir():shutil.copytree(item,p['stage']/item.name)
                else:c.stable_copy(item,p['stage']/item.name)
            relocate(p['stage'],home)
            if c.conversation_statistics(p['stage'])!=plan['conversation_statistics']:raise c.DataError('默认实例暂存副本数量核对失败。')
            # Generated global state changes; all other non-data files are byte-identical.
            for rel,value in baseline['files'].items():
                if not managed(rel.split('/')[0]) and c.digest(p['stage']/rel)!=value['sha256']:raise c.DataError('配置或登录文件保留校验失败。')
            result={**plan,'status':'default-restored','completed_at':c.stamp(),'rollback_backup':str(p['backup']),'transaction':str(p['journal']),'statistics_verified':True,
                    'restored_files':sum(v.is_file() for v in p['stage'].rglob('*')),'restored_bytes':sum(v.stat().st_size for v in p['stage'].rglob('*') if v.is_file()),
                    'default_notice':plan['default_notice']}
            c.save(p['stage']/'qingbai-restore-report.json',result)
            record.update(phase='prepared',installed_tree=tree(p['stage']));atomic_save(p['journal'],record)
            require_closed()
            if tree(home)!=baseline:raise c.DataError('默认实例在准备期间发生变化，已停止，尚未切换。')
            checkpoint('before_backup')
            home.rename(p['backup']);record['phase']='old-retained';atomic_save(p['journal'],record)
            checkpoint('after_backup');require_closed()
            if home.exists():raise c.DataError('默认路径被其他程序重新创建，保留回退副本，请退出客户端后检查事务记录。')
            p['stage'].rename(home);record['phase']='installed';atomic_save(p['journal'],record)
            checkpoint('after_install')
            if tree(home)!=record['installed_tree']:raise c.DataError('切换后的文件核对失败，请保留事务记录。')
            record['phase']='complete';atomic_save(p['journal'],record)
            return result
        except Exception:
            # Roll back only our known unchanged install; never overwrite an unexpected directory.
            try:
                require_closed()
                if p['backup'].exists() and tree(p['backup'])==baseline:
                    if home.exists():
                        if record.get('installed_tree')!=tree(home):raise c.DataError('默认路径已发生变化，不能自动回退。')
                        home.rename(p['quarantine'])
                    p['backup'].rename(home);record['phase']='automatically-rolled-back'
                elif not p['backup'].exists():record['phase']='failed-before-switch'
                atomic_save(p['journal'],record)
            except Exception as error:
                record['phase']='needs-recovery';record['recovery_message']=str(error);atomic_save(p['journal'],record)
            raise


def rollback(journal,preserve_changes=False):
    home=verified_home();require_closed()
    journal=Path(journal).resolve()
    if journal.parent!=home.parent or not journal.name.startswith(home.name+'.qingbai-transaction-'):raise c.DataError('请选择当前默认目录旁的 Qingbai 事务记录。')
    no_link(journal);record=c.load(journal)
    identifier=record.get('id','')
    if record.get('format')!=FORMAT or not re.fullmatch('[0-9a-f]{32}',identifier) or record.get('home')!=str(home):raise c.DataError('事务记录不属于当前默认实例。')
    p=paths(home,identifier)
    if journal!=p['journal'] or any(record.get(k)!=str(p[k]) for k in ('stage','backup','quarantine')):raise c.DataError('事务路径不匹配，已停止回退。')
    for path in p.values():no_link(path)
    with locked(home):
        if not p['backup'].is_dir() or tree(p['backup'])!=record['before_tree']:raise c.DataError('原默认目录回退副本缺失或已被修改，不能回退。')
        current=tree(home) if home.exists() else None
        if current is not None and current!=record.get('installed_tree') and not preserve_changes:raise c.DataError('新默认实例已经发生变化。请先备份，或明确选择保留新目录后回退。')
        if p['quarantine'].exists():raise c.DataError('回退保留目录已存在，请先检查，不能覆盖。')
        require_closed()
        if home.exists():
            if tree(home)!=current:raise c.DataError('新默认实例仍在变化，已停止回退。')
            home.rename(p['quarantine'])
        try:p['backup'].rename(home)
        except Exception:
            if not home.exists() and p['quarantine'].exists():p['quarantine'].rename(home)
            raise
        record['phase']='rolled-back';record['rolled_back_at']=c.stamp();atomic_save(journal,record)
        return {'status':'default-rolled-back','target':str(home),'preserved_after_directory':str(p['quarantine']),'transaction':str(journal)}


def main():
    parser=argparse.ArgumentParser(description='Offline default-instance restore with rollback')
    parser.add_argument('command',choices=('preview','restore','rollback'));parser.add_argument('path');parser.add_argument('--profile')
    parser.add_argument('--preserve-changes',action='store_true',help='Keep changed new home in its entirety before restoring old default');parser.add_argument('--confirm-replace',action='store_true');parser.add_argument('--map',action='append',default=[])
    args=parser.parse_args();mappings=[]
    for value in args.map:
        if '=' not in value:parser.error('Mappings require OLD=NEW')
        old,new=value.split('=',1)
        if not old or not Path(new).is_absolute():parser.error('Mappings require absolute destination')
        mappings.append((old,new))
    try:
        if args.command=='preview':result=preview(args.path,args.profile,mappings)
        elif args.command=='restore':result=apply(args.path,args.profile,mappings,args.confirm_replace)
        else:result=rollback(args.path,args.preserve_changes)
        print(json.dumps(result,ensure_ascii=False,indent=2));return 0
    except Exception as error:print('STOP: '+str(error),file=__import__('sys').stderr);return 1


if __name__=='__main__':raise SystemExit(main())
