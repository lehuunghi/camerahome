"""Run inside the native image to exercise real FFmpeg and the installed YAMNet model."""
import asyncio
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'engine'))
HAS_CV=bool(importlib.util.find_spec('cv2'))


@unittest.skipUnless(HAS_CV,'requires native engine dependencies')
class NativeMediaTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import service
        self.service=service
        self.temp=tempfile.TemporaryDirectory();self.root=Path(self.temp.name)
        self.old={k:getattr(service,k) for k in ['DATA','ROOT','SPOOL','INDEX','EXPORT_LOCK','STATUS','ffmpeg']}
        service.DATA=self.root/'data';service.ROOT=self.root/'recordings';service.SPOOL=self.root/'spool'
        for p in [service.DATA,service.ROOT,service.SPOOL]:p.mkdir()
        from core import Index
        service.INDEX=Index(service.DATA/'index.sqlite');service.EXPORT_LOCK=asyncio.Lock()

    async def asyncTearDown(self):
        for key,value in self.old.items():setattr(self.service,key,value)
        self.temp.cleanup()

    async def test_remux_preserves_hd_and_sound_then_indexes_only_final_clip(self):
        service=self.service
        source=service.SPOOL/'sample.ts'
        result=await asyncio.create_subprocess_exec('ffmpeg','-loglevel','error','-y',
            '-f','lavfi','-i','testsrc2=size=1920x1080:rate=5','-f','lavfi','-i','sine=frequency=440:sample_rate=16000',
            '-t','1','-c:v','libx264','-preset','ultrafast','-threads','1','-c:a','aac','-f','mpegts',str(source))
        self.assertEqual(await result.wait(),0)
        rows=[{'path':str(source),'start':1795860000.,'end':1795860001.}]
        with service.INDEX.connect() as db:
            db.execute("INSERT INTO segments(path,camera,start,end,state) VALUES(?,?,?,?,?)",(str(source),'test',rows[0]['start'],rows[0]['end'],'selected'))
        await service.export_segments('test',rows)
        files=list(service.ROOT.rglob('*.mp4'));self.assertEqual(len(files),1)
        info=json.loads(subprocess.check_output(['ffprobe','-v','error','-show_streams','-of','json',str(files[0])]))
        video=next(s for s in info['streams'] if s['codec_type']=='video')
        audio=next(s for s in info['streams'] if s['codec_type']=='audio')
        self.assertEqual((video['codec_name'],video['width'],video['height']),('h264',1920,1080))
        self.assertEqual(audio['codec_name'],'aac')
        with service.INDEX.connect() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM clips').fetchone()[0],1)
            self.assertEqual(db.execute('SELECT state FROM segments').fetchone()[0],'done')
        self.assertFalse(list(service.ROOT.rglob('*.working')))

    async def test_tapo_g711_audio_survives_buffer_and_mp4(self):
        import csv
        service=self.service;source=self.root/'tapo.mkv'
        proc=await asyncio.create_subprocess_exec('ffmpeg','-loglevel','error','-y',
            '-f','lavfi','-i','testsrc2=size=640x360:rate=5','-f','lavfi','-i','sine=frequency=440:sample_rate=8000',
            '-t','2','-c:v','libx264','-preset','ultrafast','-threads','1','-c:a','pcm_alaw',str(source))
        self.assertEqual(await proc.wait(),0)
        service.ffmpeg=lambda camera:['ffmpeg','-hide_banner','-loglevel','error','-nostdin','-i',str(source)]
        service.STATUS={'test':{}}
        await asyncio.wait_for(service.capture('test'),10)
        listing=next(service.SPOOL.glob('test/*/segments.csv'))
        row=next(csv.reader(listing.open()))
        segment=Path(row[0])
        if not segment.is_absolute():segment=listing.parent/segment
        segments=[{'path':str(segment),'start':1795860000.,'end':1795860000.+float(row[2])-float(row[1])}]
        await service.export_segments('test',segments)
        output=next(service.ROOT.rglob('*.mp4'))
        info=json.loads(subprocess.check_output(['ffprobe','-v','error','-show_streams','-of','json',str(output)]))
        self.assertTrue(any(s['codec_type']=='audio' and s['codec_name']=='aac' for s in info['streams']))

    async def test_export_retries_missing_audio_sample_rate_before_indexing(self):
        service = self.service
        source = service.SPOOL / 'sample.ts'
        source.touch()
        start = 1795860000.
        rows = [{'path': str(source), 'start': start, 'end': start + 1}]
        with service.INDEX.connect() as db:
            db.execute(
                'INSERT INTO segments(path,camera,start,end,state) VALUES(?,?,?,?,?)',
                (str(source), 'test', start, start + 1, 'selected'),
            )

        async def recover_audio(playlist, temporary, options):
            if options == ['-map', '0:a:0?', '-c:a', 'copy']:
                temporary.write_bytes(b'incomplete output')
                return 1, b'[mp4] sample rate not set'
            self.assertEqual(options, ['-map', '0:a:0?', '-c:a', 'aac', '-ar', '48000'])
            self.assertFalse(temporary.exists())
            temporary.write_bytes(b'recovered clip')
            return 0, b''

        with patch.object(service, 'remux_clip', new=AsyncMock(side_effect=recover_audio)) as remux:
            await service.export_segments('test', rows)

        self.assertEqual(remux.await_count, 2)
        self.assertEqual(next(service.ROOT.rglob('*.mp4')).read_bytes(), b'recovered clip')
        with service.INDEX.connect() as db:
            self.assertEqual(db.execute('SELECT state FROM segments').fetchone()[0], 'done')

    async def test_export_recovers_video_when_aac_has_invalid_time_base(self):
        service = self.service
        source = service.SPOOL / 'sample.ts'
        source.touch()
        rows = [{'path': str(source), 'start': 1795860000., 'end': 1795860001.}]

        async def recover_video(playlist, temporary, options):
            self.assertFalse(temporary.exists())
            if options[-1] == 'copy':
                return 1, b'[mp4] sample rate not set'
            if options[-1] == '48000':
                temporary.write_bytes(b'incomplete output')
                return 1, b'[abuffer] Error setting option time_base to value 1/0.'
            self.assertEqual(options, ['-an'])
            temporary.write_bytes(b'recovered video')
            return 0, b''

        with patch.object(service, 'remux_clip', new=AsyncMock(side_effect=recover_video)) as remux:
            await service.export_segments('test', rows)

        self.assertEqual(remux.await_count, 3)
        self.assertEqual(next(service.ROOT.rglob('*.mp4')).read_bytes(), b'recovered video')

    async def test_drive_streams_from_r2_without_local_spool(self):
        import hashlib
        service=self.service;content=b'verified camera recording'
        file=service.ROOT/'2026-11-28/10/test/00.00.mp4';file.parent.mkdir(parents=True);file.write_bytes(content)
        path=service.INDEX.register(file,service.ROOT,'test',1795860000.,2)
        service.INDEX.enqueue('r2','r2:bucket/recordings');service.INDEX.complete(path,'r2','r2:bucket/recordings')
        service.INDEX.enqueue('drive','drive:folder');row=service.INDEX.next_copy('drive','drive:folder')
        file.unlink();calls=[];old_cloud=service.cloud
        async def fake_cloud(remote,args,source):
            calls.append((remote,args,source))
            if args[0]=='lsjson':return json.dumps({'Size':len(content),'Hashes':{'MD5':hashlib.md5(content).hexdigest()}}).encode()
            return b''
        service.cloud=fake_cloud
        try:
            remote={'target':'drive:folder','config':'drive.conf','env':{}}
            targets={'r2':{'target':'r2:bucket/recordings','env':{'RCLONE_CONFIG_R2_TYPE':'s3'}},'drive':remote}
            await service.transfer('drive',row,remote,targets)
            copy=next(c for c in calls if c[1][0]=='copyto')
            self.assertTrue(copy[1][1].startswith('r2:'))
            self.assertTrue(copy[1][2].startswith('drive:'))
            self.assertIn('RCLONE_CONFIG_R2_TYPE',copy[0]['env'])
            self.assertFalse(list(service.SPOOL.glob('*.mp4')))
            self.assertTrue(service.INDEX.confirmed(path,[('drive',remote['target'])]))
        finally:service.cloud=old_cloud

    async def test_drive_only_upload_verifies_checksum_before_immediate_local_deletion(self):
        import hashlib
        service=self.service;content=b'original drive-only camera video'
        file=service.ROOT/'2026-11-28/10/test/00.00.mp4';file.parent.mkdir(parents=True);file.write_bytes(content)
        path=service.INDEX.register(file,service.ROOT,'test',1795860000.,2)
        (service.DATA/'cloud-policy.json').write_text(json.dumps({'backup_enabled':True,'local_enabled':False,'r2_enabled':False,'drive_enabled':True}))
        (service.DATA/'drive.conf').write_text('[drive]');(service.DATA/'drive-folder').write_text('folder')
        target='drive:folder';service.INDEX.enqueue('drive',target);row=service.INDEX.next_copy('drive',target)
        remote={'target':target,'config':'drive.conf','env':{}};calls=[];old_cloud=service.cloud;valid=False
        async def fake_cloud(remote,args,source):
            calls.append(args)
            if args[0]=='lsjson':return json.dumps({'ID':'drive_video_id','Size':len(content),'Hashes':{'MD5':hashlib.md5(content).hexdigest() if valid else 'wrong'}}).encode()
            return b''
        service.cloud=fake_cloud
        try:
            with self.assertRaisesRegex(RuntimeError,'checksum'):
                await service.transfer('drive',row,remote,{'drive':remote})
            self.assertTrue(file.exists());self.assertFalse(service.INDEX.confirmed(path,[('drive',target)]))
            valid=True
            await service.transfer('drive',row,remote,{'drive':remote})
            self.assertTrue(service.INDEX.confirmed(path,[('drive',target)]));self.assertFalse(file.exists())
            self.assertEqual(next(args for args in calls if args[0]=='copyto')[1],str(file))
            self.assertIn('Google Drive', (service.DATA/'local-retention-status').read_text())
            self.assertEqual(service.INDEX.objects('drive',target)[path]['id'],'drive_video_id')
        finally:service.cloud=old_cloud

    async def test_safe_cloud_error_never_exposes_credentials(self):
        reason=self.service.safe_cloud_error(b'403 rateLimitExceeded secret-token')
        self.assertIn('API',reason);self.assertNotIn('secret-token',reason)

    async def test_stopping_a_full_video_pipe_does_not_hang(self):
        proc=await self.service.spawn(['ffmpeg','-loglevel','error','-f','lavfi','-i',
            'testsrc2=size=1920x1080:rate=30','-pix_fmt','yuv420p','-f','rawvideo','pipe:1'],True)
        await asyncio.sleep(.3)
        await asyncio.wait_for(self.service.stop(proc,drain=True),8)
        self.assertIsNotNone(proc.returncode)

    async def test_paused_purge_does_not_export(self):
        service=self.service
        (service.DATA/'purge-request.json').write_text('{}')
        await service.export_segments('test',[{'path':'never-opened','start':1,'end':2}])
        self.assertFalse(list(service.ROOT.rglob('*.mp4')))

    async def test_real_cry_model_has_correct_label_and_rejects_silence(self):
        service=self.service
        if not service.MODEL.exists(): self.skipTest('YAMNet model not mounted')
        import numpy as np
        model=service.CryModel()
        self.assertEqual(model.cry,20)
        self.assertLess(model.score(np.zeros(model.samples,dtype=np.float32)),.35)

@unittest.skipUnless(HAS_CV,'requires native engine dependencies')
class MotionTests(unittest.TestCase):
    def test_static_noise_and_global_brightness_do_not_trigger(self):
        import numpy as np
        from vision import MotionDetector
        detector=MotionDetector()
        frame=np.full((180,320,3),80,np.uint8)
        for _ in range(20):self.assertFalse(detector.feed(frame)[0])
        rng=np.random.default_rng(42)
        for _ in range(20):
            noisy=frame+rng.integers(0,4,size=frame.shape,dtype=np.uint8)
            self.assertFalse(detector.feed(noisy)[0])
        self.assertFalse(detector.feed(np.full_like(frame,140))[0])
        self.assertFalse(detector.feed(np.full_like(frame,140))[0])

    def test_localized_motion_requires_confirmation(self):
        import numpy as np
        from vision import MotionDetector
        detector=MotionDetector();frame=np.zeros((180,320,3),np.uint8)
        for _ in range(20):detector.feed(frame)
        moving=frame.copy();moving[50:90,100:150]=200
        self.assertFalse(detector.feed(moving)[0])
        moving2=frame.copy();moving2[50:90,104:154]=200
        self.assertFalse(detector.feed(moving2)[0])
        moving3=frame.copy();moving3[50:90,108:158]=200
        self.assertTrue(detector.feed(moving3)[0])
        for _ in range(12):self.assertFalse(detector.feed(moving3)[0])

if __name__=='__main__':unittest.main()
