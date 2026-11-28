"""Admin-only, previewed deletion of CameraHome recordings by Vietnam calendar dates."""
import asyncio,datetime as dt,json,os,re,tempfile,time,uuid
from pathlib import Path
from aiohttp import web
from core import destination_targets,read_json
VN=dt.timezone(dt.timedelta(hours=7))
VIDEO=re.compile(r'\d{4}-\d{2}-\d{2}/\d{2}/[A-Za-z0-9_-]{1,100}/\d{2}\.\d{2}\.mp4')
def bounds(first,last):
    try:
        a=dt.date.fromisoformat(first);b=dt.date.fromisoformat(last)
        if a>b or (b-a).days>3650:raise ValueError()
        return dt.datetime.combine(a,dt.time(),VN).timestamp(),dt.datetime.combine(b+dt.timedelta(days=1),dt.time(),VN).timestamp()
    except (ValueError,TypeError,OverflowError):raise ValueError('Chọn ngày bắt đầu và kết thúc hợp lệ, tối đa 10 năm.')
def path_time(path):
    if not VIDEO.fullmatch(path):return None
    day,hour,_,name=path.split('/')
    try:return dt.datetime.strptime(day+' '+hour+'.'+name[:-4],'%Y-%m-%d %H.%M.%S').replace(tzinfo=dt.timezone.utc).timestamp()
    except ValueError:return None
def selected(path,start,end):
    at=path_time(path);return at is not None and start<=at<end
class Manager:
    def __init__(self,svc):
        self.svc=svc;self.plan=None;self.task=None;self.status=read_json(svc.DATA/'delete-recordings-status.json',{'state':'idle'})
        if self.status.get('state')=='running':self.persist(state='error',message='Tác vụ bị ngắt khi dịch vụ khởi động lại. Kiểm tra phạm vi trước khi xóa tiếp.')
    def persist(self,**data):
        self.status.update(data);self.status['at']=time.time();file=self.svc.DATA/'delete-recordings-status.json';tmp=file.with_suffix('.new');tmp.write_text(json.dumps(self.status));tmp.chmod(0o600);tmp.replace(file)
    async def command(self,remote,args):
        proc=await asyncio.create_subprocess_exec('rclone','--config',remote['config'],'--contimeout','10s','--timeout','60s','--retries','2','--low-level-retries','3',*args,env={**os.environ,**remote['env']},stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
        try:
            out,err=await asyncio.wait_for(proc.communicate(),300)
            if proc.returncode==3 and args[0]=='lsjson':return b'[]'
            if proc.returncode:raise RuntimeError(self.svc.safe_cloud_error(err))
            return out
        finally:await self.svc.stop(proc)
    async def remote_paths(self,remote,start,end):
        if end<=start:return set()
        first=dt.datetime.fromtimestamp(start,dt.timezone.utc).date();last=dt.datetime.fromtimestamp(end-.001,dt.timezone.utc).date()
        with tempfile.NamedTemporaryFile(mode='w',prefix='delete-filter-',dir=self.svc.DATA) as f:
            day=first
            while day<=last:f.write(day.isoformat()+'/**\n');day+=dt.timedelta(days=1)
            f.flush();rows=json.loads(await self.command(remote,['lsjson',remote['target'],'--recursive','--files-only','--fast-list','--no-modtime','--no-mimetype','--include-from',f.name]))
        return {row['Path'] for row in rows if isinstance(row.get('Path'),str) and selected(row['Path'],start,end)}
    async def preview(self,data):
        start,end=bounds(data.get('from'),data.get('to'));end=min(end,time.time())
        sources=data.get('sources')
        if not isinstance(sources,list) or not sources or any(s not in ('local','r2','drive') for s in sources) or len(set(sources))!=len(sources):raise ValueError('Chọn ít nhất một nguồn cần xóa.')
        if self.svc.paused():raise ValueError('Đang có tác vụ dọn bản ghi khác. Chờ tác vụ hoàn tất.')
        _,remotes=destination_targets(self.svc.DATA,enabled_only=False)
        if any(s!='local' and s not in remotes for s in sources):raise ValueError('Nguồn đã chọn chưa được cấu hình kết nối.')
        with self.svc.INDEX.connect() as db:known={row[0] for row in db.execute('SELECT path FROM clips') if selected(row[0],start,end)}
        local={f.relative_to(self.svc.ROOT).as_posix() for f in self.svc.ROOT.glob('*/*/*/*.mp4') if f.is_file() and not f.is_symlink() and selected(f.relative_to(self.svc.ROOT).as_posix(),start,end)}
        paths={};counts={}
        for source in sources:
            found=local if source=='local' else await self.remote_paths(remotes[source],start,end)
            paths[source]=found if source=='local' else found|known
            counts[source]=len(found)
        ticket=uuid.uuid4().hex;self.plan={'ticket':ticket,'expires':time.time()+600,'start':start,'end':end,'from':data['from'],'to':data['to'],'sources':sources,'paths':paths,'remotes':remotes,'counts':counts}
        return {'ticket':ticket,'counts':counts,'from':data['from'],'to':data['to'],'message':'Chỉ xóa video trong các nguồn và ngày đã chọn. Video mới sau lúc kiểm tra được giữ lại.'}
    async def run(self,plan):
        svc=self.svc;svc.DELETE_ACTIVE=True;self.persist(state='running',message='Đang tạm dừng ghi và sao lưu để xóa đúng phạm vi.',counts={},scope={'from':plan['from'],'to':plan['to'],'sources':plan['sources']})
        try:
            await asyncio.sleep(2)
            deadline=time.monotonic()+40
            while svc.ACTIVE_TRANSFERS:
                if time.monotonic()>deadline:raise RuntimeError('Chưa dừng được tác vụ tải lên. Hãy thử lại.')
                await asyncio.sleep(.25)
            async with svc.EXPORT_LOCK:
                for source in plan['sources']:
                    paths=set(plan['paths'][source])
                    if source=='local':
                        paths|={f.relative_to(svc.ROOT).as_posix() for f in svc.ROOT.glob('*/*/*/*.mp4') if selected(f.relative_to(svc.ROOT).as_posix(),plan['start'],plan['end'])}
                        plan['counts'][source]=sum((svc.ROOT/path).is_file() for path in paths)
                    else:
                        found=await self.remote_paths(plan['remotes'][source],plan['start'],plan['end']);plan['counts'][source]=len(found);paths|=found
                        with svc.INDEX.connect() as db:paths|={row[0] for row in db.execute('SELECT path FROM clips') if selected(row[0],plan['start'],plan['end'])}
                    if source=='local':
                        for path in paths:
                            file=svc.ROOT/path
                            if file.is_symlink() or not file.resolve().is_relative_to(svc.ROOT.resolve()):raise RuntimeError('Đường dẫn video không hợp lệ.')
                            file.unlink(missing_ok=True)
                        _,enabled=destination_targets(svc.DATA)
                        r2_target=enabled.get('r2',{}).get('target','')
                        with svc.INDEX.connect() as db:
                            for path in paths:
                                db.execute('UPDATE clips SET deleted_local=1 WHERE path=?',(path,));db.execute("UPDATE copies SET state='cancelled' WHERE path=? AND state IN ('pending','uploading','error') AND (source!='drive' OR NOT EXISTS (SELECT 1 FROM copies r WHERE r.path=copies.path AND r.source='r2' AND r.target=? AND r.state='done'))",(path,r2_target))
                            segments=list(db.execute('SELECT path FROM segments WHERE start>=? AND start<?',(plan['start'],plan['end'])))
                            for row in segments:
                                file=Path(row[0])
                                if file.is_symlink() or not file.resolve().is_relative_to(svc.SPOOL.resolve()):raise RuntimeError('Đường dẫn bộ đệm không hợp lệ.')
                                file.unlink(missing_ok=True);db.execute('DELETE FROM segments WHERE path=?',(row[0],))
                            db.execute('DELETE FROM events WHERE at>=? AND at<?',(plan['start'],plan['end']))
                        if any((svc.ROOT/path).exists() for path in paths):raise RuntimeError('Máy chủ vẫn còn video trong phạm vi đã chọn.')
                    else:
                        remote=plan['remotes'][source]
                        if paths:
                            with tempfile.NamedTemporaryFile(mode='w',prefix='delete-files-',dir=svc.DATA) as f:
                                f.write('\n'.join(sorted(paths))+'\n');f.flush();await self.command(remote,['delete',remote['target'],'--files-from',f.name,'--drive-use-trash=false'])
                        remaining=await self.remote_paths(remote,plan['start'],plan['end'])
                        if remaining:raise RuntimeError('Kho lưu trữ vẫn còn video. Chưa xác nhận xóa hoàn tất.')
                        with svc.INDEX.connect() as db:
                            for path in paths:
                                db.execute("INSERT INTO copies(path,source,target,state) VALUES(?,?,?,'deleted') ON CONFLICT(path,source,target) DO UPDATE SET state='deleted',error=''",(path,source,remote['target']))
                                if not (svc.ROOT/path).is_file():db.execute("UPDATE copies SET state='cancelled' WHERE path=? AND source!=? AND state IN ('pending','error','uploading')",(path,source))
                        catalog=svc.DATA/('cloud-catalog-'+source+'.json');saved=read_json(catalog,{})
                        if saved.get('target')==remote['target']:
                            for field in ('files','objects'):saved[field]={p:v for p,v in saved.get(field,{}).items() if not selected(p,plan['start'],plan['end'])}
                            tmp=catalog.with_suffix('.delete');tmp.write_text(json.dumps(saved));tmp.chmod(0o600);tmp.replace(catalog)
                    self.status['counts'][source]=plan['counts'][source];self.persist(message='Đã xóa và kiểm tra nguồn '+source+'.')
            self.persist(state='done',message='Đã xóa video trong ngày và nguồn đã chọn. Đã bật ghi và sao lưu trở lại.')
        except asyncio.CancelledError:self.persist(state='error',message='Tác vụ bị ngắt; các nguồn đã xóa được ghi trong kết quả. Hãy kiểm tra lại.');raise
        except Exception as error:self.persist(state='error',message=str(error) if isinstance(error,RuntimeError) else 'Chưa xóa hết phạm vi đã chọn; cần kiểm tra hoặc thử lại.')
        finally:svc.DELETE_ACTIVE=False
    async def handler(self,request):
        if request.method=='GET':return web.json_response(self.status)
        try:
            data=await request.json()
            if data.get('action')=='preview':return web.json_response(await self.preview(data))
            if data.get('action')!='delete' or data.get('confirm')!='XOA':raise ValueError('Nhập XOA để xác nhận xóa vĩnh viễn.')
            plan=self.plan
            if not plan or data.get('ticket')!=plan['ticket'] or time.time()>plan['expires']:raise ValueError('Phạm vi kiểm tra đã hết hạn. Kiểm tra lại trước khi xóa.')
            if self.task and not self.task.done() or self.svc.paused():raise ValueError('Đang có tác vụ dọn bản ghi khác.')
            _,remotes=destination_targets(self.svc.DATA,enabled_only=False)
            if any(s!='local' and remotes.get(s,{}).get('target')!=plan['remotes'][s]['target'] for s in plan['sources']):raise ValueError('Kết nối lưu trữ đã đổi. Kiểm tra lại trước khi xóa.')
            self.plan=None;self.svc.DELETE_ACTIVE=True;self.status={};self.persist(state='running',message='Đang chuẩn bị xóa bản ghi.');self.task=asyncio.create_task(self.run(plan));return web.json_response(self.status,status=202)
        except (ValueError,TypeError,KeyError) as error:return web.json_response({'message':str(error)},status=400)
        except Exception:return web.json_response({'message':'Không kiểm tra được kho lưu trữ. Chưa thực hiện xóa.'},status=502)
    async def cleanup(self,app):
        if self.task and not self.task.done():self.task.cancel();await asyncio.gather(self.task,return_exceptions=True)
def setup(app,svc):
    manager=Manager(svc);app.router.add_route('*','/api/recordings/delete',manager.handler);app.on_cleanup.append(manager.cleanup)
