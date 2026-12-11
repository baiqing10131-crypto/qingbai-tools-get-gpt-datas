import datetime as dt
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from qingbai_codex_backup.system import app_time as t
from qingbai_codex_backup.core import archive as c
from qingbai_codex_backup.system import diagnostics as diag
from qingbai_codex_backup.core import default_restore as d
from qingbai_codex_backup.ui import support as ui
class TimeTests(unittest.TestCase):
    def setUp(self):
        self.old=t.name();t.configure()
        self.temp=tempfile.TemporaryDirectory(prefix='qingbai-time-');self.base=Path(self.temp.name)
        self.config=self.base/'settings.json'
    def tearDown(self):
        diag.close();t.configure(self.old);self.temp.cleanup()
    def test_default_and_utc_conversion_crosses_date(self):
        self.assertEqual(t.name(),'UTC+08:00')
        self.assertEqual(t.format_timestamp('2026-11-17T20:13:14Z'),'2026-11-18 04:13:14 UTC+08:00')
        self.assertEqual(dt.datetime.fromisoformat(c.stamp()).utcoffset(),dt.timedelta(hours=8))
    def test_half_hour_quarter_hour_and_negative_offset(self):
        for offset,expected in [('UTC+05:30','05:30:00'),('UTC+05:45','05:45:00'),('UTC-03:30','20:30:00')]:
            t.configure(offset);self.assertIn(expected,t.format_timestamp('2026-11-17T00:00:00+00:00'))
        self.assertIn('未注明时区',t.format_timestamp('2026-11-17T00:00:00'))
        self.assertEqual(t.format_timestamp('unknown'),'unknown')
    def test_invalid_offsets_do_not_change_active_setting(self):
        for value in ['UTC+14:01','UTC-12:01','UTC+08:60','+24:00','08:00','Asia/Shanghai',None]:
            with self.assertRaises(ValueError):t.configure(value)
            self.assertEqual(t.name(),'UTC+08:00')
    def test_timezone_and_workspace_preserve_each_other_and_unknown_keys(self):
        c.save(self.config,{'extra':'keep'})
        ui.write_timezone(self.config,'+05:30')
        self.assertEqual(ui.read_workspace(self.config),ui.default_workspace())
        ui.write_workspace(self.config,self.base/'work')
        ui.write_timezone(self.config,'UTC+08:00')
        self.assertEqual(c.load(self.config),{'extra':'keep','display_timezone':'UTC+08:00','format':'qingbai-codex-ui-v1','workspace':str(self.base/'work')})
        t.configure('UTC-04:00');t.read_setting(self.config);self.assertEqual(t.name(),'UTC+08:00')
    def test_corrupt_settings_not_overwritten_and_invalid_save_has_no_output(self):
        with self.assertRaises(ValueError):ui.write_timezone(self.config,'oops')
        self.assertFalse(self.config.exists())
        self.config.write_text('bad-json')
        for action in [lambda:ui.write_timezone(self.config,'UTC+08:00'),lambda:ui.write_workspace(self.config,self.base/'work')]:
            with self.assertRaises(c.DataError):action()
            self.assertEqual(self.config.read_text(),'bad-json')
    def test_new_names_logs_and_stamps_use_one_timezone(self):
        instant=dt.datetime(2026,11,18,0,1,2,tzinfo=dt.timezone(dt.timedelta(hours=8)))
        with patch.object(t,'now',return_value=instant):
            path=diag.configure(self.base/'logs')
            diag.event('test.time');output=ui.new_output(self.base,'backup')
            self.assertIn('20261118-000102',path.name);self.assertIn('20261118-000102',output.name)
            self.assertEqual(dt.datetime.fromisoformat(c.stamp()),instant)
        records=[json.loads(line) for line in path.read_text('utf-8').splitlines()]
        self.assertTrue(all(item['time'].endswith('+08:00') for item in records))
    def test_friendly_display_converts_old_time_without_modifying_input(self):
        result={'backup_created_at':'2026-11-17T20:13:14+00:00'};original=json.dumps(result)
        self.assertIn('2026-11-18 04:13:14 UTC+08:00',ui.friendly_result('预览',result))
        self.assertEqual(json.dumps(result),original)
    def test_cli_logs_load_saved_timezone(self):
        c.save(self.config,{'display_timezone':'UTC+05:45'})
        path=diag.configure(self.base/'logs',settings=self.config)
        self.assertEqual(t.name(),'UTC+05:45')
        self.assertIn('+05:45',path.read_text('utf-8'))


@unittest.skipUnless(os.name=='nt','Windows process checks')
class ProcessTests(unittest.TestCase):
    def running(self,names):
        reply=subprocess.CompletedProcess([],0,json.dumps(names).encode(),b'')
        with patch.object(d.subprocess,'run',return_value=reply):return d.running_clients()
    def test_exact_browser_host_and_sandbox_service_do_not_block(self):
        self.assertEqual(self.running(['codex-chrome-native-host','CODEX-CHROME-NATIVE-HOST','codex-windows-sandbox-service']),[])
    def test_real_clients_and_similar_names_still_block(self):
        names=['ChatGPT','codex','cockpit-tools','codex-code-mode-host','codex-chrome-native-host-other']
        self.assertEqual(self.running(['codex-chrome-native-host',*names]),names)
    def test_single_name_and_empty_list(self):
        self.assertEqual(self.running('codex'),['codex']);self.assertEqual(self.running([]),[])
    def test_invalid_json_structure_and_failed_enumeration_stop(self):
        for value in [None,{},[None],['']]:
            with self.assertRaises(c.DataError):self.running(value)
        with patch.object(d.subprocess,'run',return_value=subprocess.CompletedProcess([],1,b'',b'failed')):
            with self.assertRaises(c.DataError):d.running_clients()
