"""Exercise both create-only writes with an isolated temporary Git origin."""
import contextlib, tempfile, unittest
from pathlib import Path
import prepare_candidate as c
class LocalGitTests(unittest.TestCase):
    def test_guarded_transport(self):
        with tempfile.TemporaryDirectory() as d:
            tmp=Path(d)
            source=tmp/'local'
            source.mkdir()
            (source/'model.txt').write_bytes(b'fixture')
            repo=tmp/'work'
            remote=tmp/'origin'
            c.command('git','init','--bare','-b','main',remote)
            c.command('git','init','-b','main',repo)
            with contextlib.chdir(repo):
                for k,v in [('user.name','Local unit test'),('user.email','test@example.invalid')]:
                    c.command('git','config',k,v)
                c.command('git','remote','add','origin',remote)
                c.command('git','commit','--allow-empty','-m','empty')
                c.command('git','push','origin','HEAD:main')
                new=c.ROOT/'candidates/2026-12-16/10'
                receipt=c.ROOT/'verified/2026-12-16/10.json'
                first=c.push_new(source,new)
                self.assertEqual(c.push_new(source,new),first)
                self.assertEqual((new/'model.txt').read_bytes(),b'fixture')
                proof=tmp/'proof.json'
                proof.write_bytes(b'{}')
                second=c.push_new(proof,receipt)
                self.assertNotEqual(first,second)
                self.assertEqual(receipt.read_bytes(),b'{}')
                (source/'model.txt').write_bytes(b'bad')
                with self.assertRaises(ValueError):c.push_new(source,new)
                self.assertEqual(c.command('git','rev-parse','origin/main'),second)
