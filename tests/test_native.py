import asyncio
import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'engine'))
from core import Index, destination_targets, eligible_local_delete, selected_mode, remove_local_after_upload, retention_seconds


class NativeIndexTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name)
        self.index=Index(self.root/'index.sqlite')
        self.file=self.root/'2026-11-28/10/camera/00.00.mp4'
        self.file.parent.mkdir(parents=True);self.file.write_bytes(b'video')
        self.path=self.index.register(self.file,self.root,'camera',time.time(),5)

    def tearDown(self): self.tmp.cleanup()

    def test_network_recovery_wakes_only_failed_destination_and_preserves_original(self):
        for target in ('drive:folder','drive:other'):
            self.index.enqueue('drive',target)
            self.index.fail(self.path,'drive',target,8,'Mất kết nối kho lưu trữ; tự thử lại.')
        self.assertIsNone(self.index.next_copy('drive','drive:folder'))
        self.assertTrue(self.index.retry_disconnected('drive','drive:folder',probe_only=True))
        self.assertEqual(self.index.retry_disconnected('drive','drive:folder'),1)
        row=self.index.next_copy('drive','drive:folder')
        self.assertEqual(row['path'],self.path)
        self.assertIsNone(self.index.next_copy('drive','drive:folder'))
        self.assertEqual(self.index.retry_disconnected('drive','drive:folder'),0)
        self.assertIsNone(self.index.next_copy('drive','drive:other'))
        self.assertTrue(self.file.exists())
        self.assertFalse(self.index.confirmed(self.path,[('drive','drive:folder')]))

    def test_network_recovery_does_not_override_quota_or_auth_backoff(self):
        self.index.enqueue('drive','drive:folder')
        for message in ('Cần kết nối lại Google Drive.','Google Drive đã hết dung lượng.',
                        'Google Drive đang giới hạn API; hệ thống sẽ tự chờ và thử lại.'):
            self.index.fail(self.path,'drive','drive:folder',8,message)
            self.assertFalse(self.index.retry_disconnected('drive','drive:folder',probe_only=True))
            self.assertEqual(self.index.retry_disconnected('drive','drive:folder'),0)
            self.assertIsNone(self.index.next_copy('drive','drive:folder'))

    def test_recent_backup_can_run_alongside_fifo_without_claiming_the_same_clip(self):
        now = time.time()
        older = []
        for name, age in [('first.mp4', 3600), ('second.mp4', 1800)]:
            file = self.root / name
            file.write_bytes(b'video')
            older.append(self.index.register(file, self.root, 'camera', now-age, 2))
        self.index.enqueue('drive', 'drive:folder')
        self.assertEqual(self.index.next_copy('drive', 'drive:folder')['path'], older[0])
        self.assertEqual(self.index.next_copy('drive', 'drive:folder', recent_after=now-900)['path'], self.path)
        self.assertEqual(self.index.next_copy('drive', 'drive:folder', recent_after=now-900)['path'], older[1])
        self.assertIsNone(self.index.next_copy('drive', 'drive:folder'))

    def test_confirmed_drive_id_is_scoped_to_target_and_excludes_pending_or_expired(self):
        self.index.enqueue('drive','drive:folder')
        self.assertEqual(self.index.objects('drive','drive:folder'),{})
        self.index.complete(self.path,'drive','drive:folder',{'ID':'file_123','Hashes':{'MD5':'ABC'}})
        obj=self.index.objects('drive','drive:folder')[self.path]
        self.assertEqual(obj,{'id':'file_123','size':5,'md5':'abc'})
        self.assertEqual(self.index.objects('drive','drive:other/recordings'),{})
        with self.index.connect() as db:db.execute("UPDATE copies SET state='expired'")
        self.assertEqual(self.index.objects('drive','drive:folder'),{})

    def test_existing_database_migration_keeps_confirmed_copies(self):
        self.index.enqueue('drive','drive:folder');self.index.complete(self.path,'drive','drive:folder')
        again=Index(self.root/'index.sqlite')
        self.assertTrue(again.confirmed(self.path,[('drive','drive:folder')]))
        again.complete(self.path,'drive','drive:folder',{'ID':'remote_id'})
        self.assertEqual(again.objects('drive','drive:folder')[self.path]['id'],'remote_id')

    def test_drive_only_deletes_local_only_after_current_destination_confirms(self):
        p={'backup_enabled':True,'local_enabled':False}
        targets={'drive':{'target':'drive:current'}}
        row={'path':self.path,'size':self.file.stat().st_size,'at':time.time()}
        self.index.enqueue('drive','drive:current')
        self.assertFalse(remove_local_after_upload(self.index,row,self.root,p,targets))
        self.index.fail(self.path,'drive','drive:current',0,'size mismatch')
        self.assertTrue(self.file.exists())
        self.assertFalse(eligible_local_delete(row,p,[('drive','drive:current')],self.index,time.time()))
        self.index.enqueue('drive','drive:old');self.index.complete(self.path,'drive','drive:old')
        self.assertFalse(remove_local_after_upload(self.index,row,self.root,p,targets))
        self.index.complete(self.path,'drive','drive:current',{'ID':'verified'})
        self.assertTrue(eligible_local_delete(row,p,[('drive','drive:current')],self.index,time.time()))
        self.assertTrue(remove_local_after_upload(self.index,row,self.root,p,targets))
        self.assertFalse(self.file.exists())
        self.assertEqual(self.index.catalog('drive','drive:current')[self.path],row['size'])

    def test_drive_only_keep_local_when_enabled_or_backup_disabled(self):
        self.index.enqueue('drive','drive:current');self.index.complete(self.path,'drive','drive:current')
        row={'path':self.path,'size':self.file.stat().st_size}
        for p,targets in [({'local_enabled':True},{'drive':{'target':'drive:current'}}),
                          ({'local_enabled':False,'backup_enabled':False},{'drive':{'target':'drive:current'}}),
                          ({'local_enabled':False},{})]:
            self.assertFalse(remove_local_after_upload(self.index,row,self.root,p,targets))
            self.assertTrue(self.file.exists())

    def test_r2_primary_still_requires_r2_confirmation_if_drive_is_done(self):
        self.index.enqueue('drive','drive:current');self.index.complete(self.path,'drive','drive:current')
        p={'local_enabled':False};targets={'r2':{'target':'r2:primary'},'drive':{'target':'drive:current'}}
        self.assertFalse(remove_local_after_upload(self.index,{'path':self.path,'size':5},self.root,p,targets))

    def test_explicit_r2_deletion_allows_drive_from_remaining_local_and_cleanup(self):
        for source,target in [('r2','r2:primary'),('drive','drive:backup')]:self.index.enqueue(source,target)
        with self.index.connect() as db:db.execute("UPDATE copies SET state='deleted' WHERE source='r2'")
        row=self.index.next_copy('drive','drive:backup',r2_first='r2:primary');self.assertIsNotNone(row)
        self.index.complete(self.path,'drive','drive:backup')
        self.assertTrue(remove_local_after_upload(self.index,row,self.root,{'local_enabled':False},{'r2':{'target':'r2:primary'},'drive':{'target':'drive:backup'}}))
        self.assertFalse(self.file.exists())

    def test_event_or_semantics_and_pre_post_buffer(self):
        self.index.event('camera',100,'crying',.8)
        self.assertTrue(self.index.active('camera',97,99))
        self.assertTrue(self.index.active('camera',103,105))
        self.assertFalse(self.index.active('other',97,99))
        self.assertFalse(self.index.active('camera',97,99,kinds=('motion',)))
        self.assertFalse(self.index.active('camera',114,120))
        self.assertEqual(selected_mode({'audio':{'enabled':True},'record':{'motion':{'days':3}}}),(True,True))

    def test_upload_recovers_after_restart_and_is_idempotent(self):
        self.index.enqueue('r2','bucket')
        self.assertIsNotNone(self.index.next_copy('r2','bucket'))
        self.assertIsNone(self.index.next_copy('r2','bucket'))
        restarted=Index(self.root/'index.sqlite')
        self.assertIsNotNone(restarted.next_copy('r2','bucket'))
        restarted.complete(self.path,'r2','bucket')
        restarted.enqueue('r2','bucket')
        self.assertIsNone(restarted.next_copy('r2','bucket'))

    def test_different_destination_must_get_its_own_copy(self):
        self.index.enqueue('drive','old-folder');self.index.complete(self.path,'drive','old-folder')
        self.assertFalse(self.index.confirmed(self.path,[('drive','new-folder')]))
        self.assertEqual(self.index.catalog('drive','new-folder'),{})

    def test_r2_confirmation_releases_staging_without_waiting_for_drive(self):
        targets=[('r2','bucket'),('drive','folder')]
        for source,target in targets:self.index.enqueue(source,target)
        policy={'backup_enabled':True,'local_enabled':False,'local_off_since':0,'local_days':0}
        row={'path':self.path,'at':time.time()}
        self.assertFalse(eligible_local_delete(row,policy,targets,self.index,time.time()))
        self.index.complete(self.path,'r2','bucket')
        self.assertTrue(eligible_local_delete(row,policy,targets,self.index,time.time()))
        self.index.complete(self.path,'drive','folder')
        self.assertTrue(eligible_local_delete(row,policy,targets,self.index,time.time()))
        policy['backup_enabled']=False
        self.assertFalse(eligible_local_delete(row,policy,targets,self.index,time.time()))

    def test_r2_primary_preserves_original_until_remote_confirmation(self):
        row={'path':self.path,'at':time.time()}
        p={'backup_enabled':True,'local_enabled':False,'local_off_since':time.time()*1000,'local_days':0}
        self.assertFalse(eligible_local_delete(row,p,[],self.index,time.time()))
        self.index.enqueue('r2','bucket');self.index.complete(self.path,'r2','bucket')
        self.assertTrue(eligible_local_delete(row,p,[('r2','bucket')],self.index,time.time()-10))

    def test_drive_waits_for_r2_and_local_deletion_does_not_drop_its_job(self):
        self.index.enqueue('r2','bucket');self.index.enqueue('drive','folder')
        self.assertIsNone(self.index.next_copy('drive','folder',r2_first='bucket'))
        p={'backup_enabled':True,'local_enabled':False}
        targets={'r2':{'target':'bucket'},'drive':{'target':'folder'}}
        row={'path':self.path,'size':self.file.stat().st_size}
        self.assertFalse(remove_local_after_upload(self.index,row,self.root,p,targets))
        self.index.complete(self.path,'r2','bucket')
        self.assertTrue(remove_local_after_upload(self.index,row,self.root,p,targets))
        self.assertFalse(self.file.exists())
        self.assertIsNotNone(self.index.next_copy('drive','folder',r2_first='bucket'))
        self.assertEqual(self.index.catalog('r2','bucket')[self.path],row['size'])

    def test_local_storage_on_preserves_original_after_r2_upload(self):
        self.index.enqueue('r2','bucket');self.index.complete(self.path,'r2','bucket')
        row={'path':self.path,'size':self.file.stat().st_size}
        self.assertFalse(remove_local_after_upload(self.index,row,self.root,{'local_enabled':True},{'r2':{'target':'bucket'}}))
        self.assertTrue(self.file.exists())

    def test_hour_retention_and_legacy_days(self):
        self.assertEqual(retention_seconds({},'r2',30),30*86400)
        self.assertEqual(retention_seconds({'r2_retention_seconds':7200},'r2',30),7200)
        self.assertEqual(retention_seconds({'r2_retention_seconds':0},'r2',30),0)
        self.assertEqual(retention_seconds({'r2_retention_seconds':None},'r2',7),7*86400)
        self.index.enqueue('r2','bucket');self.index.complete(self.path,'r2','bucket')
        p={'backup_enabled':True,'local_enabled':True,'local_retention_seconds':7200}
        self.assertFalse(eligible_local_delete({'path':self.path,'at':time.time()-3600},p,[('r2','bucket')],self.index,time.time()))
        self.assertTrue(eligible_local_delete({'path':self.path,'at':time.time()-7201},p,[('r2','bucket')],self.index,time.time()))

    def test_error_backoff_is_persisted(self):
        self.index.enqueue('drive','folder')
        row=self.index.next_copy('drive','folder')
        self.index.fail(row['path'],'drive','folder',0,'temporarily unavailable')
        self.assertIsNone(self.index.next_copy('drive','folder'))
        with self.index.connect() as db:
            result=db.execute('SELECT retry,state,attempts FROM copies').fetchone()
            self.assertGreater(result['retry'],time.time())
            self.assertEqual((result['state'],result['attempts']),('error',1))

    def test_disabled_targets_do_not_get_enabled_by_existing_credentials(self):
        (self.root/'cloud-policy.json').write_text(json.dumps({'backup_enabled':False}))
        (self.root/'drive.conf').touch();(self.root/'drive-folder').write_text('camera')
        self.assertEqual(destination_targets(self.root)[1],{})
        (self.root/'cloud-policy.json').write_text(json.dumps({'backup_enabled':True,'drive_enabled':True}))
        self.assertEqual(destination_targets(self.root)[1]['drive']['target'],'drive:camera')


if __name__=='__main__': unittest.main()
