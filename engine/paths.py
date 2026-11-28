"""CameraHome storage paths: Vietnam day / display name / clock--stable-id.mp4."""
import datetime as dt,json,re,unicodedata
VN=dt.timezone(dt.timedelta(hours=7))
ID=re.compile(r'[A-Za-z0-9_-]{1,100}')
def folder_name(name,camera):
    text=unicodedata.normalize('NFC',str(name)).strip()
    text=''.join('_' if c in '/\\:*?"<>|' or ord(c)<32 or ord(c)==127 else c for c in text).strip(' .')[:60]
    return text or camera
def recording_path(at,camera,data):
    if not ID.fullmatch(camera):raise ValueError('Invalid camera')
    try:names=json.loads((data/'camera-names.json').read_text())
    except (OSError,ValueError):names={}
    if not isinstance(names,dict):names={}
    name=names.get(camera,{'bep':'Bếp','khach':'Phòng khách','ngu':'Phòng ngủ'}.get(camera,camera))
    stamp=dt.datetime.fromtimestamp(at,VN)
    return stamp.strftime('%Y-%m-%d')+'/'+folder_name(name,camera)+'/'+stamp.strftime('%H.%M.%S')+'--'+camera+'.mp4'
def parse_path(path):
    p=path.split('/')
    try:
        if len(p)==3:
            date,folder,file=p
            if not folder or folder in ('.','..') or len(folder)>60 or any(c in '/\\:*?"<>|' or ord(c)<32 or ord(c)==127 for c in folder):return None
            clock,camera=file.removesuffix('.mp4').split('--',1)
            if not file.endswith('.mp4') or not ID.fullmatch(camera) or not re.fullmatch(r'\d{2}\.\d{2}\.\d{2}',clock):return None
            at=dt.datetime.strptime(date+' '+clock,'%Y-%m-%d %H.%M.%S').replace(tzinfo=VN).timestamp()
        elif len(p)==4:
            date,hour,camera,file=p
            if not ID.fullmatch(camera) or not re.fullmatch(r'\d{2}',hour) or not re.fullmatch(r'\d{2}\.\d{2}\.mp4',file):return None
            at=dt.datetime.strptime(date+' '+hour+'.'+file[:-4],'%Y-%m-%d %H.%M.%S').replace(tzinfo=dt.timezone.utc).timestamp()
        else:return None
        if not re.fullmatch(r'\d{4}-\d{2}-\d{2}',date):return None
        return camera,at
    except (ValueError,OverflowError):return None
