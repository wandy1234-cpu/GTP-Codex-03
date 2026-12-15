#!/usr/bin/env python3
"""Append mature groups to a verified V9 seed and rank one real input. Never publish or freeze."""
import argparse, datetime as dt, hashlib, importlib.metadata, io, json, re, shutil, sys, tempfile
from pathlib import Path
import numpy as np
import pandas as pd
from lightgbm import Booster, LGBMRanker
import alpha5d_v9_research as v9
import infer_v9

TZ = dt.timezone(dt.timedelta(hours=8))
VERSION = 'V9-quickrefit-20261215'
COLS = ['forecast_date', 'symbol'] + v9.FEATURES + ['label_proxy','grade']
XCOLS = ['symbol','name','sector','raw_close','v8_score','v8_rank'] + v9.FEATURES
sha, dump = v9.file_digest, v9.dump


def read(p):
    return json.loads(Path(p).read_text(encoding='utf-8'))


def require(ok, message):
    if not ok:
        raise ValueError(message)


def when(s):
    t = dt.datetime.fromisoformat(s)
    require(t.tzinfo is not None, 'Timestamp requires explicit timezone')
    return t.astimezone(TZ)


def timing(day, observed):
    stamp = when(observed)
    deadline = when(day+'T08:50:00+08:00')
    if stamp > deadline:
        return 'late_research', 'LATE_RESEARCH_NOT_0850_PREDICTION'
    kind = 'advance_candidate' if stamp.date() < deadline.date() else 'scheduled_research'
    return kind, 'PRE_CUTOFF_CANDIDATE_PENDING_PUBLICATION'


def validate_meta(m, clock):
    day, prev = m['forecast_date'], m['previous_session']
    sessions = m['sessions']
    require(m['status']=='VERIFIED' and m['scheduled'] and m['run_kind']=='scheduled', 'Unverified or non-scheduled source')
    require(len(sessions)==5 and sorted(set(sessions))==sessions and sessions[0]==day and sessions[-1]==m['d5'], 'Window mismatch')
    for ds in [prev]+sessions:
        require(dt.date.fromisoformat(ds).isoformat()==ds, 'Noncanonical session date')
    require(prev < day and when(m['cutoff'])==when(day+'T08:50:00+08:00'), 'Invalid close or cutoff')
    require(when(prev+'T15:00:00+08:00') <= when(m['generated_at']) <= min(when(m['cutoff']),when(clock)), 'Source time')
    require(when(m['max_feature_available_at']) <= min(when(m['cutoff']),when(clock)), 'Availability time')
    require(re.fullmatch(r'\d{8}',m['key']) is not None and m['eligible']>0, 'Invalid metadata key or count')
    require(re.fullmatch(r'[0-9a-f]{64}',m['input_sha256']) is not None, 'Input digest')


def frame_at(directory,m):
    p = directory/('x_'+m['key']+'.csv.gz')
    require(sha(p)==m['feature_file_sha256'],'Feature file changed')
    f = pd.read_csv(p,dtype={'symbol':str}).sort_values('symbol').reset_index(drop=True)
    require(len(f)==m['eligible']==f.symbol.nunique() and f.symbol.tolist()==sorted(m['eligible_codes']), 'Universe mismatch')
    require(np.isfinite(f[v9.FEATURES+['raw_close','v8_score','v8_rank']].to_numpy(float)).all() and (f.raw_close>0).all(), 'Nonfinite feature or bad price')
    return f


def load_rows(base,rec):
    manifest=read(base/'training_parts/manifest.json')
    buf=io.BytesIO()
    for i,p in enumerate(manifest['parts']):
        require(i==p['index'] and p['path']==f'training_parts/part-{i:03d}', 'Invalid training part index')
        b=(base/p['path']).read_bytes()
        require(len(b)==p['bytes'] and hashlib.sha256(b).hexdigest()==p['sha256'],'Training part mismatch')
        buf.write(b)
    require(buf.tell()==manifest['bytes'] and hashlib.sha256(buf.getvalue()).hexdigest()==manifest['sha256']==rec['training_rows_sha256'], 'Training matrix hash mismatch')
    buf.seek(0)
    # Re-read exported numbers exactly. Using the normal pandas parser again loses some low bits.
    t=pd.read_csv(buf,compression='gzip',float_precision='round_trip',dtype={'symbol':str})
    require(list(t.columns)==COLS and len(t)==rec['train_rows'] and np.isfinite(t[COLS[2:]].to_numpy(float)).all(),'Training matrix invalid')
    require(not t.duplicated(COLS[:2]).any() and t[COLS[:2]].equals(t[COLS[:2]].sort_values(COLS[:2])),'Duplicate or unsorted training rows')
    groups=t.groupby('forecast_date',sort=False)
    require(list(groups.groups)==rec['train_dates'] and groups.size().tolist()==rec['train_group_sizes'],'Training group mismatch')
    for d,g in groups:
        require(np.array_equal(v9.grade(g),g.grade.to_numpy()),'Grade mismatch '+d)
    return t


def split_rows(file, out):
    folder=out/'training_parts'
    folder.mkdir()
    parts=[]
    with file.open('rb') as f:
        while block:=f.read(860160):
            i=len(parts)
            p=folder/f'part-{i:03d}'
            p.write_bytes(block)
            parts.append(dict(index=i,path=str(p.relative_to(out)),bytes=len(block),sha256=sha(p)))
    dump(folder/'manifest.json',dict(file='training_rows.csv.gz',bytes=file.stat().st_size,sha256=sha(file),parts=parts))


def prepare_pending(base, tmp, out, target, previous, clock):
    pending=out/'pending'
    pending.mkdir()
    directory=base/'pending'
    dates=set()
    snapshots=[]
    for path in sorted(directory.glob('a_*.json')):
        m=read(path)
        validate_meta(m,clock)
        day=m['forecast_date']
        require(path.name=='a_'+m['key']+'.json' and day not in dates and previous['train_dates'][-1]<day<target['forecast_date'], 'Invalid or duplicate pending date')
        dates.add(day)
        snapshots.append((m,frame_at(directory,m)))
    require(dates and max(dates)>=previous['forecast_date'], 'Missing last scheduled feature group')
    require({p.name for p in directory.glob('x_*.csv.gz')}=={'x_'+m['key']+'.csv.gz' for m,_ in snapshots},'Orphaned pending matrix')
    old_verification=base/'verification.json'
    if old_verification.exists() and read(old_verification).get('runner')==VERSION:
        verified=read(old_verification)
        require(sorted(dates)==verified['pending_dates'],'Pending date set changed')
        for rel,h in verified['files'].items():
            if rel.startswith('pending/'):
                require(sha(base/rel)==h,'Pending file digest mismatch')
    prices=pd.read_csv(tmp/('p_'+target['key']+'.csv.gz'),dtype={'symbol':str}).pivot(index='symbol',columns='date',values='close')
    added,ledger=[],[]
    def retain(src,meta):
        for name in ['a_'+meta['key']+'.json','x_'+meta['key']+'.csv.gz']:
            require(not (pending/name).exists(),'Duplicate feature key')
            shutil.copyfile(src/name,pending/name)
    for m,f in sorted(snapshots,key=lambda z:z[0]['forecast_date']):
        d0,d5=m['previous_session'],m['d5']
        if d5>target['previous_session']:
            retain(directory,m)
            continue
        require(d5<target['forecast_date'] and d0 in prices and d5 in prices, 'Mature vintage lacks a required price date')
        f['forecast_date']=m['forecast_date']
        f['label_proxy']=f.symbol.map(prices[d5]/prices[d0]-1.)
        require(np.isfinite(f.label_proxy.dropna()).all(),'Invalid label')
        missing=f.loc[f.label_proxy.isna(),'symbol'].tolist()
        rows=f.loc[f.label_proxy.notna()].copy()
        train=len(rows)/len(f)>=.98
        ledger.append(dict(forecast_date=m['forecast_date'],previous_session=d0,d5=d5,eligible=len(f),rows=len(rows),scheduled=True,
            input_sha256=m['input_sha256'],observed_at=target['generated_at'],source_input_sha256=target['input_sha256'],
            source_artifact_id=target['artifact_id'],missing_codes=missing,included=train,reason='MATURE' if train else 'BELOW_98_PERCENT_COVERAGE'))
        if train:
            rows['grade']=v9.grade(rows)
            added.append(rows[COLS])
    retain(tmp,target)
    dump(out/'label_ledger.json',ledger)
    return added,ledger


def run(args,tmp,out):
    if not __debug__:
        raise RuntimeError('Run with Python assertions enabled for raw verification')
    clock=v9.now_cn()
    base=args.base
    day=args.forecast_date
    key=dt.date.fromisoformat(day).strftime('%Y%m%d')
    require(day==dt.date.fromisoformat(day).isoformat(),'Invalid target date')
    prior=read(base/'training_receipt.json')
    require(prior['forecast_date']<day and prior['train_latest_d5']<day and prior['parameters_sha256']==v9.digest(v9.PARAMS),'Invalid checkpoint or parameters')
    require(sha(base/'model.txt')==prior['model_sha256'],'Model digest mismatch')
    require(args.artifact_id>0 and re.fullmatch('[0-9a-f]{64}',args.artifact_sha256),'Artifact provenance missing')
    v9.prepare_one(args.artifact,args.artifact_id,args.artifact_sha256,tmp,key)
    meta=v9.load_prepared_artifact(args,tmp,key,args.artifact_id,args.artifact_sha256)
    require(meta['forecast_date']==day,'Requested date does not match artifact')
    validate_meta(meta,clock)
    if args.expected_input_sha256:
        require(meta['input_sha256']==args.expected_input_sha256,'Unexpected input SHA256')
    infer_v9.check_input_time(meta,clock)
    infer_v9.check_checkpoint(prior,base/'model.txt',read(base/'features.json'),meta,clock)
    require(when(prior['train_latest_label_observed_at'])<=min(when(meta['cutoff']),when(clock)),'Future checkpoint labels')
    t=load_rows(base,prior)
    g=frame_at(tmp,meta)
    added,ledger=prepare_pending(base,tmp,out,meta,prior,clock)
    retrained=bool(added)
    manifest=dict(artifacts=[[key,args.artifact_id,args.artifact_sha256]],forecast_date=day,
        input_sha256=meta['input_sha256'],base_forecast_date=prior['forecast_date'],base_receipt_sha256=sha(base/'training_receipt.json'),
        base_model_sha256=prior['model_sha256'],base_training_sha256=prior['training_rows_sha256'],
        label_ledger_sha256=sha(out/'label_ledger.json'),method='First available subsequent adjusted-close vintage. D5 before target, 98% coverage, no tuning.')
    dump(out/'artifact_manifest.json',manifest)
    dump(out/'features.json',v9.FEATURES)
    dump(out/'parameters.json',v9.PARAMS)
    if retrained:
        t=pd.concat([t]+added,ignore_index=True)
        sizes=t.groupby('forecast_date',sort=False).size()
        model=LGBMRanker(**v9.PARAMS).fit(t[v9.FEATURES],t.grade.to_numpy(),group=sizes.tolist())
        model.booster_.save_model(str(out/'model.txt'))
        file=tmp/'training_rows.csv.gz'
        t.to_csv(file,index=False,compression={'method':'gzip','mtime':0})
        split_rows(file,out)
        expected=model.predict(g[v9.FEATURES])
    else:
        for name in ['model.txt','training_receipt.json']:
            shutil.copyfile(base/name,out/name)
        shutil.copytree(base/'training_parts',out/'training_parts')
        expected=Booster(model_file=str(base/'model.txt')).predict(g[v9.FEATURES],num_threads=2)
    g[XCOLS].to_csv(out/'inference_features.csv',index=False)
    frame=pd.read_csv(out/'inference_features.csv',float_precision='round_trip',dtype={'symbol':str})
    reloaded=Booster(model_file=str(out/'model.txt'))
    require(reloaded.feature_name()==v9.FEATURES and frame.symbol.tolist()==g.symbol.tolist(),'Reloaded features changed')
    scores=reloaded.predict(frame[v9.FEATURES],num_threads=2)
    require(np.isfinite(scores).all() and len(scores)==meta['eligible'] and np.array_equal(expected,scores),'Score replay failed')
    ranked=g.assign(score=scores).sort_values(['score','symbol'],ascending=[False,True],kind='mergesort').reset_index(drop=True)
    ranked.insert(0,'rank',np.arange(1,len(ranked)+1))
    rows=ranked[['rank']+XCOLS[:6]+['score']].rename(columns={'raw_close':'reference_raw_close'}).to_dict('records')
    created=v9.now_cn()
    kind,status=timing(day,created)
    common=dict(version=v9.VERSION,runner_version=VERSION,forecast_date=day,previous_session=meta['previous_session'],sessions=meta['sessions'],
        created_at=created,run_kind=kind,is_0850_live_prediction=False,formal_top5_allowed=False,prediction_timing_status=status,
        input_cutoff=meta['cutoff'],input_generated_at=meta['generated_at'],input_sha256=meta['input_sha256'],
        score_semantics='Uncalibrated LambdaRank ranking score',validation_status='EXPERIMENTAL_NOT_VALIDATED',
        label_basis='Same subsequent adjusted-close vintage, certified total return incomplete',
        model_sha256=sha(out/'model.txt'),features_sha256=v9.digest(v9.FEATURES),parameters_sha256=v9.digest(v9.PARAMS),
        source_sha256=sha(__file__),preparer_sha256=sha(v9.__file__),retrained=retrained,
        status='TRAINED_AND_RELOAD_VERIFIED' if retrained else 'INFERRED_WITH_ARCHIVED_MODEL_NO_RETRAINING')
    full=dict(**common,eligible_count=len(rows),eligible_codes=sorted(meta['eligible_codes']),ranking=rows,top5=rows[:5],model_reload_verified=True)
    dump(out/'full_ranking.json',full)
    require(read(out/'full_ranking.json')==full,'Ranking readback failed')
    receipt=dict(**common,started_at=clock,completed_at=v9.now_cn(),inference_rows=len(rows),all_eligible_ranked=True,
        manifest_sha256=sha(out/'artifact_manifest.json'),inference_features_sha256=sha(out/'inference_features.csv'),
        training_rows_sha256=read(out/'training_parts/manifest.json')['sha256'],full_ranking_sha256=sha(out/'full_ranking.json'),
        reload_verification=dict(rows=len(rows),scores_exactly_equal=True,order_exactly_equal=True,max_abs_score_difference=0.),
        python_version=sys.version.split()[0],dependencies={n:importlib.metadata.version(n) for n in ('lightgbm','numpy','pandas','scikit-learn')},
        top5=rows[:5],publication_status='NOT_PUBLISHED',formal_total_return_status='INCOMPLETE',new_train_rows=len(t)-prior['train_rows'],
        new_train_dates=[r['forecast_date'] for r in ledger if r['included']])
    if retrained:
        missing={**prior['missing_training_labels_by_date'],**{r['forecast_date']:r['missing_codes'] for r in ledger if r['included']}}
        training=dict(**receipt,training_status='TRAINED_AND_RELOAD_VERIFIED',train_dates=sizes.index.tolist(),
            train_rows=len(t),train_date_count=len(sizes),train_group_sizes=sizes.tolist(),
            train_latest_d5=max(r['d5'] for r in ledger if r['included']),train_latest_label_observed_at=meta['generated_at'],
            missing_training_labels_by_date=missing,missing_training_labels_total=sum(map(len,missing.values())),
            feature_importance_gain=dict(zip(v9.FEATURES,map(float,reloaded.feature_importance(importance_type='gain')))))
        dump(out/'training_receipt.json',training)
    else:
        training=prior
    receipt.update(training_receipt_sha256=sha(out/'training_receipt.json'),train_rows=training['train_rows'],train_dates=training['train_dates'])
    dump(out/'inference_receipt.json',receipt)
    require(load_rows(out,training).equals(t),'Training matrix readback mismatch')
    verification=dict(runner=VERSION,status='PASS',forecast_date=day,run_kind=kind,prediction_timing_status=status,created_at=created,
        is_0850_live_prediction=False,formal_top5_allowed=False,retrained=retrained,train_rows=len(t),new_train_rows=receipt['new_train_rows'],
        eligible_count=len(rows),input_sha256=meta['input_sha256'],model_sha256=sha(out/'model.txt'),full_ranking_sha256=sha(out/'full_ranking.json'),
        pending_dates=sorted(read(p)['forecast_date'] for p in (out/'pending').glob('a_*.json')),
        files={str(p.relative_to(out)):sha(p) for p in sorted(out.rglob('*')) if p.is_file()},verified_at=v9.now_cn())
    require(timing(day,verification['verified_at'])[0]==kind,'Timing changed before final verification; rerun with actual clock')
    dump(out/'verification.json',verification)
    return verification


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for name in ('base','artifact','output'):
        p.add_argument('--'+name,required=True,type=Path)
    p.add_argument('--artifact-id',required=True,type=int)
    p.add_argument('--artifact-sha256',required=True)
    p.add_argument('--forecast-date',required=True)
    p.add_argument('--expected-input-sha256')
    a=p.parse_args()
    require(not a.output.exists(),'Create-only output directory already exists')
    a.output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=a.output.parent) as temp:
        tmp=Path(temp)
        out=tmp/'stage'
        out.mkdir()
        result=run(a,tmp,out)
        require(not a.output.exists(),'Output appeared during run')
        out.rename(a.output)
    print(json.dumps({k:v for k,v in result.items() if k!='files'}))


if __name__=='__main__':
    main()
