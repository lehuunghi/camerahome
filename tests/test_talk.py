import asyncio,json,re,struct,sys,unittest,shutil,subprocess,math
from pathlib import Path
from types import SimpleNamespace
from aiohttp import web,WSMsgType
from aiohttp.test_utils import TestClient,TestServer
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'engine'))
import talk

class TalkTests(unittest.IsolatedAsyncioTestCase):
 async def asyncSetUp(self):
  self.saved=talk.S;talk.ACTIVE.clear();talk.FEEDS.clear();talk.CACHE.clear();self.probes=0;self.plays=[];self.offline=False
  async def api(request):
   if request.method=='GET':
    self.probes+=1
    if self.offline:return web.Response(status=500)
    return web.json_response({'producers':[{'medias':['audio, recvonly, PCMA/8000','audio, sendonly, PCMA/8000']}]})
   self.plays.append(dict(request.query));return web.json_response({})
  app=web.Application();app.router.add_route('*','/api/streams',api)
  self.go=TestServer(app);await self.go.start_server()
  cfg={'cameras':{'bep':{}},'go2rtc':{'streams':{'bep':['rtsp://private-camera/stream1']}}}
  service=SimpleNamespace(config=lambda:cfg,GO=str(self.go.make_url('')).rstrip('/'),ID=re.compile('[A-Za-z0-9_-]{1,100}'))
  app=web.Application();talk.setup(app,service);self.client=TestClient(TestServer(app));await self.client.start_server()
 async def asyncTearDown(self):
  await self.client.close();await self.go.close();talk.S=self.saved;talk.CACHE.clear();talk.ACTIVE.clear();talk.FEEDS.clear()
 async def drained(self):
  async def wait():
   while talk.ACTIVE:await asyncio.sleep(.01)
  await asyncio.wait_for(wait(),2)
 async def connect(self):
  ws=await self.client.ws_connect('/api/bep/talk/stream')
  self.assertEqual((await ws.receive_json())['type'],'accept')
  self.assertEqual((await ws.receive_json())['type'],'ready');return ws
 async def test_capability_is_cached_and_never_plays_audio(self):
  for _ in range(2):
   result=await (await self.client.get('/api/bep/talk')).json();self.assertTrue(result['available']);self.assertEqual(result['codec'],'pcma')
  self.assertEqual(self.probes,1);self.assertEqual(self.plays,[])
 async def test_one_caller_and_disconnect_releases_camera_and_token(self):
  ws=await self.connect();token=next(iter(talk.FEEDS))
  response=await self.client.get('/api/bep/talk/stream',headers={'Connection':'Upgrade','Upgrade':'websocket','Sec-WebSocket-Version':'13','Sec-WebSocket-Key':'dGhlIHNhbXBsZSBub25jZQ=='})
  self.assertEqual(response.status,409);self.assertEqual(len(talk.ACTIVE),1)
  await ws.close();await self.drained()
  self.assertEqual(talk.FEEDS,{})
  self.assertEqual((await self.client.get('/api/talk/audio/'+token)).status,404)
  self.assertEqual(self.plays[-1]['src'],'')
 async def test_pcm_feed_has_valid_header_and_original_audio_bytes(self):
  ws=await self.connect();token=next(iter(talk.FEEDS));audio=b'\x01\x00'*320
  response=await self.client.get('/api/talk/audio/'+token)
  self.assertEqual(await response.content.readexactly(44),talk.WAV)
  self.assertEqual(struct.unpack_from('<I',talk.WAV,24)[0],16000)
  await ws.send_bytes(audio);self.assertEqual(await response.content.readexactly(len(audio)),audio)
  duplicate=await self.client.get('/api/talk/audio/'+token);self.assertEqual(duplicate.status,404)
  response.close();await ws.close();await self.drained()
 async def test_malformed_pcm_closes_call_instead_of_forwarding(self):
  ws=await self.connect();await ws.send_bytes(b'odd')
  self.assertIn((await ws.receive()).type,(WSMsgType.CLOSE,WSMsgType.CLOSED));await self.drained()
 async def test_offline_camera_does_not_leave_a_reserved_call(self):
  self.offline=True;response=await self.client.get('/api/bep/talk/stream')
  self.assertEqual(response.status,409);self.assertEqual(talk.ACTIVE,{})
 async def test_unknown_camera_and_feed_are_rejected(self):
  self.assertEqual((await self.client.get('/api/unknown/talk')).status,404)
  self.assertEqual((await self.client.get('/api/talk/audio/not-a-token')).status,404)
 @unittest.skipUnless(shutil.which('ffmpeg'),'FFmpeg is required')
 def test_microphone_wave_is_decodable_to_camera_pcma(self):
  pcm=b''.join(struct.pack('<h',int(3000*math.sin(2*math.pi*440*i/16000))) for i in range(6400))
  result=subprocess.run(['ffmpeg','-hide_banner','-loglevel','error','-i','pipe:0','-ac','1','-ar','8000','-c:a','pcm_alaw','-f','alaw','pipe:1'],input=talk.WAV+pcm,capture_output=True,timeout=8)
  self.assertEqual(result.returncode,0);self.assertGreaterEqual(len(result.stdout),3100);self.assertLessEqual(len(result.stdout),3300)
 def test_receive_only_audio_is_not_speaker_support(self):
  self.assertIsNone(talk.speaker_codec({'producers':[{'medias':['audio, recvonly, PCMA/8000']}]}))
  self.assertEqual(talk.speaker_codec({'producers':[{'medias':['audio, sendonly, PCMU/8000']}]}),'pcmu')
if __name__=='__main__':unittest.main()
