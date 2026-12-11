"""Single-default-home view repair, with immutable export and whole-home rollback."""
import contextlib
from copy import deepcopy
import hashlib
import json
from qingbai_codex_backup.core import archive as c
from qingbai_codex_backup.core import default_restore as d
from qingbai_codex_backup.system import diagnostics as diag
from qingbai_codex_backup.system.fs_paths import Path


def fingerprint(tree):
    return hashlib.sha256(json.dumps(tree,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def database_payload(path,ignore_display=False):
    """Order-independent digest of schema and every non-display value in state DB."""
    with contextlib.closing(c.ro(path)) as db:
        schema=db.execute("SELECT type,name,tbl_name,sql FROM sqlite_master ORDER BY type,name").fetchall()
        value={'schema':schema,'user_version':db.execute('PRAGMA user_version').fetchone()[0],
               'application_id':db.execute('PRAGMA application_id').fetchone()[0],'tables':{}}
        for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name").fetchall():
            quote=lambda s:'"'+s.replace('"','""')+'"'
            columns=[r[1] for r in db.execute('PRAGMA table_info('+quote(name)+')')]
            if ignore_display and name=='threads':
                columns=[v for v in columns if v not in ('rollout_path','project_id','thread_section_id','section_position')]
            if not columns:raise c.DataError('数据库存在无法安全校验的表，已停止修正。')
            hashes=[]
            for row in db.execute('SELECT '+','.join(map(quote,columns))+' FROM '+quote(name)):
                encoded=json.dumps(row,ensure_ascii=False,default=lambda b:{'binary':b.hex()},separators=(',',':')).encode()
                hashes.append(hashlib.sha256(encoded).hexdigest())
            value['tables'][name]={'columns':columns,'rows':sorted(hashes)}
    return fingerprint(value)


def validate_layout(home):
    c.check_source_layout(home)
    required={'threads':{'id','rollout_path','source','thread_source','archived','project_id','cwd'},
              'projects':{'id','name','metadata','position','created_at_ms','updated_at_ms'},
              'project_roots':{'project_id','position','path'}}
    with contextlib.closing(c.ro(Path(home)/c.STATE)) as db:
        for table,columns in required.items():
            present={r[1] for r in db.execute('PRAGMA table_info('+table+')')}
            if not columns<=present:raise c.DataError('客户端数据结构与修正功能不兼容，原数据未修改。表：'+table)


def preserve_preferences(original,view):
    result=deepcopy(original)
    for key,value in view.items():
        if key==c.SCOPE:
            current=result.setdefault(key,{})
            if not isinstance(current,dict):raise c.DataError('账号视图格式不兼容，已停止修正。')
            current['owner']=value['owner']
        elif key=='electron-persisted-atom-state' or key.startswith('electron-owner-atoms:'):
            current=result.setdefault(key,{})
            if not isinstance(current,dict):raise c.DataError('账号显示设置格式不兼容，已停止修正。')
            for field,setting in value.items():
                if field=='sidebar-custom-sections-v3':
                    buckets=current.setdefault(field,{})
                    if not isinstance(buckets,dict):raise c.DataError('侧栏分组格式不兼容，已停止修正。')
                    buckets.update(deepcopy(setting))
                else:current[field]=deepcopy(setting)
        else:result[key]=deepcopy(value)
    return result


def validate_snapshot(bundle,profile_id,home):
    c.verify(bundle);validate_layout(home)
    manifest=c.load(Path(bundle)/'manifest.json')
    entries=manifest['profiles']
    if len(entries)!=1 or entries[0]['id']!=profile_id or Path(entries[0]['source_home']).resolve()!=Path(home).resolve():
        raise c.DataError('修正仅接受刚从当前默认目录生成的单来源备份，不能使用其他目录的备份。')
    profile=Path(bundle)/'profiles'/profile_id
    for name in (c.STATE,c.HISTORY):
        source=profile/name;current=Path(home)/name
        if source.exists()!=current.exists():raise c.DataError('数据库在备份后发生变化，请重新备份并检查。')
        if source.exists() and database_payload(source)!=database_payload(current):
            raise c.DataError('默认记录在备份后发生变化，请重新备份并检查。')
    expected={v['path'].split('/',2)[2]:v['sha256'] for v in manifest['files'] if v['path'].startswith('profiles/'+profile_id+'/') and v['path'].split('/',2)[2] not in (c.STATE,c.HISTORY)}
    files={p.relative_to(home).as_posix():p for p in c.source_files(Path(home))}
    if set(files)!=set(expected):raise c.DataError('默认文件在备份后发生变化，请重新备份并检查。')
    if any(c.digest(path)!=expected[relative] for relative,path in files.items()):
        raise c.DataError('默认文件内容在备份后发生变化，请重新备份并检查。')


def verify_repaired(profile,target):
    if database_payload(Path(profile)/c.STATE,True)!=database_payload(Path(target)/c.STATE,True):
        raise c.DataError('修正超出了允许的显示字段范围，已停止，原目录尚未替换。')
    for name in (c.HISTORY,'session_index.jsonl'):
        source=Path(profile)/name;dest=Path(target)/name
        if source.exists()!=dest.exists() or (source.exists() and c.digest(source)!=c.digest(dest)):
            raise c.DataError('聊天历史或索引校验不一致，已停止修正。')
    for directory in c.ASSETS:
        def contents(root):
            folder=Path(root)/directory
            return {p.relative_to(folder).as_posix():c.digest(p) for p in folder.rglob('*') if p.is_file()} if folder.exists() else {}
        if contents(profile)!=contents(target):raise c.DataError('聊天原文或附件校验不一致，已停止修正。')
    diag.event('repair.payload_verified',state_non_display_fields=True,history=True,assets=True)


def prepare(output,archives):
    from qingbai_codex_backup.core import workspace as ui
    home=d.verified_home();d.require_closed()
    if not home.is_dir():raise c.DataError('默认目录不存在，请先正常登录默认客户端并退出。')
    output=ui.ensure_output_location(output,[home]);archives=ui.ensure_output_location(archives,[home])
    with d.locked(home):
        validate_layout(home)
        before=d.tree(home)  # Fail closed on any unreadable file; no incomplete repair.
        exported=c.export([home],output)
        archive=ui.pack_backup(output,archives,[home])
        plan=d.preview(output,repair=True)
        validate_snapshot(output,plan['profile'],home)
        if d.tree(home)!=before:raise c.DataError('默认实例在备份检查期间发生变化，请退出客户端后重新检查。')
        d.require_closed()
        plan.update(bundle=str(output),repair_original_fingerprint=fingerprint(before),**archive)
        diag.event('repair.prepared',can_restore=plan['can_restore'],backup=str(output))
        return plan


def apply(prepared,confirm=False):
    if not confirm:raise c.DataError('请先备份检查并明确确认修正默认实例。')
    if prepared.get('mode')!='default-home-repair' or not prepared.get('can_restore'):
        raise c.DataError('修正预览尚未通过，请重新备份并检查。')
    for field in ('repair_original_fingerprint','default_preview_marker','bundle','profile','zip'):
        if not prepared.get(field):raise c.DataError('修正预览不完整，请重新备份并检查。')
    result=d.apply(prepared['bundle'],prepared['profile'],confirm_replace=True,
        expected_preview=prepared['default_preview_marker'],repair=True,expected_original=prepared['repair_original_fingerprint'])
    return {**result,'bundle':prepared['bundle'],'zip':prepared.get('zip'),'reused':prepared.get('reused',False)}


def main(argv=None):
    import argparse
    import sys
    from qingbai_codex_backup.core import workspace as ui
    parser=argparse.ArgumentParser(description='Back up and preview single-default repair before explicit confirmation')
    sub=parser.add_subparsers(dest='command',required=True)
    command=sub.add_parser('prepare',help='Export, pack and validate; does not replace default data')
    command.add_argument('--output',required=True);command.add_argument('--archives',required=True)
    command.add_argument('--plan',required=True,help='New plan JSON file outside live Codex homes')
    command=sub.add_parser('apply',help='Apply an unchanged prepared repair with retained rollback copy')
    command.add_argument('plan');command.add_argument('--confirm-repair',action='store_true')
    args=parser.parse_args(argv)
    diag.configure(version=c.VERSION,settings=ui.settings_file())
    try:
        with diag.operation('repair.'+args.command),contextlib.redirect_stdout(sys.stderr):
            if args.command=='prepare':
                plan_path=ui.ensure_output_location(args.plan,[d.default_home(),*c.discover()])
                d.no_link(plan_path)
                if plan_path.exists():raise c.DataError('修正预览文件已存在，请使用新的文件名。')
                if not plan_path.suffix.lower()=='.json':raise c.DataError('修正预览文件应使用 .json 扩展名。')
                for folder in (args.output,args.archives):
                    if c.within(plan_path,folder) or c.within(folder,plan_path):
                        raise c.DataError('修正预览文件需独立于备份和 ZIP 目录。')
                result=prepare(args.output,args.archives)
                plan_path.parent.mkdir(parents=True,exist_ok=True)
                with plan_path.open('x',encoding='utf-8') as stream:
                    json.dump(result,stream,ensure_ascii=False,indent=2)
                result={**result,'repair_plan_file':str(plan_path)}
            else:
                if not args.confirm_repair:raise c.DataError('实际修正需用户明确确认，再加 --confirm-repair。')
                result=apply(c.load(args.plan),confirm=True)
        print(json.dumps(result,ensure_ascii=False,indent=2));return 0
    except (c.DataError,OSError,ValueError) as error:
        diag.exception('repair.cli_failed',error);print('STOP: '+str(error),file=sys.stderr);return 1


if __name__=='__main__':raise SystemExit(main())
