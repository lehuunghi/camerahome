import sys,tempfile,time,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'engine'))
from core import Index
from pipeline import health
class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.root=Path(self.tmp.name);self.index=Index(self.root/'index.sqlite');self.now=10000
        self.states={'bep':{'last_frame':9999,'motion_checked_at':9999,'record_status':'buffering'}}
        self.cameras={'bep':{'record':{'motion':{'days':3}}}}
        with self.index.connect() as db:db.execute("INSERT INTO segments(path,camera,start,end) VALUES('s','bep',9990,9998)")
    def run_health(self,targets=None,recording=True):return health(self.index,self.states,self.cameras,{},targets or {},self.now,9000,recording,True,9999)['bep']
    def clip(self,at=9980):
        p=self.root/'test.mp4';p.write_bytes(b'media');return self.index.register(p,self.root,'bep',at,10)
    def test_quiet_camera_is_healthy_and_does_not_claim_motion(self):
        h=self.run_health();self.assertEqual(h['alerts'],[]);self.assertIsNone(h['steps']['detection']['at']);self.assertEqual(h['steps']['recording']['level'],'ok')
    def test_substream_alive_does_not_hide_stalled_main_recording(self):
        with self.index.connect() as db:db.execute('UPDATE segments SET end=9500')
        h=self.run_health();self.assertEqual(h['steps']['image']['level'],'ok');self.assertEqual(h['steps']['recording']['level'],'warning')
    def test_detector_stall_and_user_pause_are_distinct(self):
        self.states['bep']['motion_checked_at']=9500
        h=self.run_health(recording=False);self.assertEqual(h['steps']['detection']['level'],'warning');self.assertEqual(h['steps']['recording']['level'],'paused')
    def test_event_without_video_warns_after_export_deadline(self):
        self.index.event('bep',9800,'motion',1)
        self.assertEqual(self.run_health()['steps']['recording']['level'],'warning')
    def test_missing_enqueue_is_visible_and_other_targets_do_not_hide_failure(self):
        path=self.clip(9500);self.index.enqueue('drive','old');self.index.complete(path,'drive','old')
        h=self.run_health({'drive':{'target':'new'}})
        self.assertEqual(h['steps']['backup']['level'],'warning');self.assertIsNone(h['steps']['backup']['at'])
    def test_backup_confirmation_is_durable_and_disabled_sources_are_ignored(self):
        path=self.clip();self.index.enqueue('drive','target');self.index.complete(path,'drive','target')
        h=self.run_health({'drive':{'target':'target'}});self.assertEqual(h['steps']['backup']['level'],'ok');self.assertTrue(h['steps']['backup']['at'])
        self.assertEqual(self.run_health()['steps']['backup']['level'],'disabled')
    def test_old_queue_is_working_while_drive_confirms_and_warns_on_errors(self):
        waiting = self.clip(9500)
        confirmed = self.root / 'confirmed.mp4'
        confirmed.write_bytes(b'media')
        path = self.index.register(confirmed, self.root, 'bep', 9950, 5)
        self.index.enqueue('drive', 'target')
        with self.index.connect() as db:
            db.execute("UPDATE copies SET state='done',confirmed=? WHERE path=?", (self.now-10,path))
        targets = {'drive': {'target': 'target'}}
        state = self.run_health(targets)['steps']['backup']
        self.assertEqual(state['level'], 'working')
        self.assertIn('clip tồn', state['message'])
        self.index.fail(waiting, 'drive', 'target', 0, 'API error')
        self.assertEqual(self.run_health(targets)['steps']['backup']['level'], 'warning')
    def test_config_reload_gets_a_new_camera_startup_grace(self):
        self.states['bep'].update(started_at=9999,last_frame=0,motion_checked_at=0)
        self.assertEqual(self.run_health()['steps']['image']['level'],'starting')
    def test_selected_stuck_export_warns_even_with_fresh_buffer(self):
        with self.index.connect() as db:db.execute("UPDATE segments SET start=9000,state='selected'")
        self.assertEqual(self.run_health()['steps']['recording']['level'],'warning')
if __name__=='__main__':unittest.main()
