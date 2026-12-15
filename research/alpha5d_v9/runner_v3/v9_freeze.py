#!/usr/bin/env python3
"""Verify the bytes supplied by a GitHub reader, then stage a create-only research freeze.
No broker connection, publication side effects or adjustable clock. See USAGE.md.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
from io import BytesIO
import json
import math
from pathlib import Path
import re
import zipfile

CN = dt.timezone(dt.timedelta(hours=8))
GIT_HASH = re.compile(r'[0-9a-f]{40}')
FEATURE_DIGEST = 'c2425b073127b8ac5496473b330509a0958de1788ba9feb99ddc79f0bff8eb7a'
PARAM_DIGEST = 'd9480deaaf29055e32147bf72a6d304dfd72a60c6dd41cc98c67ac953c00f643'


def now():
    return dt.datetime.now(CN)


def stamp(value):
    t = dt.datetime.fromisoformat(value)
    require(t.utcoffset() is not None, 'timestamp without offset')
    return t.astimezone(CN)


def deadline(day):
    return stamp(day + 'T08:50:00+08:00')


def require(test, reason):
    if not test:
        raise ValueError(reason)


def sha(path):
    with Path(path).open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def digest(value):
    data = json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


def read(path):
    return json.loads(Path(path).read_bytes())


def write_new(path, obj):
    data = json.dumps(obj, indent=2, ensure_ascii=False, allow_nan=False) + '\n'
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8', newline='\n') as f:
        f.write(data)


def check_copy(original, fetched, name):
    left, right = original / name, fetched / name
    require(left.is_file() and right.is_file(), 'missing original or readback file ' + name)
    require(not left.samefile(right), 'remote readback must be an independent file ' + name)
    fingerprint = sha(left)
    require(fingerprint == sha(right), 'readback mismatch ' + name)
    return fingerprint


def check_pages(m, node, contents):
    end = m['terminal_page']
    require(m == contents['manifest'] and end > 0 and m['terminal_verified'] is True and
            m['missing_pages'] == [] and m['successful_pages'] == list(range(1, end + 1)) and
            len(m['page_counts']) == len(m['source_urls']) == end and all(m['source_urls']) and
            sum(m['page_counts']) == m['raw_rows'] == len(contents['records']), 'incomplete pages ' + node)
    require(all(row['symbol'].startswith(node[:2]) for row in contents['records']), 'wrong exchange')


def check_samples(samples, prev, universe):
    boards = {r['board'] for r in samples}
    require({'sh_main','star','sz_main','chinext'} <= boards and
            len({r['symbol'] for r in samples}) == len(samples) >= 20, 'cross-source sample coverage')
    for r in samples:
        prices = [r[k] for k in ('sina_close','tencent_close','daily_close')] + [universe[r['symbol']]['raw_close']]
        require(r['identity_matches'] is True and r['security_date'] == prev and
                len(set(r['source_urls'])) >= 2 and min(prices) > 0 and
                all(math.isclose(p, prices[0], abs_tol=1e-6, rel_tol=0) for p in prices), 'sample ' + r['symbol'])


def producer(a):
    """Reconcile immutable public V8 receipt, input, review and price history with V9 universe."""
    import pandas as pd
    import alpha5d_v9_research as runner
    target, end = a.forecast_date, deadline(a.forecast_date)
    checksum = sha(a.artifact)
    require(checksum == a.artifact_sha256.removeprefix('sha256:'), 'original artifact SHA256')
    require(a.artifact_id > 0 and a.workflow_run_id > 0 and GIT_HASH.fullmatch(a.source_commit), 'source identity')
    with zipfile.ZipFile(a.artifact) as z:
        paths = [p for p in z.namelist() if p.endswith('/review.json')]
        require(len(paths) == 1 and len(z.namelist()) == len(set(z.namelist())), 'ambiguous artifact')
        prefix = paths[0][:-len('review.json')]
        def member(name):
            with z.open(prefix + name + '.json') as f:
                return json.load(f)
        checks = {}
        for name in ('receipt.json','review.json','ranking.json'):
            checks[name] = sha(a.producer / name)
            require(hashlib.sha256(z.read(prefix + name)).hexdigest() == checks[name], 'producer mismatch ' + name)
        rc, rv, rk = (member(k) for k in ('receipt','review','ranking'))
        raw = member('input')
        industry = member('industry')
        pages = {k: member(k) for k in ('sh_a','sz_a')}
    require(prefix == 'runs/' + rc['run_id'] + '/', 'run ID mismatch')
    ih = digest(raw)
    require(ih == rv['input_sha256'] == rk['input_sha256'] == rc['input_sha256'], 'normalized input SHA256')
    prev, sessions = rv['previous_session'], rv['sessions']
    require(raw['forecast_date'] == rv['forecast_date'] == rc['forecast_date'] == target and
            raw['previous_session'] == rc['previous_session'] == prev < target and
            rc['sessions'] == sessions == sorted(set(sessions)) and len(sessions) == 5 and
            sessions[0] == target and rc['calendar_source'] and
            all(dt.date.fromisoformat(d).weekday() < 5 for d in [prev] + sessions), 'dated sessions')
    require(rc['status'] == rk['ranking_health'] == rv['ranking_health'] == 'COMPLETE' and
            rk['version'] == rv['ranker_version'] == rc['ranker_version'] == 'V8.0-bootstrap-1' and
            not rc['history_missing'] and not rk['errors'] and not rc['errors'], 'incomplete producer')
    require(raw['data_commit'] == rv['data_commit'] == rk['data_commit'] and
            all(stamp(x['cutoff']) == end for x in (rv, raw, rk)) and
            all(x['generated_at'] == rv['generated_at'] and x['run_kind'] == 'scheduled'
                for x in (rv, raw, rk, rc)) and
            stamp(rc['started_at']) <= stamp(rv['generated_at']) <= stamp(rc['ended_at']) <= min(end, now()),
            'source timestamps or kind')
    raw_by_code = {r['symbol']:r for r in raw['universe']}
    n = len(raw_by_code)
    require(n == len(raw['universe']) == raw['coverage']['unique_count'] == rc['raw_count'] ==
            rv['input_count'] == rk['input_count'], 'universe size')
    quotes = []
    for node, records in pages.items():
        require(rc['coverage'][node] == raw['coverage'][node], 'coverage conflict')
        check_pages(rc['coverage'][node], node, records)
        quotes.extend(records['records'])
    require(len(quotes) == n and {r['symbol'] for r in quotes} == set(raw_by_code), 'quote symbols')
    require(rv['sample_checks'] == raw['coverage']['samples'] and
            rc['verified_sample_count'] == len(rv['sample_checks']), 'sample manifest')
    check_samples(rv['sample_checks'], prev, raw_by_code)
    ia = rv['industry_source_audit']
    require(ia == industry['audit'] == raw['industry_source_audit'] == rc['industry_source_audit'] and
            ia['covered_required_codes'] == ia['required_codes'] > 0, 'industry coverage')
    snapshot = ia.get('snapshot') or {}
    if snapshot.get('observed_at'):
        require(stamp(snapshot['observed_at']) <= stamp(rv['generated_at']), 'future industry snapshot')
    assignment = rk['industry_assignment_audit']
    require(assignment['top5_order_invariant'] is True and
            1 <= assignment['scenarios_verified'] == assignment['scenarios_required'] <= 16, 'industry scenarios')
    histories = 0
    for symbol, u in raw_by_code.items():
        require(stamp(u['available_at']) <= stamp(rv['generated_at']), 'future feature ' + symbol)
        if u['eligible']:
            bars = u['bars']
            dates = [b['date'] for b in bars]
            require(u['asof_date'] == prev and u['sector'] and u['sector'] in industry['memberships'][symbol]['sector_options']
                    and u['source_urls'] and u['adjustment_basis'] and u['amount_unit']=='CNY'
                    and len(dates) >= 61 and dates == sorted(set(dates)) and dates[-1] == prev,
                    'history or sector ' + symbol)
            histories += 1
    require(histories == ia['required_codes'] <= rc['history_success'], 'industry/history count')
    codes, rows = rv['eligible_codes'], rk['ranking']
    require(len(codes) == len(set(codes)) == len(rows) == rv['eligible_count'] == rk['verified_histories'] >= 20
            and sorted(codes) == sorted(rk['eligible_codes']) == sorted(r['symbol'] for r in rows)
            and rv['excluded'] == rk['excluded'] and not (set(codes) & set(rv['excluded']))
            and set(codes) | set(rv['excluded']) == set(raw_by_code), 'V8 eligible partition')
    require(rc['top5'] == rv['top5'] == rk['top5'] == rows[:5] and rv['top20'] == rows[:20]
            and all(r['rank'] == i and raw_by_code[r['symbol']]['eligible'] for i,r in enumerate(rows,1)),
            'V8 rank inconsistency')
    baseline = [r['symbol'] for r in sorted(rows,key=lambda r:(-r['features']['r20'],r['symbol']))[:5]]
    require(baseline == rv['baselines']['momentum20_top5'] == rk['baselines']['momentum20_top5'], 'baseline')
    frame = pd.DataFrame([runner.feature_row(raw_by_code[r['symbol']], r) for r in rows])
    frame['above_ma10'] = frame.ma10_dist >= 0
    groups = frame.groupby('sector',sort=True)
    frame['sector_r5'] = groups.r5.transform('median')
    frame['sector_accel'] = groups.accel.transform('median')
    frame['sector_breadth'] = groups.above_ma10.transform('mean')
    frame['market_breadth'] = float((frame.r1>0).mean())
    frame['market_median'] = float(frame.r1.median())
    info = dict(forecast_date=target, previous_session=prev, sessions=sessions,
                cutoff=end.isoformat(), calendar_source=rc['calendar_source'], source_repo_commit=a.source_commit,
                data_commit=rv['data_commit'], producer_run_id=rc['run_id'], workflow_run_id=a.workflow_run_id,
                artifact_id=a.artifact_id, artifact_sha256=checksum, input_sha256=ih,
                input_generated_at=rv['generated_at'], source_files_sha256=checks,
                coverage=dict(raw=n, eligible=len(rows), history=rc['history_success'], industry=histories,
                              samples=rc['verified_sample_count'], pages=sum(v['terminal_page'] for v in rc['coverage'].values())),
                industry_snapshot_at=snapshot.get('observed_at'), baseline20=baseline,
                v8_comparison=[r['symbol'] for r in rows[:5]], eligible_codes_sha256=digest(sorted(codes)))
    return info, frame.sort_values('symbol').reset_index(drop=True)


def candidate_time(info, the_rank, receipt):
    day = info['forecast_date']
    cutoff = deadline(day)
    started = stamp(receipt['started_at'])
    created = stamp(the_rank['created_at'])
    finished = stamp(receipt.get('completed_at', receipt['created_at']))
    earliest = stamp(info['previous_session'] + 'T15:00:00+08:00')
    require(earliest <= stamp(info['input_generated_at']) <= started <= created <= finished <= now(),
            'candidate clock or input availability')
    require(receipt['run_kind'] == the_rank['run_kind'] and the_rank['is_0850_live_prediction'] is False
            and receipt['is_0850_live_prediction'] is False, 'runner cannot self-publish')
    kind = the_rank['run_kind']
    require(kind in ('advance_candidate', 'scheduled_research', 'late_research'), 'unknown candidate kind')
    if kind != 'late_research':
        require(finished <= cutoff, 'completion after deadline')
        require(the_rank['prediction_timing_status'] == 'PRE_CUTOFF_CANDIDATE_PENDING_PUBLICATION', 'candidate timing label')
    if kind == 'scheduled_research':
        require(started.date() == cutoff.date(), 'scheduled start must be on forecast day')


def file_or_parts(folder, name):
    """Resolve plain runner outputs or the split training/proof package without extracting arbitrary paths."""
    direct = folder / name
    if direct.is_file():
        return direct.read_bytes(), direct
    if name == 'model.txt':
        alias = folder/'v9_lambdarank_poc.txt'
        return alias.read_bytes(), alias
    if name == 'training_rows.csv.gz':
        manifest = folder/'training_parts/manifest.json'
        m = read(manifest)
        require(m['file'] == name and m['parts'], 'training parts manifest')
        chunks = []
        for i, part in enumerate(m['parts']):
            require(i == part['index'] and re.fullmatch('training_parts/part-[0-9]+', part['path']),
                    'training part index or path')
            payload = (folder/part['path']).read_bytes()
            require(len(payload) == part['bytes'] and hashlib.sha256(payload).hexdigest() == part['sha256'],
                    'training part integrity')
            chunks.append(payload)
        data = b''.join(chunks)
        require(len(data) == m['bytes'] and hashlib.sha256(data).hexdigest() == m['sha256'], 'matrix SHA256')
        return data, manifest
    if name == 'inference_features.csv':
        archive = folder/'evidence.zip'
        bundle = read(folder/'bundle_manifest.json')
        require(sha(archive) == bundle['zip_sha256'], 'evidence archive SHA256')
        with zipfile.ZipFile(archive) as z:
            prefix = 'fit/' + name
            require(z.namelist().count(prefix) == 1, 'ambiguous feature matrix')
            payload = z.read(prefix)
            require(hashlib.sha256(payload).hexdigest() == bundle['members'][prefix], 'feature member SHA256')
        return payload, archive
    raise FileNotFoundError(direct)


def compare_files(local, remote, names):
    hashes = {}
    materialized = {}
    for name in names:
        left, source = file_or_parts(local, name)
        right, fetched = file_or_parts(remote, name)
        require(not source.samefile(fetched), 'readback must be an independent copy ' + name)
        require(left == right, 'readback differs ' + name)
        hashes[name] = hashlib.sha256(right).hexdigest()
        materialized[name] = right
    return hashes, materialized


def classify_receipts(train, pred, has_inference, training_sha):
    if not has_inference:
        require('retrained' not in train, 'incremental runner missing inference receipt')
        return True
    retrained = pred['retrained']
    require(type(retrained) is bool and pred['training_receipt_sha256'] == training_sha, 'training receipt reference')
    if retrained:
        require(pred['status'] == 'TRAINED_AND_RELOAD_VERIFIED' and train.get('retrained') is True and
                all(train[k] == v for k,v in pred.items() if k != 'training_receipt_sha256') and
                pred['new_train_rows'] > 0 and pred['new_train_dates'] and
                pred['train_dates'][-len(pred['new_train_dates']):] == pred['new_train_dates'],
                'inconsistent new training receipts')
    else:
        require(stamp(train['completed_at']) <= stamp(pred['started_at']) and
                pred['status'] == 'INFERRED_WITH_ARCHIVED_MODEL_NO_RETRAINING' and
                pred.get('new_train_rows',0) == 0 and not pred.get('new_train_dates'),
                'inference checkpoint availability')
    return retrained


def quick_archive(a, info, full, pred, train):
    name = 'verification.json'
    receipt = read(a.remote/name)
    key = check_copy(a.candidate, a.remote, name)
    require(receipt['status'] == 'PASS' and receipt['runner'] == pred['runner_version'] and
            stamp(pred['completed_at']) <= stamp(receipt['verified_at']) <= now()
            and all(receipt[k] == pred[k] for k in ('forecast_date','run_kind','retrained','model_sha256',
                'created_at','input_sha256','full_ranking_sha256','train_rows','new_train_rows'))
            and receipt['eligible_count'] == full['eligible_count'], 'quickrefit verification')
    if pred['run_kind'] != 'late_research':
        require(stamp(receipt['verified_at']) <= deadline(info['forecast_date']), 'quick verification late')
    files = receipt['files']
    for rel, expected in files.items():
        require(not Path(rel).is_absolute() and '..' not in Path(rel).parts, 'invalid archive path')
        require(check_copy(a.candidate, a.remote, rel) == expected,'quickrefit file mismatch ' + rel)
    require({'model.txt','features.json','full_ranking.json','training_receipt.json','training_parts/manifest.json',
             'artifact_manifest.json','parameters.json','inference_features.csv','inference_receipt.json',
             'label_ledger.json'} <= set(files), 'incomplete quickrefit manifest')
    manifest = read(a.remote/'artifact_manifest.json')
    require(files['artifact_manifest.json'] == pred['manifest_sha256']
            and manifest['input_sha256'] == info['input_sha256']
            and manifest['artifacts'] == [[info['forecast_date'].replace('-',''),info['artifact_id'],info['artifact_sha256']]]
            and manifest['label_ledger_sha256'] == files['label_ledger.json'], 'quickrefit artifact mismatch')
    ledger = read(a.remote/'label_ledger.json')
    for entry in ledger:
        require(entry['scheduled'] is True and entry['d5'] <= info['previous_session'] < info['forecast_date'] and
                entry['observed_at'] == info['input_generated_at'] and
                entry['source_input_sha256'] == info['input_sha256'] and
                entry['source_artifact_id'] == info['artifact_id'] and
                entry['eligible'] == entry['rows'] + len(entry['missing_codes']) and
                entry['included'] == (entry['rows']/entry['eligible'] >= .98), 'label maturity or coverage')
    require(pred['new_train_dates'] == [r['forecast_date'] for r in ledger if r['included']] and
            pred['new_train_rows'] == sum(r['rows'] for r in ledger if r['included']) and
            pred['train_dates'] == train['train_dates'] and pred['train_rows'] == train['train_rows'],
            'incremental training ledger mismatch')
    pending = []
    for name in files:
        if name.startswith('pending/a_'):
            m = read(a.remote/name)
            require(m['feature_file_sha256'] == files['pending/x_' + m['key'] + '.csv.gz'], 'pending matrix digest')
            pending.append(m['forecast_date'])
    require(info['forecast_date'] in pending and sorted(set(pending)) == receipt['pending_dates'], 'pending dates')
    info.update(runner_readback_sha256=key, runner_files_verified=len(files), verified_at=receipt['verified_at'])


def candidate(a, info, expected):
    """Replay all scores using the independently fetched archive bytes."""
    import numpy as np
    import pandas as pd
    from lightgbm import Booster
    require(GIT_HASH.fullmatch(a.archive_commit), 'archive needs immutable Git commit')
    directory = a.remote
    # Checkpoint and prediction can be archived under distinct paths, but the caller
    # must materialize both from the recorded commit into two independent folders.
    model = 'model.txt'
    has_inference = (directory/'inference_receipt.json').is_file()
    names = [model, 'full_ranking.json', 'training_receipt.json', 'training_rows.csv.gz',
             'inference_features.csv', 'features.json']
    if has_inference:
        names.append('inference_receipt.json')
    hashes, raw = compare_files(a.candidate, directory, names)
    full = read(directory/'full_ranking.json')
    train = read(directory/'training_receipt.json')
    pred = read(directory/'inference_receipt.json') if has_inference else train
    features = read(directory/'features.json')
    date = info['forecast_date']
    for k in ('forecast_date','previous_session','sessions','input_sha256','input_generated_at'):
        require(info[k] == pred[k] == full[k], 'prediction mismatch ' + k)
    require(stamp(full['input_cutoff']) == stamp(pred['input_cutoff']) == deadline(date) and
            full['created_at'] == pred['created_at'] and full['version'] == pred['version'] == train['version'],
            'prediction metadata')
    candidate_time(info, full, pred)
    require(FEATURE_DIGEST == digest(features) == full['features_sha256'] == pred['features_sha256'] ==
            train['features_sha256'] and train['parameters_sha256'] == PARAM_DIGEST, 'changed feature or parameter contract')
    require(hashes[model] == train['model_sha256'] == full['model_sha256'] == pred['model_sha256'] and
            hashes['training_rows.csv.gz'] == train['training_rows_sha256'] and
            hashes['full_ranking.json'] == pred['full_ranking_sha256'] and
            hashes['inference_features.csv'] == pred['inference_features_sha256'], 'receipt file hashes')
    require(train['training_status'] == 'TRAINED_AND_RELOAD_VERIFIED' and
            train['train_latest_d5'] < train['forecast_date'] <= date and
            max(train['train_dates']) <= train['train_latest_d5'] and
            stamp(train['train_latest_label_observed_at']) <= min(stamp(train['started_at']), stamp(train['input_cutoff'])) and
            stamp(train['started_at']) <= stamp(train['completed_at']) <= now(), 'training cutoff or status')
    retrained = classify_receipts(train, pred, has_inference, hashes['training_receipt.json'])
    if pred.get('runner_version','').startswith('V9-quickrefit-'):
        quick_archive(a, info, full, pred, train)
    train_rows = pd.read_csv(BytesIO(raw['training_rows.csv.gz']), compression='gzip', dtype={'symbol':str}, float_precision='round_trip')
    counts = train_rows.groupby('forecast_date',sort=True).size()
    require(len(train_rows) == train['train_rows'] and counts.index.tolist() == train['train_dates'] and
            counts.tolist() == train['train_group_sizes'] and not train_rows.duplicated(['forecast_date','symbol']).any()
            and np.isfinite(train_rows[features + ['grade','label_proxy']].to_numpy()).all(), 'training matrix')
    frame = pd.read_csv(BytesIO(raw['inference_features.csv']), dtype={'symbol':str}, float_precision='round_trip',
                        keep_default_na=False).sort_values('symbol').reset_index(drop=True)
    codes = expected.symbol.tolist()
    rows = full['ranking']
    require(frame.symbol.tolist() == codes == sorted(full['eligible_codes']) == sorted(r['symbol'] for r in rows)
            and len(codes) == pred['inference_rows'] == full['eligible_count'] and pred['all_eligible_ranked'] is True,
            'universe changed or incomplete')
    for k in ('sector','name','v8_rank'):
        require(expected[k].tolist() == frame[k].tolist(), 'inference mismatch ' + k)
    numeric = features + ['raw_close','v8_score']
    require(np.isfinite(frame[numeric].to_numpy()).all() and
            np.allclose(frame[numeric], expected[numeric], atol=1e-12,rtol=1e-12), 'raw feature replay')
    booster = Booster(model_str=raw[model].decode('utf-8'))
    require(booster.feature_name() == features and booster.num_trees() == 120, 'model schema')
    scores = booster.predict(frame[features], num_threads=2)
    require(np.isfinite(scores).all(), 'nonfinite scores')
    order = sorted(range(len(codes)), key=lambda i:(-scores[i], codes[i]))
    by_symbol = frame.set_index('symbol').to_dict('index')
    for rank, (i, row) in enumerate(zip(order, rows, strict=True), 1):
        ref = by_symbol[codes[i]]
        require(row['rank'] == rank and row['symbol'] == codes[i] and row['score'] == scores[i] and
                all(row[k] == ref[k] for k in ('name','sector','v8_rank','v8_score')) and
                row['reference_raw_close'] == ref['raw_close'], 'prediction row mismatch rank ' + str(rank))
    require(rows[:5] == full['top5'] and [r['symbol'] for r in rows[:5]] == [r['symbol'] for r in pred['top5']],
            'selection order')
    info.update(archive_commit=a.archive_commit, archive_files_sha256=hashes,
                archive_committed_at=a.archive_committed_at, model_version=full['version'],
                model_sha256=hashes[model], candidate_created_at=full['created_at'],
                candidate_completed_at=pred.get('completed_at', pred['created_at']), candidate_kind=full['run_kind'],
                training_rows=train['train_rows'], training_groups=len(counts), retrained=retrained,
                training_latest_d5=train['train_latest_d5'], training_missing=train['missing_training_labels_total'],
                replay_rows=len(rows), max_abs_replay_error=0.0, top5=rows[:5])
    return full


def pre_conditions(info, started_at, checked_at):
    day = info['forecast_date']
    end = deadline(day)
    start = stamp(started_at)
    committed = stamp(info['archive_committed_at'])
    require(info['candidate_kind'] in ('scheduled_research','advance_candidate'), 'late packet can never be frozen')
    require(start.date() == end.date() and start <= checked_at < end, 'prefreeze must run before 08:50 on forecast day')
    # Git records seconds, whereas the training process records microseconds.
    require(stamp(info['candidate_completed_at']).replace(microsecond=0) <= committed <= checked_at,
            'archive must be committed by prefreeze')


def preflight(info, started_at):
    t = now()
    require(started_at and info.get('archive_committed_at'), 'missing actual start or archive commit time')
    pre_conditions(info, started_at, t)
    result = dict(status='BYTES_VERIFIED_PENDING_FINAL_REVIEW', started_at=started_at,
                  checked_at=t.isoformat(), is_0850_live_prediction=False, evidence=info)
    result['record_sha256'] = digest(result)
    return result


def review_evidence(evidence, pre, full, checked):
    """Verify record structure and provenance. A human/agent must really review the linked sources."""
    info = pre['evidence']
    end = deadline(info['forecast_date'])
    require(evidence and evidence.get('status') == 'PASSED', 'missing or failed external review')
    require(evidence['prefreeze_sha256'] == pre['record_sha256'] and stamp(evidence['through']) == end
            and end <= stamp(evidence['refreshed_at']) <= checked, 'refresh through cutoff required')
    require(evidence['forecast_date'] == info['forecast_date'] and
            evidence['input_sha256'] == info['input_sha256'] and evidence['model_sha256'] == info['model_sha256'],
            'review identity')
    require(evidence.get('calendar_verified') is True and evidence.get('industry_verified') is True and
            evidence.get('source_timing_verified') is True and evidence.get('rerank_required') is False and
            evidence.get('unresolved_blockers') == [], 'review gates')
    top = full['ranking'][:20]
    require(len(evidence['top20']) == 20 and
            [x['symbol'] for x in evidence['top20']] == [r['symbol'] for r in top], 'review top20 order')
    require(len(evidence['sectors']) >= 3 and
            len({s['sector'] for s in evidence['sectors']}) == len(evidence['sectors']), 'sector review')
    for item in evidence['top20'] + evidence['sectors'] + [evidence['refresh']]:
        require(isinstance(item['finding'],str) and item['finding'].strip() and item['sources'], 'missing finding or sources')
        for src in item['sources']:
            require(src['url'].startswith(('https://','http://')) and stamp(src['retrieved_at']) <= checked, 'source identity')
            if src.get('first_public_at'):
                require(stamp(src['first_public_at']) <= min(end, stamp(src['retrieved_at'])), 'future event')
            else:
                require(src.get('timing') == 'UNVERIFIED' and src.get('scored') is False, 'unverified event cannot score')
    require(len(evidence['cards']) == 5 and [c['symbol'] for c in evidence['cards']] ==
            [r['symbol'] for r in top[:5]], 'five cards, unchanged order')
    for card in evidence['cards']:
        for field in ('hypothesis','risk','confirmation','invalidation','action'):
            require(isinstance(card.get(field),str) and card[field].strip(), 'missing research card ' + field)


def freeze_pair(info, full, pre, evidence, started_at, frozen_at=None):
    t = now()
    end = deadline(info['forecast_date'])
    require(end <= t and end.date() == t.date(), 'freeze cannot precede 08:50 or be backdated')
    require(pre and pre['status'] == 'BYTES_VERIFIED_PENDING_FINAL_REVIEW' and pre['started_at'] == started_at
            and pre['evidence'] == info and pre['record_sha256'] == digest({k:v for k,v in pre.items() if k!='record_sha256'}),
            'prefreeze record mismatch')
    pre_conditions(info, started_at, stamp(pre['checked_at']))
    actual = stamp(frozen_at) if frozen_at else t
    require(end <= actual <= t, 'invalid freeze clock')
    review_evidence(evidence, pre, full, actual)
    date = info['forecast_date']
    cohort_path = 'data/alpha5d/cohorts/' + date + '.json'
    publication_path = 'data/alpha5d/publications/' + date + '-0850-evidence.json'
    common = dict(**info, cohort_id=date, cohort_path=cohort_path, publication_path=publication_path,
                  freeze_verified_at=actual.isoformat(), generated_at=actual.isoformat(), started_at=started_at,
                  rank_generated_at=full['created_at'], run_kind='scheduled_research', is_0850_live_prediction=True,
                  model_state='V9_EXPERIMENTAL_NOT_VALIDATED', selection_delivery_count=5,
                  formal_research_selection=True, delivered_at=None, private_holdings_in_public=False,
                  execution='RESEARCH_ONLY_FILLS_UNVERIFIED', formal_total_return_status='INCOMPLETE',
                  prefreeze_sha256=pre['record_sha256'], evidence_review_sha256=digest(evidence),
                  momentum20_top5=info['baseline20'])
    cohort = dict(**common, schema_version='alpha5d-cohort-v1', eligible_codes=sorted(full['eligible_codes']),
                  evidence_review=evidence, prefreeze=pre)
    publication = dict(**common, schema_version='alpha5d-publication-v1',
                       publication_state='FROZEN_RESEARCH_V9_EXPERIMENTAL', cohort_json_sha256=digest(cohort))
    return {cohort_path:cohort, publication_path:publication}


def run(a):
    if a.mode != 'verify':
        require(a.started_at and a.archive_committed_at, 'need --started-at and --archive-committed-at')
        end = deadline(a.forecast_date)
        if a.mode == 'prefreeze':
            require(stamp(a.started_at).date() == end.date() and stamp(a.started_at) <= now() < end,
                    'not the live preparation window')
        else:
            require(a.prefreeze and a.review, 'missing prefreeze or evidence review')
            require(end <= now() and now().date() == end.date(), 'outside live freeze day')
    info, frame = producer(a)
    full = candidate(a, info, frame)
    if a.mode == 'verify':
        if a.archive_committed_at:
            require(stamp(info['candidate_completed_at']).replace(microsecond=0) <=
                    stamp(a.archive_committed_at) <= now(), 'archive time')
        result = dict(status='ARCHIVE_BYTES_MATCH_REPLAY_VERIFIED', is_0850_live_prediction=False,
                      checked_at=now().isoformat(), evidence=info)
        write_new(a.out/'verification.json', result)
    elif a.mode == 'prefreeze':
        result = preflight(info, a.started_at)
        write_new(a.out/'prefreeze.json', result)
    else:
        frozen_at = None
        if a.mode == 'confirm':
            require(a.published and GIT_HASH.fullmatch(a.publication_commit or '') and a.publication_committed_at,
                    'publication readback path and immutable commit time required')
            frozen_at = read(a.out/'data/alpha5d/cohorts'/(a.forecast_date+'.json'))['freeze_verified_at']
            require(stamp(frozen_at).replace(microsecond=0) <= stamp(a.publication_committed_at) <= now(),
                    'publication timestamp conflict')
        pair = freeze_pair(info, full, read(a.prefreeze), read(a.review), a.started_at, frozen_at)
        if a.mode == 'freeze':
            require(all(not (a.out/name).exists() for name in pair), 'existing freeze records, never overwrite')
            for name, obj in pair.items():
                write_new(a.out/name, obj)
            result = dict(status='STAGED_NOT_PUBLISHED', files=list(pair))
        else:
            for name, obj in pair.items():
                require(read(a.out/name) == obj, 'staged publication inconsistent')
            hashes = {name:check_copy(a.out, a.published, name) for name in pair}
            result = dict(status='FORMAL_RESEARCH_READBACK_VERIFIED', forecast_date=a.forecast_date,
                          publication_commit=a.publication_commit, publication_committed_at=a.publication_committed_at,
                          checked_at=now().isoformat(), freeze_verified_at=frozen_at, files_sha256=hashes,
                          input_sha256=info['input_sha256'], model_sha256=info['model_sha256'], top5=info['top5'],
                          delivery_at=None, experimental=True, is_0850_live_prediction=True)
            write_new(a.out/'publication_readback.json', result)
    return result


def parse():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode', choices=('verify','prefreeze','freeze','confirm'))
    for name in ('forecast-date','archive-commit','source-commit','artifact-sha256'):
        p.add_argument('--'+name, required=True)
    for name in ('workflow-run-id','artifact-id'):
        p.add_argument('--'+name, type=int, required=True)
    for name in ('producer','candidate','remote','artifact','out'):
        p.add_argument('--'+name, type=Path, required=True)
    for name in ('prefreeze','review','published'):
        p.add_argument('--'+name, type=Path)
    for name in ('started-at','archive-committed-at','publication-commit','publication-committed-at'):
        p.add_argument('--'+name)
    return p.parse_args()


if __name__ == '__main__':
    if not __debug__:
        raise RuntimeError('Optimized interpreter disables runner integrity checks')
    result = run(parse())
    print(json.dumps({'status':result['status'],'files':result.get('files',[])}, ensure_ascii=False))
