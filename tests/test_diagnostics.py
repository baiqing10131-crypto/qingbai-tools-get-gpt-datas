import json
from pathlib import Path
import tempfile
import unittest
from qingbai_codex_backup.system import diagnostics as d
class DiagnosticsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='qingbai-log-tests-')
        self.path=d.configure(Path(self.temp.name),'test')
    def tearDown(self):d.close();self.temp.cleanup()
    def records(self):return [json.loads(line) for line in self.path.read_text(encoding='utf-8').splitlines()]
    def test_error_records_stage_traceback_and_correlation_without_values(self):
        with self.assertRaises(RuntimeError):
            with d.operation('copy-settings',target='D:/isolated-test'):
                d.event('sensitive-field',api_key='synthetic-key-must-not-appear',credential={'value':'hidden-value'})
                raise RuntimeError('password=synthetic-password Bearer synthetic-bearer')
        records=self.records();failed=next(r for r in records if r['event']=='operation.failed')
        self.assertEqual(failed['operation'],next(r for r in records if r['event']=='operation.started')['operation'])
        self.assertIn('RuntimeError',failed['traceback'])
        text=self.path.read_text(encoding='utf-8')
        for secret in ('synthetic-key-must-not-appear','hidden-value','synthetic-password','synthetic-bearer'):
            self.assertNotIn(secret,text)
    def test_results_log_only_counters_and_paths(self):
        summary=d.result_summary({'target':'D:/output','files':3,'conversation_statistics':{'threads':2},'thread_items':[{'text':'synthetic-chat-body'}],'globals':{'auth':'synthetic-auth'}})
        d.event('result',**summary)
        self.assertEqual(summary['files'],3)
        self.assertNotIn('synthetic-chat-body',self.path.read_text(encoding='utf-8'))
        self.assertNotIn('synthetic-auth',self.path.read_text(encoding='utf-8'))
    def test_quoted_key_and_connection_uri_redaction(self):
        text=d.clean('failure {"api_key": "synthetic-json-key"} postgres://test:synthetic-uri-password@localhost/db')
        self.assertNotIn('synthetic-json-key',text);self.assertNotIn('synthetic-uri-password',text)
    def test_large_log_rotates_and_preserves_session_identifier(self):
        handler=d._logger.handlers[0];handler.maxBytes=500
        for _ in range(12):d.event('large',message='x'*100)
        self.assertTrue(self.path.with_name(self.path.name+'.1').is_file())
        self.assertTrue(all(r['session'] for r in self.records()))


if __name__=='__main__':unittest.main()
