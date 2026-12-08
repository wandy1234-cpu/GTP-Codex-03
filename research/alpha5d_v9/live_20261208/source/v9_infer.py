#!/usr/bin/env python3
"""Run a saved V9 LightGBM checkpoint against a verified prepared cross-section.

This command performs inference only. It never trains, tunes, publishes, or
freezes a prediction. A publication requires a separate cutoff/evidence review.
All output files are create-only so existing research batches remain intact.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import importlib.metadata
import json
import re
import sys
from pathlib import Path


TZ = dt.timezone(dt.timedelta(hours=8))
SCRIPT_VERSION = 'alpha5d-v9-checkpoint-inference-1'


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def sha256(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def aware_time(value):
    result = dt.datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    if result.tzinfo is None:
        raise ValueError('Every timestamp must contain an explicit timezone.')
    return result


def require(condition, message):
    if not condition:
        raise ValueError(message)


def create_json(path, value):
    with Path(path).open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write('\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prepared', required=True, help='Directory containing a_<key>.json and x_<key>.csv.gz.')
    parser.add_argument('--predict-key', required=True, help='Exact original prepared artifact key, not an invented forecast date.')
    parser.add_argument('--model', required=True, help='Existing trained LightGBM checkpoint; never modified.')
    parser.add_argument('--output', required=True, help='A fresh inference batch directory; existing output files are never replaced.')
    parser.add_argument('--model-version', required=True, help='Provenance label for the saved checkpoint; SHA256 is its immutable identity.')
    parser.add_argument('--cutoff', required=True, help='Actual timezone-aware information cutoff, no later than this execution.')
    parser.add_argument('--expected-forecast-date', default=None, help='Optional external check against source forecast_date.')
    parser.add_argument('--expected-input-hash', default=None, help='Optional external check against the verified original input SHA256.')
    parser.add_argument('--expected-model-hash', default=None, help='Optional immutable checkpoint SHA256 to require.')
    parser.add_argument('--training-receipt', default=None, help='Optional original training receipt, to verify checkpoint hash and training time.')
    args = parser.parse_args()

    started_at = dt.datetime.now(TZ)
    try:
        import numpy as np
        import pandas as pd
        from lightgbm import Booster

        prepared = Path(args.prepared).resolve()
        model_path = Path(args.model).resolve()
        output = Path(args.output).resolve()
        key = args.predict_key
        require(re.fullmatch(r'[A-Za-z0-9_.-]+', key) is not None and key not in ('.', '..'),
                'predict-key must be a safe, exact prepared filename key.')
        source_path = prepared / f'a_{key}.json'
        feature_path = prepared / f'x_{key}.csv.gz'
        source = read_json(source_path)
        cutoff = aware_time(args.cutoff)
        require(cutoff <= started_at, 'The requested cutoff is in the future; a future freeze cannot be inferred now.')
        require(source['status'] == 'VERIFIED', 'Prepared source status is not VERIFIED.')
        require(str(source['key']) == key, 'Prepared source key does not match --predict-key.')

        forecast = str(source['forecast_date'])
        previous_session = str(source['previous_session'])
        forecast_day = dt.date.fromisoformat(forecast)
        previous_day = dt.date.fromisoformat(previous_session)
        require(previous_day < forecast_day, 'previous_session must strictly precede forecast_date.')
        require(isinstance(source['sessions'], list) and len(source['sessions']) == 5
                and source['sessions'] == sorted(set(source['sessions']))
                and source['sessions'][0] == forecast and source['d5'] == source['sessions'][-1],
                'Original five-session forecast window is inconsistent; do not invent a replacement calendar.')
        for session in source['sessions']:
            dt.date.fromisoformat(session)
        source_generated = aware_time(source['generated_at'])
        source_cutoff = aware_time(source['cutoff'])
        previous_close_time = dt.datetime.combine(previous_day, dt.time(15), tzinfo=TZ)
        require(previous_close_time <= source_generated <= cutoff,
                'Prepared input must be generated after its previous-session close and before the actual information cutoff.')
        require(source_generated <= source_cutoff, 'Prepared input was generated after its own declared cutoff.')
        require(re.fullmatch(r'[0-9a-fA-F]{64}', source['input_sha256']) is not None,
                'Source input SHA256 is missing or malformed.')
        if args.expected_forecast_date:
            require(forecast == args.expected_forecast_date, 'Source forecast date differs from the expected date.')
        if args.expected_input_hash:
            require(source['input_sha256'].lower() == args.expected_input_hash.lower(), 'Original input SHA256 differs from the expected value.')
        require(bool(args.model_version.strip()), 'A model version label is required.')

        output_names = ('ranking.json', 'ranking.csv', 'inference_receipt.json')
        require(not any((output / name).exists() for name in output_names),
                'Inference output already exists. Use a new batch directory; historical results are create-only.')
        model_hash = sha256(model_path)
        if args.expected_model_hash:
            require(model_hash == args.expected_model_hash.lower(), 'Checkpoint SHA256 differs from the expected value.')
        training_provenance = None
        if args.training_receipt:
            training_path = Path(args.training_receipt).resolve()
            training = read_json(training_path)
            recorded_hashes = training.get('hashes', {})
            expected_hash = recorded_hashes.get('model.txt', recorded_hashes.get('model_sha256', recorded_hashes.get('model')))
            if isinstance(expected_hash, dict):
                expected_hash = expected_hash.get('sha256')
            require(expected_hash is not None and str(expected_hash).lower() == model_hash,
                    'Training receipt does not identify this checkpoint hash.')
            recorded_version = training.get('model_version', training.get('version'))
            require(recorded_version is not None and recorded_version == args.model_version,
                    'Checkpoint version differs from its original training receipt.')
            trained_time = training.get('trained_at', training.get('training_completed_at', training.get('generated_at', training.get('created_at'))))
            require(trained_time is not None and aware_time(trained_time) <= cutoff,
                    'Training receipt must prove checkpoint completion at or before this inference cutoff.')
            training_provenance = dict(path=str(training_path), sha256=sha256(training_path),
                                       model_version=recorded_version, trained_at=trained_time)

        x_all = pd.read_csv(feature_path, dtype={'symbol': str})
        require(all(c in x_all for c in ('symbol', 'name', 'sector', 'raw_close')), 'Required prepared identity or reference fields are missing.')
        eligible_count = int(source['eligible'])
        require(eligible_count > 0 and len(x_all) == eligible_count
                and x_all.symbol.notna().all() and x_all.symbol.nunique() == eligible_count,
                'Prepared features must contain every source-eligible stock exactly once.')
        require(x_all['name'].notna().all() and x_all['sector'].notna().all(), 'Prepared security names or sectors are missing.')
        require(np.isfinite(x_all.raw_close.to_numpy(dtype=float)).all() and (x_all.raw_close > 0).all(),
                'Prepared raw reference prices must all be positive and finite.')
        if 'eligible_codes' in source:
            require(len(source['eligible_codes']) == eligible_count and set(source['eligible_codes']) == set(x_all.symbol),
                    'Prepared feature symbols do not match the source eligible_codes.')

        model = Booster(model_file=str(model_path))
        feature_names = model.feature_name()
        require(feature_names and len(feature_names) == len(set(feature_names)), 'Saved model feature names are empty or duplicated.')
        require(all(f in x_all for f in feature_names), 'Prepared cross-section is missing a feature required by the saved model.')
        x = x_all[feature_names]
        require(np.isfinite(x.to_numpy(dtype=float)).all(), 'The complete model feature matrix must be finite; no silent row dropping.')
        scores = np.asarray(model.predict(x), dtype=float)
        require(scores.shape == (eligible_count,) and np.isfinite(scores).all(), 'Model did not produce one finite score per eligible stock.')

        reloaded = Booster(model_file=str(model_path))
        require(reloaded.feature_name() == feature_names, 'Feature order changed when checkpoint was reloaded.')
        reload_scores = np.asarray(reloaded.predict(x), dtype=float)
        require(np.array_equal(scores, reload_scores), 'Reloaded checkpoint scores are not exactly identical for the full universe.')
        require(sha256(model_path) == model_hash, 'Checkpoint changed during inference.')
        ranked = x_all[['symbol', 'name', 'sector', 'raw_close'] + feature_names].copy()
        ranked['score'] = scores
        ranked = ranked.sort_values(['score', 'symbol'], ascending=[False, True], kind='mergesort').reset_index(drop=True)
        ranked.insert(0, 'rank', np.arange(1, eligible_count + 1))
        records = ranked.to_dict('records')
        require(len(records) == eligible_count, 'Full ranking unexpectedly lost eligible stocks.')

        generated_at = dt.datetime.now(TZ)
        freeze_time = dt.datetime.combine(forecast_day, dt.time(8, 50), tzinfo=TZ)
        late = generated_at > freeze_time
        run_kind = 'late_research' if late else 'prefreeze_inference'
        publication_state = 'AWAITING_EVIDENCE_REVIEW' if late else 'AWAITING_CUTOFF_AND_EVIDENCE_REVIEW'
        eligible_codes = sorted(x_all.symbol.tolist())
        shared = dict(
            version=args.model_version,
            forecast_date=forecast, previous_session=previous_session,
            sessions=source['sessions'], cutoff=cutoff.isoformat(), generated_at=generated_at.isoformat(),
            run_kind=run_kind, is_0850_live_prediction=False,
            frozen=False, formal_top5_allowed=False, publication_state=publication_state,
            input_sha256=source['input_sha256'], model_sha256=model_hash,
        )
        ranking = dict(
            **shared, schema='alpha5d-v9-inference-ranking-1',
            ranking_health='COMPLETE', ranking=records, top5=records[:5], eligible_codes=eligible_codes,
            score_kind='raw_LightGBM_ranking_score_not_probability',
            validation_status='EXPERIMENTAL_NOT_PROVEN_SUPERIOR_TO_BASELINES',
        )
        output.mkdir(parents=True, exist_ok=True)
        create_json(output / 'ranking.json', ranking)
        with (output / 'ranking.csv').open('x', encoding='utf-8', newline='') as stream:
            ranked.to_csv(stream, index=False)
        saved = read_json(output / 'ranking.json')
        require([r['symbol'] for r in saved['ranking']] == ranked.symbol.tolist(), 'Saved ranking failed exact symbol readback.')
        require(np.array_equal(np.asarray([r['score'] for r in saved['ranking']]), ranked.score.to_numpy()),
                'Saved ranking failed exact score readback.')

        receipt = dict(
            **shared, schema='alpha5d-v9-inference-receipt-1',
            status='INFERENCE_COMPLETE_NOT_FROZEN', script_version=SCRIPT_VERSION,
            started_at=started_at.isoformat(), completed_at=dt.datetime.now(TZ).isoformat(),
            inference_only=True, model_training_performed=False,
            checkpoint_version_origin='training_receipt' if training_provenance else 'caller_supplied_label_with_immutable_checkpoint_hash',
            training_provenance=training_provenance,
            predict_key=key, features=feature_names, eligible_count=eligible_count,
            eligible_codes=eligible_codes, top5=records[:5],
            source_forecast_date=forecast, source_previous_session=previous_session,
            source_generated_at=source['generated_at'], source_declared_cutoff=source['cutoff'],
            source_artifact_id=source.get('artifact_id'), source_artifact_sha256=source.get('artifact_sha256'),
            source_raw_count=source.get('raw_count'), source_scheduled=source.get('scheduled'),
            model_reload_exact=True, model_reload_score_max_abs_diff=0., saved_ranking_exact_readback=True,
            is_historical_forecast_date=forecast_day < generated_at.date(),
            execution_returns_status='UNVERIFIED_NO_PUBLICATION_PRICE_OR_EXECUTION_DATA',
            model_validation_status='EXPERIMENTAL_NOT_PROVEN_SUPERIOR_TO_BASELINES',
            runtime_versions={name: importlib.metadata.version(name) for name in ('lightgbm', 'numpy', 'pandas')},
            hashes={
                'model': {'path': str(model_path), 'sha256': model_hash},
                'prepared_features': {'path': str(feature_path), 'sha256': sha256(feature_path)},
                'prepared_metadata': {'path': str(source_path), 'sha256': sha256(source_path)},
                'ranking.json': sha256(output / 'ranking.json'),
                'ranking.csv': sha256(output / 'ranking.csv'),
            },
            limitations=[
                'This execution reused saved weights; it did not perform new training or tuning.',
                'A complete ranking is not an evidence-reviewed or frozen publication.',
                'Before the forecast-day 08:50 cutoff, this is preliminary inference only.',
                'Generation after forecast-day 08:50 is late_research and cannot be backdated.',
                'No superiority, calibrated probability, or investment return is established by successful inference.',
                'Prepared inputs are checked here; original raw-source validation belongs to the separate prepare workflow.',
            ],
        )
        create_json(output / 'inference_receipt.json', receipt)
        print(json.dumps(dict(
            status=receipt['status'], version=args.model_version, forecast_date=forecast,
            generated_at=generated_at.isoformat(), run_kind=run_kind, is_0850_live_prediction=False,
            frozen=False, eligible_count=eligible_count, model_training_performed=False,
            model_reload_exact=True, model_sha256=model_hash,
            top5=[{'rank': r['rank'], 'symbol': r['symbol'], 'name': r['name'], 'score': r['score']} for r in records[:5]],
            output=str(output), inference_receipt_sha256=sha256(output / 'inference_receipt.json'),
        ), ensure_ascii=False, indent=2, allow_nan=False))
        return 0
    except Exception as error:
        print(json.dumps(dict(status='FAILED', script_version=SCRIPT_VERSION,
                              started_at=started_at.isoformat(), failed_at=dt.datetime.now(TZ).isoformat(),
                              error_type=type(error).__name__, error=str(error),
                              model_training_performed=False, frozen=False), ensure_ascii=False, indent=2), file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
