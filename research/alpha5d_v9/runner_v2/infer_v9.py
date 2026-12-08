#!/usr/bin/env python3
"""Reuse an archived V9 checkpoint for a verified target-day universe; never train."""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd
from lightgbm import Booster

import alpha5d_v9_research as research


def check_input_time(meta, started_at):
    started = research.parse(started_at)
    cutoff = research.parse(meta['cutoff'])
    generated = research.parse(meta['generated_at'])
    if generated > started:
        raise ValueError('Input generation is later than the actual inference start')
    if generated > cutoff:
        raise ValueError('Input generation exceeds its stated cutoff')
    if meta.get('max_feature_available_at'):
        if research.parse(meta['max_feature_available_at']) > min(cutoff, started):
            raise ValueError('Feature availability exceeds the actual clock or input cutoff')


def check_checkpoint(receipt, model_path, features, target, actual_at):
    if research.file_digest(model_path) != receipt['model_sha256']:
        raise ValueError('Archived model SHA256 mismatch')
    if features != research.FEATURES or research.digest(features) != receipt['features_sha256']:
        raise ValueError('Archived feature list mismatch')
    if receipt.get('training_status') != 'TRAINED_AND_RELOAD_VERIFIED':
        raise ValueError('Checkpoint has no verified training receipt')
    if receipt['forecast_date'] > target['forecast_date']:
        raise ValueError('Checkpoint originates after the target date')
    if receipt['train_latest_d5'] >= target['forecast_date']:
        raise ValueError('Future training labels cross target date')
    if research.parse(receipt['train_latest_label_observed_at']) > research.parse(target['cutoff']):
        raise ValueError('Future training labels were unavailable at target cutoff')
    if any(day >= target['forecast_date'] for day in receipt['train_dates']):
        raise ValueError('Training dates cross target date')
    completed = receipt.get('completed_at', receipt.get('created_at'))
    if not completed or research.parse(completed) > research.parse(actual_at):
        raise ValueError('Checkpoint training completion is in the future or absent')


def infer(args):
    started = research.now_cn()
    prepared = Path(args.prepared_dir)
    matches = []
    for key, artifact_id, sha in research.manifest_entries(args):
        path = prepared / f'a_{key}.json'
        if path.exists():
            meta = json.loads(path.read_text())
            if meta.get('forecast_date') == args.forecast_date:
                matches.append((key, artifact_id, sha))
    if len(matches) != 1:
        raise ValueError('Requested target input absent, rejected, or ambiguous; old-date fallback forbidden')
    meta = research.load_prepared_artifact(args, prepared, *matches[0])
    research.target_date(args, {meta['forecast_date']: meta})
    research.validate_run_kind(args.run_kind, args.forecast_date, started)
    check_input_time(meta, started)
    model_path = Path(args.model)
    receipt_path = Path(args.training_receipt)
    checkpoint = json.loads(receipt_path.read_text())
    features = json.loads(Path(args.features).read_text())
    check_checkpoint(checkpoint, model_path, features, meta, started)
    # Preserve the training runner's parser contract for prepared feature files.
    frame = pd.read_csv(prepared / f'x_{meta["key"]}.csv.gz', dtype={'symbol': str}).sort_values('symbol').reset_index(drop=True)
    if frame.symbol.duplicated().any() or len(frame) != meta['eligible'] or set(frame.symbol) != set(meta['eligible_codes']):
        raise ValueError('Target eligible universe is incomplete or duplicated')
    if not np.isfinite(frame[features].to_numpy(float)).all():
        raise ValueError('Non-finite target features')
    booster = Booster(model_file=str(model_path))
    if booster.feature_name() != features:
        raise ValueError('Model-embedded feature order mismatch')
    scores = np.asarray(booster.predict(frame[features]), float)
    if len(scores) != len(frame) or not np.isfinite(scores).all():
        raise ValueError('Partial or non-finite inference')
    ranked = frame.assign(score=scores).sort_values(['score', 'symbol'], ascending=[False, True], kind='mergesort').copy()
    ranked['rank'] = np.arange(1, len(ranked) + 1)
    actual = research.now_cn()
    research.validate_run_kind(args.run_kind, args.forecast_date, actual)
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    columns = ['symbol', 'name', 'sector', 'raw_close', 'v8_score', 'v8_rank'] + features
    frame[columns].to_csv(output / 'inference_features.csv', index=False)
    rows = ranked[['rank', 'symbol', 'name', 'sector', 'raw_close', 'v8_score', 'v8_rank', 'score']].rename(columns={'raw_close': 'reference_raw_close'}).to_dict('records')
    common = dict(version=checkpoint['version'], execution_version='V9-archived-inference-20261208',
        status='INFERRED_WITH_ARCHIVED_MODEL_NO_RETRAINING', retrained=False,
        forecast_date=args.forecast_date, previous_session=meta['previous_session'], sessions=meta['sessions'],
        input_cutoff=meta['cutoff'], input_generated_at=meta['generated_at'], input_sha256=meta['input_sha256'],
        started_at=started, created_at=actual, run_kind=args.run_kind, is_0850_live_prediction=False,
        prediction_timing_status='PRE_CUTOFF_CANDIDATE_PENDING_PUBLICATION' if args.run_kind=='scheduled_research' else 'LATE_RESEARCH_NOT_0850_PREDICTION',
        model_sha256=checkpoint['model_sha256'], features_sha256=research.digest(features),
        checkpoint_forecast_date=checkpoint['forecast_date'], checkpoint_training_completed_at=checkpoint.get('completed_at') or checkpoint.get('created_at'),
        checkpoint_train_dates=checkpoint['train_dates'], checkpoint_train_rows=checkpoint['train_rows'],
        checkpoint_latest_label_observed_at=checkpoint['train_latest_label_observed_at'], checkpoint_latest_d5=checkpoint['train_latest_d5'],
        training_receipt_sha256=research.file_digest(receipt_path), source_sha256=research.file_digest(__file__),
        score_semantics='Uncalibrated LambdaRank ranking score; NOT a probability or V8 0-100 score',
        validation_status='EXPERIMENTAL_NOT_VALIDATED', publication_status='NOT_PUBLISHED_BY_INFERENCE_SCRIPT',
        formal_total_return_status='INCOMPLETE')
    full = dict(**common, eligible_count=len(rows), eligible_codes=sorted(frame.symbol.tolist()), ranking=rows, top5=rows[:5])
    research.dump(output / 'full_ranking.json', full)
    result = dict(**common, inference_rows=len(rows), all_eligible_ranked=True,
        manifest_sha256=research.file_digest(args.manifest), prepared_feature_sha256=research.file_digest(prepared / f'x_{meta["key"]}.csv.gz'),
        inference_features_sha256=research.file_digest(output / 'inference_features.csv'),
        full_ranking_sha256=research.file_digest(output / 'full_ranking.json'), top5=rows[:5])
    research.dump(output / 'inference_receipt.json', result)
    return result


def parser():
    p = argparse.ArgumentParser()
    for name in ['forecast-date', 'manifest', 'prepared-dir', 'input-dir', 'model', 'training-receipt', 'features', 'output']:
        p.add_argument('--'+name, required=True)
    p.add_argument('--run-kind', choices=['late_research', 'scheduled_research'], default='late_research')
    return p


if __name__ == '__main__':
    result = infer(parser().parse_args())
    print(json.dumps({key: result[key] for key in ['status', 'forecast_date', 'inference_rows', 'model_sha256', 'retrained']}, ensure_ascii=False))
