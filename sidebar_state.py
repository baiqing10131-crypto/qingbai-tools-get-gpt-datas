"""Recover local sidebar sections from saved account views without guessing names."""
from copy import deepcopy

SECTIONS='sidebar-custom-sections-v3'
CHAT_SIDEBAR='chatgpt-sidebar-state-v2'
OWNER='electron-renderer-content-owner'
OWNER_ATOMS='electron-owner-atoms:'
SHARED='electron-persisted-atom-state'
SCOPE='electron-account-renderer-state-v1'


def atom_views(state):
    shared=state.get(SHARED,{})
    shared=shared if isinstance(shared,dict) else {}
    current_key=OWNER_ATOMS+str(state.get(OWNER,''))
    current=state.get(current_key,{})
    current=current if isinstance(current,dict) else {}
    yield True,{**shared,**current}
    for value in state.get(SCOPE,{}).get('inactive',{}).values():
        if not isinstance(value,dict):continue
        atoms=value.get('atoms',{})
        if isinstance(atoms,dict):yield False,atoms
        other=value.get('globals',{}).get(SHARED,{})
        if isinstance(other,dict) and other:yield False,other
    for key,value in state.items():
        if key.startswith(OWNER_ATOMS) and key!=current_key and isinstance(value,dict):yield False,value


def target_account_slot(state):
    atoms=next(atom_views(state))[1]
    sets=[]
    for field in (SECTIONS,CHAT_SIDEBAR):
        value=atoms.get(field)
        if isinstance(value,dict) and value:sets.append({k for k in value if isinstance(k,str) and k})
    if sets:
        common=set.intersection(*sets)
        if len(common)==1:return next(iter(common))
        union=set.union(*sets)
        if len(union)==1:return next(iter(union))
    return None


def merge_sidebar(source,target,aliases,legacy,thread_ids,db_sections,thread_sections=None):
    """Return only supported local sidebar preferences, plus a public report.

    Group identity is a saved local server section ID or the original section UUID.
    Matching names alone never merge groups. Active explicit membership wins;
    contradictory inactive memberships block restore rather than choosing a cache.
    """
    known_sections={v['id']:v for v in db_sections}
    groups={};by_section_id={};occurrences=[];issues=[];skipped=[]
    orders=[];collapsed=set()
    views=list(atom_views(source));deleted=set()
    for active,atoms in views:
        buckets=atoms.get(SECTIONS,{})
        if active and isinstance(buckets,dict):
            for bucket in buckets.values():
                if isinstance(bucket,dict):deleted.update(x for x in bucket.get('appServerDeletedSectionIds',[]) if isinstance(x,str))
    def item_key(item):
        if item.startswith('codex:project:'):
            pid=aliases.get(item[len('codex:project:'):])
            return 'codex:project:'+legacy[pid] if pid in legacy else None
        if item.startswith('codex:thread:local:'):
            tid=item[len('codex:thread:local:'):]
            return item if tid in thread_ids else None
        return None
    for active,atoms in views:
        buckets=atoms.get(SECTIONS,{})
        if not isinstance(buckets,dict):
            issues.append({'reason':'unsupported_sidebar_format'});continue
        for bucket in buckets.values():
            if not isinstance(bucket,dict) or not isinstance(bucket.get('sections'),list):
                issues.append({'reason':'unsupported_sidebar_format'});continue
            local_ids={}
            for section in bucket['sections']:
                if not isinstance(section,dict) or not isinstance(section.get('id'),str) or not section['id'] or not isinstance(section.get('name'),str) or not section['name'].strip() or not isinstance(section.get('itemKeys'),list) or not all(isinstance(k,str) for k in section['itemKeys']):
                    issues.append({'reason':'unsupported_section_format'});continue
                sid=section['id'];host_ids=section.get('hostSectionIds',{})
                if not isinstance(host_ids,dict):issues.append({'reason':'unsupported_section_hosts','section_name':section['name']});continue
                server_id=host_ids.get('local')
                if server_id is not None and not isinstance(server_id,str):issues.append({'reason':'unsupported_section_hosts','section_name':section['name']});continue
                if sid in deleted or server_id in deleted:continue
                identity=('server',server_id) if server_id else ('saved',sid)
                previous=by_section_id.get(sid)
                if previous is not None and previous!=identity:
                    issues.append({'reason':'conflicting_section_binding','section_name':section['name']});continue
                by_section_id[sid]=identity;local_ids[sid]=identity
                if identity not in groups:
                    clean={'id':sid,'name':section['name'],'itemKeys':[]}
                    if server_id in known_sections:clean['hostSectionIds']={'local':server_id}
                    groups[identity]=clean
                for item in section['itemKeys']:
                    normalized=item_key(item)
                    if normalized is None:
                        skipped.append({'section_name':section['name'],'item_key':item,'reason':'not_available_in_selected_local_backup'})
                    else:occurrences.append((normalized,identity,active))
            order=bucket.get('sectionOrder',[]);closed=bucket.get('collapsedSectionIds',[])
            if not isinstance(order,list) or not isinstance(closed,list):issues.append({'reason':'unsupported_section_order'});continue
            for key in order:
                if isinstance(key,str) and key.startswith('custom:') and key[7:] in local_ids:orders.append(local_ids[key[7:]])
            if active:
                collapsed.update(local_ids[k] for k in closed if isinstance(k,str) and k in local_ids)
    choices={};active_choices={}
    for item,identity,active in occurrences:
        choices.setdefault(item,set()).add(identity)
        if active:active_choices.setdefault(item,set()).add(identity)
    assigned={}
    for item,candidates in choices.items():
        preferred=active_choices.get(item,set())
        candidates=preferred if preferred else candidates
        if len(candidates)!=1:
            issues.append({'reason':'conflicting_sidebar_membership','item_key':item,'candidate_section_names':[groups[k]['name'] for k in sorted(candidates)]})
        else:assigned[item]=next(iter(candidates))
    for item,identity,_active in occurrences:
        if assigned.get(item)==identity and item not in groups[identity]['itemKeys']:groups[identity]['itemKeys'].append(item)
    order=list(dict.fromkeys([*orders,*groups]))
    sections=[groups[k] for k in order]
    thread_memberships=[]
    for section in sections:
        server_id=section.get('hostSectionIds',{}).get('local')
        if not server_id:continue  # Saved legacy groups are migrated by the native client.
        members=[item[len('codex:thread:local:'):] for item in section['itemKeys'] if item.startswith('codex:thread:local:')]
        for position,tid in enumerate(members):
            previous=thread_sections.get(tid) if thread_sections is not None else None
            if thread_sections is None:
                issues.append({'reason':'unsupported_thread_section_layout','section_name':section['name']})
            elif previous is not None and previous!=server_id:
                issues.append({'reason':'thread_section_database_conflict','section_name':section['name'],'thread_id':tid})
            else:thread_memberships.append({'thread_id':tid,'section_id':server_id,'position':position})
    report={'sidebar_thread_memberships':thread_memberships,'sidebar_sections':len(sections),'sidebar_items':sum(len(s['itemKeys']) for s in sections),
            'sidebar_unavailable_items':list({(x['section_name'],x['item_key']):x for x in skipped}.values()),
            'unresolved_sidebar_conflicts':issues,'sidebar_account_ready':True,'sidebar_message':''}
    if not sections:return {},report
    slot=target_account_slot(target)
    if slot is None:
        report.update(sidebar_account_ready=False,sidebar_message='无法唯一识别目标账号的侧栏账号标记。请用目标实例打开项目侧栏后退出 Codex，再选择它的账号视图文件并预览。')
        return {},report
    legacy_sections=[s['id'] for s in sections if 'local' not in s.get('hostSectionIds',{})]
    value={'sections':deepcopy(sections),'collapsedSectionIds':[groups[k]['id'] for k in order if k in collapsed],
           'sectionOrder':['custom:'+groups[k]['id'] for k in order],
           'appServerLegacySectionIds':legacy_sections,'appServerMigratedHostIds':[] if legacy_sections else ['local']}
    return {SECTIONS:{slot:value}},report
