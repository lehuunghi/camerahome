"""Recorder supervisor recovery, without disconnecting a production camera."""
import asyncio,sys,unittest
from unittest.mock import patch,MagicMock,AsyncMock
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'engine'))
import service
class BackupRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_recovery_probes_real_target_before_waking(self):
        remote={'target':'drive:folder'}
        index=MagicMock(); index.retry_disconnected.return_value=True
        async def finish(_):raise asyncio.CancelledError()
        with patch.object(service,'INDEX',index),patch.object(service,'destination_targets',return_value=({}, {'drive':remote})),patch.object(service,'paused',return_value=False),patch.object(service,'cloud',new_callable=AsyncMock) as cloud,patch.object(service.asyncio,'sleep',side_effect=finish):
            with self.assertRaises(asyncio.CancelledError):await service.recover_backup('drive')
            cloud.assert_awaited_once_with(remote,['lsjson','drive:folder','--stat'],'drive',timeout=8)
            self.assertEqual(index.retry_disconnected.call_count,2)
            self.assertEqual(index.retry_disconnected.call_args.args,('drive','drive:folder'))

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
