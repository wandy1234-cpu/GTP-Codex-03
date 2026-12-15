from pathlib import Path
import json,sys,hashlib,zipfile,io,tempfile
import numpy as np,pandas as pd
from lightgbm import Booster,LGBMRanker
def h(data):return hashlib.sha256(data).hexdigest()
def read(p):return json.loads(p.read_bytes())
def check(root):
 if not __debug__:raise RuntimeError('assertions required')
 b=read(root/'bundle_manifest.json')
 arc=root/'evidence.zip'
 assert h(arc.read_bytes())==b['zip_sha256']
 with zipfile.ZipFile(arc) as z:
  assert sorted(z.namelist())==sorted(b['members'])
  for name,sha in b['members'].items():assert h(z.read(name))==sha
  f=pd.read_csv(z.open('fit/inference_features.csv'),float_precision='round_trip')
  for path in ['features.json','parameters.json','full_ranking.json','training_receipt.json','v9_lambdarank_poc.txt']:
   assert z.read('fit/'+path)==(root/('model.txt' if path.endswith('.txt') else path)).read_bytes()
 manifest=read(root/'training_parts/manifest.json')
 parts=[]
 for i,item in enumerate(manifest['parts']):
  assert item['path']==f'training_parts/part-{i:03d}' and item['index']==i
  data=(root/item['path']).read_bytes()
  assert h(data)==item['sha256'] and len(data)==item['bytes']
  parts.append(data)
 data=b''.join(parts)
 rec=read(root/'training_receipt.json')
 assert h(data)==manifest['sha256']==rec['training_rows_sha256']
 train=pd.read_csv(io.BytesIO(data),compression='gzip',float_precision='round_trip')
 cols=read(root/'features.json')
 assert list(train.groupby('forecast_date').size())==rec['train_group_sizes']
 assert h((root/'model.txt').read_bytes())==rec['model_sha256']
 fit=LGBMRanker(**read(root/'parameters.json')).fit(train[cols],train.grade.to_numpy(),group=rec['train_group_sizes'])
 with tempfile.TemporaryDirectory() as d:
  p=Path(d)/'model.txt'
  fit.booster_.save_model(str(p))
  assert p.read_bytes()==(root/'model.txt').read_bytes()
 model=Booster(model_file=str(root/'model.txt'))
 scores=model.predict(f[cols],num_threads=2)
 assert np.array_equal(scores,fit.predict(f[cols]))
 rank=read(root/'full_ranking.json')
 table=f.assign(score=scores).sort_values(['score','symbol'],ascending=[False,True])
 assert table.symbol.tolist()==[r['symbol'] for r in rank['ranking']]
 assert table.score.tolist()==[r['score'] for r in rank['ranking']]
 assert len(set(table.symbol))==len(rank['eligible_codes'])==rank['eligible_count'] and sorted(table.symbol)==sorted(rank['eligible_codes'])
 assert rank['top5']==rank['ranking'][:5]
 out=dict(status='PASS',zip_members=len(b['members']),training_parts=len(parts),training_rows=len(train),training_sha256=h(data),model_sha256=rec['model_sha256'],identical_refit=True,ranking_sha256=rec['full_ranking_sha256'],all_rows_matched=len(table),max_abs_diff=0,order_mismatches=0)
 print(json.dumps(out))
if __name__=='__main__':check(Path(sys.argv[1]))
