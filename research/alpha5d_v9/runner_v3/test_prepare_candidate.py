import json, tempfile, unittest
from unittest.mock import patch
from pathlib import Path
import prepare_candidate as c
class ArchiveTests(unittest.TestCase):
    def test_never_write_official_paths(self):
        with self.assertRaises(ValueError):
            c.push_new(Path('n/a'),Path('data/alpha5d/cohorts/2026-12-15.json'))
    def test_cannot_select_same_day_seed(self):
        with self.assertRaises(ValueError):
            c.choose_base('2026-12-15')
    def test_bad_source(self):
        with tempfile.TemporaryDirectory() as d:
            zip_file=Path(d)/'bad.zip'
            zip_file.write_bytes(b'invalid')
            with self.assertRaises(ValueError):
                c.inspect_source(zip_file,{'digest':'0'*64},123)
    def test_prior_complete_only(self):
        with tempfile.TemporaryDirectory() as d, patch.object(c,'ROOT',Path(d)):
            seed=Path(d)/'candidates/2026-12-15/3'
            seed.mkdir(parents=True)
            (seed/'model.txt').write_text('example')
            for day,num,kind in [('2026-12-15',3,'advance_candidate'),('2026-12-15',5,'late_research'),('2026-12-16',6,'scheduled_research')]:
                receipt=Path(d)/'verified'/day/(str(num)+'.json')
                receipt.parent.mkdir(exist_ok=True,parents=True)
                receipt.write_text(json.dumps(dict(forecast_date=day,status='ARCHIVE_BYTES_MATCH_REPLAY_VERIFIED',
                  files=c.index(seed),candidate_kind=kind,artifact_id=num,is_0850_live_prediction=False,
                  input_generated_at=day+'T07:00:00+08:00')))
            self.assertEqual(c.choose_base('2026-12-16'),seed)
            (seed/'model.txt').write_text('tampered')
            with self.assertRaises(ValueError):
                c.choose_base('2026-12-16')
