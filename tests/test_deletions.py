import asyncio,importlib.util,json,sys,tempfile,time,unittest
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'engine'))
from core import Index,destination_targets
HAS_HTTP=bool(importlib.util.find_spec('aiohttp'))
if HAS_HTTP:from deletions import Manager,bounds,selected
@unittest.skipUnless(HAS_HTTP,'requires engine dependencies')
class ScopedDeleteTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory();root=Path(self.temp.name)
        self.svc=SimpleNamespace(DATA=root/'data',ROOT=root/'recordings',SPOOL=root/'spool',DELETE_ACTIVE=False,ACTIVE_TRANSFERS=set(),EXPORT_LOCK=asyncio.Lock())
        for p in [self.svc.DATA,self.svc.ROOT,self.svc.SPOOL]:p.mkdir()
        self.svc.INDEX=Index(self.svc.DATA/'index.sqlite');self.svc.paused=lambda:self.svc.DELETE_ACTIVE;self.manager=Manager(self.svc)
        self.path='2020-01-01/17/camera/00.00.mp4';self.next='2020-01-02/17/camera/00.00.mp4';self.before='2020-01-01/16/camera/59.59.mp4'
        for path in [self.path,self.next,self.before]:
            file=self.svc.ROOT/path;file.parent.mkdir(parents=True,exist_ok=True);file.write_bytes(b'video');self.svc.INDEX.register(file,self.svc.ROOT,'camera',1577898000.,5)
    async def asyncTearDown(self):self.temp.cleanup()
    def test_vietnam_dates_include_both_calendar_endpoints(self):
        start,end=bounds('2020-01-02','2020-01-02');self.assertTrue(selected(self.path,start,end));self.assertFalse(selected(self.next,start,end));self.assertFalse(selected(self.before,start,end))
        for path in ['../other.mp4','2020-01-01/17/../00.00.mp4','2020-99-99/12/camera/01.02.mp4']:self.assertFalse(selected(path,start,end))
        with self.assertRaises(ValueError):bounds('2020-02-01','2020-01-01')
    async def test_local_delete_preserves_other_dates_and_cloud_copies(self):
        index=self.svc.INDEX;index.enqueue('drive','drive:folder/recordings');index.complete(self.path,'drive','drive:folder/recordings')
        plan=await self.manager.preview({'from':'2020-01-02','to':'2020-01-02','sources':['local']});self.assertEqual(plan['counts'],{'local':1});await self.manager.run(self.manager.plan)
        self.assertFalse((self.svc.ROOT/self.path).exists());self.assertTrue((self.svc.ROOT/self.next).exists());self.assertTrue((self.svc.ROOT/self.before).exists());self.assertTrue(index.confirmed(self.path,[('drive','drive:folder/recordings')]));self.assertEqual(self.manager.status['state'],'done');self.assertFalse(self.svc.DELETE_ACTIVE)
    async def test_remote_delete_works_when_backup_disabled_and_never_requeues(self):
        data=self.svc.DATA;(data/'cloud-policy.json').write_text(json.dumps({'backup_enabled':False,'drive_enabled':False}));(data/'drive.conf').write_text('[drive]');(data/'drive-folder').write_text('folder')
        self.assertEqual(destination_targets(data)[1],{});self.assertIn('drive',destination_targets(data,enabled_only=False)[1]);remaining={self.path,self.next,self.before};commands=[]
        async def listing(remote,start,end):return {path for path in remaining if selected(path,start,end)}
        async def command(remote,args):
            commands.append(args);f=Path(args[args.index('--files-from')+1]);remaining.difference_update(f.read_text().splitlines());return b''
        self.manager.remote_paths=listing;self.manager.command=command;self.svc.INDEX.enqueue('drive','drive:folder/recordings');self.svc.INDEX.complete(self.path,'drive','drive:folder/recordings')
        await self.manager.preview({'from':'2020-01-02','to':'2020-01-02','sources':['drive']});await self.manager.run(self.manager.plan)
        self.assertNotIn(self.path,remaining);self.assertIn(self.next,remaining);self.assertTrue((self.svc.ROOT/self.path).exists());self.assertEqual(self.manager.status['state'],'done');self.assertIn('--drive-use-trash=false',commands[0]);self.svc.INDEX.enqueue('drive','drive:folder/recordings');self.assertFalse(self.svc.INDEX.confirmed(self.path,[('drive','drive:folder/recordings')]))
        with self.svc.INDEX.connect() as db:self.assertEqual(db.execute("SELECT state FROM copies WHERE path=? AND source='drive'",(self.path,)).fetchone()[0],'deleted')
    async def test_failed_remote_verification_is_not_reported_as_success(self):
        data=self.svc.DATA;(data/'drive.conf').write_text('[drive]');(data/'drive-folder').write_text('folder')
        async def listing(remote,start,end):return {self.path}
        async def command(remote,args):return b''
        self.manager.remote_paths=listing;self.manager.command=command;await self.manager.preview({'from':'2020-01-02','to':'2020-01-02','sources':['drive']});await self.manager.run(self.manager.plan)
        self.assertEqual(self.manager.status['state'],'error');self.assertFalse(self.svc.DELETE_ACTIVE);self.assertTrue((self.svc.ROOT/self.path).exists())
    def enable_r2(self):
        (self.svc.DATA/'r2.json').write_text(json.dumps({'account_id':'test','bucket':'bucket','prefix':'home','access_key':'dummy','secret_key':'dummy','days':30,'enabled':True}))
        (self.svc.DATA/'drive.conf').write_text('[drive]');(self.svc.DATA/'drive-folder').write_text('folder')
    async def test_local_deletion_preserves_pending_drive_when_confirmed_r2_exists(self):
        self.enable_r2();index=self.svc.INDEX
        index.enqueue('r2','r2:bucket/home/recordings');index.complete(self.path,'r2','r2:bucket/home/recordings');index.enqueue('drive','drive:folder/recordings')
        await self.manager.preview({'from':'2020-01-02','to':'2020-01-02','sources':['local']});await self.manager.run(self.manager.plan)
        row=index.next_copy('drive','drive:folder/recordings',r2_first='r2:bucket/home/recordings');self.assertIsNotNone(row);self.assertEqual(row['path'],self.path)
    async def test_deleting_last_r2_original_cancels_unrecoverable_pending_drive(self):
        self.enable_r2();index=self.svc.INDEX;remaining={self.path}
        index.enqueue('r2','r2:bucket/home/recordings');index.complete(self.path,'r2','r2:bucket/home/recordings');index.enqueue('drive','drive:folder/recordings');(self.svc.ROOT/self.path).unlink()
        async def listing(remote,start,end):return set(remaining)
        async def command(remote,args):remaining.clear();return b''
        self.manager.remote_paths=listing;self.manager.command=command
        await self.manager.preview({'from':'2020-01-02','to':'2020-01-02','sources':['r2']});await self.manager.run(self.manager.plan)
        with index.connect() as db:self.assertEqual(db.execute("SELECT state FROM copies WHERE path=? AND source='drive'",(self.path,)).fetchone()[0],'cancelled')
        self.assertEqual(self.manager.status['state'],'done')

    def test_interrupted_job_is_marked_failed_without_leaving_recording_paused(self):
        (self.svc.DATA/'delete-recordings-status.json').write_text(json.dumps({'state':'running'}))
        manager=Manager(self.svc);self.assertEqual(manager.status['state'],'error');self.assertEqual(json.loads((self.svc.DATA/'delete-recordings-status.json').read_text())['state'],'error');self.assertFalse(self.svc.paused())

    async def test_unpreviewed_request_cannot_delete_anything(self):
        class Request:
            method='POST'
            async def json(self):return {'action':'delete','ticket':'fake','confirm':'XOA'}
        response=await self.manager.handler(Request());self.assertEqual(response.status,400);self.assertTrue((self.svc.ROOT/self.path).exists());self.assertIsNone(self.manager.task)
