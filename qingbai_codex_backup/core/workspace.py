"""Workspace settings, source discovery and verified backup workflows shared by CLI and GUI."""
import os
import uuid
import zipfile
from qingbai_codex_backup.system import app_time
from qingbai_codex_backup.system.fs_paths import Path
from qingbai_codex_backup.core import archive as core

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
    from qingbai_codex_backup.system import diagnostics as diag
    diag.event('backup.verification_started',bundle=str(bundle))
    checks=core.verify(bundle)
    history=core.deep_verify(bundle)
    diag.event('backup.verification_completed',bundle=str(bundle))
    return {'bundle':str(bundle),'checksums':checks,'history':history}


def open_backup(archive,output):
    from qingbai_codex_backup.system import diagnostics as diag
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
