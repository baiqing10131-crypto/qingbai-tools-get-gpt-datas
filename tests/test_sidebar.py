import unittest
from copy import deepcopy
from qingbai_codex_backup.core import sidebar_state as s
def group(gid='one',server='native-one',name='资料',items=()):
    value={'id':gid,'name':name,'itemKeys':list(items)}
    if server:value['hostSectionIds']={'local':server}
    return value


def atoms(groups,account='source-slot'):
    return {s.SECTIONS:{account:{'sections':groups,'sectionOrder':['custom:'+g['id'] for g in groups],'collapsedSectionIds':[]}}}


class SidebarMergeTests(unittest.TestCase):
    def setUp(self):
        self.aliases={'p1':'p1','old-one':'p1','p2':'p2'};self.legacy={'p1':'new-one','p2':'p2'}
        self.target={s.SHARED:{s.CHAT_SIDEBAR:{'target-slot':{}}}}
        self.db=[{'id':'native-one','name':'资料'},{'id':'native-two','name':'资料'}]
    def merge(self,source,target=None):
        return s.merge_sidebar(source,self.target if target is None else target,self.aliases,self.legacy,{'t1'},self.db,{'t1':None})
    def sections(self,output):return output[s.SECTIONS]['target-slot']['sections']
    def test_inactive_members_merge_by_native_section_id_and_rebase_project_alias(self):
        source={s.SHARED:atoms([group()]),s.SCOPE:{'inactive':{'old':{'atoms':atoms([group('different-id',items=['codex:project:old-one'])])}}}}
        out,report=self.merge(source)
        self.assertEqual(len(self.sections(out)),1);self.assertEqual(self.sections(out)[0]['itemKeys'],['codex:project:new-one'])
        self.assertTrue(report['sidebar_account_ready']);self.assertFalse(report['unresolved_sidebar_conflicts'])
    def test_current_owner_atoms_members_are_retained_without_copying_other_preferences(self):
        source={s.OWNER:'source-owner',s.OWNER_ATOMS+'source-owner':{**atoms([group(items=['codex:thread:local:t1'])]),'prompt-history':{'private':'do-not-copy'}}}
        out,report=self.merge(source)
        self.assertEqual(set(out),{s.SECTIONS});self.assertEqual(report['sidebar_items'],1)
    def test_same_names_with_different_native_ids_are_not_merged(self):
        out,report=self.merge({s.SHARED:atoms([group(items=['codex:project:p1']),group('two','native-two',items=['codex:project:p2'])])})
        self.assertEqual(report['sidebar_sections'],2)
    def test_ambiguous_inactive_membership_is_reported(self):
        source={s.SCOPE:{'inactive':{'a':{'atoms':atoms([group(items=['codex:project:p1'])])},'b':{'atoms':atoms([group('two','native-two',items=['codex:project:p1'])])}}}}
        out,report=self.merge(source)
        self.assertEqual(report['sidebar_items'],0)
        self.assertEqual(report['unresolved_sidebar_conflicts'][0]['reason'],'conflicting_sidebar_membership')
    def test_explicit_current_membership_wins_over_inactive_other_group(self):
        source={s.SHARED:atoms([group(items=['codex:project:p1'])]),s.SCOPE:{'inactive':{'old':{'atoms':atoms([group('two','native-two',items=['codex:project:p1'])])}}}}
        out,report=self.merge(source)
        self.assertFalse(report['unresolved_sidebar_conflicts']);self.assertEqual(self.sections(out)[0]['itemKeys'],['codex:project:new-one'])
        self.assertEqual(self.sections(out)[1]['itemKeys'],[])
    def test_account_slot_is_not_guessed_and_other_owner_slots_are_ignored(self):
        source={s.SHARED:atoms([group(items=['codex:project:p1'])])}
        out,report=self.merge(source,{s.OWNER:'target-owner',s.OWNER_ATOMS+'other-owner':self.target[s.SHARED]})
        self.assertFalse(out);self.assertFalse(report['sidebar_account_ready'])
    def test_target_current_owner_slot_wins_over_shared_old_slot(self):
        target={s.OWNER:'target-owner',s.SHARED:{s.CHAT_SIDEBAR:{'old-slot':{}}},s.OWNER_ATOMS+'target-owner':{s.CHAT_SIDEBAR:{'target-slot':{}}}}
        self.assertEqual(s.target_account_slot(target),'target-slot')
    def test_cloud_remote_and_missing_items_are_reported_not_registered(self):
        source={s.SHARED:atoms([group(items=['chatgpt:project:cloud-only','codex:thread:remote:t1','codex:project:missing','codex:thread:local:t1'])])}
        out,report=self.merge(source)
        self.assertEqual(report['sidebar_items'],1);self.assertEqual(len(report['sidebar_unavailable_items']),3)
        self.assertEqual(self.sections(out)[0]['itemKeys'],['codex:thread:local:t1'])
    def test_legacy_group_without_native_replica_is_left_for_native_migration(self):
        out,report=self.merge({s.SHARED:atoms([group(server=None,items=['codex:project:p1'])])})
        bucket=out[s.SECTIONS]['target-slot'];self.assertEqual(bucket['appServerLegacySectionIds'],['one']);self.assertEqual(bucket['appServerMigratedHostIds'],[])
    def test_conflicting_section_binding_is_not_merged(self):
        out,report=self.merge({s.SHARED:atoms([group(),group(server='native-two')])})
        self.assertTrue(report['unresolved_sidebar_conflicts'])
    def test_native_thread_membership_is_planned_for_copied_database(self):
        out,report=self.merge({s.SHARED:atoms([group(items=['codex:thread:local:t1'])])})
        self.assertEqual(report['sidebar_thread_memberships'],[{'thread_id':'t1','section_id':'native-one','position':0}])
    def test_conflicting_database_thread_section_stops_instead_of_moving(self):
        source={s.SHARED:atoms([group(items=['codex:thread:local:t1'])])}
        out,report=s.merge_sidebar(source,self.target,self.aliases,self.legacy,{'t1'},self.db,{'t1':'native-two'})
        self.assertEqual(report['unresolved_sidebar_conflicts'][0]['reason'],'thread_section_database_conflict')
    def test_explicitly_deleted_current_section_is_not_resurrected_from_old_cache(self):
        current=atoms([]);current[s.SECTIONS]['source-slot']['appServerDeletedSectionIds']=['native-one']
        source={s.SHARED:current,s.SCOPE:{'inactive':{'old':{'atoms':atoms([group(items=['codex:project:p1'])])}}}}
        out,report=self.merge(source);self.assertFalse(out);self.assertEqual(report['sidebar_sections'],0)
    def test_source_objects_are_not_modified(self):
        source={s.SHARED:atoms([group(items=['codex:project:p1'])])};before=deepcopy(source)
        self.merge(source);self.assertEqual(source,before)


if __name__=='__main__':unittest.main()
