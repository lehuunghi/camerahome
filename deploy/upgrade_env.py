#!/usr/bin/env python3
"""Preserve settings from the already running container on older installations."""
import json,subprocess
from pathlib import Path

def recover(file,inspect):
    text=file.read_text();values={line.split('=',1)[0]:line.split('=',1)[1] for line in text.splitlines() if '=' in line and not line.lstrip().startswith('#')}
    keys=['PUBLIC_ORIGIN','CAMERA_SUBNET','CAMERAHOME_PORT'];missing=[k for k in keys if not values.get(k)]
    if not missing:return
    container=inspect();environment=dict(item.split('=',1) for item in container['Config']['Env'] if '=' in item)
    ports=container.get('NetworkSettings',{}).get('Ports',{}).get('8080/tcp') or []
    inherited={'PUBLIC_ORIGIN':environment.get('PUBLIC_ORIGIN',''),'CAMERA_SUBNET':environment.get('CAMERA_SUBNET',''),'CAMERAHOME_PORT':ports[0]['HostPort'] if ports else ''}
    if any(not inherited.get(k) or '\n' in inherited[k] for k in missing):raise ValueError('Không suy ra được domain/subnet/cổng hiện có. Điền các giá trị đó trong deploy/.env trước khi cập nhật.')
    for key in missing:values[key]=inherited[key]
    temp=file.with_suffix('.upgrade');temp.write_text('\n'.join(line for line in text.splitlines() if not any(line.startswith(k+'=') for k in missing))+'\n'+''.join(k+'='+values[k]+'\n' for k in missing));temp.chmod(0o600);temp.replace(file)
if __name__=='__main__':
    recover(Path('/opt/camerahome/deploy/.env'),lambda:json.loads(subprocess.check_output(['docker','inspect','camerahome-camerahome-1'],text=True))[0])
