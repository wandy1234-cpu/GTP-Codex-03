"""Fast unit tests for candidate timing and tamper rejection. No market-performance tests."""
import datetime as dt
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import quickrefit as q


class GateTests(unittest.TestCase):
    def setUp(self):
        self.m=dict(status='VERIFIED',scheduled=True,run_kind='scheduled',
            forecast_date='2026-12-15',previous_session='2026-12-14',d5='2026-12-21',
            sessions=['2026-12-15','2026-12-16','2026-12-17','2026-12-18','2026-12-21'],
            key='20261215',cutoff='2026-12-15T08:50:00+08:00',generated_at='2026-12-14T19:59:01+08:00',
            max_feature_available_at='2026-12-14T19:59:00+08:00',input_sha256='f'*64,eligible=1)
        self.clock='2026-12-15T08:40:11+08:00'

    def test_preparation(self):
        q.validate_meta(self.m,self.clock)

    def test_no_late_data(self):
        for field in ['generated_at','max_feature_available_at']:
            with self.subTest(field=field), self.assertRaises(ValueError):
                q.validate_meta(dict(self.m,**{field:'2026-12-15T08:40:12+08:00'}),self.clock)

    def test_complete_sessions_only(self):
        with self.assertRaises(ValueError):
            q.validate_meta(dict(self.m,sessions=self.m['sessions'][:4]),self.clock)

    def test_scheduled_only(self):
        with self.assertRaises(ValueError):
            q.validate_meta(dict(self.m,scheduled=False),self.clock)

    def test_no_naive_time(self):
        with self.assertRaises(ValueError):
            q.when(self.clock[:-6])

    def test_cannot_postdate_cutoff(self):
        self.assertEqual(q.timing('2026-12-15','2026-12-15T00:50:00.000001+00:00')[0],'late_research')

    def test_previous_night_is_unpublished(self):
        self.assertEqual(q.timing('2026-12-15','2026-12-14T12:00:00+00:00'),
            ('advance_candidate','PRE_CUTOFF_CANDIDATE_PENDING_PUBLICATION'))

    def test_scheduled_is_unpublished(self):
        self.assertEqual(q.timing('2026-12-15',self.clock),('scheduled_research','PRE_CUTOFF_CANDIDATE_PENDING_PUBLICATION'))

    def test_changed_part_rejected(self):
        with TemporaryDirectory() as tmp:
            folder=Path(tmp)
            source=folder/'data'
            source.write_bytes(b'a'*860161)
            q.split_rows(source,folder)
            (folder/'training_parts/part-001').write_bytes(b'b')
            with self.assertRaisesRegex(ValueError,'Training part mismatch'):
                q.load_rows(folder,{'training_rows_sha256':q.sha(source)})

    def test_manifest_alone_insufficient(self):
        with TemporaryDirectory() as tmp:
            folder=Path(tmp)
            source=folder/'data'
            source.write_bytes(b'a'*860161)
            q.split_rows(source,folder)
            with self.assertRaisesRegex(ValueError,'Training matrix hash mismatch'):
                q.load_rows(folder,{'training_rows_sha256':'0'*64})

    def test_pending_features_must_match(self):
        with TemporaryDirectory() as tmp:
            folder=Path(tmp)
            (folder/'x_20261215.csv.gz').write_bytes(b'x')
            with self.assertRaisesRegex(ValueError,'Feature file changed'):
                q.frame_at(folder,dict(self.m,feature_file_sha256='0'*64))


if __name__=='__main__':
    unittest.main()
