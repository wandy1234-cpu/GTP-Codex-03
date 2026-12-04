import json
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path
import alpha5d_persist as x
import alpha5d_pipeline as p

class ResultPersistence(unittest.TestCase):
    def test_old_checkout_cannot_replace_newer_status_but_keeps_its_run(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);stage=root/'stage';dest=root/'destination'
            p.atomic(dest/'pipeline_status.json',{'status':'COMPLETE','started_at':'2026-11-03T09:30:00+08:00'})
            p.atomic(stage/'pipeline_status.json',{'status':'INCOMPLETE','started_at':'2026-11-03T09:20:00+08:00'})
            p.atomic(stage/'runs'/'older-run'/'receipt.json',{'status':'INCOMPLETE'})
            x.apply_result(stage,dest)
            self.assertEqual(json.loads((dest/'pipeline_status.json').read_text())['status'],'COMPLETE')
            self.assertTrue((dest/'runs'/'older-run'/'receipt.json').exists())
    def test_later_failure_is_visible_and_does_not_erase_prior_success(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);stage=root/'stage';dest=root/'destination'
            p.atomic(dest/'pipeline_status.json',{'status':'COMPLETE','started_at':'2026-11-03T09:20:00+08:00'})
            p.atomic(dest/'runs'/'successful'/'ranking.json',{'top5':['preserved']})
            p.atomic(stage/'pipeline_status.json',{'status':'INCOMPLETE','started_at':'2026-11-03T09:30:00+08:00'})
            x.apply_result(stage,dest)
            self.assertEqual(json.loads((dest/'pipeline_status.json').read_text())['status'],'INCOMPLETE')
            self.assertEqual(json.loads((dest/'runs'/'successful'/'ranking.json').read_text())['top5'],['preserved'])
    def test_frozen_evidence_is_create_only(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);stage=root/'stage';dest=root/'destination'
            p.atomic(stage/'pipeline_status.json',{'status':'COMPLETE'})
            p.atomic(stage/'runs'/'frozen'/'ranking.json',{'top5':['changed']})
            p.atomic(dest/'runs'/'frozen'/'ranking.json',{'top5':['original']})
            with self.assertRaisesRegex(ValueError,'Immutable evidence collision'):x.apply_result(stage,dest)
    def test_interrupted_run_cannot_be_staged_as_running_or_complete(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);p.atomic(root/'source'/'pipeline_status.json',{'status':'RUNNING'})
            result=x.stage_result(root/'source',root/'stage','123')
            self.assertEqual(result['status'],'INTERRUPTED');self.assertEqual(result['workflow_run_id'],'123')
    def test_killed_history_attempt_gets_immutable_stage_receipt(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);p.atomic(root/'source'/'pipeline_status.json',
                {'status':'RUNNING','run_id':'20261112T090000','stage':'history'})
            result=x.stage_result(root/'source',root/'stage','123')
            receipt=json.loads((root/'stage'/'runs'/'20261112T090000'/'receipt.json').read_text())
            self.assertEqual(receipt,result);self.assertEqual(receipt['failed_stage'],'history')
            self.assertFalse(receipt['formal_top5_allowed']);self.assertIn('ended_at',receipt)
    def test_runtime_interruption_replaces_only_its_unfinished_receipt(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);run_id='20261112T090000'
            p.atomic(root/'source'/'pipeline_status.json',{'status':'INCOMPLETE','run_id':run_id,'stage':'history'})
            p.atomic(root/'source'/'runs'/run_id/'receipt.json',{'status':'RUNNING','run_id':run_id})
            x.stage_result(root/'source',root/'stage','123')
            receipt=json.loads((root/'stage'/'runs'/run_id/'receipt.json').read_text())
            self.assertEqual(receipt['status'],'INCOMPLETE');self.assertEqual(receipt['failed_stage'],'history')

class AttemptProvenance(unittest.TestCase):
    def test_failure_before_collection_keeps_attempt_and_executed_source(self):
        with tempfile.TemporaryDirectory() as d, patch.dict('os.environ',{'GITHUB_RUN_ATTEMPT':'2','GITHUB_SHA':'executed-source'}):
            root=Path(d)
            result=x.stage_result(root/'missing',root/'stage','123')
            stored=json.loads((root/'stage/attempts/123/2/status.json').read_text())
            self.assertEqual(stored,result)
            self.assertEqual(stored['status'],'FAILED_BEFORE_COLLECTION')
            self.assertEqual(stored['source_commit'],'executed-source')
            self.assertEqual(stored['workflow_run_attempt'],'2')
    def test_rerun_preserves_each_attempt_separately(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            for attempt in ('1','2'):
                with patch.dict('os.environ',{'GITHUB_RUN_ATTEMPT':attempt}):
                    stage=root/('stage'+attempt)
                    x.stage_result(root/'missing',stage,'123')
                    x.apply_result(stage,root/'destination')
            self.assertTrue((root/'destination/attempts/123/1/status.json').exists())
            self.assertTrue((root/'destination/attempts/123/2/status.json').exists())

if __name__=='__main__':unittest.main()
