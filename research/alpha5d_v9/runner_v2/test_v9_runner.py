"""Software regressions only: synthetic examples are not investment backtests."""
import contextlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pandas as pd
from lightgbm import LGBMRanker

import alpha5d_v9_research as runner

HERE = Path(__file__).parent


class RunnerBoundaryTests(unittest.TestCase):
    def test_scheduled_mode_cannot_be_used_after_cutoff_or_for_another_date(self):
        self.assertEqual(runner.validate_run_kind('scheduled_research', '2026-12-08',
            '2026-12-08T08:49:59+08:00'), 'scheduled_research')
        for actual in ['2026-12-08T08:50:01+08:00', '2026-12-09T08:00:00+08:00']:
            with self.assertRaisesRegex(ValueError, 'late_research'):
                runner.validate_run_kind('scheduled_research', '2026-12-08', actual)

    def test_default_prepare_does_not_drop_twentieth_artifact(self):
        with tempfile.TemporaryDirectory(dir=HERE) as folder:
            out = Path(folder)
            manifest = out / 'manifest.json'
            entries = [[str(i), i, str(i)] for i in range(20)]
            runner.dump(manifest, {'artifacts': entries})
            args = runner.argument_parser().parse_args([
                '--phase', 'prepare', '--manifest', str(manifest),
                '--output', str(out), '--input-dir', str(out)])
            self.assertIsNone(args.stop)
            with patch.object(runner, 'prepare_one') as prepare_one:
                runner.prepare(args)
            self.assertEqual(prepare_one.call_count, 20)
            self.assertEqual(prepare_one.call_args.args[-1], '19')

    def test_missing_or_rejected_target_never_falls_back(self):
        args = SimpleNamespace(forecast_date='2026-12-08')
        for metadata in [
            {'2026-12-07': {'status': 'VERIFIED'}},
            {'2026-12-08': {'status': 'REJECTED'}},
        ]:
            with self.assertRaises(ValueError):
                runner.target_date(args, metadata)
        with self.assertRaisesRegex(ValueError, 'required'):
            runner.target_date(SimpleNamespace(forecast_date=None), {
                '2026-12-08': {'status': 'VERIFIED'}})

    def test_rejected_preparation_is_a_failure(self):
        with tempfile.TemporaryDirectory(dir=HERE) as folder:
            out = Path(folder)
            manifest = out / 'manifest.json'
            runner.dump(manifest, {'artifacts': [['today', 20, 'expected']]})
            args = runner.argument_parser().parse_args([
                '--phase', 'prepare', '--manifest', str(manifest),
                '--output', str(out), '--input-dir', str(out)])
            with patch.object(runner, 'prepare_one', side_effect=ValueError('bad hash')):
                with contextlib.redirect_stdout(io.StringIO()):
                    with self.assertRaisesRegex(RuntimeError, 'today'):
                        runner.prepare(args)
            rejection = json.loads((out / 'a_today.json').read_text())
            self.assertEqual(rejection['status'], 'REJECTED')
            self.assertIn('bad hash', rejection['error'])

    def test_legacy_preparation_is_source_checked_then_tamper_detected(self):
        with tempfile.TemporaryDirectory(dir=HERE) as folder:
            out = Path(folder)
            entry = dict(symbol='synthetic', rank=1, score=23.5,
                reference_raw_close=10., sector='TEST',
                features={'r5': .1, 'r20': .3, 'close_pos': .4})
            archive = out / 'alpha5d-evidence-today.zip'
            with zipfile.ZipFile(archive, 'w') as z:
                z.writestr('run/review.json', '{}')
                z.writestr('run/ranking.json', json.dumps({
                    'eligible_codes': ['synthetic'], 'input_sha256': 'synthetic-input',
                    'ranking': [entry]}))
            sha = runner.file_digest(archive)
            runner.dump(out / 'a_today.json', dict(status='VERIFIED', artifact_id=1,
                artifact_sha256=sha, input_sha256='synthetic-input', eligible=1))
            frame = pd.DataFrame([dict(symbol='synthetic', sector='TEST',
                v8_rank=1, v8_score=23.5, raw_close=10., r5=.1, r20=.3, close_pos=.4)])
            frame.to_csv(out / 'x_today.csv.gz', index=False)
            pd.DataFrame([dict(symbol='synthetic', date='2026-12-07', close=10.)]).to_csv(
                out / 'p_today.csv.gz', index=False)
            args = SimpleNamespace(input_dir=str(out))
            loaded = runner.load_prepared_artifact(args, out, 'today', 1, sha)
            self.assertEqual(loaded['eligible_codes'], ['synthetic'])
            self.assertTrue(loaded['metadata_migration']['legacy_source_sha256_reverified'])
            frame.loc[0, 'r5'] = .9
            frame.to_csv(out / 'x_today.csv.gz', index=False)
            with self.assertRaisesRegex(ValueError, 'changed'):
                runner.load_prepared_artifact(args, out, 'today', 1, sha)


class ModelPersistenceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rng = np.random.default_rng(113)
        cls.train_dates = ['2026-11-23', '2026-11-24', '2026-11-25']
        rows = 1200
        cls.training = pd.DataFrame(rng.normal(size=(rows, len(runner.FEATURES))), columns=runner.FEATURES)
        cls.training['symbol'] = [f'synthetic{i:04d}' for i in range(rows)]
        cls.training['forecast_date'] = np.repeat(cls.train_dates, 400)
        cls.training['label_proxy'] = cls.training.r1
        cls.training['grade'] = pd.cut(cls.training.r1, [-np.inf, -.8, -.2, .2, .8, np.inf], labels=False)
        cls.model = LGBMRanker(**runner.PARAMS).fit(
            cls.training[runner.FEATURES], cls.training.grade, group=[400, 400, 400])
        cls.target = pd.DataFrame(rng.normal(size=(27, len(runner.FEATURES))), columns=runner.FEATURES)
        cls.target['symbol'] = [f'synthetic{i:04d}' for i in range(27)]
        cls.target['name'] = 'SYNTHETIC_TEST_ONLY'
        cls.target['sector'] = 'SYNTHETIC'
        cls.target['raw_close'] = 10.
        cls.target['v8_rank'] = np.arange(1, 28)
        cls.target['v8_score'] = np.arange(27.)
        cls.metadata = {
            '2026-12-08': dict(status='VERIFIED', eligible=27,
                eligible_codes=cls.target.symbol.tolist(), previous_session='2026-12-07',
                sessions=['2026-12-08', '2026-12-09', '2026-12-10', '2026-12-11', '2026-12-14'],
                cutoff='2026-12-08T08:50:00+08:00', generated_at='2026-12-08T05:00:00+08:00', input_sha256='SYNTHETIC'),
            '2026-11-23': dict(d5='2026-11-27', label_observed_at='2026-11-30T05:00:00+08:00', missing_label_codes=[]),
            '2026-11-24': dict(d5='2026-11-30', label_observed_at='2026-12-01T05:00:00+08:00', missing_label_codes=[]),
            '2026-11-25': dict(d5='2026-12-01', label_observed_at='2026-12-02T05:00:00+08:00', missing_label_codes=[]),
        }

    def test_full_universe_survives_persistence_and_model_reload(self):
        with tempfile.TemporaryDirectory(dir=HERE) as folder:
            out = Path(folder)
            manifest = out / 'manifest.json'
            runner.dump(manifest, {'synthetic': True})
            args = SimpleNamespace(manifest=str(manifest), run_kind='late_research')
            receipt = runner.export_prediction(out, self.model, self.target, self.training,
                self.metadata, '2026-12-08', self.train_dates, args, runner.now_cn())
            full = json.loads((out / 'full_ranking.json').read_text())
            self.assertEqual(full['eligible_count'], 27)
            self.assertEqual(len(full['ranking']), 27)
            self.assertEqual(set(full['eligible_codes']), set(self.target.symbol))
            self.assertEqual([x['rank'] for x in full['ranking']], list(range(1, 28)))
            self.assertEqual([x['symbol'] for x in full['ranking']],
                runner.ranked(self.target, self.model.predict(self.target[runner.FEATURES])))
            self.assertTrue(receipt['reload_verification']['scores_exactly_equal'])
            self.assertTrue(receipt['reload_verification']['order_exactly_equal'])
            self.assertEqual(receipt['reload_verification']['max_abs_score_difference'], 0.)
            self.assertEqual(receipt['full_ranking_sha256'], runner.file_digest(out / 'full_ranking.json'))
            self.assertEqual(receipt['train_rows'], 1200)
            self.assertFalse(receipt['is_0850_live_prediction'])
            self.assertEqual(receipt['validation_status'], 'EXPERIMENTAL_NOT_VALIDATED')

    def test_purge_or_future_label_rejects_before_export(self):
        for change in [dict(d5='2026-12-08'), dict(label_observed_at='2026-12-08T09:00:00+08:00')]:
            metadata = {key: dict(value) for key, value in self.metadata.items()}
            metadata[self.train_dates[0]].update(change)
            with tempfile.TemporaryDirectory(dir=HERE) as folder:
                with self.assertRaisesRegex(ValueError, 'boundary'):
                    runner.export_prediction(Path(folder), self.model, self.target, self.training,
                        metadata, '2026-12-08', self.train_dates,
                        SimpleNamespace(run_kind='late_research'), runner.now_cn())


if __name__ == '__main__':
    unittest.main()
