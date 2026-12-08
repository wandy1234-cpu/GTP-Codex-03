#!/usr/bin/env python3
"""Fixed-parameter V9 refit and full-universe late research publication.

Imports the verified 2026-12-07 feature implementation. No parameter search,
no production V8 writes, no orders, and no claim of validated total returns.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import importlib.metadata
import json
import platform
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
from lightgbm import Booster, LGBMRanker

sys.path.insert(0, str(Path(__file__).parent / 'v9_source'))
from alpha5d_v9_research import FEATURES, PARAMS, grade, parse

VERSION = 'V9.0-poc-2-fixed-refit-20261208'
TZ = dt.timezone(dt.timedelta(hours=8))


def now():
    return dt.datetime.now(TZ).isoformat()


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def dump(path, obj):
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, indent=2,
                                   allow_nan=False) + '\n', encoding='utf-8')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--prepared', required=True)
    ap.add_argument('--manifest', required=True)
    ap.add_argument('--preregistration', required=True)
    ap.add_argument('--output', required=True)
    ap.add_argument('--predict-key', default='20261208')
    args = ap.parse_args()
    out, prepared = Path(args.output), Path(args.prepared)
    out.mkdir(parents=True, exist_ok=True)
    started, timer = now(), time.monotonic()
    reg = json.loads(Path(args.preregistration).read_text())
    assert reg['version'] == VERSION and reg['parameters'] == PARAMS
    assert reg['features'] == FEATURES
    assert sha(Path(__file__).parent / 'v9_source/alpha5d_v9_research.py') == reg['original_script_sha256']
    cutoff = parse(reg['training_information_cutoff'])
    assert parse(reg['registered_at']) <= parse(started)
    assert cutoff <= parse(started)
    manifest = json.loads(Path(args.manifest).read_text())
    metas = []
    for key, artifact_id, artifact_sha in manifest['artifacts']:
        meta = json.loads((prepared / f'a_{key}.json').read_text())
        assert meta['status'] == 'VERIFIED', (key, meta)
        assert meta['artifact_id'] == artifact_id and meta['artifact_sha256'] == artifact_sha
        assert parse(meta['generated_at']) <= cutoff
        metas.append(meta)
    metas.sort(key=lambda m: m['forecast_date'])
    assert len({m['forecast_date'] for m in metas}) == len(metas)
    prediction_meta = next(m for m in metas if m['key'] == args.predict_key)
    day = prediction_meta['forecast_date']
    assert day == reg['forecast_date']
    prediction = pd.read_csv(prepared / f'x_{args.predict_key}.csv.gz', dtype={'symbol': str})
    prediction = prediction.sort_values('symbol').reset_index(drop=True)
    assert len(prediction) == prediction_meta['eligible'] == reg['expected_prediction_rows']
    assert prediction.symbol.is_unique

    price_cache = {}
    training, train_groups, ledger = [], [], []
    for meta in metas:
        key = meta['key']
        g = pd.read_csv(prepared / f'x_{key}.csv.gz', dtype={'symbol': str})
        g = g.sort_values('symbol').reset_index(drop=True)
        row = {**meta, 'missing_label_codes': [], 'label_coverage': 0,
               'training_included': False, 'label_basis': 'same_later_vintage_adjusted_close_proxy'}
        if meta['d5'] >= day:
            row['training_exclusion'] = 'D5_NOT_BEFORE_PREDICTION_DATE'
            ledger.append(row)
            continue
        vintages = sorted((v for v in metas if v['previous_session'] >= meta['d5']
                           and v['forecast_date'] > meta['forecast_date']
                           and parse(v['generated_at']) <= cutoff),
                          key=lambda v: parse(v['generated_at']))
        if not vintages:
            row['training_exclusion'] = 'NO_MATURE_OBSERVED_LABEL_VINTAGE'
            ledger.append(row)
            continue
        vintage = vintages[0]
        if vintage['key'] not in price_cache:
            price_cache[vintage['key']] = pd.read_csv(
                prepared / f'p_{vintage["key"]}.csv.gz', dtype={'symbol': str}
            ).pivot(index='symbol', columns='date', values='close')
        prices = price_cache[vintage['key']]
        d0, d5 = meta['previous_session'], meta['d5']
        g['label_proxy'] = np.nan
        if d0 in prices and d5 in prices:
            g['label_proxy'] = g.symbol.map(prices[d5] / prices[d0] - 1)
        assert np.isfinite(g.loc[g.label_proxy.notna(), 'label_proxy']).all()
        row.update(label_vintage=vintage['forecast_date'], label_vintage_key=vintage['key'],
                   label_observed_at=vintage['generated_at'],
                   label_coverage=int(g.label_proxy.notna().sum()),
                   missing_label_codes=g.loc[g.label_proxy.isna(), 'symbol'].tolist(),
                   label_price_file_sha256=sha(prepared / f'p_{vintage["key"]}.csv.gz'))
        if not meta['scheduled']:
            row['training_exclusion'] = 'ORIGINAL_FEATURE_SNAPSHOT_NOT_SCHEDULED'
        elif row['label_coverage'] / len(g) < 0.98:
            row['training_exclusion'] = 'PROXY_LABEL_COVERAGE_BELOW_REGISTERED_98_PERCENT'
        else:
            t = g.loc[g.label_proxy.notna()].copy()
            t['forecast_date'] = meta['forecast_date']
            t['grade'] = grade(t)
            assert np.isfinite(t[FEATURES].to_numpy()).all()
            training.append(t)
            train_groups.append(dict(
                forecast_date=meta['forecast_date'], previous_session=d0, d5=d5,
                scheduled=meta['scheduled'], key=key, rows=len(t), eligible=len(g),
                label_observed_at=vintage['generated_at'], label_vintage_key=vintage['key'],
                missing_label_codes=row['missing_label_codes'],
                input_sha256=meta['input_sha256'],
                feature_file_sha256=sha(prepared / f'x_{key}.csv.gz'),
                label_price_file_sha256=row['label_price_file_sha256']))
            row['training_included'] = True
        ledger.append(row)
    assert len(training) >= 3
    t = pd.concat(training, ignore_index=True)
    t.to_csv(out / 'training_data.csv.gz', index=False,
             compression={'method': 'gzip', 'mtime': 0})
    dump(out / 'label_ledger.json', ledger)
    print('TRAIN_START', VERSION, len(t), 'rows', len(training), 'date_groups', flush=True)
    fit_started = now()
    model = LGBMRanker(**PARAMS).fit(t[FEATURES], t.grade.to_numpy(),
                                   group=[len(g) for g in training])
    fit_completed = now()
    model.booster_.save_model(str(out / 'model.txt'))
    scores = model.predict(prediction[FEATURES])
    assert np.isfinite(scores).all()
    reload_scores = Booster(model_file=str(out / 'model.txt')).predict(prediction[FEATURES])
    delta = float(np.max(np.abs(scores - reload_scores)))
    assert delta == 0, delta
    ranked = prediction.assign(score=scores).sort_values(
        ['score', 'symbol'], ascending=[False, True], kind='mergesort').reset_index(drop=True)
    ranked['rank'] = np.arange(1, len(ranked) + 1)
    records = ranked.to_dict('records')
    generated = now()
    eligible_codes = sorted(prediction.symbol.tolist())
    ranking = dict(version=VERSION, forecast_date=day,
                   previous_session=prediction_meta['previous_session'],
                   sessions=prediction_meta['sessions'], generated_at=generated,
                   run_kind='late_research', is_0850_live_prediction=False,
                   training_information_cutoff=reg['training_information_cutoff'],
                   original_input_cutoff=prediction_meta['cutoff'],
                   input_sha256=prediction_meta['input_sha256'],
                   eligible_codes=eligible_codes, ranking=records, top5=records[:5],
                   score_semantics='Uncalibrated LambdaRank relevance score; not probability or expected return',
                   model_sha256=sha(out / 'model.txt'),
                   formal_total_return_status='INCOMPLETE', validation_status='EXPERIMENTAL_NOT_PROMOTED')
    dump(out / 'ranking.json', ranking)
    ranked.to_csv(out / 'ranking.csv', index=False)
    importance = dict(zip(FEATURES, map(float, model.booster_.feature_importance(importance_type='gain'))))
    dump(out / 'feature_importance.json', importance)
    prediction_file = prepared / f'x_{args.predict_key}.csv.gz'
    hashes = {name: sha(out / name) for name in ['model.txt', 'ranking.json', 'ranking.csv',
              'feature_importance.json', 'training_data.csv.gz', 'label_ledger.json']}
    hashes[prediction_file.name] = sha(prediction_file)
    hashes['preregistration.json'] = sha(args.preregistration)
    hashes['artifact_manifest_20261208.json'] = sha(args.manifest)
    hashes['v9_refit_20261208.py'] = sha(__file__)
    receipt = dict(
        schema='alpha5d-v9-fixed-refit-2', version=VERSION,
        status='TRAINED_AND_FULL_UNIVERSE_INFERRED_EXPERIMENTAL',
        forecast_date=day, previous_session=prediction_meta['previous_session'],
        sessions=prediction_meta['sessions'], cutoff=reg['training_information_cutoff'],
        prediction_input_cutoff=prediction_meta['cutoff'],
        started_at=started, fit_started_at=fit_started, fit_completed_at=fit_completed,
        generated_at=generated, elapsed_seconds=time.monotonic()-timer,
        predict_key=args.predict_key, run_kind='late_research', is_0850_live_prediction=False,
        features=FEATURES, parameters=PARAMS,
        artifact_count=len(metas), verified_snapshot_rows=sum(m['eligible'] for m in metas),
        train_rows=len(t), train_date_count=len(training), train_groups=train_groups,
        train_missing_proxy_labels=sum(len(g['missing_label_codes']) for g in train_groups),
        new_training_rows_vs_previous_poc=len(t)-41363,
        new_training_dates_vs_previous_poc=len(training)-11,
        prediction_rows=len(prediction), raw_count=prediction_meta['raw_count'],
        input_sha256=prediction_meta['input_sha256'], eligible_codes=eligible_codes,
        top5=records[:5], hashes=hashes,
        model_reload_max_abs_diff=delta, model_reload_exact=delta == 0,
        environment={'python': platform.python_version(), **{p: importlib.metadata.version(p)
                     for p in ['numpy', 'pandas', 'lightgbm', 'scikit-learn']}},
        label_basis='Same later-vintage adjusted-close ratio; independent corporate-action total return certification INCOMPLETE',
        evaluation={'old_four_folds': 'REUSED_DIAGNOSTIC_NOT_NEW_OOS',
                    'new_independent_oos_completed': False,
                    'forward_cohort': 'starts only at actual late publication',
                    'return_since_previous_close': 'retrospective benchmark includes prepublication moves',
                    'publication_price': 'UNVERIFIED', 'execution_return': 'UNVERIFIED'},
        validated_superiority=False, private_portfolio_data_used=False,
        original_v8_publication_modified=False)
    dump(out / 'training_receipt.json', receipt)
    print('TRAIN_COMPLETE', json.dumps({k: receipt[k] for k in [
        'version', 'train_rows', 'train_date_count', 'new_training_rows_vs_previous_poc',
        'prediction_rows', 'model_reload_exact', 'generated_at', 'elapsed_seconds']}, ensure_ascii=False), flush=True)
    print('V9_TOP5', ranked.head(5)[['rank', 'symbol', 'name', 'raw_close', 'score', 'v8_rank']].to_json(orient='records', force_ascii=False), flush=True)


if __name__ == '__main__':
    main()
