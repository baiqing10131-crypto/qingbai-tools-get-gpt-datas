"""Tool timestamps only; original conversation and backup timestamps stay immutable."""
import datetime as dt
import json
import re
from qingbai_codex_backup.system.fs_paths import Path

DEFAULT='UTC+08:00'
_offset=480


def parse(value):
    match=re.fullmatch(r'(?:UTC)?([+-])(\d{2}):(\d{2})',str(value).strip(),re.I)
    if not match:raise ValueError('时区格式应为 UTC+08:00，例如 UTC+05:30。')
    sign,hour,minute=match.groups();hour,minute=int(hour),int(minute)
    offset=(hour*60+minute)*(1 if sign=='+' else -1)
    if minute>59 or not -720<=offset<=840:
        raise ValueError('时区范围应在 UTC-12:00 到 UTC+14:00 之间。')
    return offset


def name():
    return f"UTC{'+' if _offset>=0 else '-'}{abs(_offset)//60:02}:{abs(_offset)%60:02}"


def configure(value=DEFAULT):
    global _offset
    _offset=parse(value)
    return name()


def read_setting(config):
    configure()
    path=Path(str(config))
    if path.exists():
        value=json.loads(path.read_text(encoding='utf-8-sig'))
        if not isinstance(value,dict):raise ValueError('设置文件应为对象，原文件已保留。')
        configure(value.get('display_timezone',DEFAULT))
    return name()


def now():return dt.datetime.now(dt.timezone(dt.timedelta(minutes=_offset)))
def stamp():return now().isoformat()
def filename_stamp():return now().strftime('%Y%m%d-%H%M%S')


def format_timestamp(value):
    if not isinstance(value,str):return str(value) if value is not None else '未记录'
    try:instant=dt.datetime.fromisoformat(value)
    except ValueError:return value
    if instant.tzinfo is None:return value+'（原记录未注明时区）'
    local=instant.astimezone(dt.timezone(dt.timedelta(minutes=_offset)))
    return local.strftime('%Y-%m-%d %H:%M:%S')+' '+name()
