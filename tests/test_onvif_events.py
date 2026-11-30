import asyncio,sys,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'engine'))
from onvif_events import Client,ProbeError,endpoint,xml,motion_notifications,SOAP,EVENT,DEVICE,WSA,WSNT,settings_for
from aiohttp import web
class EventParsingTests(unittest.TestCase):
    def test_motion_initialization_is_not_a_verified_changed_event(self):
        def message(operation,active):return xml(f'<r xmlns:n="{WSNT}" xmlns:t="http://www.onvif.org/ver10/schema"><n:NotificationMessage><n:Topic>x:RuleEngine/CellMotionDetector/Motion</n:Topic><n:Message><t:Message PropertyOperation="{operation}"><t:Data><t:SimpleItem Name="IsMotion" Value="{active}"/></t:Data></t:Message></n:Message></n:NotificationMessage></r>'.encode())
        initial=motion_notifications(message('Initialized','true'))[0];self.assertTrue(initial['active']);self.assertFalse(initial['changed'])
        self.assertTrue(motion_notifications(message('Changed','true'))[0]['changed']);self.assertFalse(motion_notifications(message('Changed','false'))[0]['active'])
    def test_camera_can_allocate_a_different_pullpoint_port(self):
        self.assertEqual(endpoint('http://192.168.88.14:1028/onvif/service','192.168.88.14',2020),'http://192.168.88.14:1028/onvif/service')
    def test_missing_explicit_onvif_uses_same_camera_account_without_mutating_config(self):
        cfg={'cameras':{'bep':{}},'go2rtc':{'streams':{'bep':['rtsp://test%40user:test%2Bpass@192.168.88.14:554/stream1']}}}
        s=settings_for(cfg,'bep');self.assertEqual((s['host'],s['port'],s['user'],s['password']),('192.168.88.14',2020,'test@user','test+pass'));self.assertNotIn('onvif',cfg['cameras']['bep'])
    def test_untrusted_endpoint_and_xml_are_rejected(self):
        for value in ('http://evil.test:2020/x','https://192.168.88.14:2020/x','http://192.168.88.14:80/x','http://user:pass@192.168.88.14:2020/x'):
            with self.assertRaises(ProbeError):endpoint(value,'192.168.88.14',2020)
        with self.assertRaises(ProbeError):xml(b'<!DOCTYPE x><x/>')

class EventClientTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.calls=[];self.fail=False
        app=web.Application();app.router.add_post('/{path:.*}',self.handle);self.runner=web.AppRunner(app);await self.runner.setup();self.site=web.TCPSite(self.runner,'127.0.0.1',0);await self.site.start();self.port=self.site._server.sockets[0].getsockname()[1]
        self.client=Client({'host':'127.0.0.1','port':self.port,'user':'test-only','password':'never-plain-password'})
    async def asyncTearDown(self):await self.client.close();await self.runner.cleanup()
    async def handle(self,request):
        data=await request.text();self.calls.append(data);self.assertNotIn('never-plain-password',data)
        if self.fail:return web.Response(status=401)
        if 'GetCapabilities>' in data:body=f'<tds:GetCapabilitiesResponse xmlns:tt="http://www.onvif.org/ver10/schema"><tds:Capabilities><tt:Events><tt:XAddr>http://127.0.0.1:{self.port}/events</tt:XAddr></tt:Events></tds:Capabilities></tds:GetCapabilitiesResponse>'
        elif '<tev:GetEventProperties/>' in data:body='<tev:GetEventPropertiesResponse><tev:TopicSet><Motion xmlns="urn:motion"/></tev:TopicSet></tev:GetEventPropertiesResponse>'
        elif 'CreatePullPointSubscription>' in data:body=f'<tev:CreatePullPointSubscriptionResponse><tev:SubscriptionReference><a:Address>http://127.0.0.1:{self.port}/pull/1</a:Address><a:ReferenceParameters><token xmlns="urn:camera">one</token></a:ReferenceParameters></tev:SubscriptionReference></tev:CreatePullPointSubscriptionResponse>'
        elif '<tev:PullMessages>' in data:
            self.assertIn('urn:camera',data);body='<tev:PullMessagesResponse/>'
        else:body='<wsnt:UnsubscribeResponse/>'
        return web.Response(text=f'<s:Envelope xmlns:s="{SOAP}" xmlns:tds="{DEVICE}" xmlns:tev="{EVENT}" xmlns:a="{WSA}" xmlns:wsnt="{WSNT}"><s:Body>{body}</s:Body></s:Envelope>',content_type='application/soap+xml')
    async def test_capability_subscription_and_empty_poll_are_not_motion(self):
        await self.client.connect();self.assertEqual(await self.client.poll(),[]);self.assertEqual(len(self.calls),4);self.assertTrue(self.client.motion_advertised)
    async def test_auth_failure_is_not_reported_as_unsupported(self):
        self.fail=True
        with self.assertRaises(ProbeError) as error:await self.client.connect()
        self.assertEqual(error.exception.state,'auth_error')
if __name__=='__main__':unittest.main()
