#!/usr/bin/env python3
import os,urllib.request
from pathlib import Path
root=Path('/opt/camerahome-models');root.mkdir(parents=True,exist_ok=True)
items=[('yamnet.tflite','https://tfhub.dev/google/lite-model/yamnet/tflite/1?lite-format=tflite',lambda b:len(b)>8 and b[4:8]==b'TFL3'),('yamnet_class_map.csv','https://raw.githubusercontent.com/tensorflow/models/master/research/audioset/yamnet/yamnet_class_map.csv',lambda b:b'/t/dd00002' in b and len(b.splitlines())==522)]
for name,url,valid in items:
    dest=root/name
    if dest.exists():
        if not valid(dest.read_bytes()):raise SystemExit('Model/nhãn hiện có không hợp lệ: '+name)
        continue
    req=urllib.request.Request(url,headers={'User-Agent':'CameraHome/1.0'})
    with urllib.request.urlopen(req,timeout=120) as response:data=response.read()
    if not valid(data):raise SystemExit('Nội dung model/nhãn tải về không hợp lệ: '+name)
    temp=dest.with_suffix('.new');temp.write_bytes(data);temp.chmod(0o600);temp.replace(dest)
