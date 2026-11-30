#!/usr/bin/env python3
import json,time,urllib.request,urllib.error,subprocess
from pathlib import Path
settings={}
for line in Path('/opt/camerahome/deploy/.env').read_text().splitlines():
    if '=' in line:k,v=line.split('=',1);settings[k]=v
token=Path('/opt/camerahome-auth/proxy-token').read_text().strip();port=settings.get('CAMERAHOME_PORT','8180')
for attempt in range(45):
    try:
        req=urllib.request.Request('http://127.0.0.1:'+port+'/api/engine',headers={'X-CameraHome-Proxy':token,'X-CameraHome-User':'admin'})
        with urllib.request.urlopen(req,timeout=5) as response:value=json.load(response)
        if value.get('engine')=='camerahome-native':
            go=subprocess.run(['docker','compose','-p','camerahome','-f','/opt/camerahome/deploy/native.compose.yaml','exec','-T','engine','python','-c',"import urllib.request; r=urllib.request.urlopen('http://go2rtc:1984/api/streams',timeout=3); assert r.status==200"],capture_output=True,timeout=7)
            if go.returncode==0:print('OK: web, engine và go2rtc đã sẵn sàng. Kiểm tra camera sau khi thêm trên website.');break
    except (OSError,ValueError,subprocess.TimeoutExpired):pass
    time.sleep(2)
else:raise SystemExit('Chưa sẵn sàng. Xem: docker compose -p camerahome -f deploy/native.compose.yaml logs --tail=100')
