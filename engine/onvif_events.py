"""Bounded ONVIF event diagnostics. No camera events trigger recordings yet."""
import asyncio,base64,datetime,hashlib,ipaddress,secrets,time,uuid
from urllib.parse import urlsplit,unquote
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape
import aiohttp
SOAP='http://www.w3.org/2003/05/soap-envelope'
DEVICE='http://www.onvif.org/ver10/device/wsdl'
EVENT='http://www.onvif.org/ver10/events/wsdl'
WSNT='http://docs.oasis-open.org/wsn/b-2'
WSA='http://www.w3.org/2005/08/addressing'
class ProbeError(Exception):
    def __init__(self,state):self.state=state

def xml(data):
    if len(data)>1024*1024 or b'<!DOCTYPE' in data.upper() or b'<!ENTITY' in data.upper():raise ProbeError('invalid_response')
    try:return ET.fromstring(data)
    except ET.ParseError:raise ProbeError('invalid_response')

def endpoint(value,host,port):
    u=urlsplit(value)
    if u.scheme!='http' or u.hostname!=host or not ((u.port or 80)==port or 1024<=(u.port or 80)<=65535) or u.username or u.password or u.fragment:raise ProbeError('unsafe_endpoint')
    return value

def motion_notifications(root):
    result=[]
    for n in root.iter('{'+WSNT+'}NotificationMessage'):
        topic=n.find('{'+WSNT+'}Topic');topic=(topic.text or '') if topic is not None else ''
        if not any(word in topic.lower() for word in ('motion','celldetector')):continue
        for item in n.iter():
            if item.tag.rsplit('}',1)[-1]=='SimpleItem' and item.get('Name','').lower() in ('ismotion','state','motion'):
                changed=any(e.get('PropertyOperation')=='Changed' for e in n.iter())
                result.append({'active':item.get('Value','').lower() in ('true','1'),'changed':changed,'topic':topic[:160]})
    return result


def settings_for(cfg,camera):
    explicit=cfg.get('cameras',{}).get(camera,{}).get('onvif')
    if explicit:return dict(explicit)
    streams=cfg.get('go2rtc',{}).get('streams',{}).get(camera,[])
    for source in [streams] if isinstance(streams,str) else streams:
        if not isinstance(source,str) or not source.startswith('rtsp://'):continue
        u=urlsplit(source)
        if u.hostname and u.username is not None and u.password is not None:
            return {'host':u.hostname,'port':2020,'user':unquote(u.username),'password':unquote(u.password)}
    return None

class Client:
    def __init__(self,settings):
        self.host=str(ipaddress.IPv4Address(settings['host']));self.port=int(settings.get('port',2020))
        if not ipaddress.ip_address(self.host).is_private or not 1<=self.port<=65535:raise ProbeError('invalid_config')
        self.user=settings['user'];self.password=settings['password'];self.subscription=None;self.reference_headers='';self.motion_advertised=None
        self.session=aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=12),connector=aiohttp.TCPConnector(force_close=True,limit=2),trust_env=False)
    async def call(self,url,action,body):
        endpoint(url,self.host,self.port)
        nonce=secrets.token_bytes(20);created=datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        digest=base64.b64encode(hashlib.sha1(nonce+created.encode()+self.password.encode()).digest()).decode()
        token='<wsse:UsernameToken><wsse:Username>'+escape(self.user)+'</wsse:Username><wsse:Password Type="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-username-token-profile-1.0#PasswordDigest">'+digest+'</wsse:Password><wsse:Nonce EncodingType="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-soap-message-security-1.0#Base64Binary">'+base64.b64encode(nonce).decode()+'</wsse:Nonce><wsu:Created>'+created+'</wsu:Created></wsse:UsernameToken>'
        envelope=f'<s:Envelope xmlns:s="{SOAP}" xmlns:a="{WSA}" xmlns:tds="{DEVICE}" xmlns:tev="{EVENT}" xmlns:wsnt="{WSNT}" xmlns:wsse="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-secext-1.0.xsd" xmlns:wsu="http://docs.oasis-open.org/wss/2004/01/oasis-200401-wss-wssecurity-utility-1.0.xsd"><s:Header><a:Action s:mustUnderstand="1">{escape(action)}</a:Action><a:To s:mustUnderstand="1">{escape(url)}</a:To><a:MessageID>urn:uuid:{uuid.uuid4()}</a:MessageID><a:ReplyTo><a:Address>{WSA}/anonymous</a:Address></a:ReplyTo><wsse:Security>{token}</wsse:Security>{self.reference_headers}</s:Header><s:Body>{body}</s:Body></s:Envelope>'
        async with self.session.post(url,data=envelope.encode(),headers={'Content-Type':f'application/soap+xml; charset=utf-8; action="{action}"'},allow_redirects=False) as response:
            if response.status in (401,403):raise ProbeError('auth_error')
            if 300<=response.status<400:raise ProbeError('unsafe_endpoint')
            chunks=[];size=0
            async for chunk in response.content.iter_chunked(16384):
                size+=len(chunk)
                if size>1024*1024:raise ProbeError('invalid_response')
                chunks.append(chunk)
            root=xml(b''.join(chunks))
            fault=root.find('.//{'+SOAP+'}Fault')
            if fault is not None:
                words=' '.join(fault.itertext())
                if any(x in words for x in ('ActionNotSupported','NotImplemented','OptionalActionNotImplemented')):raise ProbeError('unsupported')
                if any(x in words for x in ('NotAuthorized','FailedAuthentication')):raise ProbeError('auth_error')
                raise ProbeError('soap_error')
            if response.status>=400:raise ProbeError('connection_error')
            return root
    async def connect(self):
        root=await self.call(f'http://{self.host}:{self.port}/onvif/device_service',DEVICE+'/GetCapabilities','<tds:GetCapabilities><tds:Category>Events</tds:Category></tds:GetCapabilities>')
        address=root.find('.//{http://www.onvif.org/ver10/schema}Events/{http://www.onvif.org/ver10/schema}XAddr')
        if address is None or not address.text:raise ProbeError('not_advertised')
        url=endpoint(address.text,self.host,self.port)
        try:
            properties=await self.call(url,EVENT+'/EventPortType/GetEventPropertiesRequest','<tev:GetEventProperties/>')
            self.motion_advertised=any('motion' in e.tag.rsplit('}',1)[-1].lower() for e in properties.iter())
        except (ProbeError,aiohttp.ClientError,asyncio.TimeoutError):pass
        root=await self.call(url,EVENT+'/EventPortType/CreatePullPointSubscriptionRequest','<tev:CreatePullPointSubscription><tev:InitialTerminationTime>PT5M</tev:InitialTerminationTime></tev:CreatePullPointSubscription>')
        ref=root.find('.//{'+EVENT+'}SubscriptionReference')
        if ref is None:raise ProbeError('invalid_response')
        address=next((e for e in ref if e.tag.rsplit('}',1)[-1]=='Address'),None)
        if address is None or not address.text:raise ProbeError('invalid_response')
        self.subscription=endpoint(address.text,self.host,self.port)
        self.reference_headers=''.join(ET.tostring(child,encoding='unicode') for group in ref if group.tag.rsplit('}',1)[-1]=='ReferenceParameters' for child in group)
    async def poll(self):
        root=await self.call(self.subscription,EVENT+'/PullPointSubscription/PullMessagesRequest','<tev:PullMessages><tev:Timeout>PT5S</tev:Timeout><tev:MessageLimit>20</tev:MessageLimit></tev:PullMessages>')
        return motion_notifications(root)
    async def close(self):
        try:
            if self.subscription:
                await asyncio.wait_for(self.call(self.subscription,'http://docs.oasis-open.org/wsn/bw-2/SubscriptionManager/UnsubscribeRequest','<wsnt:Unsubscribe/>'),3)
        except Exception:pass
        finally:await self.session.close()

async def monitor(camera,settings,status):
    if not settings:
        status['onvif']={'state':'not_configured'};return
    previous={}
    while True:
        client=None;delay=0
        try:
            status['onvif']={**previous,'state':'checking','checked_at':time.time(),'requested_at':status.get('onvif',{}).get('requested_at',0)}
            client=Client(settings);await client.connect();began=time.monotonic()
            status['onvif'].update(motion_advertised=client.motion_advertised,subscription_created_at=time.time())
            previous=dict(status['onvif'])
            while time.monotonic()-began<230:
                messages=await client.poll();now=time.time()
                state=status['onvif'];state.update(state='listening',checked_at=now,motion_advertised=client.motion_advertised)
                for message in messages:
                    state['last_message_at']=now;state['topic']=message['topic']
                    if message['active'] and message['changed']:
                        state['last_motion_at']=now;state['motion_verified']=True
                previous=dict(state)
                await asyncio.sleep(.25 if messages else 1)
        except asyncio.CancelledError:raise
        except Exception as error:
            state=error.state if isinstance(error,ProbeError) else 'connection_error'
            status['onvif']={**previous,'state':state,'checked_at':time.time()}
            delay=300 if state in ('unsupported','not_advertised','auth_error') else 30
        finally:
            if client:await client.close()
        if delay:await asyncio.sleep(delay)
