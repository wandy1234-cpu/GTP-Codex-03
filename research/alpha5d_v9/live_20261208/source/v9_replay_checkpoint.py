#!/usr/bin/env python3
"""Reproduce the registered fit from the archived feature/label matrix.
This validates reproducibility only; it is not a new model or an OOS test.
"""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
from lightgbm import LGBMRanker

p = argparse.ArgumentParser(description=__doc__)
p.add_argument('--run-dir', required=True)
p.add_argument('--prepared', required=True)
args = p.parse_args()
root, prepared = Path(args.run_dir), Path(args.prepared)
receipt = json.loads((root / 'training_receipt.json').read_text())
train = pd.read_csv(root / 'training_data.csv.gz', dtype={'symbol': str}, float_precision='round_trip')
groups = receipt['train_groups']
assert train.groupby('forecast_date', sort=False).size().tolist() == [g['rows'] for g in groups]
assert train.forecast_date.drop_duplicates().tolist() == [g['forecast_date'] for g in groups]
assert len(train) == receipt['train_rows']
model = LGBMRanker(**receipt['parameters']).fit(train[receipt['features']], train.grade.to_numpy(),
                                               group=[g['rows'] for g in groups])
model_path = root / 'reproduced_model.txt'
model.booster_.save_model(str(model_path))
features = pd.read_csv(prepared / ('x_' + receipt['predict_key'] + '.csv.gz'), dtype={'symbol': str})
features = features.sort_values('symbol').reset_index(drop=True)
actual = model.predict(features[receipt['features']])
ranking = json.loads((root / 'ranking.json').read_text())
expected_by_symbol = {r['symbol']: r['score'] for r in ranking['ranking']}
expected = np.array([expected_by_symbol[s] for s in features.symbol])
delta = float(np.max(np.abs(actual - expected)))
reproduced_hash = hashlib.sha256(model_path.read_bytes()).hexdigest()
result = {'status': 'PASS' if delta == 0 else 'FAIL', 'score_max_abs_diff': delta,
          'prediction_count': len(actual), 'train_rows': len(train),
          'original_model_sha256': receipt['hashes']['model.txt'],
          'reproduced_model_sha256': reproduced_hash,
          'model_file_byte_identical': reproduced_hash == receipt['hashes']['model.txt'],
          'purpose': 'Checkpoint reproducibility only, not new training iteration or OOS validation'}
(root / 'checkpoint_reproducibility.json').write_text(json.dumps(result, indent=2) + '\n')
print(json.dumps(result))
assert delta == 0
