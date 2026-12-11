"""Local, rotating structured diagnostics. Never serialize credentials or chat data."""
import contextlib
import contextvars
from qingbai_codex_backup.system import app_time
import json
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import platform
import re
import sys
import time
import traceback
import uuid

_logger=logging.getLogger('qingbai.backup.diagnostics')
_logger.propagate=False
_logger.addHandler(logging.NullHandler())
_operation=contextvars.ContextVar('qingbai_operation',default=None)
_session=None
_path=None
_private=re.compile(r'(?i)(authorization|authentication|credential|password|passwd|api[_-]?key|access[_-]?token|refresh[_-]?token|secret|cookie|private[_-]?key|chat[_-]?body|prompt)')


def clean(value):
    if isinstance(value,dict):
        return {str(k):'[redacted]' if _private.search(str(k)) else clean(v) for k,v in value.items()}
    if isinstance(value,(list,tuple)):return [clean(v) for v in value]
    if isinstance(value,str):
        value=re.sub(r'(?i)\bBearer\s+[^\s,;\"\']+','Bearer [redacted]',value)
        value=re.sub(r'\bsk-[A-Za-z0-9_-]+','[redacted]',value)
        value=re.sub(r'''(?i)((?:password|passwd|api[_-]?key|access[_-]?token|refresh[_-]?token|secret)["']?\s*[=:]\s*["']?)[^\s,;"']+''',r'\1[redacted]',value)
        value=re.sub(r'(?i)(\b[a-z][a-z0-9+.-]*://)[^\s/@]+:[^\s/@]+@',r'\1[redacted]@',value)
        return value
    if value is None or isinstance(value,(bool,int,float)):return value
    return clean(str(value))


def configure(directory=None,version=None,settings=None):
    global _session,_path
    warning=None
    if settings is not None:
        try:app_time.read_setting(settings)
        except (OSError,ValueError) as error:warning=str(error)
    directory=Path(directory) if directory is not None else Path(os.environ.get('LOCALAPPDATA',Path.home()/'.config'))/'QingbaiCodexBackup'/'logs'
    directory.mkdir(parents=True,exist_ok=True)
    _session=uuid.uuid4().hex
    _path=directory/('session-'+app_time.filename_stamp()+'-'+_session[:8]+'.log')
    for handler in _logger.handlers[:]:
        _logger.removeHandler(handler);handler.close()
    handler=RotatingFileHandler(_path,maxBytes=4*1024*1024,backupCount=3,encoding='utf-8',delay=False)
    handler.setFormatter(logging.Formatter('%(message)s'))
    _logger.addHandler(handler);_logger.setLevel(logging.INFO)
    event('session.started',tool_version=version,python=sys.version.split()[0],platform=platform.platform(),pid=os.getpid(),app_directory=str(Path(__file__).resolve().parents[2]))
    if warning:event('settings.timezone_invalid',message=warning,using=app_time.name())
    return _path


def log_path():return _path


def close():
    for handler in _logger.handlers[:]:
        _logger.removeHandler(handler);handler.close()
    _logger.addHandler(logging.NullHandler())


def event(name,**fields):
    value={'time':app_time.stamp(),'session':_session,'operation':_operation.get(),'event':name,**clean(fields)}
    _logger.info(json.dumps(value,ensure_ascii=False,default=str))


def exception(name,error):
    # format_exception contains no frame locals, request bodies or DB rows.
    event(name,error_type=type(error).__name__,message=str(error),traceback=''.join(traceback.format_exception(error)))


@contextlib.contextmanager
def operation(label,**fields):
    token=_operation.set(uuid.uuid4().hex);started=time.monotonic()
    event('operation.started',label=label,**fields)
    try:
        yield
    except BaseException as error:
        exception('operation.failed',error);raise
    else:
        event('operation.completed',elapsed_seconds=round(time.monotonic()-started,3))
    finally:
        _operation.reset(token)


def runtime_context(home=None):
    default=Path.home()/'.codex';effective=Path(os.environ.get('CODEX_HOME',default)).expanduser()
    result={'default_home':str(default),'process_home':str(effective),'selected_home':str(home) if home else None,'registered_home':None}
    if os.name=='nt':
        try:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,r'SOFTWARE\OpenAI\Codex\WindowsSandboxService') as key:
                registration=json.loads(winreg.QueryValueEx(key,'ProvisionedInstallation')[0])
            result['registered_home']=registration.get('codex_home')
        except FileNotFoundError:result['registration_status']='missing'
        except (OSError,ValueError,TypeError,AttributeError) as error:result['registration_status']=type(error).__name__
    selected=Path(home) if home else effective
    try:
        import tomllib
        config=selected/'config.toml'
        if config.is_file():
            settings=tomllib.loads(config.read_text(encoding='utf-8-sig'))
            result['configured_windows_sandbox']=settings.get('windows',{}).get('sandbox')
            result['prefer_mxc']=settings.get('features',{}).get('prefer_mxc')
            result['config_modified_ns']=config.stat().st_mtime_ns
    except (OSError,ValueError,TypeError,AttributeError) as error:result['config_status']=type(error).__name__
    if result['registered_home']:
        from qingbai_codex_backup.system.fs_paths import display_path
        result['registered_home_matches_process']=os.path.normcase(os.path.abspath(display_path(result['registered_home'])))==os.path.normcase(os.path.abspath(effective))
    try:
        folder=effective/'.sandbox'
        latest=max(folder.glob('sandbox*.log'),key=lambda path:path.stat().st_mtime_ns,default=None)
        if latest is not None:
            with latest.open('rb') as stream:
                stream.seek(max(0,latest.stat().st_size-65536));tail=stream.read().decode('utf-8',errors='replace')
            matches=re.findall(r'^(.{0,100}Windows sandbox selection: (mxc|elevated|unelevated))\s*$',tail,re.MULTILINE)
            if matches:result['last_observed_sandbox']=matches[-1][1];result['sandbox_observation']=matches[-1][0]
            result['sandbox_log']=str(latest)
    except OSError as error:result['sandbox_log_status']=type(error).__name__
    # A path difference alone does not prove that an active sandbox is broken.
    event('instance.context',**result)
    return result


def result_summary(result):
    if isinstance(result,list):return {'sources':len(result)}
    if not isinstance(result,dict):return {'result_type':type(result).__name__}
    keys=('status','mode','target','bundle','zip','bytes','files','profile','source_home','can_restore','transaction','rollback_backup','statistics_verified','restored_files','restored_bytes','reused','backup_files','backup_bytes','conversation_statistics','preserved_links','preserved_external_skill_links')
    return {k:result[k] for k in keys if k in result}
