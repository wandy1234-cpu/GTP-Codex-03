#!/usr/bin/env python3
"""V9.0-poc-1 isolated point-in-time price-feature experiment. No production writes.
Later-vintage adjusted closes are research proxies, NOT certified total returns.
Missing labels are explicit; no filtering of the prediction universe using outcomes.
All parameters fixed before this pilot's evaluation. Do not deploy on this pilot.
"""
from __future__ import annotations
import argparse, datetime as dt, gc, hashlib, json, math, zipfile
from pathlib import Path
import numpy as np
import pandas as pd
from lightgbm import LGBMRanker
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler
from sklearn.pipeline import make_pipeline
VERSION='V9.0-poc-1'; SEED=20261207
FEATURES=['r1','r3','r5','r20','r60','accel','ma10_dist','ma20_slope','breakout20','drawdown20','prior_drawdown','vol_contraction','rv20','range_contraction','close_pos','upper_wick','vol_surge','amt_ratio','log_amt20','up_amount_share','sector_r5','sector_accel','sector_breadth','market_breadth','market_median','ignition','reversal','second_wave']
PARAMS=dict(objective='lambdarank',n_estimators=120,learning_rate=.035,max_depth=3,num_leaves=7,min_child_samples=200,reg_lambda=10.,reg_alpha=.1,colsample_bytree=.85,random_state=SEED,n_jobs=2,deterministic=True,force_col_wise=True,verbosity=-1,lambdarank_truncation_level=50,label_gain=[0,1,3,7,15])
def dump(p,x):p.write_text(json.dumps(x,ensure_ascii=False,indent=2,allow_nan=False)+'\n',encoding='utf-8')
def digest(x):return hashlib.sha256(json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()
def zread(z,n):return json.loads(z.read(n))
def ratio(a,b):return float(a/b) if b>0 else 0.
def parse(s):return dt.datetime.fromisoformat(s)
def feature_row(raw,rr):
    bars=raw['bars']; dates=[b['date'] for b in bars]
    assert len(bars)>=61 and dates==sorted(set(dates)) and dates[-1]==raw['asof_date'], raw['symbol']
    v=np.asarray([[b[k] for k in ('open','high','low','close','volume','amount')] for b in bars[-61:]],float)
    o,h,l,c,vol,amt=v.T
    assert np.isfinite(v).all() and (c>0).all(),raw['symbol']
    r=lambda n:ratio(c[-1],c[-n-1])-1
    dr=c[1:]/c[:-1]-1; ma10=c[-10:].mean();ma20=c[-20:].mean();pm20=c[-25:-5].mean()
    pos=ratio(c[-1]-l[-1],h[-1]-l[-1]) if h[-1]>l[-1] else .5
    rg=(h-l)/c; olddd=ratio(c[-4],c[-23:-3].max())-1; vr=ratio(vol[-1],vol[-21:-1].mean())
    f=dict(r1=r(1),r3=r(3),r5=r(5),r20=r(20),r60=r(60),accel=r(3)-.15*r(20),ma10_dist=ratio(c[-1],ma10)-1,ma20_slope=ratio(ma20,pm20)-1,breakout20=ratio(c[-1],c[-21:-1].max())-1,drawdown20=ratio(c[-1],c[-20:].max())-1,prior_drawdown=olddd,vol_contraction=ratio(np.std(dr[-5:]),np.std(dr[-20:])),rv20=float(np.std(dr[-20:])),range_contraction=ratio(rg[-5:].mean(),rg[-20:].mean()),close_pos=pos,upper_wick=ratio(h[-1]-max(c[-1],o[-1]),h[-1]-l[-1]),vol_surge=vr,amt_ratio=ratio(amt[-3:].mean(),amt[-20:].mean()),log_amt20=float(np.log1p(np.median(amt[-20:]))),up_amount_share=ratio(amt[-5:][dr[-5:]>0].sum(),amt[-5:].sum()),ignition=float(c[-1]>=c[-21:-1].max() and r(5)<.15 and vr>1.3),reversal=float(r(20)<0 and r(3)>0 and c[-1]>=ma10),second_wave=float(r(20)>0 and olddd<-.035 and c[-1]>=c[-5:].mean() and r(3)>0 and ma20>pm20))
    checks=dict(r5=f['r5'],r20=f['r20'],r10=r(10),breakout=ratio(c[-1],c[:-1].max())-1,close_pos=pos,volume_ratio=ratio(vol[-5:].mean(),vol[-20:].mean()),trend=ratio(ma10,c[-13:-3].mean())-1,overheat=max(0.,f['ma10_dist']-.15))
    delta=max(abs(rr['features'][k]-a) for k,a in checks.items())
    if delta>1e-8 or raw['sector']!=rr['sector'] or abs(raw['raw_close']-rr['reference_raw_close'])>1e-8:raise ValueError(f"old feature mismatch {raw['symbol']} {delta}")
    return dict(symbol=raw['symbol'],name=raw['name'],sector=rr['sector'],raw_close=raw['raw_close'],v8_score=rr['score'],v8_rank=rr['rank'],catalyst=rr.get('catalyst_points',0),earnings=rr.get('earnings_points',0),**f)
def prepare_one(path,aid,expected,out,key):
    with open(path,'rb') as f:zh=hashlib.file_digest(f,'sha256').hexdigest()
    if zh!=expected:raise ValueError('artifact sha256 mismatch')
    with zipfile.ZipFile(path) as z:
      names=[n for n in z.namelist() if n.endswith('/review.json')];assert len(names)==1
      prefix=names[0].rsplit('/',1)[0];rv=zread(z,names[0]);rk=zread(z,prefix+'/ranking.json');rc=zread(z,prefix+'/receipt.json');raw=json.load(z.open(prefix+'/input.json'))
      ih=digest(raw);day=rv['forecast_date'];prev=rv['previous_session'];cut=rv['cutoff'];gen=rv['generated_at']
      if not ih==rk['input_sha256']==rv['input_sha256']==rc['input_sha256']:raise ValueError('input hash mismatch')
      assert raw['forecast_date']==day and raw['previous_session']==prev and raw['cutoff']==cut and rk['cutoff']==cut
      assert rk['version']=='V8.0-bootstrap-1' and rk['ranking_health']=='COMPLETE' and rv['ranking_health']=='COMPLETE'
      assert parse(gen)<=parse(cut)
      scheduled=(rv['run_kind']=='scheduled' and parse(gen)<=parse(day+'T08:50:00+08:00'))
      rs={r['symbol']:r for r in rk['ranking']};u={r['symbol']:r for r in raw['universe']}
      assert len(rs)==len(rk['ranking']) and len(u)==len(raw['universe']) and set(rs)==set(rk['eligible_codes'])==set(rv['eligible_codes'])
      assert rk['top5']==rk['ranking'][:5] and rv['top20']==rk['ranking'][:20] and rc['top5']==rk['top5']
      for r in raw['universe']:
        assert parse(r['available_at'])<=parse(cut),r['symbol']
      rows=pd.DataFrame([feature_row(u[s],rr) for s,rr in rs.items()]);rows['above_ma10']=rows.ma10_dist>=0
      by=rows.groupby('sector',sort=True);rows['sector_r5']=by.r5.transform('median');rows['sector_accel']=by.accel.transform('median');rows['sector_breadth']=by.above_ma10.transform('mean');rows['market_breadth']=float((rows.r1>0).mean());rows['market_median']=float(rows.r1.median())
      assert np.isfinite(rows[FEATURES].to_numpy()).all()
      rows.to_csv(out/f'x_{key}.csv.gz',index=False,compression='gzip')
      prices=[]
      for s,r in u.items():
        if r.get('adjustment_basis'):
          prices.extend((s,b['date'],b['close']) for b in r.get('bars',[]) if '2026-11-02'<=b['date']<=prev and b['close']>0)
      pd.DataFrame(prices,columns=['symbol','date','close']).to_csv(out/f'p_{key}.csv.gz',index=False,compression='gzip')
      mp='market/'+prev+'.json';raw_n=0
      if mp in z.namelist():
        mr=zread(z,mp);prices_raw=[(s,float(x['trade'])) for s,x in mr.get('records',{}).items() if x.get('trade') is not None and float(x['trade'])>0];raw_n=len(prices_raw);pd.DataFrame(prices_raw,columns=['symbol','raw_final']).to_csv(out/f'm_{key}.csv.gz',index=False,compression='gzip')
      meta=dict(status='VERIFIED',key=key,forecast_date=day,previous_session=prev,sessions=rv['sessions'],d5=rv['sessions'][-1],cutoff=cut,generated_at=gen,scheduled=scheduled,artifact_id=aid,artifact_sha256=zh,input_sha256=ih,raw_count=len(u),eligible=len(rs),run_kind=rv['run_kind'],ranking_path=prefix+'/ranking.json',positive_event_rows=int(((rows.catalyst>0)|(rows.earnings>0)).sum()),raw_outcome_count=raw_n,core_factors_recomputed=True)
      dump(out/f'a_{key}.json',meta);print('VERIFIED',day,len(rs),'scheduled',scheduled,flush=True)
def prepare(args):
    out=Path(args.output);out.mkdir(parents=True,exist_ok=True);ma=json.loads(Path(args.manifest).read_text())
    for key,aid,sha in ma['artifacts'][args.start:args.stop]:
      try:prepare_one(Path(args.input_dir)/f'alpha5d-evidence-{key}.zip',aid,sha,out,key)
      except Exception as e:
        dump(out/f'a_{key}.json',{'status':'REJECTED','key':key,'artifact_id':aid,'error':str(e)});print('REJECTED',key,repr(e),flush=True)
      gc.collect()
def ranked(g,score):
    t=g[['symbol']].copy();t['score']=np.asarray(score,float);return t.sort_values(['score','symbol'],ascending=[False,True],kind='mergesort').symbol.tolist()
def grade(g):
    order=g.label_proxy.rank(method='first',ascending=False);n=len(g);return np.select([order<=5,order<=20,order<=math.ceil(.05*n),order<=math.ceil(.2*n)],[4,3,2,1],default=0).astype(int)
def evaluate(g,picks):
    v=g[g.label_proxy.notna()].sort_values(['label_proxy','symbol'],ascending=[False,True]);labels=v.set_index('symbol').label_proxy;order={s:i+1 for i,s in enumerate(v.symbol)};p=picks[:5];known=[s for s in p if s in order];ret=[float(labels[s]) if s in order else None for s in p];complete=len(v)==len(g);all5=len(known)==5
    gains=np.array([15 if i<=5 else 7 if i<=20 else 3 if i<=math.ceil(.05*len(v)) else 1 if i<=math.ceil(.2*len(v)) else 0 for i in range(1,len(v)+1)],float)
    def ndcg(k):
      chosen=picks[:k]
      if any(s not in order for s in chosen):return None
      w=1/np.log2(np.arange(2,len(chosen)+2));return float(np.dot([gains[order[s]-1] for s in chosen],w)/np.dot(gains[:len(chosen)],w))
    return dict(eligible=len(g),verified_proxy_outcomes=len(v),complete_proxy_universe=complete,formal_total_return_status='INCOMPLETE',picks=p,candidate_known=len(known),returns_proxy=ret,ranks_among_verified=[order.get(s) for s in p],mean_proxy=float(np.mean(ret)) if all5 else None,median_proxy=float(np.median(ret)) if all5 else None,top5_capture_proxy=sum(order[s]<=5 for s in known),top20_capture_proxy=sum(order[s]<=20 for s in known),top5pct_capture_proxy=sum(order[s]<=math.ceil(.05*len(v)) for s in known),ndcg5_proxy=ndcg(5),ndcg20_proxy=ndcg(20),capture_status='PROXY_COMPLETE_NOT_TOTAL_RETURN' if complete else 'INCOMPLETE_UNIVERSE_DIAGNOSTIC_ONLY')
def train(args):
    out=Path(args.output);audit=[json.loads(p.read_text()) for p in sorted(out.glob('a_*.json'))];ms=sorted([m for m in audit if m['status']=='VERIFIED'],key=lambda m:m['forecast_date']);groups={};prices={}
    for m in ms:
      key=m['key'];prices[key]=pd.read_csv(out/f'p_{key}.csv.gz',dtype={'symbol':str}).pivot(index='symbol',columns='date',values='close')
    for m in ms:
      day=m['forecast_date'];g=pd.read_csv(out/f'x_{m["key"]}.csv.gz',dtype={'symbol':str}).sort_values('symbol').reset_index(drop=True);g['forecast_date']=day;g['label_proxy']=np.nan;g['raw_return']=np.nan
      vintages=sorted([v for v in ms if v['previous_session']>=m['d5'] and v['forecast_date']>day],key=lambda v:parse(v['generated_at']))
      if vintages:
        v=vintages[0];p=prices[v['key']];d0=m['previous_session'];d5=m['d5']
        if d0 in p and d5 in p:g['label_proxy']=g.symbol.map(p[d5]/p[d0]-1)
        if v['previous_session']==d5 and (out/f'm_{v["key"]}.csv.gz').exists():
          q=pd.read_csv(out/f'm_{v["key"]}.csv.gz',dtype={'symbol':str}).set_index('symbol').raw_final;g['raw_return']=g.symbol.map(q)/g.raw_close-1
        m.update(label_vintage=v['forecast_date'],label_observed_at=v['generated_at'],label_coverage=int(g.label_proxy.notna().sum()),raw_price_coverage=int(g.raw_return.notna().sum()),missing_label_codes=g.loc[g.label_proxy.isna(),'symbol'].tolist())
        print('LABEL',day,m['label_coverage'],'/',len(g),'observed',v['generated_at'],flush=True)
      groups[day]=g
    del prices;md={m['forecast_date']:m for m in ms};scheduled=[d for d in sorted(groups) if md[d]['scheduled']];mature=[d for d in scheduled if md[d].get('label_coverage',0)/len(groups[d])>=.98]
    def available(day):
      return [groups[d].loc[groups[d].label_proxy.notna()].assign(grade=lambda x:grade(x)) for d in mature if d<day and md[d]['d5']<day and parse(md[d]['label_observed_at'])<=parse(md[day]['cutoff'])]
    rng=np.random.default_rng(SEED);folds=[];history=[]
    for day,g in groups.items():
      if not g.label_proxy.notna().any():continue
      p=lambda x:x.rank(pct=True,method='average')
      early=(p(g.accel)+p(g.vol_surge)+p(g.sector_accel)+p(-abs(g.ma10_dist)))/4
      baselines={'V8':ranked(g,-g.v8_rank),'5D_momentum':ranked(g,g.r5),'20D_momentum':ranked(g,g.r20),'5D_reversal':ranked(g,-g.r5),'early_phase_rule':ranked(g,early),'random_seeded':list(rng.permutation(g.symbol.to_numpy()))}
      history.append(dict(date=day,scheduled=md[day]['scheduled'],models={n:evaluate(g,r) for n,r in baselines.items()}))
      if day not in mature:continue
      tr=available(day)
      if len(tr)<3:continue
      t=pd.concat(tr,ignore_index=True);X=t[FEATURES];y=t.grade.to_numpy();model=LGBMRanker(**PARAMS).fit(X,y,group=[len(x) for x in tr]);lr=make_pipeline(StandardScaler(),LogisticRegression(C=.1,class_weight='balanced',max_iter=500,random_state=SEED));lr.fit(X,(y>=2).astype(int))
      forecasts={**baselines,'V9_LambdaRank':ranked(g,model.predict(g[FEATURES])),'V9_linear_tail':ranked(g,lr.decision_function(g[FEATURES]))}
      fold=dict(date=day,train_dates=[x.forecast_date.iloc[0] for x in tr],train_rows=len(t),test_rows=len(g),test_coverage=md[day]['label_coverage'],train_latest_label_observed_at=max(md[x.forecast_date.iloc[0]]['label_observed_at'] for x in tr),models={n:evaluate(g,r) for n,r in forecasts.items()});folds.append(fold);print('FOLD',day,len(tr),len(t),fold['models']['V9_LambdaRank']['mean_proxy'],flush=True)
    names=list(folds[0]['models']) if folds else []
    def summary(fs):
      result={}
      for n in names:
        rs=[x['models'][n] for x in fs];avg=lambda k:float(np.mean([r[k] for r in rs])) if rs and all(r[k] is not None for r in rs) else None
        result[n]=dict(dates=len(rs),mean_proxy=avg('mean_proxy'),mean_of_medians_proxy=avg('median_proxy'),top5_hits_proxy=sum(r['top5_capture_proxy'] for r in rs),top20_hits_proxy=sum(r['top20_capture_proxy'] for r in rs),top5pct_hits_proxy=sum(r['top5pct_capture_proxy'] for r in rs),mean_ndcg5_proxy=avg('ndcg5_proxy'),complete_proxy_dates=sum(r['complete_proxy_universe'] for r in rs),all5_label_dates=sum(r['candidate_known']==5 for r in rs))
      return result
    latest=max(scheduled);g=groups[latest];tr=available(latest);shadow=None
    if len(tr)>=3:
      t=pd.concat(tr,ignore_index=True);model=LGBMRanker(**PARAMS).fit(t[FEATURES],t.grade.to_numpy(),group=[len(x) for x in tr]);scores=model.predict(g[FEATURES]);s=g.assign(shadow_score=scores).sort_values(['shadow_score','symbol'],ascending=[False,True]);model.booster_.save_model(str(out/'v9_lambdarank_poc.txt'))
      shadow=dict(forecast_date=latest,created_at=dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).isoformat(),run_kind='retrospective_shadow_demonstration',is_0850_live_prediction=False,input_sha256=md[latest]['input_sha256'],train_dates=[x.forecast_date.iloc[0] for x in tr],train_rows=len(t),top5=s.head(5)[['symbol','name','sector','raw_close','r5','r20','ma10_dist','v8_rank','shadow_score']].to_dict('records'),feature_importance_gain=dict(zip(FEATURES,map(float,model.booster_.feature_importance(importance_type='gain')))))
    complete=[x for x in folds if x['test_coverage']==x['test_rows']];result=dict(version=VERSION,created_at=dt.datetime.now(dt.timezone.utc).isoformat(),status='PILOT_NOT_VALIDATED_DO_NOT_DEPLOY',label_basis='Same later vintage adjusted-close price ratio, NOT certified total return',features=FEATURES,parameters=PARAMS,artifacts=audit,cohorts=md,scheduled_dates=scheduled,mature_scheduled_dates=mature,walk_forward=folds,walk_forward_summary_proxy=summary(folds),complete_universe_only_proxy_summary=summary(complete),baseline_diagnostics=history,today_shadow_demonstration=shadow,guardrails=['D5 before test date; label vintage observed by test cutoff','Archived eligibility, as-of features; late snapshots excluded from training/test','Select from entire eligible test universe before outcome filter','Proxy ranks among verified labels only; formal TR INCOMPLETE','Few overlapping dates; no superiority or profitability claim','No hyperparameter tuning on these folds','Historical catalyst/consensus unavailable; not invented','Production unchanged'])
    dump(out/'results.json',result);print('SUMMARY',json.dumps(result['walk_forward_summary_proxy'],ensure_ascii=False),flush=True);print('SHADOW',json.dumps(shadow,ensure_ascii=False),flush=True)
def main():
    p=argparse.ArgumentParser();p.add_argument('--input-dir',default='/mnt/data');p.add_argument('--manifest',default=str(Path(__file__).with_name('artifact_manifest.json')));p.add_argument('--output',default=str(Path(__file__).parent));p.add_argument('--phase',choices=['prepare','train','all'],default='all');p.add_argument('--start',type=int,default=0);p.add_argument('--stop',type=int,default=19);a=p.parse_args()
    if a.phase in ('prepare','all'):prepare(a)
    if a.phase in ('train','all'):train(a)
if __name__=='__main__':main()
