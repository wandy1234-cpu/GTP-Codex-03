"""Synthetic unit tests. Never produce market forecasts or remote writes."""
import copy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import v9_freeze as gate


class Gates(unittest.TestCase):
    def setUp(self):
        self.day = '2026-12-15'
        self.start = '2026-12-15T08:37:00+08:00'
        self.tick = gate.stamp('2026-12-15T08:43:00+08:00')
        clock = patch.object(gate, 'now', side_effect=lambda: self.tick)
        clock.start()
        self.addCleanup(clock.stop)
        self.info = dict(forecast_date=self.day, previous_session='2026-12-14',
                         candidate_kind='advance_candidate', candidate_completed_at='2026-12-14T21:31:00+08:00',
                         candidate_created_at='2026-12-14T21:30:55+08:00',
                         archive_committed_at='2026-12-14T21:32:00+08:00',
                         input_generated_at='2026-12-14T21:30:00+08:00',
                         model_sha256='1'*64, input_sha256='2'*64, baseline20=list('abcde'))
        self.full = dict(created_at=self.info['candidate_created_at'], run_kind='advance_candidate',
                         is_0850_live_prediction=False, prediction_timing_status='PRE_CUTOFF_CANDIDATE_PENDING_PUBLICATION',
                         eligible_codes=list('abcdefghijklmnopqrst'))
        self.full['ranking']=[dict(symbol=s) for s in self.full['eligible_codes']]
        self.info['top5']=self.full['ranking'][:5]
        self.receipt = dict(self.full, started_at='2026-12-14T21:30:12+08:00',
                            completed_at=self.info['candidate_completed_at'])
        self.pre = gate.preflight(self.info, self.start)
        self.tick = gate.stamp('2026-12-15T08:50:30+08:00')
        source = dict(url='https://example.invalid/fixture',first_public_at='2026-12-14T18:43:00+08:00',
                      retrieved_at='2026-12-15T08:50:04+08:00')
        item = dict(finding='synthetic',sources=[source])
        self.review = dict(status='PASSED', prefreeze_sha256=self.pre['record_sha256'], forecast_date=self.day,
                           through='2026-12-15T08:50:00+08:00', refreshed_at='2026-12-15T08:50:08+08:00',
                           input_sha256='2'*64,model_sha256='1'*64, calendar_verified=True, industry_verified=True,
                           source_timing_verified=True, rerank_required=False, unresolved_blockers=[],
                           top20=[dict(item, symbol=s) for s in self.full['eligible_codes']],
                           sectors=[dict(item,sector=x) for x in range(3)], refresh=item,
                           cards=[dict(symbol=s, hypothesis='fixture',risk='fixture', confirmation='fixture',
                                       invalidation='fixture', action='WAIT') for s in 'abcde'])

    def freeze(self):
        return gate.freeze_pair(self.info,self.full,self.pre,self.review,self.start)

    def test_advance_never_self_publishes(self):
        gate.candidate_time(self.info, self.full, self.receipt)
        self.assertFalse(self.pre['is_0850_live_prediction'])
        self.assertEqual(len(self.freeze()), 2)

    def test_before_close_rejected(self):
        self.info['input_generated_at']='2026-12-14T14:59:59+08:00'
        with self.assertRaises(ValueError):
            gate.candidate_time(self.info, self.full, self.receipt)

    def test_not_yet_available_input(self):
        self.info['input_generated_at']='2026-12-14T21:30:13+08:00'
        with self.assertRaises(ValueError):
            gate.candidate_time(self.info, self.full, self.receipt)

    def test_inference_finishes_late(self):
        self.receipt['completed_at']='2026-12-15T08:50:01+08:00'
        with self.assertRaises(ValueError):
            gate.candidate_time(self.info, self.full, self.receipt)

    def test_late_cannot_be_promoted(self):
        self.tick = gate.stamp('2026-12-15T08:43:00+08:00')
        self.info['candidate_kind']='late_research'
        with self.assertRaises(ValueError):
            gate.preflight(self.info,self.start)

    def test_no_prefreeze_if_run_started_after_cutoff(self):
        self.tick = gate.stamp('2026-12-15T08:56:00+08:00')
        with self.assertRaises(ValueError):
            gate.preflight(self.info,'2026-12-15T08:55:53+08:00')

    def test_no_future_readback(self):
        self.tick = gate.stamp('2026-12-15T08:43:00+08:00')
        self.info['archive_committed_at']='2026-12-15T08:43:01+08:00'
        with self.assertRaises(ValueError):
            gate.preflight(self.info, self.start)

    def test_no_early_freeze(self):
        self.tick = gate.stamp('2026-12-15T08:49:59.999999+08:00')
        with self.assertRaises(ValueError):
            self.freeze()

    def test_missing_review(self):
        self.review = {}
        with self.assertRaises(ValueError):
            self.freeze()

    def test_no_early_update(self):
        self.review['refreshed_at']='2026-12-15T08:49:59+08:00'
        with self.assertRaises(ValueError):
            self.freeze()

    def test_unresolved_review(self):
        self.review['unresolved_blockers']=['pending']
        with self.assertRaises(ValueError):
            self.freeze()

    def test_no_future_news(self):
        self.review['top20'][0]['sources'][0]['first_public_at']='2026-12-15T08:50:01+08:00'
        with self.assertRaises(ValueError):
            self.freeze()

    def test_no_positive_undated_event(self):
        item=self.review['top20'][0]['sources'][0]
        item.pop('first_public_at')
        item.update(timing='UNVERIFIED', scored=True)
        with self.assertRaises(ValueError):
            self.freeze()

    def test_no_rank_replacement(self):
        self.review['top20'][0]['symbol']='z'
        with self.assertRaises(ValueError):
            self.freeze()

    def test_incomplete_coverage(self):
        self.review['top20'].pop()
        with self.assertRaises(ValueError):
            self.freeze()

    def test_no_missing_risk(self):
        self.review['cards'][0]['risk']=''
        with self.assertRaises(ValueError):
            self.freeze()

    def test_no_changed_prefreeze(self):
        self.pre=copy.deepcopy(self.pre)
        self.pre['evidence']['model_sha256']='f'*64
        with self.assertRaises(ValueError):
            self.freeze()

    def test_missing_offset(self):
        with self.assertRaises(ValueError):
            gate.stamp('2026-12-15T08:50:00')

    def test_create_only(self):
        with TemporaryDirectory() as d:
            p=Path(d)/'new.json'
            gate.write_new(p, {'original':True})
            with self.assertRaises(FileExistsError):
                gate.write_new(p, {'original':False})
            self.assertTrue(gate.read(p)['original'])

    def test_readback_not_identical(self):
        with TemporaryDirectory() as d:
            p=Path(d)
            (p/'readback').mkdir()
            (p/'new.json').write_text('one')
            (p/'readback/new.json').write_text('two')
            with self.assertRaises(ValueError):
                gate.check_copy(p,p/'readback','new.json')

    def test_no_local_alias(self):
        with TemporaryDirectory() as d:
            p=Path(d)
            (p/'new.json').write_text('one')
            with self.assertRaises(ValueError):
                gate.check_copy(p,p,'new.json')

    def test_incremental_receipt_is_training(self):
        training = dict(retrained=True,status='TRAINED_AND_RELOAD_VERIFIED',new_train_rows=7,
                        train_dates=['A','B'],new_train_dates=['B'])
        pred = dict(training, training_receipt_sha256='abc')
        self.assertTrue(gate.classify_receipts(training, pred, True, 'abc'))

    def test_incremental_receipt_wrong_training_date(self):
        training = dict(retrained=True,status='TRAINED_AND_RELOAD_VERIFIED',new_train_rows=7,
                        train_dates=['A','B'],new_train_dates=['B'])
        pred = dict(training, training_receipt_sha256='abc', new_train_dates=['A'])
        with self.assertRaises(ValueError):
            gate.classify_receipts(training, pred, True, 'abc')

    def test_inference_receipt_without_new_rows(self):
        train = dict(completed_at='2026-12-14T06:22:01+08:00')
        pred = dict(training_receipt_sha256='abc', started_at=self.start, retrained=False,
                    status='INFERRED_WITH_ARCHIVED_MODEL_NO_RETRAINING', new_train_rows=0,new_train_dates=[])
        self.assertFalse(gate.classify_receipts(train, pred, True, 'abc'))

    def test_inference_receipt_with_new_rows(self):
        train = dict(completed_at='2026-12-14T06:22:01+08:00')
        pred = dict(training_receipt_sha256='abc', started_at=self.start, retrained=False,
                    status='INFERRED_WITH_ARCHIVED_MODEL_NO_RETRAINING', new_train_rows=7,new_train_dates=[])
        with self.assertRaises(ValueError):
            gate.classify_receipts(train, pred, True, 'abc')

    def test_freeze_confirm_roundtrip_and_change_detection(self):
        from types import SimpleNamespace
        import shutil
        with TemporaryDirectory() as d:
            root=Path(d)
            args=SimpleNamespace(mode='freeze', started_at=self.start, forecast_date=self.day,
                                 archive_committed_at=self.info['archive_committed_at'],
                                 prefreeze=root/'prep.json',review=root/'external.json',
                                 out=root/'staged',published=root/'readback',
                                 publication_commit='b'*40, publication_committed_at=self.tick.isoformat())
            gate.write_new(args.prefreeze,self.pre)
            gate.write_new(args.review,self.review)
            with patch.object(gate,'producer',return_value=(self.info,None)), \
                    patch.object(gate,'candidate',return_value=self.full):
                staged=gate.run(args)
                self.assertEqual(staged['status'],'STAGED_NOT_PUBLISHED')
                with self.assertRaises(ValueError):
                    gate.run(args)
                args.mode='confirm'
                shutil.copytree(args.out,args.published)
                confirmed=gate.run(args)
                self.assertEqual(confirmed['status'],'FORMAL_RESEARCH_READBACK_VERIFIED')
                (args.published/staged['files'][0]).write_text('{}')
                with self.assertRaises(ValueError):
                    gate.run(args)


if __name__ == '__main__':
    unittest.main()
