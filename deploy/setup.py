#!/usr/bin/env python3
"""Generate fresh-install defaults without replacing existing data or credentials."""
import argparse,getpass,ipaddress,json,os,re,secrets,subprocess
from pathlib import Path

def validate(domain,subnet,port):
    if not re.fullmatch(r'(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?',domain) or any(not p or len(p)>63 or p.startswith('-') or p.endswith('-') for p in domain.split('.')):
        raise ValueError('Domain chỉ gồm tên miền, không có https://, đường dẫn hoặc cổng.')
    network=ipaddress.ip_network(subnet+'.0/24',strict=True)
    if not network.is_private or not 1024<=port<=65535:raise ValueError('Dùng mạng camera IPv4 riêng /24 và cổng từ 1024 đến 65535.')

def private(file,text,replace=False):
    if file.is_symlink():raise ValueError('Không dùng file cấu hình dạng symlink: '+str(file))
    if file.exists() and not replace:return
    temp=file.with_name(file.name+'.setup-new');temp.write_text(text);temp.chmod(0o600);temp.replace(file)

def prepare(root,repo,domain,subnet,port,password=None):
    validate(domain,subnet,port)
    def host(path):return root/path.lstrip('/')
    for path in ['/opt/camerahome-data','/opt/camerahome-data/native','/opt/camerahome-auth','/opt/frigate/config','/opt/frigate/storage/camerahome-clips','/opt/frigate/backup-status','/opt/camerahome-models','/opt/camerahome-spool']:
        folder=host(path)
        if folder.is_symlink():raise ValueError('Không dùng thư mục dữ liệu dạng symlink.')
        folder.mkdir(parents=True,exist_ok=True);folder.chmod(0o700)
    auth=host('/opt/camerahome-auth');data=host('/opt/camerahome-data');data.chmod(0o700)
    users=auth/'users'
    if users.is_symlink():raise ValueError('Không dùng users dạng symlink.')
    if not users.exists():
        if password is None:
            password=getpass.getpass('Mật khẩu admin mới (ít nhất 6 ký tự): ')
            if password!=getpass.getpass('Nhập lại mật khẩu: '):raise ValueError('Mật khẩu không khớp.')
        if len(password)<6 or len(password.encode('utf-8'))>128 or any(ord(c)<32 or ord(c)==127 for c in password):raise ValueError('Mật khẩu cần ít nhất 6 ký tự, tối đa 128 byte UTF-8 và không có ký tự điều khiển.')
        result=subprocess.run(['openssl','passwd','-6','-stdin'],input=password+'\n',text=True,capture_output=True,check=True)
        private(users,'admin:'+result.stdout.strip()+'\n')
    private(auth/'proxy-token',secrets.token_hex(32)+'\n')
    token=(auth/'proxy-token').read_text().strip()
    if not re.fullmatch('[0-9a-fA-F]{64}',token):raise ValueError('proxy-token hiện có không đúng dạng hex 64 ký tự; giữ file gốc và kiểm tra thủ công.')
    private(auth/'proxy-headers.conf',f'proxy_set_header X-CameraHome-Proxy "{token}";\nproxy_set_header X-CameraHome-User "";\nproxy_set_header X-CameraHome-Client $remote_addr;\n',replace=True)
    config=host('/opt/frigate/config/config.yml')
    # JSON is valid YAML and allows an empty, ready-to-configure camera list.
    private(config,json.dumps({'mqtt':{'enabled':False},'go2rtc':{'streams':{}},'cameras':{}},indent=2)+'\n')
    private(data/'cloud-policy.json',json.dumps({'backup_enabled':True,'local_enabled':True,'drive_enabled':False,'r2_enabled':False,'local_days':7,'local_retention_seconds':604800,'local_retention_unit':'days','drive_days':0,'r2_retention_seconds':2592000,'r2_retention_unit':'days'})+'\n')
    private(data/'native-enabled','CameraHome native installer\n')
    env=repo/'deploy/.env';existing={}
    if env.exists():
        for line in env.read_text().splitlines():
            if '=' in line and not line.lstrip().startswith('#'):
                k,v=line.split('=',1);existing[k]=v
    existing.update(PUBLIC_ORIGIN='https://'+domain,CAMERA_SUBNET=subnet,CAMERAHOME_PORT=str(port))
    private(env,''.join(k+'='+v+'\n' for k,v in existing.items()),replace=True)
    # Contains only an include of the host-private header file, never its secret value.
    snippet=f'''# CameraHome: add inside the aaPanel server {{}} for {domain}.
# Replace an existing location / instead of creating a duplicate.
location / {{
    proxy_pass http://127.0.0.1:{port};
    include /opt/camerahome-auth/proxy-headers.conf;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection "upgrade";
    proxy_read_timeout 300s;
    proxy_send_timeout 300s;
    proxy_buffering off;
}}
location = /drive/callback {{
    access_log off;
    proxy_pass http://127.0.0.1:{port};
    include /opt/camerahome-auth/proxy-headers.conf;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
}}
'''
    private(data/'aapanel-proxy.conf',snippet,replace=True)

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--domain',required=True);parser.add_argument('--subnet',default='192.168.88');parser.add_argument('--port',type=int,default=8180);parser.add_argument('--password-stdin',action='store_true');args=parser.parse_args()
    import sys
    try:prepare(Path('/'),Path('/opt/camerahome'),args.domain,args.subnet,args.port,sys.stdin.readline().rstrip('\n') if args.password_stdin else None)
    except (ValueError,OSError,subprocess.CalledProcessError) as error:raise SystemExit(str(error))
