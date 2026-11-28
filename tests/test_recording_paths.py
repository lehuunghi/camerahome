import datetime as dt,json,sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'engine'))
from paths import parse_path,recording_path,folder_name,VN
from core import destination_targets
class RecordingPathTests(unittest.TestCase):
    def test_vietnam_midnight_and_rename_preserve_identity(self):
        with tempfile.TemporaryDirectory() as temp:
            data=Path(temp);(data/'camera-names.json').write_text(json.dumps({'ngu':'Phòng của bé'}))
            at=dt.datetime(2026,11,28,17,1,2,tzinfo=dt.timezone.utc).timestamp();path=recording_path(at,'ngu',data)
            self.assertEqual(path,'2026-11-29/Phòng của bé/00.01.02--ngu.mp4');self.assertEqual(parse_path(path),('ngu',at));(data/'camera-names.json').write_text(json.dumps({'ngu':'Em bé'}));other=recording_path(at,'ngu',data);self.assertNotEqual(path,other);self.assertEqual(parse_path(other),parse_path(path))
    def test_legacy_layout_still_parses(self):self.assertEqual(parse_path('2026-11-28/17/ngu/01.02.mp4'),parse_path('2026-11-29/Phòng ngủ/00.01.02--ngu.mp4'))
    def test_unsafe_components_cannot_escape_storage(self):
        self.assertEqual(folder_name('../Phòng/ngủ','ngu'),'_Phòng_ngủ')
        for path in ['2026-11-29/../00.01.02--ngu.mp4','2026-11-29/a\\b/00.01.02--ngu.mp4','2026-11-29/Bếp/99.01.02--bep.mp4','2026-02-30/Bếp/12.00.00--bep.mp4']:
            self.assertIsNone(parse_path(path))
    def test_configured_targets_have_no_recordings_suffix(self):
        with tempfile.TemporaryDirectory() as temp:
            data=Path(temp);(data/'drive.conf').write_text('[drive]');(data/'drive-folder').write_text('Camera');(data/'r2.json').write_text(json.dumps({'bucket':'bucket','prefix':'home','days':30,'enabled':True,'account_id':'dummy','access_key':'dummy','secret_key':'dummy'}));targets=destination_targets(data)[1];self.assertEqual(targets['drive']['target'],'drive:Camera');self.assertEqual(targets['r2']['target'],'r2:bucket/home')
