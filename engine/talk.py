"""Private, ephemeral microphone bridge. Audio is never written to disk."""
import asyncio,contextlib,json,secrets,struct,time
import aiohttp
from aiohttp import web

ACTIVE={}
FEEDS={}
CACHE={}
RELEASES=set()
S=None
RATE=16000
WAV=struct.pack('<4sI4s4sIHHIIHH4sI',b'RIFF',0xffffffff,b'WAVE',b'fmt ',16,1,1,RATE,RATE*2,2,16,b'data',0xffffffff)

def target(camera):
    cfg=S.config()
    if not S.ID.fullmatch(camera) or camera not in cfg.get('cameras',{}):raise web.HTTPNotFound()
    streams=cfg.get('go2rtc',{}).get('streams',{})
    name=camera+'__talk' if camera+'__talk' in streams else camera
    return name,name!=camera,json.dumps(streams.get(name),sort_keys=True)

def speaker_codec(data):
    for producer in data.get('producers',[]) or []:
        for media in producer.get('medias',[]) or []:
            fields=media.split(', ')
            if len(fields)>=3 and fields[0]=='audio' and fields[1]=='sendonly':
                for codec in ('PCMA','PCMU'):
                    if any(codec in value.split('/') for value in fields[2:]):return codec.lower()
    return None

async def capability(camera,force=False):
    name,configured,key=target(camera)
    cached=CACHE.get(camera)
    if not force and cached and cached[0]==key and time.monotonic()-cached[1]<cached[2]:return dict(cached[3])
    result={'available':False,'configured':configured,'reason':'offline' if configured else 'setup_required'}
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as client:
            async with client.get(S.GO+'/api/streams',params={'src':name,'microphone':''}) as response:
                if response.status==200:
                    codec=speaker_codec(await response.json())
                    if codec:result.update(available=True,reason='ready',codec=codec)
                    elif configured:result['reason']='unsupported'
    except (aiohttp.ClientError,asyncio.TimeoutError,ValueError):pass
    CACHE[camera]=(key,time.monotonic(),60 if result['available'] else 10,result)
    return dict(result)

async def info(request):
    return web.json_response(await capability(request.match_info['camera']))

async def audio_feed(request):
    call=FEEDS.get(request.match_info['token'])
    if not call or call['closed'] or call['feeding']:raise web.HTTPNotFound()
    call['feeding']=True
    response=web.StreamResponse(headers={'Content-Type':'audio/wav','Cache-Control':'no-store'})
    await response.prepare(request)
    try:
        await response.write(WAV)
        while not call['closed']:
            try:data=await asyncio.wait_for(call['queue'].get(),2)
            except asyncio.TimeoutError:continue
            if data is None:break
            await response.write(data)
    except (ConnectionError,RuntimeError):pass
    finally:
        # A broken camera-side feed must release the browser microphone too.
        call['closed']=True
        await call['ws'].close()
    return response

async def play(call,codec):
    source=f"ffmpeg:http://engine:5000/api/talk/audio/{call['token']}#audio={codec}"
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=18)) as client:
            async with client.post(S.GO+'/api/streams',params={'dst':call['target'],'src':source}) as response:
                if response.status!=200:raise RuntimeError('speaker unavailable')
                await response.read()
        if not call['closed']:await call['ws'].send_json({'type':'ready'})
    except (aiohttp.ClientError,asyncio.TimeoutError,RuntimeError):
        if not call['closed']:
            with contextlib.suppress(ConnectionError):await call['ws'].send_json({'type':'error','message':'Camera chưa nhận được âm thanh. Thử kết nối lại đàm thoại.'})
            await call['ws'].close()

async def stream(request):
    camera=request.match_info['camera'];name,_,_=target(camera)
    if camera in ACTIVE:raise web.HTTPConflict(text='Camera đang có người đàm thoại.')
    # Reserve before any await, preventing two simultaneous callers.
    call={'camera':camera,'target':name,'token':secrets.token_hex(24),'queue':asyncio.Queue(maxsize=25),'closed':False,'feeding':False}
    ACTIVE[camera]=call
    ws=web.WebSocketResponse(max_msg_size=3200,receive_timeout=6,heartbeat=2)
    call['ws']=ws;task=None
    try:
        cap=await capability(camera)
        if not cap['available']:raise web.HTTPConflict(text='Chưa kết nối được kênh đàm thoại của camera.')
        await ws.prepare(request)
        await ws.send_json({'type':'accept'})
        FEEDS[call['token']]=call
        task=asyncio.create_task(play(call,cap['codec']))
        window=time.monotonic();received=0
        async for message in ws:
            if message.type!=aiohttp.WSMsgType.BINARY:break
            data=message.data
            if not data or len(data)%2 or len(data)>3200:break
            if time.monotonic()-window>=1:window=time.monotonic();received=0
            received+=len(data)
            if received>64000:break
            if call['queue'].full():
                if call['feeding']:break
                call['queue'].get_nowait()  # Discard startup speech, never replay a growing backlog.
            call['queue'].put_nowait(data)
    except asyncio.TimeoutError:pass
    finally:
        call['closed']=True;FEEDS.pop(call['token'],None)
        release=asyncio.create_task(release_call(call,task))
        RELEASES.add(release);release.add_done_callback(RELEASES.discard)
        await asyncio.shield(release)
    return ws

async def release_call(call,task):
    camera=call['camera'];ws=call['ws']
    try:
        if task:
            task.cancel();await asyncio.gather(task,return_exceptions=True)
        if call['feeding'] or task:
            try:
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=3)) as client:
                    async with client.post(S.GO+'/api/streams',params={'dst':call['target'],'src':''}) as response:await response.read()
            except (aiohttp.ClientError,asyncio.TimeoutError):pass
    finally:
        if ACTIVE.get(camera) is call:ACTIVE.pop(camera,None)
        if ws.prepared:
            with contextlib.suppress(ConnectionError,RuntimeError):await ws.close()

async def cleanup(app):
    for call in list(ACTIVE.values()):
        call['closed']=True
        if call['ws'].prepared:await call['ws'].close()
    if RELEASES:await asyncio.gather(*list(RELEASES),return_exceptions=True)

def setup(app,service):
    global S
    S=service
    app.router.add_get('/api/{camera}/talk',info)
    app.router.add_get('/api/{camera}/talk/stream',stream)
    app.router.add_get('/api/talk/audio/{token}',audio_feed)
    app.on_cleanup.append(cleanup)
