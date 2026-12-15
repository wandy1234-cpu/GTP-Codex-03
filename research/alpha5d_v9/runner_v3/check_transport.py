"""Read-only GitHub Actions transport integration check. No Git writes, no forecasts."""
from pathlib import Path
import tempfile
from types import SimpleNamespace
import prepare_candidate as c
import v9_freeze as gate

def check():
    with tempfile.TemporaryDirectory() as t:
        job=Path(t)
        commit=c.command('git','rev-parse','HEAD')
        archive=job/'archive'
        committed=c.restore(commit,c.SEED,archive,c.SEED)
        gate.require(c.index(c.SEED)==c.index(archive),'remote tree mismatch')
        print('VERIFIED_REMOTE_FILES',len(c.index(archive)),commit,flush=True)
        proof=gate.read(archive/'seed_verification.json') if (archive/'seed_verification.json').exists() else gate.read(c.HERE/'seed_verification.json')
        e=proof['evidence']
        if gate.now()>=gate.stamp('2027-03-14T00:00:00+08:00'):
            print('Original Actions ZIP retention window passed. Checked the durable model archive only.')
            return
        path,src=c.acquire(e['workflow_run_id'],1,job)
        prod,r=c.inspect_source(path,src,e['workflow_run_id'])
        gate.require(src['id']==e['artifact_id'] and gate.sha(path)==e['artifact_sha256'] and
                     r['input_sha256']==e['input_sha256'],'unexpected historical source')
        args=SimpleNamespace(forecast_date=e['forecast_date'],producer=prod,artifact=path,artifact_sha256=gate.sha(path),
            artifact_id=src['id'],workflow_run_id=e['workflow_run_id'],source_commit=commit,candidate=c.SEED,remote=archive,
            archive_commit=commit,archive_committed_at=committed,mode='verify',out=job/'check')
        result=gate.run(args)
        gate.require(result['status']=='ARCHIVE_BYTES_MATCH_REPLAY_VERIFIED' and
                     result['evidence']['replay_rows']==3641 and not result['is_0850_live_prediction'],'replay failed')
        print('VERIFIED_SOURCE_AND_REPLAY',src['id'],result['evidence']['replay_rows'],result['evidence']['max_abs_replay_error'])
if __name__=='__main__':check()
