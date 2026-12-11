"""Snapshot and copy retained local settings without following directory links."""
import os
import stat
from qingbai_codex_backup.system.fs_paths import Path, display_path
from qingbai_codex_backup.core import archive as c
from qingbai_codex_backup.system import diagnostics as diag
def linked(path):
    try:
        value=Path(path).lstat()
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(value.st_mode) or bool(getattr(value,'st_file_attributes',0)&0x400)


def no_link(path):
    path=Path(path)
    for item in (path,*path.parents):
        if linked(item):
            raise c.DataError('操作目录及其上层不能是链接或目录联接：'+str(item))


def link_info(path,root,logical_root,managed):
    relative=path.relative_to(root)
    if managed(relative.parts[0]):
        raise c.DataError('聊天数据目录不支持链接，已停止迁移：'+str(path))
    if path.is_junction():
        kind='junction'
    elif path.is_symlink():
        kind='symlink'
    else:
        raise c.DataError('不支持的重解析点类型，已停止迁移：'+str(path))
    raw=display_path(os.readlink(path))
    target=Path(raw)
    absolute=Path(os.path.normpath(str(target if target.is_absolute() else logical_root/relative.parent/target)))
    try:
        target_relative=absolute.relative_to(logical_root)
    except ValueError:
        # Only preserve existing directory references in the target's skills.
        # Never stat, enumerate, hash or copy the external target.
        directory=kind=='junction' or bool(getattr(path.lstat(),'st_file_attributes',0)&0x10)
        if relative.parts[0]=='skills' and target.is_absolute() and directory:
            return {'kind':kind,'target':raw,'directory':True,'external':True}
        raise c.DataError('链接指向实例外部，已停止迁移：'+str(path)) from None
    if not target_relative.parts or managed(target_relative.parts[0]):
        raise c.DataError('链接指向实例根目录或聊天数据，已停止迁移：'+str(path))
    if relative==target_relative or relative.is_relative_to(target_relative):
        raise c.DataError('链接形成目录循环，已停止迁移：'+str(path))
    physical=root/target_relative
    no_link(physical)
    if not physical.exists() or not (physical.is_dir() or physical.is_file()):
        raise c.DataError('链接目标不存在或类型不受支持：'+str(path))
    if kind=='junction' and not physical.is_dir():
        raise c.DataError('目录联接的目标不是目录：'+str(path))
    return {'kind':kind,'target':raw,'relative_target':target_relative.as_posix(),'directory':physical.is_dir()}


def check_cycles(links):
    active=set();done=set()
    def visit(name):
        if name in active:
            raise c.DataError('保留目录中的链接存在循环，已停止迁移：'+name)
        if name in done:return
        active.add(name)
        item=links[name]
        if item['directory'] and not item.get('external'):
            target=Path(item['relative_target'])
            for other in links:
                if Path(other).is_relative_to(target):visit(other)
        active.remove(name);done.add(name)
    for name in links:visit(name)


def snapshot(path,managed,logical_root=None,allow_opaque_managed=False):
    root=Path(path);no_link(root)
    logical=Path(logical_root) if logical_root is not None else root
    result={'dirs':[],'files':{}};links={};opaque={}
    def remember_denied(item):
        relative=item.relative_to(root)
        # Only original asset payloads are retained by whole-directory rename.
        # Credentials/settings and incoming restored data must remain fully readable.
        if not allow_opaque_managed or not relative.parts or relative.parts[0] not in c.ASSETS:
            return False
        value=item.lstat()
        if linked(item) or not (stat.S_ISDIR(value.st_mode) or stat.S_ISREG(value.st_mode)):
            raise c.DataError('无法读取的旧数据不是普通文件或目录，已停止：'+str(item))
        opaque[relative.as_posix()]={'mode':value.st_mode,'device':value.st_dev,'inode':value.st_ino,
            'bytes':value.st_size,'mtime_ns':value.st_mtime_ns,'attributes':getattr(value,'st_file_attributes',0)}
        diag.event('tree.old_asset_unreadable',path=str(item),action='retained intact; no ACL changes or payload verification')
        return True
    def walk(directory):
        try:items=sorted(directory.iterdir())
        except PermissionError:
            if remember_denied(directory):return
            raise
        for item in items:
            relative=item.relative_to(root).as_posix()
            if linked(item):
                info=link_info(item,root,logical,managed)
                if info!=link_info(item,root,logical,managed):
                    raise c.DataError('链接在检查期间发生变化：'+str(item))
                links[relative]=info
            elif item.is_dir():
                result['dirs'].append(relative);walk(item)
            elif item.is_file():
                before=item.stat()
                try:checksum=c.digest(item)
                except PermissionError:
                    if remember_denied(item):continue
                    raise
                after=item.stat()
                if linked(item) or (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):
                    raise c.DataError('目录中的文件仍在变化，请退出客户端后重试。')
                result['files'][relative]={'bytes':after.st_size,'sha256':checksum}
            else:
                raise c.DataError('存在不支持的文件类型：'+str(item))
    walk(root);check_cycles(links)
    # Keep old link-free transaction records comparable for rollback.
    if links:result['links']=links
    if opaque:result['opaque_managed']=opaque
    diag.event('tree.checked',path=str(root),logical_root=str(logical),files=len(result['files']),directories=len(result['dirs']),links=len(links),unverified_old_assets=len(opaque))
    return result


def copy_retained(home,stage,baseline,managed):
    home,stage=Path(home),Path(stage)
    for relative in baseline['dirs']:
        if not managed(Path(relative).parts[0]):
            no_link(home/relative);(stage/relative).mkdir(parents=True,exist_ok=True)
    copied=0
    for relative in baseline['files']:
        if not managed(Path(relative).parts[0]):
            no_link(home/relative);c.stable_copy(home/relative,stage/relative);copied+=1
    for relative,info in baseline.get('links',{}).items():
        if link_info(home/relative,home,home,managed)!=info:
            raise c.DataError('链接在准备期间发生变化，尚未切换：'+relative)
        destination=stage/relative;destination.parent.mkdir(parents=True,exist_ok=True)
        if info['kind']=='junction':
            import _winapi
            # CreateJunction adds the extended prefix to its target internally.
            target=info['target'] if info.get('external') else str(home/info['relative_target'])
            _winapi.CreateJunction(target,os.fspath(destination))
        else:
            os.symlink(info['target'],destination,target_is_directory=info['directory'])
        diag.event('link.preserved',path=relative,kind=info['kind'],target=info.get('relative_target',info['target']),external=info.get('external',False))
    diag.event('settings.copied',files=copied,links=len(baseline.get('links',{})))
