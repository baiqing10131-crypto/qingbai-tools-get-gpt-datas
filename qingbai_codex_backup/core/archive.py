"""Offline-first Codex archive utility. No network, no writes to source homes."""
from __future__ import annotations
import argparse
import contextlib
from qingbai_codex_backup.system import app_time
import hashlib
import json
import os
import re
from pathlib import PurePosixPath, PureWindowsPath
from qingbai_codex_backup.system.fs_paths import Path
import shutil
import sqlite3
import sys
import time
import uuid
import zipfile
from qingbai_codex_backup.system import diagnostics as diag
VERSION = '1.3.5'
FORMAT = 'qingbai-codex-local-v1'
STATE = 'state_5.sqlite'
HISTORY = 'thread_history_1.sqlite'
GLOBAL = '.codex-global-state.json'
ASSETS = ('sessions', 'archived_sessions', 'attachments', 'generated_images', 'visualizations')
SCOPE = 'electron-account-renderer-state-v1'
CONTENT_OWNER = 'electron-renderer-content-owner'
OWNER_VALUE_PREFIX = 'electron-owner-value:'

class DataError(Exception):
    pass

def stamp():
    return app_time.stamp()

def emit(message):
    diag.event('progress',message=message)
    print(message, flush=True)

def load(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))

def save(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')

def database_connection(path, readonly=False):
    resolved = Path(path).resolve()
    if os.name == 'nt':
        from urllib.parse import quote
        uri = 'file:' + quote(os.fspath(resolved),safe='')
    else:
        uri = resolved.as_uri()
    uri += '?mode=ro' if readonly else '?mode=rwc'
    if os.name == 'nt':
        # Same Windows locking, with long file names supported by the private SQLite.
        uri += '&vfs=win32-longpath'
    return sqlite3.connect(uri, uri=True, timeout=30)

def ro(path):
    return database_connection(path, readonly=True)

def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda: f.read(4 * 1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()

def within(path, root):
    return Path(path).resolve().is_relative_to(Path(root).resolve())

def safe_relative(name):
    p = PurePosixPath(name)
    if not name or '\\' in name or p.is_absolute() or '..' in p.parts or ':' in name or str(p) != name:
        raise DataError('Unsafe archive path: ' + repr(name))
    if any(part.endswith((' ', '.')) or part.upper().split('.')[0] in
           {'CON', 'PRN', 'AUX', 'NUL', *('COM'+str(i) for i in range(10)), *('LPT'+str(i) for i in range(10))}
           for part in p.parts):
        raise DataError('Unsafe Windows archive path: ' + repr(name))
    return p

def discover():
    candidates = [Path.home()/'.codex']
    if os.getenv('CODEX_HOME'):
        candidates.append(Path(os.environ['CODEX_HOME']))
    for directory in ('.antigravity_cockpit', '.cockpit_tools'):
        config = Path.home()/directory/'codex_instances.json'
        if config.exists():
            for instance in load(config).get('instances', []):
                value = instance.get('userDataDir') or instance.get('dataDir') or instance.get('data_dir')
                if value:
                    candidates.append(Path(value))
    result = []
    for path in candidates:
        path = path.expanduser().resolve()
        if path not in result and (path/STATE).is_file():
            result.append(path)
    return result

def check_source_layout(home):
    import tomllib
    settings = tomllib.loads((home/'config.toml').read_text(encoding='utf-8-sig')) if (home/'config.toml').exists() else {}
    external = settings.get('sqlite_home') or os.getenv('CODEX_SQLITE_HOME')
    if external and Path(external).expanduser().resolve() != home:
        raise DataError('Separate SQLite directory detected; this version refuses an incomplete export')
    for pattern, supported in (('state_*.sqlite',STATE),('thread_history_*.sqlite',HISTORY)):
        unknown = [p.name for p in home.glob(pattern) if p.name != supported]
        if unknown:
            raise DataError('Unrecognized database version; review before export: '+','.join(unknown))

def scan(home):
    home = Path(home).resolve()
    with contextlib.closing(ro(home/STATE)) as db:
        db.row_factory = sqlite3.Row
        threads = [dict(r) for r in db.execute('SELECT * FROM threads')]
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        projects = [dict(r) for r in db.execute('SELECT * FROM projects')] if 'projects' in tables else []
        main = [r for r in threads if r.get('source') == 'vscode' and r.get('thread_source') in ('user', 'agent_created_thread')]
    files = [p for name in ASSETS for p in (home/name).rglob('*') if p.is_file()]
    gs = load(home/GLOBAL) if (home/GLOBAL).exists() else {}
    views = [gs] + [v.get('globals', {}) for v in gs.get(SCOPE, {}).get('inactive', {}).values()]
    return {'home': str(home), 'threads': len(threads), 'main_chats': len(main),
            'main_archived': sum(bool(r.get('archived')) for r in main),
            'internal_threads': len(threads)-len(main), 'projects': len(projects),
            'account_views': len(views), 'files': len(files),
            'bytes': sum(p.stat().st_size for p in files),
            'zstd_files': sum(p.name.endswith('.zst') for p in files)}

def sqlite_snapshot(source, destination):
    # Online backup includes committed WAL content. Never open the live DB for writes.
    with contextlib.closing(ro(source)) as src, contextlib.closing(database_connection(destination)) as dst:
        src.backup(dst, pages=2048, sleep=0.05)
        dst.execute('PRAGMA journal_mode=DELETE')
        dst.commit()

def stable_copy(source, destination):
    source, destination = Path(source), Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    for attempt in range(4):
        before = source.stat()
        if source.is_symlink():
            raise DataError('Refusing linked source file: '+str(source))
        shutil.copyfile(source, destination)
        after = source.stat()
        if (before.st_size, before.st_mtime_ns) == (after.st_size, after.st_mtime_ns):
            return
        time.sleep(0.1)
    raise DataError('Source kept changing; close Codex and export again: '+str(source))

def source_files(home):
    for directory in ASSETS:
        root = home/directory
        if root.is_symlink():
            raise DataError('Refusing linked data directory: '+str(root))
        if root.exists():
            for p in sorted(root.rglob('*')):
                if p.is_symlink() or (hasattr(p, 'is_junction') and p.is_junction()):
                    raise DataError('Linked asset directory/file requires separate review: '+str(p))
                if p.is_file():
                    if not within(p, home):
                        raise DataError('Asset escaped source home: '+str(p))
                    yield p
    for pattern in ('.codex-global-state.json*', 'session_index.jsonl*'):
        yield from sorted(p for p in home.glob(pattern) if p.is_file())
    # Old repair snapshots are retained for recovery, never automatically applied.
    for pattern in ('backup-*', 'project-mapping-repair-backup-*'):
        for directory in sorted(home.glob(pattern)):
            if directory.is_dir():
                for p in sorted(directory.rglob('*')):
                    if p.is_file() and (p.suffix in ('.json', '.bak', '.jsonl') or p.name.endswith('.sqlite')):
                        if not within(p, home):
                            raise DataError('Backup escaped source home')
                        yield p

def logical_relative(rollout, source_home):
    # Windows paths must remain interpretable when verifying on another OS.
    rollout = rollout.removeprefix('\\\\?\\')
    source_home = source_home.removeprefix('\\\\?\\')
    path_cls = PureWindowsPath if '\\' in rollout or ':' in rollout[:3] else PurePosixPath
    try:
        return path_cls(rollout).relative_to(path_cls(source_home)).as_posix()
    except ValueError:
        raise DataError('Rollout is outside its recorded source home: '+rollout)

def rollout_file(profile, relative):
    safe_relative(relative)
    path = profile/relative
    if path.is_file():
        return path
    if Path(str(path)+'.zst').is_file():
        return Path(str(path)+'.zst')
    raise DataError('Required rollout is missing: '+relative)

def check_databases(profile, source_home):
    result = {}
    for name in (STATE, HISTORY):
        p = profile/name
        if not p.exists():
            if name == STATE:
                raise DataError('Missing state database')
            continue
        with contextlib.closing(ro(p)) as db:
            check = db.execute('PRAGMA quick_check').fetchall()
            if check != [('ok',)]:
                raise DataError(name+' SQLite integrity check failed')
            fk = db.execute('PRAGMA foreign_key_check').fetchmany(5)
            if fk:
                raise DataError(name+' has broken foreign keys')
            result[name] = {r[0]: db.execute('SELECT count(*) FROM "'+r[0]+'"').fetchone()[0]
                            for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
                            if r[0] in ('threads','projects','thread_turns','thread_items','thread_realtime_items','thread_history_projection_state')}
    with contextlib.closing(ro(profile/STATE)) as db:
        columns = {r[1] for r in db.execute('PRAGMA table_info(threads)')}
        if 'history_mode' in columns and db.execute("SELECT 1 FROM threads WHERE history_mode='paginated' LIMIT 1").fetchone() and not (profile/HISTORY).is_file():
            raise DataError('Paginated history database is required but missing')
        missing = []
        for tid, path in db.execute('SELECT id,rollout_path FROM threads'):
            try:
                rollout_file(profile, logical_relative(path, source_home))
            except DataError:
                missing.append(tid)
        if missing:
            raise DataError(f'{len(missing)} threads have unavailable rollout files; first IDs: '+','.join(missing[:3]))
    return result

def export(homes, output):
    homes = [Path(p).expanduser().resolve() for p in homes]
    output = Path(output).expanduser().resolve()
    if not homes:
        raise DataError('No Codex source homes found')
    if output.exists() or any(within(output, h) or within(h, output) for h in homes):
        raise DataError('Export needs a new directory outside all source homes')
    output.parent.mkdir(parents=True, exist_ok=True)
    stage = output.with_name(output.name+'.partial-'+uuid.uuid4().hex[:8])
    stage.mkdir()
    manifest = {'format': FORMAT, 'tool_version': VERSION, 'created_at': stamp(), 'status': 'incomplete',
                'snapshot': 'online: per-database consistent; files copied with change detection',
                'includes_credentials': False, 'profiles': [], 'files': [],
                'limitations': ['Only locally present data; cloud-only chats cannot be recovered.',
                                'Project source directories, skills, credentials and external temporary attachments are not copied.',
                                'Live app can keep writing; re-export with all Codex clients closed before a final migration.']}
    try:
        for index, home in enumerate(homes):
            check_source_layout(home)
            profile = stage/'profiles'/f'profile-{index+1:03}'
            profile.mkdir(parents=True)
            emit('Snapshot '+str(home))
            for name in (STATE, HISTORY):
                if (home/name).exists():
                    sqlite_snapshot(home/name, profile/name)
            copied = set()
            for count, p in enumerate(source_files(home), 1):
                rel = p.relative_to(home)
                if rel in copied:
                    continue
                stable_copy(p, profile/rel)
                copied.add(rel)
                if count % 200 == 0:
                    emit(f'Copied {count} files')
            checks = check_databases(profile, str(home))
            manifest['profiles'].append({'id': profile.name, 'source_home': str(home),
                                         'scan': {**scan(profile), 'home': str(home)}, 'database_counts': checks})
        emit('Calculating SHA-256 checksums')
        for p in sorted(stage.rglob('*')):
            if p.is_file():
                rel = p.relative_to(stage).as_posix()
                safe_relative(rel)
                manifest['files'].append({'path':rel, 'bytes':p.stat().st_size, 'sha256':digest(p)})
        manifest['completed_at'] = stamp()
        manifest['status'] = 'complete'
        save(stage/'manifest.json', manifest)
        verify(stage)
        deep_verify(stage)
        stage.rename(output)
        emit('Export complete: '+str(output))
        return {'bundle':str(output), 'profiles':manifest['profiles'], 'files':len(manifest['files']),
                'bytes':sum(f['bytes'] for f in manifest['files'])}
    except Exception:
        # Keep failed output for diagnosis. Never delete or modify source data.
        save(stage/'FAILED.json', {'failed_at':stamp(), 'status':'incomplete; do not restore'})
        raise

def verify(bundle):
    bundle = Path(bundle).resolve()
    manifest = load(bundle/'manifest.json')
    if manifest.get('format') != FORMAT or manifest.get('status') != 'complete':
        raise DataError('Unsupported or incomplete bundle')
    expected = {'manifest.json'}
    for f in manifest['files']:
        rel = str(safe_relative(f['path']))
        p = bundle/rel
        if not within(p, bundle) or p.is_symlink() or not p.is_file():
            raise DataError('Missing/linked archive file: '+rel)
        if p.stat().st_size != f['bytes'] or digest(p) != f['sha256']:
            raise DataError('Checksum mismatch: '+rel)
        if rel in expected:
            raise DataError('Duplicate manifest entry: '+rel)
        expected.add(rel)
    all_paths = list(bundle.rglob('*'))
    if any(p.is_symlink() or (hasattr(p, 'is_junction') and p.is_junction()) for p in all_paths):
        raise DataError('Linked entries in archive are not supported')
    actual = {p.relative_to(bundle).as_posix() for p in all_paths if p.is_file()}
    if actual != expected:
        raise DataError('Unexpected files in bundle: '+str(sorted(actual-expected)[:3]))
    counts = {}
    for profile in manifest['profiles']:
        pid = str(safe_relative(profile['id']))
        if '/' in pid:
            raise DataError('Invalid profile ID')
        counts[pid] = check_databases(bundle/'profiles'/pid, profile['source_home'])
        if counts[pid] != profile['database_counts']:
            raise DataError('Database counts differ from manifest')
    return {'verified_at':stamp(), 'files':len(manifest['files']),
            'bytes':sum(f['bytes'] for f in manifest['files']), 'database_counts':counts}

def history_stream(path):
    if path.name.endswith('.zst'):
        try:
            from compression import zstd
            return zstd.open(path, 'rb')
        except ImportError:
            try:
                import zstandard
                return zstandard.open(path, 'rb')
            except ImportError:
                raise DataError('Compressed history requires Python 3.14+, or pip install zstandard')
    return path.open('rb')

def deep_verify(bundle, profile_id=None):
    bundle = Path(bundle).resolve()
    manifest = load(bundle/'manifest.json')
    results = {}
    for entry in manifest['profiles']:
        if profile_id and entry['id'] != profile_id:
            continue
        profile = bundle/'profiles'/entry['id']
        with contextlib.closing(ro(profile/STATE)) as db:
            threads = dict(db.execute('SELECT id,rollout_path FROM threads'))
        offsets = {}
        if (profile/HISTORY).exists():
            with contextlib.closing(ro(profile/HISTORY)) as db:
                offsets = dict(db.execute('SELECT thread_id,next_rollout_byte_offset FROM thread_history_projection_state'))
        # Scan every physical rollout, including ancestors without registry rows.
        sizes, metadata, physical, problems = {}, {}, {}, []
        line_count = 0
        for directory in ('sessions','archived_sessions'):
            files = sorted(p for p in (profile/directory).rglob('*') if p.is_file() and
                           (p.name.endswith('.jsonl') or p.name.endswith('.jsonl.zst')))
            for i, path in enumerate(files):
                if i and i % 200 == 0:
                    emit(f'History verification: {directory} {i}/{len(files)}')
                total, first = 0, None
                with history_stream(path) as stream:
                    for line in stream:
                        total += len(line)
                        if not line.strip():
                            continue
                        try:
                            event = json.loads(line)
                        except (ValueError, UnicodeError):
                            raise DataError('Invalid JSON history: '+path.relative_to(profile).as_posix())
                        if first is None:
                            first = event
                        line_count += 1
                match = re.search(r'([0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12})\.jsonl(?:\.zst)?$',path.name)
                if not match:
                    raise DataError('Unknown rollout filename: '+path.name)
                physical_id = match.group(1)
                if physical_id in physical:
                    raise DataError('Duplicate physical rollout ID: '+physical_id)
                physical[physical_id] = {'size':total,'base':None}
                if first and first.get('type') == 'session_meta':
                    payload = first.get('payload', {})
                    tid = payload.get('id') or payload.get('session_id')
                    if tid:
                        metadata.setdefault(tid, []).append(payload)
                    physical[physical_id]['base'] = payload.get('history_base')
                relative = path.relative_to(profile).as_posix().removesuffix('.zst')
                sizes[relative] = total
        dependencies = 0
        edges = {}
        for physical_id, node in physical.items():
            base = node['base']
            if base:
                if not isinstance(base,dict) or not isinstance(base.get('thread_id'),str):
                    raise DataError('Unknown history_base format for '+physical_id)
                ancestor = base['thread_id']
                dependencies += 1
                edges[physical_id] = ancestor
                if ancestor not in physical:
                    problems.append('Missing history ancestor '+ancestor)
                else:
                    offset = base.get('end_byte_offset')
                    if not isinstance(offset,int) or not 0 <= offset <= physical[ancestor]['size']:
                        problems.append('History ancestor byte range is invalid '+physical_id)
        for start in edges:
            seen = set()
            node = start
            while node in edges:
                if node in seen:
                    problems.append('Cyclic history chain '+start)
                    break
                seen.add(node)
                node = edges[node]
        for tid, offset in offsets.items():
            if tid not in physical:
                problems.append('Projection references missing physical segment '+tid)
            elif not 0 <= offset <= physical[tid]['size']:
                problems.append('Projection exceeds physical segment '+tid)
        for tid, original in threads.items():
            relative = logical_relative(original, entry['source_home']).removesuffix('.zst')
            if relative not in sizes:
                problems.append('Unreadable rollout '+tid)
            if tid not in metadata:
                problems.append('Missing session_meta '+tid)
        if problems:
            raise DataError('; '.join(problems[:8]))
        results[entry['id']] = {'rollouts':len(sizes), 'json_events':line_count,
                                 'registered_threads':len(threads), 'dependency_edges':dependencies,
                                 'projection_offsets_checked':len(offsets)}
    if profile_id and not results:
        raise DataError('Unknown profile ID')
    return results

def rebase_path(value, mappings):
    if not isinstance(value, str):
        return value
    for old, new in sorted(mappings, key=lambda x:len(x[0]), reverse=True):
        cls = PureWindowsPath if '\\' in old or ':' in old[:3] else PurePosixPath
        try:
            relative = cls(value.removeprefix('\\\\?\\')).relative_to(cls(old.removeprefix('\\\\?\\')))
            return str(Path(new).joinpath(*relative.parts))
        except ValueError:
            pass
    return value

def map_json_paths(value, mappings):
    if isinstance(value, str):
        return rebase_path(value, mappings)
    if isinstance(value, list):
        return [map_json_paths(v,mappings) for v in value]
    if isinstance(value, dict):
        return {k:map_json_paths(v,mappings) for k,v in value.items()}
    return value

def merged_view(profile, target_home, owner=None, mappings=(), target_state=None):
    gs = load(profile/GLOBAL) if (profile/GLOBAL).exists() else {}
    sources = [gs] + [v.get('globals',{}) for v in gs.get(SCOPE,{}).get('inactive',{}).values()]
    with contextlib.closing(ro(profile/STATE)) as db:
        db.row_factory = sqlite3.Row
        projects = [dict(r) for r in db.execute('SELECT * FROM projects ORDER BY position,id')]
        roots = {}
        for pid, pos, path in db.execute('SELECT project_id,position,path FROM project_roots ORDER BY position'):
            roots.setdefault(pid, []).append(rebase_path(path,mappings))
        threads = [dict(r) for r in db.execute('SELECT * FROM threads')]
        has_sections = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='thread_sections'").fetchone()
        db_sections = [dict(r) for r in db.execute('SELECT id,name FROM thread_sections')] if has_sections else []
        thread_columns = {r[1] for r in db.execute('PRAGMA table_info(threads)')}
        thread_sections = {t['id']:t.get('thread_section_id') for t in threads} if {'thread_section_id','section_position'} <= thread_columns else None
    ids = {p['id'] for p in projects}
    aliases, legacy = {}, {}
    detached = []
    for project in projects:
        pid = project['id']
        meta = json.loads(project.get('metadata') or '{}')
        lid = meta.get('codex.localProjectId') or pid
        if lid in legacy.values():
            raise DataError('Two projects share one legacy project ID')
        legacy[pid] = lid
        aliases[pid] = pid
        aliases[lid] = pid
        if any(k.startswith('codex.chatGptBacking') for k in meta):
            detached.append(pid)
    for source in sources:
        for mapping in source.get('app-server-project-id-by-legacy-project-id-by-host',{}).values():
            for alias, pid in mapping.items():
                if pid in ids:
                    if alias in aliases and aliases[alias] != pid:
                        raise DataError('Conflicting project alias: '+alias)
                    aliases[alias] = pid
    thread_by_id = {t['id']:t for t in threads}
    database_assignments = {t['id']:t['project_id'] for t in threads if t.get('project_id') in ids}
    view_choices = {}
    current_choices = {}
    for index, source in enumerate(sources):
        for tid, value in source.get('thread-project-assignments',{}).items():
            if tid not in thread_by_id or not isinstance(value,dict) or value.get('projectKind','local') != 'local':
                continue
            pid = aliases.get(value.get('projectId'))
            if pid:
                view_choices.setdefault(tid,set()).add(pid)
                if index == 0:
                    current_choices[tid] = pid

    def most_specific_projects(thread, allowed):
        cwd = rebase_path(thread.get('cwd',''),mappings)
        matches = []
        for pid in allowed:
            for root in roots.get(pid,[]):
                cls = PureWindowsPath if chr(92) in root or ':' in root[:3] else PurePosixPath
                try:
                    normalized_cwd = cls(cwd.removeprefix(chr(92)*2+'?'+chr(92)))
                    normalized_root = cls(root.removeprefix(chr(92)*2+'?'+chr(92)))
                    normalized_cwd.relative_to(normalized_root)
                    matches.append((len(normalized_root.parts),pid))
                except ValueError:
                    pass
        if not matches:
            return set()
        deepest = max(depth for depth,pid in matches)
        return {pid for depth,pid in matches if depth == deepest}

    assignments = dict(database_assignments)
    resolved, unresolved = [], []
    conflict_count = 0
    for tid in sorted(set(database_assignments)|set(view_choices)):
        candidates = set(view_choices.get(tid,()))
        if tid in database_assignments:
            candidates.add(database_assignments[tid])
        if len(candidates) == 1:
            assignments[tid] = next(iter(candidates))
            continue
        conflict_count += 1
        chosen = current_choices.get(tid)
        evidence = 'current_account_view' if chosen else None
        if chosen is None:
            supported = most_specific_projects(thread_by_id[tid],candidates)
            # Other accounts' explicit grouping may be newer than the database.
            # Only use a unique workspace match backed by an actual saved view.
            if len(supported) == 1 and next(iter(supported)) in view_choices.get(tid,set()):
                chosen = next(iter(supported))
                evidence = 'unique_workspace_match_and_saved_account_view'
        detail = {'thread_id':tid,'candidate_project_ids':sorted(candidates),
                  'candidate_project_names':[next(p['name'] for p in projects if p['id']==pid) for pid in sorted(candidates)],
                  'database_project_id':database_assignments.get(tid)}
        if chosen is None:
            unresolved.append(detail)
        else:
            assignments[tid] = chosen
            resolved.append({**detail,'chosen_project_id':chosen,
                             'chosen_project_name':next(p['name'] for p in projects if p['id']==chosen),
                             'evidence':evidence})
    inferred = 0
    for thread in threads:
        if thread['id'] in assignments or thread.get('thread_source') not in ('user','agent_created_thread'):
            continue
        possible = most_specific_projects(thread,ids)
        if len(possible) == 1:
            assignments[thread['id']] = next(iter(possible))
            inferred += 1
    host = 'local:'+str(target_home)
    view = {'local-projects':{}, 'project-order':[legacy[p['id']] for p in projects],
            'app-server-project-id-by-legacy-project-id-by-host':{host:{legacy[pid]:pid for pid in ids}},
            'app-server-projects-migration-by-host':{host:{'projectsMigrated':True,'threadAssignmentsMigrated':True,'version':1}},
            'thread-project-assignments':{}, 'thread-project-membership-host-ids':{}}
    for project in projects:
        pid = project['id']; lid = legacy[pid]
        view['local-projects'][lid] = {'id':lid,'name':project['name'],'rootPaths':roots.get(pid,[]),
                                      'createdAt':project['created_at_ms'],'updatedAt':project['updated_at_ms']}
    for tid,pid in assignments.items():
        view['thread-project-assignments'][tid] = {'projectId':legacy[pid],'projectKind':'local'}
        view['thread-project-membership-host-ids'][tid] = 'local'
    # Native account-state owner comes from target computer's existing global state,
    # never from exported login tokens. Discard remote connections/queues for testing.
    atoms = gs.get('electron-persisted-atom-state',{})
    shared = {k:v for k,v in atoms.items() if k in ('last_completed_onboarding','electron:onboarding-projectless-completed','thread-sort-key')}
    from qingbai_codex_backup.core.sidebar_state import merge_sidebar
    sidebar_atoms, sidebar_report = merge_sidebar(gs,target_state or {},aliases,legacy,set(thread_by_id),db_sections,thread_sections)
    output = {**view, SCOPE:{'owner':owner,'inactive':{}}, 'electron-persisted-atom-state':{**shared,**sidebar_atoms}}
    return output, assignments, {**sidebar_report,** {'projects':len(projects),'assigned_threads':len(assignments),
                                'inferred_from_unique_root':inferred,'assignment_conflicts':conflict_count,
                                'resolved_assignment_conflicts':resolved,'unresolved_assignment_conflicts':unresolved,
                                'cloud_backed_projects_as_local_copies':detached}}

def validate_target(bundle, target, manifest):
    target, bundle = Path(target).expanduser().resolve(), Path(bundle).resolve()
    protected = [Path.home()/'.codex', *discover()]
    protected += [Path(p['source_home']) for p in manifest['profiles']]
    if target == Path(target.anchor) or any(within(target,p) or within(p,target) for p in protected):
        raise DataError('Live/source Codex homes and their parent/child directories are protected')
    if within(target,bundle) or within(bundle,target):
        raise DataError('Restore target must be separate from bundle')
    if target.exists():
        raise DataError('Restore target must not exist; choose a NEW empty path')
    return target

def account_view_status(state_path, bundle):
    path = Path(state_path).expanduser().resolve()
    result = {'path':str(path),'ready':False,'owner':None}
    if path.name.lower() == 'auth.json':
        return {**result,'reason':'selected_auth_file','message':'请选择 .codex-global-state.json，不能选择 auth.json；工具不需要登录令牌。'}
    if within(path,bundle):
        return {**result,'reason':'selected_backup_file','message':'账号视图应来自这台电脑正在使用的 Codex 目录，不能选择备份中的文件。'}
    if not path.is_file():
        return {**result,'reason':'file_missing','message':'找不到账号视图文件。请确认目标电脑已登录 Codex；若从 Cockpit 实例启动，请选择那个实例目录中的 .codex-global-state.json。'}
    try:
        state = load(path)
    except (OSError,ValueError) as error:
        return {**result,'reason':'unreadable','message':'无法读取账号视图文件：'+str(error)}
    if not isinstance(state,dict):
        return {**result,'reason':'unsupported_state','message':'所选文件不是支持的 Codex 界面状态对象。'}
    scope = state.get(SCOPE)
    legacy_owner = scope.get('owner') if isinstance(scope,dict) else None
    current_owner = state.get(CONTENT_OWNER)
    if current_owner == 'signed-out':
        return {**result,'reason':'signed_out','message':'所选 Codex 目录当前处于退出登录状态，请先正常登录目标个人账号。'}
    if current_owner is not None and legacy_owner is not None and current_owner != legacy_owner:
        return {**result,'reason':'owner_conflict','message':'两种账号状态格式的当前账号标记不一致，暂不恢复；请先用此目录正常打开并退出 Codex，再重新检查。'}
    if isinstance(current_owner,str) and re.fullmatch(r'[0-9a-fA-F]{64}',current_owner):
        owner = current_owner
        layout = 'owner-values'
    else:
        owner = legacy_owner
        layout = 'renderer-v1'
    if not isinstance(owner,str) or not owner.strip():
        return {**result,'reason':'owner_missing','message':'文件存在，但没有可识别的当前账号标记。可能尚未登录、选到了其他实例，或 Codex 版本的状态格式不同；暂不执行恢复。',
                'has_account_scope':isinstance(scope,dict)}
    return {**result,'ready':True,'owner':owner,'layout':layout,'reason':'ready','message':'已读取目标电脑的当前账号视图（'+layout+'）。'}

def conversation_statistics(home):
    """Count registered conversations from this profile, not cached manifest scans."""
    with contextlib.closing(ro(Path(home)/STATE)) as db:
        main="source='vscode' AND thread_source IN ('user','agent_created_thread')"
        total, chats, archived = db.execute('SELECT count(*),coalesce(sum(CASE WHEN '+main+' THEN 1 ELSE 0 END),0),coalesce(sum(CASE WHEN '+main+' AND archived!=0 THEN 1 ELSE 0 END),0) FROM threads').fetchone()
        projects=db.execute('SELECT count(*) FROM projects').fetchone()[0]
    return {'projects':projects,'threads':total,'main_chats':chats,'main_active':chats-archived,'main_archived':archived,'internal_threads':total-chats}


def restore_preview(bundle, target, profile_id=None, account_state=None, mappings=(), repair=False):
    bundle = Path(bundle).resolve()
    manifest = load(bundle/'manifest.json')
    if manifest.get('format') != FORMAT or manifest.get('status') != 'complete':
        raise DataError('Invalid bundle')
    target = validate_target(bundle,target,manifest)
    entries = manifest['profiles']
    if profile_id:
        entries = [p for p in entries if p['id'] == profile_id]
    if len(entries) != 1:
        raise DataError('Choose exactly one profile with --profile; separate homes are not silently merged')
    entry = entries[0]
    pid = str(safe_relative(entry['id']))
    if '/' in pid:
        raise DataError('Invalid profile ID')
    state_path = Path(account_state) if account_state else Path.home()/'.codex'/GLOBAL
    status = account_view_status(state_path,bundle)
    target_state = load(state_path) if status['ready'] else {}
    global_state, assignments, report = merged_view(bundle/'profiles'/pid,target,status['owner'],mappings,target_state)
    if status.get('layout') == 'owner-values':
        # Native Desktop 26.1106 keeps projects/assignments shared, but namespaces
        # the migration checkpoint by the confirmed current content owner.
        owner = status['owner']
        # Sidebar preferences are account-owned in this native layout.
        from qingbai_codex_backup.core.sidebar_state import SECTIONS
        atoms = global_state['electron-persisted-atom-state']
        if SECTIONS in atoms:
            global_state['electron-owner-atoms:'+owner] = {SECTIONS:atoms.pop(SECTIONS)}
        global_state.pop(SCOPE,None)
        global_state[CONTENT_OWNER] = owner
        key = 'app-server-projects-migration-by-host'
        global_state[OWNER_VALUE_PREFIX+key+':'+owner] = global_state.pop(key)
    if repair:
        if mappings:raise DataError('单目录修正不支持代码路径映射。')
        from qingbai_codex_backup.core.local_repair import preserve_preferences
        global_state=preserve_preferences(load(bundle/'profiles'/pid/GLOBAL),global_state)
        report.update(cloud_backed_projects_as_local_copies=[],repair_preserves_preferences=True)
    public_status = {k:v for k,v in status.items() if k != 'owner'}
    statistics=conversation_statistics(bundle/'profiles'/pid)
    files=[f for f in manifest.get('files',[]) if f['path'].startswith('profiles/'+pid+'/')]
    provenance={'tool_version':VERSION,'backup_created_at':manifest.get('created_at'),'backup_manifest_sha256':digest(bundle/'manifest.json')}

    return {'target':str(target),'profile':pid,'source_home':entry['source_home'],**provenance,
            'conversation_statistics':statistics,'backup_files':len(files),'backup_bytes':sum(f['bytes'] for f in files),
            'mode':'isolated new-directory restore; no live overwrite',**report,
            'can_restore':status['ready'] and not report['unresolved_assignment_conflicts'] and not report['unresolved_sidebar_conflicts'] and report['sidebar_account_ready'],'account_state':public_status}, global_state, assignments


def restore(bundle, target, profile_id=None, account_state=None, mappings=(), repair=False):
    bundle = Path(bundle).resolve()
    verify(bundle)
    plan, globals_, assignments = restore_preview(bundle,target,profile_id,account_state,mappings,repair=repair)
    if plan['unresolved_assignment_conflicts']:
        raise DataError('项目归属存在无法自动确认的冲突，已停止恢复。请先核对预览中的 unresolved_assignment_conflicts；未写入目标目录。')
    if plan['unresolved_sidebar_conflicts']:
        raise DataError('侧栏分组的成员关系存在冲突，已停止恢复。请查看预览结果，不会猜测分组归属。')
    if not plan['sidebar_account_ready']:
        raise DataError(plan['sidebar_message'])
    if not plan['account_state']['ready']:
        raise DataError(plan['account_state']['message']+' 所选路径：'+plan['account_state']['path'])
    deep_verify(bundle,plan['profile'])
    target = Path(plan['target'])
    target.parent.mkdir(parents=True,exist_ok=True)
    stage = target.with_name(target.name+'.partial-'+uuid.uuid4().hex[:8])
    profile = bundle/'profiles'/plan['profile']
    try:
        stage.mkdir()
        # Only working data, never re-apply old repair snapshots/global .bak files.
        for name in (*ASSETS,STATE,HISTORY,'session_index.jsonl'):
            source = profile/name
            if source.is_dir():
                shutil.copytree(source,stage/name)
            elif source.exists():
                shutil.copyfile(source,stage/name)
        with contextlib.closing(database_connection(stage/STATE)) as db:
            for tid, original in db.execute('SELECT id,rollout_path FROM threads').fetchall():
                relative = logical_relative(original,plan['source_home'])
                db.execute('UPDATE threads SET rollout_path=? WHERE id=?',(str(target/relative),tid))
            for tid,pid in assignments.items():
                db.execute('UPDATE threads SET project_id=? WHERE id=?',(pid,tid))
            for member in plan['sidebar_thread_memberships']:
                db.execute('UPDATE threads SET thread_section_id=?,section_position=? WHERE id=?',(member['section_id'],member['position'],member['thread_id']))
            if not repair:
                for pid,metadata in db.execute('SELECT id,metadata FROM projects').fetchall():
                    metadata = json.loads(metadata or '{}')
                    metadata = {k:v for k,v in metadata.items() if not k.startswith('codex.chatGptBacking')}
                    db.execute('UPDATE projects SET metadata=? WHERE id=?',(json.dumps(metadata),pid))
                for pid,pos,path in db.execute('SELECT project_id,position,path FROM project_roots').fetchall():
                    db.execute('UPDATE project_roots SET path=? WHERE project_id=? AND position=?',
                               (rebase_path(path,mappings),pid,pos))
                for tid,cwd in db.execute('SELECT id,cwd FROM threads').fetchall():
                    db.execute('UPDATE threads SET cwd=? WHERE id=?',(rebase_path(cwd,mappings),tid))
                # Remote enrollment is not part of an isolated offline test profile.
                db.execute('DELETE FROM remote_control_enrollments')
            db.commit()
        save(stage/GLOBAL,globals_)
        if repair:
            from qingbai_codex_backup.core.local_repair import verify_repaired
            verify_repaired(profile,stage)
            plan['repair_payload_verified']=True
        checks = check_databases(stage,str(target))
        actual_statistics=conversation_statistics(stage)
        if actual_statistics!=plan['conversation_statistics']:
            raise DataError('恢复副本的项目和会话数量与备份不一致，已停止。')
        restored_files=[p for p in stage.rglob('*') if p.is_file()]
        plan.update({'conversation_statistics':actual_statistics,'statistics_verified':True,
                     'restored_files':len(restored_files),'restored_bytes':sum(p.stat().st_size for p in restored_files)})
        plan.update({'completed_at':stamp(),'database_counts':checks,'status':'ready-for-isolated-app-test',
                     'warning':'Application UI acceptance has not been performed. Login separately in this isolated profile.'})
        save(stage/'qingbai-restore-report.json',plan)
        # Refuse late changes to the destination. rename is non-overwriting on Windows.
        validate_target(bundle,target,load(bundle/'manifest.json'))
        stage.rename(target)
        return plan
    except Exception:
        if stage.exists():
            save(stage/'FAILED.json',{'status':'restore failed; original data untouched'})
        raise

def verify_zip(archive):
    with zipfile.ZipFile(archive) as z:
        entries = z.infolist()
        names = set()
        for entry in entries:
            safe_relative(entry.filename)
            key = entry.filename.casefold()
            if key in names or ((entry.external_attr >> 16) & 0o170000) == 0o120000:
                raise DataError('Duplicate or linked ZIP entry')
            names.add(key)
        try:
            manifest = json.loads(z.read('manifest.json').decode('utf-8-sig'))
        except KeyError:
            raise DataError('ZIP manifest is missing')
        if manifest.get('format') != FORMAT or manifest.get('status') != 'complete':
            raise DataError('Unsupported or incomplete ZIP')
        expected = {'manifest.json'}
        archive_names = {entry.filename for entry in entries}
        total = 0
        for index, entry in enumerate(manifest['files']):
            name = str(safe_relative(entry['path']))
            if name in expected or name not in archive_names:
                raise DataError('Duplicate or missing ZIP file: '+name)
            expected.add(name)
            h = hashlib.sha256();size = 0
            with z.open(name) as source:
                for block in iter(lambda:source.read(4*1024*1024),b''):
                    h.update(block);size += len(block)
            if size != entry['bytes'] or h.hexdigest() != entry['sha256']:
                raise DataError('ZIP checksum mismatch: '+name)
            total += size
            if index and index % 2000 == 0:
                emit(f'ZIP checksums verified: {index} files')
        if {e.filename for e in entries} != expected:
            raise DataError('Unexpected ZIP entries')
        return {'files':len(manifest['files']),'bytes':total,'verified_at':stamp()}

def pack(bundle, output):
    bundle, output = Path(bundle).resolve(), Path(output).resolve()
    verify(bundle)
    checksum_path = output.with_name(output.name+'.sha256')
    if output.exists() or checksum_path.exists() or within(output,bundle):
        raise DataError('ZIP output must be new and outside bundle')
    output.parent.mkdir(parents=True,exist_ok=True)
    stage = output.with_name(output.name+'.partial-'+uuid.uuid4().hex[:8])
    with zipfile.ZipFile(stage,'x',compression=zipfile.ZIP_DEFLATED,compresslevel=1,allowZip64=True) as z:
        for path in sorted(bundle.rglob('*')):
            if path.is_file():
                # Zstandard files are already compressed.
                z.write(path,path.relative_to(bundle).as_posix(),
                        compress_type=zipfile.ZIP_STORED if path.name.endswith('.zst') else zipfile.ZIP_DEFLATED)
    zip_checks = verify_zip(stage)
    if output.exists():
        raise DataError('ZIP destination appeared during packing')
    stage.rename(output)
    checksum = digest(output)
    with checksum_path.open('x',encoding='utf-8') as checksum_file:
        checksum_file.write(checksum+'  '+output.name+'\n')
    return {'zip':str(output),'bytes':output.stat().st_size,'sha256':checksum,'zip_checks':zip_checks}

def unpack(archive, output):
    archive, output = Path(archive).resolve(), Path(output).resolve()
    if output.exists():
        raise DataError('Extraction target must not exist')
    if any(within(output,h) or within(h,output) for h in discover()):
        raise DataError('Extraction into live Codex paths is blocked')
    stage = output.with_name(output.name+'.partial-'+uuid.uuid4().hex[:8])
    with zipfile.ZipFile(archive) as z:
        entries = z.infolist()
        names = set()
        for entry in entries:
            safe_relative(entry.filename)
            key = entry.filename.casefold()
            if key in names or ((entry.external_attr >> 16) & 0o170000) == 0o120000:
                raise DataError('Duplicate or linked ZIP entry')
            names.add(key)
        # A fresh portable installation has no exports/ directory yet.
        # Create only the parent after path validation; the target stays exclusive.
        output.parent.mkdir(parents=True, exist_ok=True)
        if sum(e.file_size for e in entries) > shutil.disk_usage(output.parent).free:
            raise DataError('Insufficient space to extract')
        stage.mkdir(parents=True)
        for entry in entries:
            path = stage/entry.filename
            path.parent.mkdir(parents=True,exist_ok=True)
            with z.open(entry) as src,path.open('xb') as dst:
                shutil.copyfileobj(src,dst)
    verify(stage)
    if output.exists():
        raise DataError('Extraction destination appeared during extraction')
    stage.rename(output)
    return {'bundle':str(output)}


def main():
    parser = argparse.ArgumentParser(description='Safe local Codex export; no live restore')
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('scan'); p.add_argument('--home', action='append')
    p = sub.add_parser('export'); p.add_argument('--home', action='append'); p.add_argument('--output', required=True)
    p = sub.add_parser('verify'); p.add_argument('bundle'); p.add_argument('--deep',action='store_true')
    p = sub.add_parser('pack'); p.add_argument('bundle'); p.add_argument('--output',required=True)
    p = sub.add_parser('unpack'); p.add_argument('archive'); p.add_argument('--output',required=True)
    p = sub.add_parser('verify-zip'); p.add_argument('archive')
    for command in ('preview','restore-test'):
        p = sub.add_parser(command); p.add_argument('bundle'); p.add_argument('--target',required=True)
        p.add_argument('--profile'); p.add_argument('--account-state')
        p.add_argument('--map',action='append',default=[],metavar='OLD=NEW')
    args = parser.parse_args()
    try:
        if args.command == 'scan':
            result = [scan(h) for h in (args.home or discover())]
        elif args.command == 'export':
            result = export(args.home or discover(), args.output)
        elif args.command == 'verify':
            result = verify(args.bundle)
            if args.deep:
                result['deep'] = deep_verify(args.bundle)
        elif args.command == 'pack':
            result = pack(args.bundle,args.output)
        elif args.command == 'verify-zip':
            result = verify_zip(args.archive)
        elif args.command == 'unpack':
            result = unpack(args.archive,args.output)
        else:
            mappings = []
            for value in args.map:
                if '=' not in value:
                    raise DataError('--map needs OLD=NEW')
                old,new = value.split('=',1)
                if not old or not Path(new).is_absolute():
                    raise DataError('Mappings require a nonempty old root and absolute new root')
                mappings.append((old,new))
            if args.command == 'preview':
                result = restore_preview(args.bundle,args.target,args.profile,args.account_state,mappings)[0]
            else:
                result = restore(args.bundle,args.target,args.profile,args.account_state,mappings)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except (DataError, OSError, sqlite3.Error, ValueError) as error:
        diag.exception('cli.failed',error)
        print('STOP: '+str(error), file=sys.stderr)
        return 1

def cli():
    from qingbai_codex_backup.core import workspace as ui_support
    diag.configure(version=VERSION,settings=ui_support.settings_file())
    with diag.operation('cli',command=sys.argv[1] if len(sys.argv)>1 else None):
        code=main()
        diag.event('cli.finished',exit_code=code)
    return code


if __name__ == '__main__':raise SystemExit(cli())
