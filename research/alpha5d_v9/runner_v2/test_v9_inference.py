"""Boundary tests for inference reuse; synthetic fixtures are not backtests."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import alpha5d_v9_research as research
import infer_v9

HERE = Path(__file__).parent


class InferenceBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=HERE)
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        self.model = self.path/'model.txt'
        self.model.write_text('synthetic model hash fixture')
        self.receipt = dict(model_sha256=research.file_digest(self.model),
            features_sha256=research.digest(research.FEATURES), training_status='TRAINED_AND_RELOAD_VERIFIED',
            forecast_date='2026-12-08', train_latest_d5='2026-12-07', train_dates=['2026-12-01'],
            train_latest_label_observed_at='2026-12-08T05:00:00+08:00', completed_at='2026-12-08T09:41:00+08:00')
        self.target = dict(forecast_date='2026-12-08', cutoff='2026-12-08T08:50:00+08:00')

    def check(self):
        infer_v9.check_checkpoint(self.receipt, self.model, research.FEATURES,
            self.target, '2026-12-08T10:00:00+08:00')

    def test_valid_archived_checkpoint(self):
        self.check()

    def test_wrong_model_hash(self):
        self.model.write_text('changed')
        with self.assertRaisesRegex(ValueError, 'SHA256'):
            self.check()

    def test_future_label_rejected(self):
        self.receipt['train_latest_label_observed_at']='2026-12-08T09:00:00+08:00'
        with self.assertRaisesRegex(ValueError, 'Future training labels'):
            self.check()

    def test_old_target_input_not_reused(self):
        manifest=self.path/'manifest.json'
        manifest.write_text(json.dumps({'artifacts':[['old',1,'sha']]}))
        (self.path/'a_old.json').write_text(json.dumps({'forecast_date':'2026-12-07'}))
        with self.assertRaisesRegex(ValueError, 'old-date fallback forbidden'):
            infer_v9.infer(SimpleNamespace(manifest=str(manifest),prepared_dir=str(self.path),forecast_date='2026-12-08'))

    def test_future_input_generation_rejected_before_scheduled_cutoff(self):
        meta=dict(generated_at='2026-12-08T08:45:00+08:00', cutoff='2026-12-08T08:50:00+08:00')
        with self.assertRaisesRegex(ValueError, 'later than the actual inference start'):
            infer_v9.check_input_time(meta, '2026-12-08T08:40:00+08:00')

    def test_feature_availability_must_pass_clock_and_cutoff(self):
        meta=dict(generated_at='2026-12-08T08:30:00+08:00', cutoff='2026-12-08T08:50:00+08:00')
        for feature_at, actual_at in [
            ('2026-12-08T08:45:00+08:00', '2026-12-08T08:40:00+08:00'),
            ('2026-12-08T09:00:00+08:00', '2026-12-08T10:00:00+08:00'),
        ]:
            with self.assertRaisesRegex(ValueError, 'Feature availability'):
                infer_v9.check_input_time(dict(meta, max_feature_available_at=feature_at), actual_at)
        infer_v9.check_input_time(dict(meta, max_feature_available_at='2026-12-08T08:35:00+08:00'),
            '2026-12-08T08:40:00+08:00')


if __name__=='__main__':
    unittest.main()
