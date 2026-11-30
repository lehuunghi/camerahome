"""Recorder supervisor recovery, without disconnecting a production camera."""
import asyncio,sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'engine'))
import service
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
