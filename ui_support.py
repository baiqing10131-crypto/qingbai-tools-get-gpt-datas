"""Local UI settings, source labels, summaries and non-overwriting ZIP reuse."""
import app_time
import json
import os
import uuid
import zipfile
from fs_paths import Path
import codex_data as core


def settings_file():
    return Path(os.environ.get('LOCALAPPDATA', str(Path.home()/'.config')))/'QingbaiCodexBackup'/'settings.json'


def default_workspace():
    return Path.home()/'Documents'/'QingbaiCodexBackups'


def workspace_paths(root):
    root = Path(root).expanduser().resolve()
    return {name:root/name for name in ('backups','archives','unpacked','restored')}


def read_workspace(config):
    config = Path(config)
    if not config.exists():
        return default_workspace()
    try:
        value = core.load(config)
        if isinstance(value,dict) and 'workspace' not in value:return default_workspace()
        root = value.get('workspace') if isinstance(value,dict) else None
        if not isinstance(root,str) or not Path(root).is_absolute():
            raise ValueError('工作目录必须是完整路径')
        return Path(root).resolve()
    except (OSError,ValueError) as error:
        raise core.DataError('工作目录设置无法读取，请重新选择工作目录。原设置已保留。 '+str(error))


def ensure_output_location(path, protected):
    path = Path(path).expanduser().resolve()
    if path == Path(path.anchor):
        raise core.DataError('不能把磁盘根目录作为输出位置，请选择专用文件夹。')
    if any(core.within(path,p) or core.within(p,path) for p in protected):
        raise core.DataError('输出位置与正在使用的 Codex 数据目录重叠，请选择其他位置。')
    return path


def write_workspace(config, root, protected=()):
    root = Path(root).expanduser().resolve()
    if root == Path(root.anchor) or any(core.within(root,p) for p in protected):
        raise core.DataError('工作目录不能放在正在使用的 Codex 数据目录内，也不能是磁盘根目录。')
    for path in workspace_paths(root).values():
        if any(core.within(path,p) for p in protected):
            raise core.DataError('工作子目录不能位于正在使用的 Codex 数据目录内。')
    write_settings(config,{'format':'qingbai-codex-ui-v1','workspace':str(root)},protected)
    return root


def write_settings(config,changes,protected=()):
    config=Path(config)
    ensure_output_location(config,protected)
    if config.is_symlink():raise core.DataError('设置文件不能是符号链接。')
    try:
        value=core.load(config) if config.exists() else {}
        if not isinstance(value,dict):raise ValueError('设置文件应为对象')
    except (OSError,ValueError) as error:
        raise core.DataError('设置文件无法读取，原文件已保留。 '+str(error)) from error
    value.update(changes)
    config.parent.mkdir(parents=True,exist_ok=True)
    stage=config.with_name(config.name+'.partial-'+uuid.uuid4().hex[:8])
    try:
        core.save(stage,value)
        stage.replace(config)
    finally:
        if stage.exists():stage.unlink()


def write_timezone(config,value,protected=()):
    # Validate before creating any file; activate only after the save succeeds.
    offset=app_time.parse(value)
    canonical=f"UTC{'+' if offset>=0 else '-'}{abs(offset)//60:02}:{abs(offset)%60:02}"
    write_settings(config,{'display_timezone':canonical},protected)
    return app_time.configure(canonical)


def new_output(parent, prefix):
    return Path(parent)/(prefix+'-'+app_time.filename_stamp()+'-'+uuid.uuid4().hex[:6])


def source_choices():
    try:homes=core.discover()
    except (OSError,ValueError,TypeError,AttributeError) as error:
        raise core.DataError('本机实例配置不完整，请检查 Cockpit 实例配置。'+str(error))
    names={str((Path.home()/'.codex').resolve()):'默认实例'}
    for directory in ('.antigravity_cockpit','.cockpit_tools'):
        config=Path.home()/directory/'codex_instances.json'
        if not config.exists():continue
        data=core.load(config)
        if not isinstance(data,dict) or not isinstance(data.get('instances',[]),list):
            raise core.DataError('Cockpit 实例配置格式不完整：'+str(config))
        for item in data.get('instances',[]):
            if not isinstance(item,dict):raise core.DataError('Cockpit 实例条目格式不完整：'+str(config))
            value=item.get('userDataDir') or item.get('dataDir') or item.get('data_dir')
            if value:
                names[str(Path(value).expanduser().resolve())]=item.get('name') or 'Cockpit 实例'
    return [{'name':names.get(str(p),'Codex 实例'),'path':str(p)} for p in homes]


def backup_manifest(bundle):
    m=core.load(Path(bundle)/'manifest.json')
    if not isinstance(m,dict) or m.get('format')!=core.FORMAT or m.get('status')!='complete':
        raise core.DataError('请选择已导出或已解包的完整备份目录，里面应有 manifest.json。')
    return m


def checked_bundle(bundle):
    import diagnostics as diag
    diag.event('backup.verification_started',bundle=str(bundle))
    checks=core.verify(bundle)
    history=core.deep_verify(bundle)
    diag.event('backup.verification_completed',bundle=str(bundle))
    return {'bundle':str(bundle),'checksums':checks,'history':history}


def open_backup(archive,output):
    import diagnostics as diag
    diag.event('archive.selected',archive=str(archive),output=str(output))
    result=core.unpack(archive,output)
    return {**result,**checked_bundle(result['bundle']),'backup_archive_path':str(Path(archive).resolve()),'backup_data_directory':str(Path(result['bundle']).resolve()),'backup_directory_kind':'unpacked'}


def pack_backup(bundle, archives, protected=(), force=False):
    """Serialize pack attempts for this snapshot; reuse only fully verified ZIPs."""
    bundle=Path(bundle).resolve();archives=ensure_output_location(archives,protected)
    if core.within(archives,bundle) or core.within(bundle,archives):
        raise core.DataError('ZIP 保存目录必须与备份数据目录分开。')
    core.verify(bundle)
    manifest=(bundle/'manifest.json').read_bytes()
    import hashlib
    identity=hashlib.sha256(manifest).hexdigest()
    archives.mkdir(parents=True,exist_ok=True)
    lock=archives/('.pack-'+identity+'.lock')
    try:
        stream=lock.open('x',encoding='utf-8')
    except FileExistsError:
        raise core.DataError('这份备份已有打包任务，或上次打包意外中断留下锁文件。请先确认没有打包任务；不要连续点击。锁文件：'+str(lock))
    try:
        with stream:stream.write(str(os.getpid()))
        if not force:
            roots=list(dict.fromkeys((archives,bundle.parent)))
            for folder in roots:
                for archive in sorted(folder.glob('*.zip'),reverse=True):
                    try:
                        with zipfile.ZipFile(archive) as z:
                            matches=z.read('manifest.json')==manifest
                    except (OSError,ValueError,KeyError,zipfile.BadZipFile):
                        continue
                    if not matches:continue
                    core.emit('Checking existing ZIP: '+str(archive))
                    checks=core.verify_zip(archive)
                    checksum=core.digest(archive)
                    sidecar=archive.with_name(archive.name+'.sha256')
                    if not sidecar.is_file():
                        raise core.DataError('找到已有 ZIP，但缺少同名 .sha256 文件。请保留原文件，使用“另打包一份”。路径：'+str(archive))
                    words=sidecar.read_text('utf-8-sig').split()
                    if not words or words[0].lower()!=checksum:
                        raise core.DataError('已有 ZIP 的校验文件不匹配，请保留原文件，检查后使用“另打包一份”。路径：'+str(archive))
                    return {'zip':str(archive),'bytes':archive.stat().st_size,'sha256':checksum,'zip_checks':checks,'reused':True}
        output=new_output(archives,bundle.name)
        output=output.with_name(output.name+'.zip')
        return {**core.pack(bundle,output),'reused':False}
    finally:
        lock.unlink(missing_ok=True)


def size_text(value):
    value=float(value)
    for unit in ('B','KB','MB','GB','TB'):
        if value<1024 or unit=='TB':return f'{value:,.1f} {unit}'
        value/=1024


def cleanup_inventory(workspace,home,archive='',protected=()):
    """List known storage locations only; never read payloads, create or delete files."""
    import re
    home=Path(home).resolve();paths=workspace_paths(workspace);items=[]
    protected=[home,*[Path(p).resolve() for p in protected]]
    def add(kind,path,advice,guard=False):
        path=Path(path)
        if guard and any(core.within(path,p) or core.within(p,path) for p in protected):
            advice='与本机实例数据目录重叠，请勿整体清理；先确认实例和具体文件。'
        try:state='存在' if path.exists() else '未生成或已移走'
        except OSError:state='无法读取，先保留'
        items.append({'kind':kind,'path':str(path),'state':state,'advice':advice})
    add('默认正式数据',home,'当前默认实例使用；禁止清理。')
    for name,kind,advice in [
        ('archives','ZIP 与校验文件','至少保留一份完整 ZIP 和同名 .sha256，最好另存一份到其他磁盘；可清理确认重复或不再需要的旧版本。'),
        ('backups','导出备份目录','确认已有完整 ZIP、恢复显示正常后，可清理不再需要的导出副本；未打包的唯一备份须保留。'),
        ('unpacked','ZIP 解包副本','确认恢复正常，且不再用于预览、恢复或作为实例使用后，可清理解包副本。'),
        ('restored','新目录恢复副本','可能仍被 Cockpit 或其他启动方式当作实例使用；确认已停用且无独有聊天后才清理。')]:
        add(kind,paths[name],advice,guard=True)
    if archive:
        add('本次备份 ZIP',Path(archive),'至少保留一份 ZIP 和同名 .sha256。这里仅显示本次使用的文件，不表示整个桌面文件夹可删除。',guard=True)
    pattern=re.compile(re.escape(home.name)+r'\.qingbai-(before|after|stage|transaction)-([0-9a-f]{32})$')
    try:entries=sorted(home.parent.iterdir())
    except OSError:
        items.append({'kind':'回退副本检查','path':str(home.parent),'state':'无法列出','advice':'无法确认旧目录和事务记录，请保留并手动核对。'})
        return items
    for path in entries:
        match=pattern.fullmatch(path.name)
        if not match:continue
        kind,identifier=match.groups();transaction=home.with_name(home.name+'.qingbai-transaction-'+identifier)
        before=home.with_name(home.name+'.qingbai-before-'+identifier)
        if kind=='before':
            advice='完整原默认目录，建议确认稳定使用后再考虑清理；失去它就不能用对应事务回退。配套事务：'+transaction.name
            title='原默认目录回退副本'
        elif kind=='transaction':
            advice='用于对应旧目录的回退；保留旧目录时必须同时保留此记录。配套原目录：'+before.name
            title='配套事务记录'
        elif kind=='after':
            advice='回退前保留的新目录，可能包含新增聊天；核对并备份独有记录后再考虑清理。'
            title='回退后另存的新目录'
        else:
            advice='可能来自尚未完成或失败的迁移，需先确认事务状态；暂不建议清理。配套事务：'+transaction.name
            title='迁移暂存副本'
        add(title,path,advice)
    return items


def backup_location_lines(result):
    lines=[]
    if result.get('source_home'):lines.append('原始数据来源（备份时）：'+str(result['source_home']))
    if 'backup_archive_path' in result:
        lines.append('备份 ZIP：'+(result['backup_archive_path'] or '未记录（当前直接使用备份数据目录）'))
    if result.get('backup_data_directory'):
        title='解包目录' if result.get('backup_directory_kind')=='unpacked' else '备份数据目录'
        lines.append(title+'：'+result['backup_data_directory'])
    if result.get('target'):lines.append('恢复目标：'+result['target'])
    return lines


def friendly_result(label,result):
    if isinstance(result,dict) and result.get('status') in ('clients-closed','clients-still-running'):
        closed=result['status']=='clients-closed'
        lines=['相关客户端已退出，可以重新备份检查。' if closed else '仍有客户端进程未退出，继续修正前需要处理。']
        if result.get('forced'):lines.append(f"已强制结束 {len(result.get('terminated',[]))} 个已确认的进程。")
        else:lines.append('已请求正常退出，尚未执行强制结束。')
        for item in result.get('remaining',[]):lines.append(f"仍在运行：{item['name']}（PID {item['pid']}）")
        for item in result.get('blocked',[])+result.get('force_errors',[]):lines.append(f"{item['name']}（PID {item['pid']}）：{item['reason']}")
        if result.get('skipped'):lines.append('已经退出或身份发生变化的进程已跳过；新启动的进程需重新检查确认。')
        lines.append('ChatGPT Chrome native host 浏览器连接辅助进程无需结束，已排除处理。')
        lines.append('退出操作不会自动开始修正或恢复。')
        return '\n'.join(lines)
    lines=[label+'完成。']
    def profiles(items):
        for index,p in enumerate(items,1):
            scan=p.get('scan',p)
            lines.extend([f'来源 {index}：'+str(p.get('source_home',scan.get('home',''))),
                          f"项目 {scan.get('projects','—')} 个；主要聊天 {scan.get('main_chats','—')} 条（其中归档 {scan.get('main_archived','—')} 条）；内部会话 {scan.get('internal_threads','—')} 条。"])
    if isinstance(result,list):
        profiles(result)
        lines.append('归档包含在主要聊天中；多个来源的记录可能重复，不作为去重后的聊天总数。')
        return '\n'.join(lines)
    if not isinstance(result,dict):return '\n'.join(lines)
    if 'profiles' in result:profiles(result['profiles'])
    if 'backup_archive_path' in result:lines.extend(backup_location_lines(result))
    for key,label in (('backup_created_at','备份时间'),('completed_at','完成时间'),('verified_at','校验时间')):
        if result.get(key):lines.append(label+'：'+app_time.format_timestamp(result[key]))
    if 'files' in result:lines.append('文件数：'+str(result['files']))
    if 'bytes' in result:lines.append('数据大小：'+size_text(result['bytes']))
    if 'bundle' in result and 'backup_archive_path' not in result:lines.append('备份数据目录：'+result['bundle'])
    if 'zip' in result:
        lines.extend(['已校验并使用已有压缩包，没有重复生成。' if result.get('reused') else '已生成一个 ZIP 和一个 .sha256 校验文件。',
                      'ZIP：'+result['zip'],'校验文件：'+result['zip']+'.sha256','修正前的备份已保留在上述位置。' if result.get('mode')=='default-home-repair' else '下一步：把 ZIP、校验文件和工具便携包带到目标电脑。'])
    if 'checksums' in result:lines.append('文件校验和完整历史链校验均已通过。')
    if result.get('mode')=='default-home-replacement':
        lines.extend(['恢复方式：迁入默认实例。',result.get('default_notice',''),f"原默认目录中有 {result.get('target_only_threads',0)} 个备份未包含的注册会话；不会自动合并，原内容完整留在回退副本中。"])
        lines.extend(result.get('default_blockers',[]))
        old=result.get('default_statistics')
        if old:lines.append(f"原默认目录：项目 {old['projects']} 个，主要聊天 {old['main_chats']} 条（归档 {old['main_archived']} 条）。")
        if result.get('running_clients'):lines.append('仍在运行：'+', '.join(result['running_clients'])+'。请完全退出后重新预览。')
    if result.get('unverified_old_assets'):
        lines.append(f"旧目录有 {len(result['unverified_old_assets'])} 项附件或生成文件无法逐文件校验，已随整个旧目录原样保留在回退副本；未修改权限。新恢复数据仍已完整校验。")
    if result.get('mode')=='default-home-repair':
        lines.extend([result.get('default_notice',''),'单目录修正：只重建当前默认实例的账号视图、项目及分组关联，不合并其他目录。'])
        lines.extend(result.get('default_blockers',[]))
        if result.get('running_clients'):lines.append('请完全退出客户端和 Cockpit 后重新备份检查。')
        if result.get('repair_original_fingerprint'):lines.append('备份与默认目录一致性检查已通过。核对上方统计后，点击“确认修正默认实例”。')
    if result.get('repair_payload_verified'):lines.append('聊天正文、附件、历史库及数据库非显示字段校验通过；登录、模型配置和其他本地设置保留。')
    if result.get('status') in ('default-restored','default-repaired'):
        if result.get('preserved_external_skill_links'):lines.append(f"已保留 {result['preserved_external_skill_links']} 个外部技能目录引用；没有复制或改动外部技能库。")
        lines.extend(['默认实例修正完成。请从开始菜单直接打开官方客户端。' if result.get('status')=='default-repaired' else '默认实例迁移完成。请从开始菜单直接打开官方客户端，不要从 Cockpit 启动。','原默认目录回退副本：'+result['rollback_backup'],'事务记录（回退时选择）：'+result['transaction'],
                      '清理提示：原默认目录与事务记录配套保留。确认客户端显示正常并稳定使用后再考虑清理；至少保留一份备份 ZIP 和校验文件。详见“备份与清理说明”。'])
    if result.get('status')=='default-rolled-back':lines.extend(['已还原原默认实例。','迁移后的目录已另行保留：'+result['preserved_after_directory']])
    if 'can_restore' in result:
        lines.extend([('修正副本已通过校验。' if result.get('status')=='default-repaired' else '恢复副本已通过校验。' if result.get('status')=='ready-for-isolated-app-test' else '检查通过，可以确认修正。' if result.get('mode')=='default-home-repair' else '可以恢复。') if result['can_restore'] else '暂不能恢复，请处理下列提示。',
                      f"项目：{result.get('projects',0)} 个；已确认项目归属的会话：{result.get('assigned_threads',0)} 条。",
                      *([] if 'backup_archive_path' in result else backup_location_lines(result))])
        stats=result.get('conversation_statistics')
        if stats is not None:
            lines.extend([f"主要聊天：{stats['main_chats']} 条（未归档 {stats['main_active']} 条，已归档 {stats['main_archived']} 条）。",
                          f"内部会话：{stats['internal_threads']} 条；全部注册会话：{stats['threads']} 条。",
                          '归档包含在主要聊天中；内部会话不等于用户对话，项目归属数也不是全部对话数。'])
        if 'backup_files' in result:lines.append(f"本来源备份文件：{result['backup_files']} 个，{size_text(result['backup_bytes'])}。")
        if result.get('statistics_verified'):lines.append(f"恢复后项目与会话数量核对通过；恢复内容文件 {result['restored_files']} 个，{size_text(result['restored_bytes'])}（不含恢复报告）。")
        account=result.get('account_state',{})
        lines.append('账号视图：'+('已识别。' if account.get('ready') else account.get('message','尚未识别。')))
        unresolved=result.get('unresolved_assignment_conflicts',[])
        resolved=result.get('resolved_assignment_conflicts',[])
        if resolved:lines.append(f'已根据保存的分组与工作区证据确认 {len(resolved)} 处项目归属。')
        if unresolved:
            lines.append(f'仍有 {len(unresolved)} 处项目归属无法唯一确认，已禁止恢复。')
            for item in unresolved[:10]:lines.append('涉及项目：'+' / '.join(item.get('candidate_project_names',[])))
        if result.get('sidebar_sections'):
            lines.append(f"侧栏分组：{result['sidebar_sections']} 个；已确认的成员：{result.get('sidebar_items',0)} 项。")
        if result.get('sidebar_account_ready') is False:lines.append(result.get('sidebar_message','尚未识别侧栏账号标记。'))
        if result.get('unresolved_sidebar_conflicts'):lines.append('侧栏分组成员关系有冲突，暂不恢复；详细记录见原始详情。')
        if result.get('sidebar_unavailable_items'):lines.append(f"另有 {len(result['sidebar_unavailable_items'])} 项不在所选本地备份范围内（例如云端内容或远程记录），未登记为已恢复成员；原始备份保留其引用。")
        if result.get('cloud_backed_projects_as_local_copies'):lines.append('含原云端关联的项目将恢复为本地副本，不迁移云端账号关系。')
    if result.get('status')=='ready-for-isolated-app-test':
        lines.extend(['副本恢复与数据校验完成。下一步在 Cockpit 添加实例：',
                      '① 初始化方式：使用已存在目录。','② 实例目录：'+result['target'],
                      '③ 选择与账号视图一致的个人账号，关闭自动同步。','④ 从该实例打开 Codex，核对项目与聊天；保留原数据和备份。',
                      '清理提示：此恢复目录可能仍被作为实例使用，停用并确认无独有记录前不要删除。位置与说明见“备份与清理说明”。'])
    return '\n'.join(lines)


def friendly_error(error):
    text=str(error)
    translations=(
        ('Restore target must not exist','恢复目录已经存在，请换一个尚不存在的新目录名。'),
        ('Live/source Codex homes','恢复位置与正在使用的实例或来源目录重叠，请选择其他新目录。'),
        ('Restore target must be separate','恢复目录必须与备份目录分开。'),
        ('Export needs a new directory','备份位置已存在或与来源重叠，请选择其他工作目录。'),
        ('No Codex source homes','没有发现可备份的数据目录，请手动添加或重新发现。'),
        ('Unrecognized database version','Codex 数据库结构与工具不兼容，已停止，需先检查适配。'),
        ('Source kept changing','来源数据在备份期间持续变化，请退出相关 Codex 实例后重新导出。'),
        ('Checksum mismatch','备份文件校验未通过，请保留原备份并查看原始详情中的文件路径。'),
        ('ZIP checksum mismatch','ZIP 内的文件校验未通过，请保留原文件并查看原始详情。'),
        ('Unsupported or incomplete','备份格式不受支持或备份尚未完成，请选择完整的数据备份。'),
        ('Invalid bundle','所选目录不是完整的数据备份，请选择含 manifest.json 的备份目录。'),
        ('ZIP manifest is missing','所选 ZIP 没有数据备份清单，请确认没有误选工具便携包。'),
        ('Extraction target must not exist','解包目录已存在，请重新选择备份并解包。'),
    )
    for prefix,message in translations:
        if text.startswith(prefix):return message
    if isinstance(error,FileNotFoundError):return '找不到所需的文件或目录：'+str(error.filename or '请查看原始详情中的路径。')
    if isinstance(error,PermissionError):return '无法访问文件或目录，请检查文件权限和是否被其他程序占用。路径：'+str(error.filename or '见原始详情。')
    if isinstance(error,zipfile.BadZipFile):return 'ZIP 无法读取或内容损坏，请重新核对并复制数据 ZIP。原文件已保留。'
    if any('\u4e00'<=ch<='\u9fff' for ch in text):return text
    return '操作未完成，原始数据未被替换。请在“原始详情”查看具体错误，确认备份完整及磁盘空间足够后重试。'
