"""Precompute on successful, pinned public input only. Never writes a formal prediction.
Use checkout of main. Without --publish the only writes are to a new local work directory.
"""
import argparse, hashlib, json, re, shutil, subprocess, sys, zipfile
from pathlib import Path
from types import SimpleNamespace
import quickrefit as q
import v9_freeze as gate

ROOT=Path('data/alpha5d/research/v9')
SEED=ROOT/'runs/20261215-repair'
REPO='wandy1234-cpu/GTP-Codex-03'
HERE=Path(__file__).resolve().parent
def command(*args):
    return subprocess.check_output([str(x) for x in args]).decode().strip()

def index(folder):
    return {str(p.relative_to(folder)):gate.sha(p) for p in sorted(folder.rglob('*')) if p.is_file()}

def choose_base(day):
    """Use the newest prior scheduled source with a verified remote receipt, never same-day."""
    options=[]
    for f in (ROOT/'verified').glob('*/*.json'):
        r=gate.read(f)
        if r['forecast_date']>=day or r['status']!='ARCHIVE_BYTES_MATCH_REPLAY_VERIFIED':continue
        if r['is_0850_live_prediction'] is not False or r['candidate_kind']=='late_research':continue
        options.append((r['forecast_date'],gate.stamp(r['input_generated_at']),r['artifact_id'],r))
    if options:
        r=max(options,key=lambda a:a[:3])[3]
        folder=ROOT/'candidates'/r['forecast_date']/str(int(r['artifact_id']))
        gate.require(index(folder)==r['files'],'previous checkpoint altered')
        return folder
    gate.require(day>'2026-12-15','no earlier verified seed for this day')
    proof=gate.read(SEED/'persistence_readback.json')
    gate.require(proof['remote_only_refit']['identical_refit'] and not proof['failures'],'seed not verified')
    for path,record in proof['results'].items():
        if path.startswith(str(SEED)+'/'):
            gate.require(gate.sha(Path(path))==record['sha256'],'initial archive changed')
    return SEED

def api(suffix):
    return json.loads(command('gh','api','repos/'+REPO+'/'+suffix))

def acquire(run,attempt,work):
    data=api('actions/runs/'+str(run))
    gate.require(data['head_branch']=='main' and data['head_repository']['full_name']==REPO
                 and data['path']=='.github/workflows/alpha5d-data.yml' and data['conclusion']=='success'
                 and data['run_attempt']==attempt,'unexpected upstream')
    name='alpha5d-public-evidence-'+str(run)+'-'+str(attempt)
    files=[r for r in api('actions/runs/'+str(run)+'/artifacts?per_page=100')['artifacts']
           if r['name']==name and not r['expired']]
    gate.require(len(files)==1,'ambiguous source')
    src=files[0]
    path=work/'source.zip'
    with path.open('xb') as f:
        subprocess.run(['gh','api','repos/'+REPO+'/actions/artifacts/'+str(src['id'])+'/zip'],stdout=f,check=True)
    gate.require(gate.sha(path)==src['digest'].removeprefix('sha256:') and path.stat().st_size==src['size_in_bytes'],'source ZIP')
    return path,src

def inspect_source(path,src,run):
    gate.require(gate.sha(path)==src['digest'].removeprefix('sha256:') and
                 src['workflow_run']['id']==run and src['workflow_run']['head_branch']=='main','source identity')
    with zipfile.ZipFile(path) as z:
        reviews=[n for n in z.namelist() if n.endswith('/review.json')]
        if not reviews:
            if 'pipeline_status.json' in z.namelist() and json.loads(z.read('pipeline_status.json')).get('status')=='NOT_TRADING_DAY':
                return None
            raise ValueError('no complete review')
        gate.require(len(reviews)==1 and re.fullmatch(r'runs/[0-9]{8}T[0-9]{6}/review.json',reviews[0]),'source path')
        prefix=reviews[0].rsplit('/',1)[0]
        prod=Path('data/alpha5d')/prefix
        for n in ['receipt.json','review.json','ranking.json']:
            gate.require((prod/n).read_bytes()==z.read(prefix+'/'+n),'producer bytes '+n)
    r=gate.read(prod/'review.json')
    day=r['forecast_date']
    limit=gate.deadline(day)
    gate.require(r['run_kind']=='scheduled' and r['ranking_health']=='COMPLETE' and
                 gate.stamp(r['generated_at'])<=gate.stamp(src['created_at'])<=min(limit,gate.now()),'source not scheduled or late')
    return prod,r

def push_new(local,rel):
    """Only two create-only trees. Retry non-fast-forward races in an isolated checkout."""
    gate.require(rel.is_relative_to(ROOT/'candidates') or rel.is_relative_to(ROOT/'verified'),'disallowed output')
    gate.require(re.fullmatch(r'data/alpha5d/research/v9/(candidates|verified)/\d{4}-\d\d-\d\d/\d+(\.json)?',str(rel)),'unsafe target')
    for _ in range(3):
        command('git','fetch','origin','main')
        command('git','switch','--detach','origin/main')
        if rel.exists():
            same=index(rel)==index(local) if local.is_dir() else gate.sha(rel)==gate.sha(local)
            gate.require(same,'immutable candidate collision')
            return command('git','rev-parse','HEAD')
        rel.parent.mkdir(exist_ok=True,parents=True)
        if local.is_dir():shutil.copytree(local,rel)
        else:shutil.copyfile(local,rel)
        command('git','add','--force','--',rel)
        command('git','commit','-m','Archive V9 unpublished research '+str(rel),'--',rel)
        if subprocess.run(['git','push','origin','HEAD:main']).returncode==0:
            return command('git','rev-parse','HEAD')
    raise RuntimeError('publication race, no verified readback')

def restore(commit,rel,tmp,source):
    # Assert the server tree matches the local commit, then download every blob anew.
    import base64
    obj=api('git/commits/'+commit)
    gate.require(obj['sha']==commit and obj['tree']['sha']==command('git','rev-parse',commit+'^{tree}'),'remote tree mismatch')
    for p in sorted(source.rglob('*')) if source.is_dir() else [source]:
        if not p.is_file():continue
        suffix=p.relative_to(source) if source.is_dir() else None
        name=rel/suffix if suffix else rel
        dest=tmp/suffix if suffix else tmp
        oid=command('git','rev-parse',commit+':'+str(name))
        data=api('git/blobs/'+oid)
        raw=base64.b64decode(data['content'])
        gate.require(data['sha']==oid and raw==p.read_bytes(),'remote blob mismatch '+str(name))
        dest.parent.mkdir(parents=True,exist_ok=True)
        with dest.open('xb') as out:out.write(raw)
    return obj['committer']['date']

def run(a):
    a.work=a.work.resolve()
    if a.publish:
        import os
        gate.require(os.getenv('GITHUB_ACTIONS')=='true' and os.getenv('GITHUB_REPOSITORY')==REPO
                     and os.getenv('GITHUB_EVENT_NAME')=='workflow_run' and os.getenv('GITHUB_REF')=='refs/heads/main'
                     and not a.local_zip and not a.base and not a.source_commit and not a.work.is_relative_to(Path.cwd()),
                     'requires isolated default-branch workflow')
    a.work.mkdir(parents=True,exist_ok=False)
    path,src=(a.local_zip,gate.read(a.metadata)) if a.local_zip else acquire(a.run,a.attempt,a.work)
    inspected=inspect_source(path,src,a.run)
    if not inspected:
        print('No session, no prediction');return
    prod,r=inspected
    day=r['forecast_date']
    source=a.source_commit or command('git','rev-parse','HEAD')
    ident=str(int(src['id']))
    rel=ROOT/'candidates'/day/ident
    proof=ROOT/'verified'/day/(ident+'.json')
    if a.publish and proof.exists():
        gate.require(gate.read(proof)['files']==index(rel),'previous result mismatch')
        print('Already verified');return
    if a.publish and gate.now()>=gate.deadline(day):
        print('Past cutoff. Automatic precomputation skipped.');return
    out=a.work/'candidate'
    original=source
    base=a.base or choose_base(day)
    if a.publish and rel.exists():
        shutil.copytree(rel,out)
        original=gate.read(out/'lineage.json')['source_commit']
        gate.require(gate.read(out/'lineage.json')['artifact_id']==src['id'],'source collision')
    else:
        command(sys.executable,HERE/'quickrefit.py','--base',base,'--artifact',path,'--artifact-id',ident,
                '--artifact-sha256',gate.sha(path),'--forecast-date',day,'--output',out,'--expected-input-sha256',r['input_sha256'])
        gate.write_new(out/'lineage.json',dict(base=str(base),source_commit=source,artifact_id=src['id'],
            workflow_run=a.run,attempt=a.attempt,input_sha256=r['input_sha256'],generated_at=r['generated_at'],
            source_artifact_sha256=gate.sha(path),src_available=src['created_at'],is_0850_live_prediction=False))
    meta=gate.read(out/'verification.json')
    gate.require(meta['status']=='PASS' and meta['input_sha256']==r['input_sha256'],'inference verification')
    for f,h in meta['files'].items():gate.require(gate.sha(out/f)==h,'mismatch '+f)
    if not a.publish:
        print('Local replay only',day,meta['model_sha256']);return
    sha=push_new(out,rel)
    remote=a.work/'readback'
    committed_at=restore(sha,rel,remote,out)
    args=SimpleNamespace(forecast_date=day,producer=prod,artifact=path,artifact_sha256=gate.sha(path),
        artifact_id=src['id'],workflow_run_id=a.run,source_commit=original,candidate=out,remote=remote,
        archive_commit=sha,archive_committed_at=committed_at,mode='verify',out=a.work/'check')
    gate.run(args)
    verified=gate.read(args.out/'verification.json')
    e=verified['evidence']
    receipt=dict(**e,status=verified['status'],checked_at=verified['checked_at'],files=index(out),
                 archive_dir=str(rel),is_0850_live_prediction=False,formal_top5_allowed=False)
    dest=a.work/'readback.json'
    gate.write_new(dest,receipt)
    final=push_new(dest,proof)
    restore(final,proof,a.work/'proof.json',dest)
    print('Remote archive verified. Pending independent review.',day,sha,final)

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--work',type=Path,required=True)
    p.add_argument('--run',type=int,required=True)
    p.add_argument('--attempt',type=int,default=1)
    p.add_argument('--publish',action='store_true')
    for n in ['local-zip','metadata','base']:p.add_argument('--'+n,type=Path)
    p.add_argument('--source-commit')
    run(p.parse_args())
