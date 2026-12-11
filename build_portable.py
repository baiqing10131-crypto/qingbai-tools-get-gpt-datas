"""Build an offline Windows x64 distribution from an installed CPython 3.14.
No downloads, pip, registry, system PATH or Codex data changes.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import struct
import sys
import uuid
import zipfile

BASE=Path(__file__).resolve().parent
EXCLUDE={'site-packages','__pycache__','ensurepip','idlelib','test','tests','turtledemo',
         'venv','sitecustomize.py','usercustomize.py'}
RUNTIME_FILES=('python.exe','pythonw.exe','python3.dll','python314.dll','vcruntime140.dll','vcruntime140_1.dll','LICENSE.txt')
APP_FILES=('process_control.py','local_repair.py','app_time.py','diagnostics.py','preserved_tree.py','default_restore.py','app_icon.py','app.ico','sidebar_state.py','ui_support.py','fs_paths.py','codex_data.py','gui.py','portable_start.py','启动工具.cmd','命令行.cmd',
           'LICENSE','README.md','操作步骤.md','THIRD_PARTY_NOTICES.md','AGENTS.md','.gitignore')

def sha(path):
    h=hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda:f.read(4*1024*1024),b''):h.update(block)
    return h.hexdigest()

def ignore(directory,names):
    return [name for name in names if name in EXCLUDE or name.endswith(('.pyc','.pyo','.pth'))]

def make_runtime(python_root):
    target=BASE/'runtime'
    if target.exists():raise RuntimeError('Runtime already exists; refusing to overwrite it')
    if sys.version_info[:2]!=(3,14) or sys.platform!='win32' or struct.calcsize('P')!=8:
        raise RuntimeError('Build with Windows x64 CPython 3.14')
    if python_root.resolve()!=Path(sys.base_prefix).resolve():
        raise RuntimeError('Use the intended installed Python to run this builder')
    stage=BASE/('runtime.partial-'+uuid.uuid4().hex[:8]);stage.mkdir()
    for name in RUNTIME_FILES:
        shutil.copyfile(python_root/name,stage/name)
    shutil.copytree(python_root/'Lib',stage/'Lib',ignore=ignore)
    (stage/'DLLs').mkdir()
    for path in (python_root/'DLLs').iterdir():
        if path.suffix.lower() in ('.dll','.pyd') and not path.name.startswith(('_test','_ctypes_test')):
            shutil.copyfile(path,stage/'DLLs'/path.name)
    shutil.copytree(python_root/'tcl',stage/'tcl',ignore=ignore)
    # A private import path, without site initialization or user/system packages.
    (stage/'python314._pth').write_text('.\nLib\nDLLs\n..\n',encoding='ascii')
    record={'python':sys.version,'platform':platform.platform(),'architecture':'Windows x64',
            'isolated':True,'site_packages_included':False,'downloaded_packages':False,
            'files':[]}
    for path in sorted(stage.rglob('*')):
        if path.is_file():record['files'].append({'path':path.relative_to(stage).as_posix(),'bytes':path.stat().st_size,'sha256':sha(path)})
    (stage/'runtime-manifest.json').write_text(json.dumps(record,indent=2)+'\n',encoding='utf-8')
    stage.rename(target)
    print('Private runtime ready:',target,flush=True)

def make_package(output):
    runtime=BASE/'runtime'
    if not (runtime/'python.exe').is_file():raise RuntimeError('Build the private runtime first')
    if output.exists():raise RuntimeError('Package output already exists; refusing overwrite')
    if not output.resolve().is_relative_to(BASE):raise RuntimeError('Package output must be within this project')
    stage=output.with_name(output.name+'.partial-'+uuid.uuid4().hex[:8]);stage.mkdir(parents=True)
    for name in APP_FILES:shutil.copyfile(BASE/name,stage/name)
    for directory in ('runtime','tests','third_party_licenses','.agents'):
        shutil.copytree(BASE/directory,stage/directory,ignore=lambda d,n:[x for x in n if x=='__pycache__'])
    files=[]
    for path in sorted(stage.rglob('*')):
        if path.is_file():files.append({'path':path.relative_to(stage).as_posix(),'bytes':path.stat().st_size,'sha256':sha(path)})
    manifest={'format':'qingbai-codex-portable-v1','architecture':'Windows x64','requires_system_python':False,
              'includes_user_data':False,'files':files}
    (stage/'portable-manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    stage.rename(output)
    archive=output.with_name(output.name+'.zip')
    if archive.exists():raise RuntimeError('ZIP output already exists')
    with zipfile.ZipFile(archive,'x',zipfile.ZIP_DEFLATED,compresslevel=6) as z:
        for path in sorted(output.rglob('*')):
            if path.is_file():z.write(path,output.name+'/'+path.relative_to(output).as_posix())
    with zipfile.ZipFile(archive) as z:
        if z.testzip() is not None:raise RuntimeError('ZIP integrity check failed')
    with archive.with_name(archive.name+'.sha256').open('x',encoding='utf-8') as f:f.write(sha(archive)+'  '+archive.name+'\n')
    print(json.dumps({'package':str(output),'zip':str(archive),'zip_bytes':archive.stat().st_size,
                      'files':len(files),'unpacked_bytes':sum(f['bytes'] for f in files)},ensure_ascii=False,indent=2))

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--runtime-from',type=Path)
    p.add_argument('--package',type=Path)
    a=p.parse_args()
    if a.runtime_from:make_runtime(a.runtime_from)
    if a.package:make_package(a.package.resolve())
