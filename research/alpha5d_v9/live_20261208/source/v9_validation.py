#!/usr/bin/env python3
"""Independent, read-only audit of the V9 fixed-refit experiment.

The script never fits or modifies a model.  It verifies the saved predictions,
the original prepared input metadata, and independently reconstructs which
mature training labels were available at the prediction cutoff.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import re
import sys
from pathlib import Path

import numpy as np
import pandas as pd


EXPECTED_FEATURES = [
    'r1', 'r3', 'r5', 'r20', 'r60', 'accel', 'ma10_dist', 'ma20_slope',
    'breakout20', 'drawdown20', 'prior_drawdown', 'vol_contraction', 'rv20',
    'range_contraction', 'close_pos', 'upper_wick', 'vol_surge', 'amt_ratio',
    'log_amt20', 'up_amount_share', 'sector_r5', 'sector_accel',
    'sector_breadth', 'market_breadth', 'market_median', 'ignition',
    'reversal', 'second_wave',
]
EXPECTED_PARAMETERS = dict(
    objective='lambdarank', n_estimators=120, learning_rate=.035, max_depth=3,
    num_leaves=7, min_child_samples=200, reg_lambda=10., reg_alpha=.1,
    colsample_bytree=.85, random_state=20261207, n_jobs=2, deterministic=True,
    force_col_wise=True, verbosity=-1, lambdarank_truncation_level=50,
    label_gain=[0, 1, 3, 7, 15],
)
TZ = dt.timezone(dt.timedelta(hours=8))


def load_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def sha256(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def stamp(value):
    value = dt.datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    if value.tzinfo is None:
        raise ValueError('Naive datetime is not a valid audit timestamp')
    return value


def symbols(items):
    return [item['symbol'] if isinstance(item, dict) else item for item in items]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-dir', required=True)
    parser.add_argument('--prepared-dir', required=True)
    parser.add_argument('--expected-universe-size', type=int, default=3654)
    parser.add_argument('--expected-forecast', default='2026-12-08')
    parser.add_argument('--expected-version', default='V9.0-poc-2-fixed-refit-20261208')
    parser.add_argument('--expected-input-hash', default=None)
    parser.add_argument('--score-atol', type=float, default=0.)
    parser.add_argument('--output', default=None)
    args = parser.parse_args()
    run = Path(args.run_dir).resolve()
    prepared = Path(args.prepared_dir).resolve()
    report = dict(
        schema='alpha5d-v9-independent-validation-1',
        checked_at=dt.datetime.now(TZ).isoformat(),
        run_dir=str(run), prepared_dir=str(prepared),
        checks=[], failures=[], limitations=[
            'Proxy labels are not independently certified total returns.',
            'Passing this audit proves computation and time discipline, not predictive superiority.',
            'Previously inspected historical folds are reused diagnostics, not fresh holdouts.',
        ],
    )

    def check(condition, label, **details):
        passed = bool(condition)
        report['checks'].append(dict(check=label, passed=passed, **details))
        if not passed:
            report['failures'].append(label)
        return passed

    try:
        from lightgbm import Booster

        receipt = load_json(run / 'training_receipt.json')
        ranking = load_json(run / 'ranking.json')
        key = str(receipt['predict_key'])
        meta = load_json(prepared / f'a_{key}.json')
        feature_path = prepared / f'x_{key}.csv.gz'
        features = pd.read_csv(feature_path, dtype={'symbol': str})
        rows = ranking['ranking']
        ranked_codes = symbols(rows)
        expected_codes = features.symbol.tolist()
        cutoff = stamp(receipt['cutoff'])
        forecast = receipt['forecast_date']

        check(forecast == ranking['forecast_date'] == meta['forecast_date'] == args.expected_forecast,
              'forecast_date_matches_all_inputs')
        check(ranking['version'] == args.expected_version,
              'model_version_is_registered', actual=ranking['version'])
        receipt_version = receipt.get('version', receipt.get('model_version'))
        if receipt_version is not None:
            check(receipt_version == args.expected_version, 'receipt_version_is_registered')
        check(receipt['features'] == EXPECTED_FEATURES, 'registered_28_feature_order')
        check(receipt['parameters'] == EXPECTED_PARAMETERS, 'unchanged_registered_hyperparameters')
        check(meta['status'] == 'VERIFIED', 'predict_source_metadata_verified')
        check(stamp(meta['generated_at']) <= stamp(meta['cutoff']) <= cutoff,
              'predict_input_observed_by_cutoff')
        check(receipt['input_sha256'] == ranking['input_sha256'] == meta['input_sha256'],
              'input_hash_matches_prepared_source')
        if args.expected_input_hash:
            check(receipt['input_sha256'] == args.expected_input_hash,
                  'input_hash_matches_external_expected_value')
        n = args.expected_universe_size
        check(len(rows) == len(features) == len(ranked_codes) == len(set(ranked_codes)) == n,
              'full_unique_prediction_universe', expected=n, actual=len(rows))
        check(int(meta['eligible']) == n, 'source_eligible_count_matches')
        check(set(ranked_codes) == set(expected_codes) == set(ranking['eligible_codes']) == set(receipt['eligible_codes']),
              'no_missing_or_added_eligible_codes')
        check(len(ranking['eligible_codes']) == len(set(ranking['eligible_codes'])) == n
              and len(receipt['eligible_codes']) == len(set(receipt['eligible_codes'])) == n,
              'eligible_code_lists_unique_and_complete')
        scores = np.asarray([r['score'] for r in rows], dtype=float)
        check(np.isfinite(scores).all(), 'finite_scores')
        check(ranked_codes == symbols(sorted(rows, key=lambda r: (-float(r['score']), r['symbol']))),
              'scores_descending_symbol_ascending_on_ties')
        check([r['rank'] for r in rows] == list(range(1, n + 1)), 'consecutive_ranks')
        check(symbols(receipt['top5']) == ranked_codes[:5], 'receipt_top5_matches_complete_ranking')
        if 'top5' in ranking:
            check(symbols(ranking['top5']) == ranked_codes[:5], 'ranking_top5_matches_first_five')

        indexed_features = features.set_index('symbol').loc[ranked_codes]
        x = indexed_features[EXPECTED_FEATURES]
        check(np.isfinite(x.to_numpy()).all(), 'finite_saved_feature_matrix')
        feature_values = np.asarray([[r[f] for f in EXPECTED_FEATURES] for r in rows], dtype=float)
        feature_delta = float(np.max(np.abs(feature_values - x.to_numpy())))
        check(feature_delta <= 1e-12, 'ranking_features_match_original_prepared_input', max_abs_diff=feature_delta)
        for column in ('name', 'sector'):
            check([r[column] for r in rows] == indexed_features[column].tolist(), f'{column}_matches_prepared_input')
        raw_delta = float(np.max(np.abs(np.asarray([r['raw_close'] for r in rows]) - indexed_features.raw_close.to_numpy())))
        check(raw_delta <= 1e-12, 'raw_reference_prices_match_prepared_input', max_abs_diff=raw_delta)

        booster = Booster(model_file=str(run / 'model.txt'))
        check(booster.feature_name() == EXPECTED_FEATURES, 'saved_model_feature_order')
        reloaded_scores = booster.predict(x)
        max_delta = float(np.max(np.abs(reloaded_scores - scores)))
        check(max_delta <= args.score_atol, 'model_reload_all_scores_match',
              max_abs_diff=max_delta, allowed_abs_diff=args.score_atol,
              exact_equal_count=int(np.count_nonzero(reloaded_scores == scores)), total=n)
        reload_order = sorted(zip(ranked_codes, reloaded_scores), key=lambda r: (-float(r[1]), r[0]))
        check([s for s, _ in reload_order] == ranked_codes, 'model_reload_full_ranking_matches')
        check([s for s, _ in reload_order[:5]] == symbols(receipt['top5']), 'model_reload_top5_matches')
        csv = pd.read_csv(run / 'ranking.csv', dtype={'symbol': str})
        check(csv.symbol.tolist() == ranked_codes, 'csv_and_json_symbols_identical')
        check(csv['rank'].tolist() == list(range(1, n + 1)), 'csv_ranks_identical')
        csv_delta = float(np.max(np.abs(csv.score.to_numpy() - scores)))
        check(csv_delta <= 1e-12, 'csv_and_json_scores_identical_to_serialization_precision', max_abs_diff=csv_delta)

        # Read original source metadata, not only the training receipt's claims.
        all_meta = [load_json(p) for p in sorted(prepared.glob('a_*.json'))]
        verified_meta = [m for m in all_meta if m['status'] == 'VERIFIED']
        by_day = {m['forecast_date']: m for m in verified_meta}
        check(len(by_day) == len(verified_meta), 'one_verified_snapshot_per_forecast_date')
        group_days = [g['forecast_date'] for g in receipt['train_groups']]
        check(len(group_days) == len(set(group_days)), 'unique_training_date_groups')
        reconstructed = []
        for source in sorted(verified_meta, key=lambda m: m['forecast_date']):
            day = source['forecast_date']
            if not source['scheduled'] or not day < forecast or not source['d5'] < forecast:
                continue
            vintages = sorted((v for v in verified_meta if v['previous_session'] >= source['d5']
                               and v['forecast_date'] > day), key=lambda v: stamp(v['generated_at']))
            if not vintages:
                continue
            vintage = vintages[0]
            if stamp(vintage['generated_at']) > cutoff:
                continue
            old_x = pd.read_csv(prepared / f"x_{source['key']}.csv.gz", usecols=['symbol'], dtype={'symbol': str})
            wanted = {source['previous_session'], source['d5']}
            selected = []
            for chunk in pd.read_csv(prepared / f"p_{vintage['key']}.csv.gz", dtype={'symbol': str}, chunksize=100000):
                selected.append(chunk.loc[chunk.date.isin(wanted), ['symbol', 'date', 'close']])
            price_rows = pd.concat(selected, ignore_index=True)
            check(not price_rows.duplicated(['symbol', 'date']).any(), f'training_label_prices_unique_{day}')
            prices = price_rows.pivot(index='symbol', columns='date', values='close')
            if wanted.issubset(set(prices.columns)):
                labels = old_x.symbol.map(prices[source['d5']] / prices[source['previous_session']] - 1.)
                label_count = int(labels.notna().sum())
                check(np.isfinite(labels.dropna().to_numpy()).all(), f'finite_training_proxy_labels_{day}')
            else:
                label_count = 0
            if label_count / len(old_x) < .98:
                continue
            reconstructed.append(dict(forecast_date=day, d5=source['d5'], scheduled=source['scheduled'],
                                      label_observed_at=vintage['generated_at'], label_vintage_key=vintage['key'],
                                      rows=label_count, eligible=len(old_x)))
        expected_groups = {g['forecast_date']: g for g in reconstructed}
        check(set(group_days) == set(expected_groups), 'training_groups_match_independently_available_mature_dates',
              expected=sorted(expected_groups), actual=sorted(group_days))
        for group in receipt['train_groups']:
            day = group['forecast_date']
            source = by_day[day]
            scheduled_cutoff = stamp(day + 'T08:50:00+08:00')
            check(group['scheduled'] is True and source['scheduled'] is True and source['run_kind'] == 'scheduled'
                  and stamp(source['generated_at']) <= scheduled_cutoff,
                  f'no_late_training_input_{day}')
            check(group['d5'] == source['d5'] and group['d5'] < forecast,
                  f'training_d5_precedes_prediction_{day}')
            check(stamp(group['label_observed_at']) <= cutoff,
                  f'training_labels_available_by_cutoff_{day}')
            actual = expected_groups.get(day)
            check(actual is not None and stamp(group['label_observed_at']) == stamp(actual['label_observed_at']),
                  f'training_label_observation_matches_actual_source_{day}')
            check(actual is not None and int(group['rows']) == actual['rows'],
                  f'training_label_row_count_independently_reconstructed_{day}',
                  declared=group['rows'], reconstructed=None if actual is None else actual['rows'])
        total_train_rows = sum(int(g['rows']) for g in receipt['train_groups'])
        report['training'] = dict(groups=len(group_days), rows=total_train_rows, independently_reconstructed=reconstructed)
        if 'train_rows' in receipt:
            check(int(receipt['train_rows']) == total_train_rows, 'receipt_total_training_rows_matches_groups')
        report['comparison_with_verified_20261207_fit'] = dict(
            previous_rows=41363, previous_groups=11, current_rows=total_train_rows, current_groups=len(group_days),
            row_delta=total_train_rows - 41363, group_delta=len(group_days) - 11,
            same_counts_as_previous=(total_train_rows == 41363 and len(group_days) == 11),
            note='Equal counts do not by themselves prove identical row identities or values; newly generated predictions can differ with a new prediction input even when training counts are unchanged.',
        )

        known_paths = {name: run / name for name in ('model.txt', 'ranking.json', 'ranking.csv', 'feature_importance.json')}
        known_paths[feature_path.name] = feature_path
        aliases = dict(model='model.txt', model_sha256='model.txt', model_file='model.txt',
                       ranking='ranking.json', ranking_sha256='ranking.json', ranking_json='ranking.json',
                       ranking_csv='ranking.csv', features=feature_path.name, features_sha256=feature_path.name,
                       prepared_features=feature_path.name, feature_importance='feature_importance.json')
        covered = set()
        verified_hashes = {}
        for name, value in receipt['hashes'].items():
            filename = aliases.get(name, name)
            declared = value
            if isinstance(value, dict):
                filename = value.get('path', filename)
                declared = value.get('sha256')
            path = known_paths.get(filename)
            if path is None:
                candidate = Path(filename)
                if candidate.is_absolute():
                    path = candidate
                elif (run / candidate).exists():
                    path = run / candidate
                elif (prepared / candidate).exists():
                    path = prepared / candidate
            if not check(path is not None and path.is_file(), f'declared_hash_file_resolves_{name}'):
                continue
            check(isinstance(declared, str) and re.fullmatch(r'[0-9a-fA-F]{64}', declared) is not None,
                  f'valid_sha256_format_{name}')
            actual = sha256(path)
            check(actual == str(declared).lower(), f'file_hash_matches_receipt_{name}', actual_sha256=actual)
            covered.add(path.resolve())
            verified_hashes[str(path)] = actual
        check(all(path.resolve() in covered for path in known_paths.values()), 'required_model_ranking_features_and_importance_hashes_present')
        report['verified_hashes'] = verified_hashes
        report['training_receipt_sha256'] = sha256(run / 'training_receipt.json')
        report['top5'] = rows[:5]
        report['model_reload_max_abs_diff'] = max_delta
    except Exception as error:
        report['failures'].append('audit_execution_error')
        report['error'] = dict(type=type(error).__name__, message=str(error))
    report['status'] = 'PASS' if not report['failures'] else 'FAIL'
    report['checks_passed'] = sum(c['passed'] for c in report['checks'])
    report['checks_total'] = len(report['checks'])
    rendered = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False) + '\n'
    if args.output:
        Path(args.output).write_text(rendered, encoding='utf-8')
    print(rendered, end='')
    return 0 if report['status'] == 'PASS' else 1


if __name__ == '__main__':
    sys.exit(main())
