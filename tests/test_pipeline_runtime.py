"""Recorder supervisor recovery, without disconnecting a production camera."""
import asyncio,sys,tempfile,unittest
from unittest.mock import patch,MagicMock,AsyncMock
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'engine'))
import service


class ClipBatchTests(unittest.TestCase):
    @staticmethod
    def segment(start, end, session='session'):
        return {'path': f'/spool/bep/{session}/{start}.ts', 'start': start, 'end': end}

    def test_short_event_waits_twenty_seconds_before_closing(self):
        selected = [self.segment(100, 105)]
        self.assertEqual(list(service.ready_clip_batches(selected, [], 124.9)), [])
        self.assertEqual(list(service.ready_clip_batches(selected, [], 125)), [selected])

    def test_contiguous_buffer_holds_the_clip_until_its_event_decision(self):
        selected = [self.segment(100, 105)]
        following = self.segment(105, 118)
        self.assertEqual(list(service.ready_clip_batches(selected, [following], 125)), [])
        joined = [*selected, following]
        self.assertEqual(list(service.ready_clip_batches(joined, [], 138)), [joined])
        self.assertEqual(list(service.ready_clip_batches(selected, [], 129)), [selected])

    def test_a_gap_or_new_session_does_not_hold_the_clip(self):
        selected = [self.segment(100, 105)]
        for following in [self.segment(108, 118), self.segment(105, 118, 'new-session')]:
            with self.subTest(following=following):
                self.assertEqual(list(service.ready_clip_batches(selected, [following], 125)), [selected])

    def test_clip_cuts_at_segment_boundary_before_exceeding_limit(self):
        selected = [self.segment(i, i+5) for i in range(100, 275, 5)]
        following = self.segment(275, 280)
        self.assertEqual(list(service.ready_clip_batches(selected, [following], 285)), [selected])
        self.assertEqual(list(service.ready_clip_batches([*selected, following], [], 300)), [selected, [following]])
        exact = self.segment(275, 278)
        self.assertEqual(list(service.ready_clip_batches([*selected, exact], [], 288)), [[*selected, exact]])


class BackupRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_recovery_probes_real_target_before_waking(self):
        remote={'target':'drive:folder'}
        index=MagicMock(); index.retry_disconnected.return_value=True
        cooldown={('drive','drive:folder'):120}
        async def finish(_):raise asyncio.CancelledError()
        with patch.object(service,'INDEX',index),patch.object(service,'BACKUP_RETRY_AT',cooldown),patch.object(service,'destination_targets',return_value=({}, {'drive':remote})),patch.object(service,'paused',return_value=False),patch.object(service,'cloud',new_callable=AsyncMock) as cloud,patch.object(service.asyncio,'sleep',side_effect=finish) as sleep:
            with self.assertRaises(asyncio.CancelledError):await service.recover_backup('drive')
            cloud.assert_awaited_once_with(remote,['lsjson','drive:folder','--stat'],'drive',timeout=5)
            self.assertEqual(index.retry_disconnected.call_count,2)
            self.assertEqual(index.retry_disconnected.call_args.args,('drive','drive:folder'))
            self.assertEqual(cooldown,{})
            sleep.assert_awaited_once_with(3)

    async def test_failed_probe_keeps_backoff_and_originals(self):
        index=MagicMock();index.retry_disconnected.return_value=True
        async def finish(_):raise asyncio.CancelledError()
        with patch.object(service,'INDEX',index),patch.object(service,'destination_targets',return_value=({}, {'drive':{'target':'drive:folder'}})),patch.object(service,'paused',return_value=False),patch.object(service,'cloud',new_callable=AsyncMock,side_effect=ConnectionError()),patch.object(service.asyncio,'sleep',side_effect=finish):
            with self.assertRaises(asyncio.CancelledError):await service.recover_backup('drive')
            index.retry_disconnected.assert_called_once_with('drive','drive:folder',probe_only=True)

    def test_cloud_failure_classification(self):
        self.assertTrue(service.network_cloud_failure(b'dial tcp: lookup host: no such host'))
        self.assertTrue(service.network_cloud_failure(b'connection reset by peer'))
        self.assertFalse(service.network_cloud_failure(b'Error 429: rateLimitExceeded'))
        self.assertFalse(service.network_cloud_failure(b'invalid_grant'))

    async def test_connection_failure_temporarily_stops_claiming_more_files(self):
        index = MagicMock()
        index.next_copy.return_value = {'path': 'clip.mp4', 'attempts': 0}
        remote = {'target': 'drive:folder', 'retention_seconds': 0}
        cooldown = {}
        delays = []

        async def finish(delay):
            delays.append(delay)
            if len(delays) == 2:
                raise asyncio.CancelledError()

        with patch.object(service, 'INDEX', index), patch.object(service, 'DATA', MagicMock()), \
             patch.object(service, 'BACKUP_RETRY_AT', cooldown), patch.object(service, 'paused', return_value=False), \
             patch.object(service, 'destination_targets', return_value=({}, {'drive': remote})), \
             patch.object(service, 'transfer', new_callable=AsyncMock, side_effect=service.NetworkCloudError('network')), \
             patch.object(service.asyncio, 'sleep', side_effect=finish):
            with self.assertRaises(asyncio.CancelledError):
                await service.uploader('drive')

        index.next_copy.assert_called_once()
        index.fail.assert_called_once_with('clip.mp4', 'drive', 'drive:folder', 0, 'network')
        self.assertIn(('drive', 'drive:folder'), cooldown)

class CameraIsolationTests(unittest.IsolatedAsyncioTestCase):
    async def test_ip_change_restarts_only_affected_camera(self):
        saved=(service.STATUS,service.TASKS,service.PTZ,service.ONVIF_REQUESTED)
        async def park(*args):await asyncio.Event().wait()
        old_bep=asyncio.create_task(park());old_khach=asyncio.create_task(park())
        kept={'last_frame':123,'last_motion':120}
        service.STATUS={'bep':{},'khach':kept};service.TASKS={('bep','motion'):old_bep,('khach','motion'):old_khach}
        service.PTZ={'bep':'old','khach':'keep'};service.ONVIF_REQUESTED={}
        previous={'cameras':{'bep':{},'khach':{}},'go2rtc':{'streams':{'bep':'old','khach':'same'}}}
        current={'cameras':{'bep':{},'khach':{}},'go2rtc':{'streams':{'bep':'new','khach':'same'}}}
        try:
            with patch.object(service,'supervise',side_effect=park),patch.object(service.onvif_events,'monitor',side_effect=park),patch.object(service.onvif_events,'settings_for',return_value={}):
                await service.restart_cameras(current,previous)
            self.assertTrue(old_bep.cancelled())
            self.assertFalse(old_khach.cancelled())
            self.assertIs(service.STATUS['khach'],kept)
            self.assertIs(service.TASKS[('khach','motion')],old_khach)
            self.assertEqual(service.PTZ,{'khach':'keep'})
            self.assertIn(('bep','capture'),service.TASKS)
        finally:
            tasks=list(service.TASKS.values());[task.cancel() for task in tasks]
            await asyncio.gather(*tasks,return_exceptions=True)
            service.STATUS,service.TASKS,service.PTZ,service.ONVIF_REQUESTED=saved

class SupervisorTests(unittest.IsolatedAsyncioTestCase):
    async def test_retry_delay_is_fast_and_bounded(self):
        async def failing_worker(_):
            raise ConnectionError()

        delays = []
        async def finish(delay):
            delays.append(delay)
            if len(delays) == 5:
                raise asyncio.CancelledError()

        with patch.object(service, 'STATUS', {'bep': {}}), patch.object(service.asyncio, 'sleep', side_effect=finish):
            with self.assertRaises(asyncio.CancelledError):
                await service.supervise('bep', failing_worker)
        self.assertEqual(delays, [1, 2, 4, 8, 8])

    def test_forward_timestamp_jump_uses_file_write_time(self):
        self.assertEqual(service.segment_times(1000, ('1', '3'), 1004), (1001, 1003, False))
        self.assertEqual(service.segment_times(1000, ('30000', '30002'), 1004), (1002, 1004, True))
        self.assertEqual(service.segment_times(1000, ('1', '30002'), 1004), (989, 1004, True))
        with self.assertRaises(ValueError):
            service.segment_times(1000, ('1', 'nan'), 1004)

    async def test_capture_stops_the_affected_session_on_forward_jump(self):
        status = {'recording_audio': True}
        process = MagicMock(returncode=None)

        async def start_capture(_):
            status['capture_restart'] = status['capture_session']
            return process

        with tempfile.TemporaryDirectory() as directory, \
             patch.object(service, 'SPOOL', Path(directory)), patch.object(service, 'STATUS', {'bep': status}), \
             patch.object(service, 'can_record', return_value=True), \
             patch.object(service.shutil, 'disk_usage', return_value=MagicMock(free=3*1024**3)), \
             patch.object(service, 'spawn', side_effect=start_capture), \
             patch.object(service, 'stop', new_callable=AsyncMock) as stop:
            with self.assertRaisesRegex(RuntimeError, 'timestamp advanced'):
                await service.capture('bep')
        stop.assert_awaited_once_with(process)

    async def test_capture_records_video_when_audio_probe_finds_no_samples(self):
        status = {}
        process = MagicMock(returncode=0)
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(service, 'SPOOL', Path(directory)), patch.object(service, 'STATUS', {'khach': status}), \
             patch.object(service, 'can_record', return_value=True), \
             patch.object(service.shutil, 'disk_usage', return_value=MagicMock(free=3*1024**3)), \
             patch.object(service, 'recording_audio_available', new_callable=AsyncMock, return_value=False), \
             patch.object(service, 'spawn', new_callable=AsyncMock, return_value=process) as spawn, \
             patch.object(service, 'stop', new_callable=AsyncMock):
            await service.capture('khach')
        args = spawn.await_args.args[0]
        self.assertIn('-an', args)
        self.assertNotIn('0:a:0?', args)
        self.assertFalse(status['recording_audio'])

    async def test_failed_worker_restarts_without_erasing_camera_evidence(self):
        previous=service.STATUS;service.STATUS={'bep':{'last_motion':123}}
        recovered=asyncio.Event();calls=[]
        async def probe_worker(camera):
            calls.append(camera)
            if len(calls)==1:raise ConnectionError('simulated stream disconnect')
            recovered.set();await asyncio.Event().wait()
        task=asyncio.create_task(service.supervise('bep',probe_worker))
        try:
            await asyncio.wait_for(recovered.wait(),5)
            self.assertEqual(calls,['bep','bep']);self.assertEqual(service.STATUS['bep']['last_motion'],123)
            self.assertIn('probe_worker_error',service.STATUS['bep'])
        finally:
            task.cancel();await asyncio.gather(task,return_exceptions=True);service.STATUS=previous
if __name__=='__main__':unittest.main()
