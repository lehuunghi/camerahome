from html.parser import HTMLParser
from pathlib import Path
import unittest
class Page(HTMLParser):
    def __init__(self,text):super().__init__();self.stack=[];self.ids={};self.duplicate=[];self.feed(text)
    def handle_starttag(self,tag,attrs):
        attrs=dict(attrs);id=attrs.get('id')
        if id:
            if id in self.ids:self.duplicate.append(id)
            self.ids[id]=tuple(self.stack)
        if tag not in ['area','base','br','col','embed','hr','img','input','link','meta','param','source','track','wbr']:self.stack.append((tag,id))
    def handle_endtag(self,tag):
        for i in range(len(self.stack)-1,-1,-1):
            if self.stack[i][0]==tag:self.stack=self.stack[:i];break
class AdminStructureTests(unittest.TestCase):
    def test_tabs_contain_related_forms_and_no_cleanup_in_replay(self):
        page=Page((Path(__file__).resolve().parents[1]/'web/index.html').read_text());self.assertEqual(page.duplicate,[]);self.assertNotIn('cleanup',page.ids)
        for form,panel in [('camera-form','cameras'),('camera-name-form','cameras'),('drive-form','backup'),('r2-form','backup'),('retention-form','storage'),('cloud-policy-form','storage'),('delete-range-form','storage'),('account-form','accounts'),('site-form','general')]:self.assertIn(('div','admin-panel-'+panel),page.ids[form])
        self.assertIn(('div','live-frame'),page.ids['live-video']);self.assertNotIn(('div','live-frame'),page.ids['live-fullscreen']);self.assertIn(('div','replay-frame'),page.ids['player-next'])

    def test_replay_controls_have_one_restore_location_and_all_seek_controls(self):
        page=Page((Path(__file__).resolve().parents[1]/'web/index.html').read_text());self.assertEqual(page.duplicate,[])
        for control in ['timeline','timeline-viewport','timeline-time','speed','toggle-replay','prev-clip','next-clip']:
            self.assertIn(('div','replay-controls'),page.ids[control]);self.assertIn(('div','replay-controls-home'),page.ids[control])
