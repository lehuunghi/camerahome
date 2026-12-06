"""CameraHome native capture. Private internal API, never publish port 5000/1984."""
import asyncio
import contextlib
import csv
import datetime as dt
import hashlib
import json
import math
import os
import shutil
import signal
import time
import uuid
from pathlib import Path

import pipeline,onvif_events
import aiohttp
from aiohttp import web
import cv2
import numpy as np
import yaml
from vision import MotionDetector
from paths import recording_path,parse_path
from core import Index, destination_targets, read_json, selected_mode, eligible_local_delete, remove_local_after_upload

DATA = Path(os.getenv('DATA_DIR', '/app-data'))
ROOT = Path(os.getenv('RECORDINGS_DIR', '/recordings'))
SPOOL = Path(os.getenv('SPOOL_DIR', '/spool'))
CONFIG = Path(os.getenv('CAMERA_CONFIG', '/config/config.yml'))
GO = os.getenv('GO2RTC_URL', 'http://go2rtc:1984')
RTSP = os.getenv('GO2RTC_RTSP', 'rtsp://go2rtc:8554')
MODEL = Path(os.getenv('CRY_MODEL', '/models/yamnet.tflite'))
ID = __import__('re').compile(r'[A-Za-z0-9_-]{1,100}')
STATUS = {}
TASKS = {}
INDEX = None
DELETE_ACTIVE=False
ACTIVE_TRANSFERS=set()
BACKUP_RETRY_AT={}
MODEL_OK = False
STARTED_AT=time.time()
COLLECTOR_AT=0
ONVIF_REQUESTED={}
EXPORT_LOCK = asyncio.Lock()
CONFIG_LOCK = asyncio.Lock()
STREAM_IO_TIMEOUT = 8
FRAME_TIMEOUT = 12
CAPTURE_STALL_TIMEOUT = 15
RECORD_AUDIO_PROBE_TIMEOUT = 4
RECORD_AUDIO_RECHECK = 120
SEGMENT_DECISION_DELAY = 10
CLIP_IDLE_DELAY = 20
CLIP_MAX_LENGTH = 178
WORKER_MAX_RETRY = 8
BACKUP_PROBE_INTERVAL = 3
BACKUP_PROBE_TIMEOUT = 5
BACKUP_NETWORK_COOLDOWN = 12
RECENT_DRIVE_WINDOW = 15 * 60


_CONFIG_CACHE=None
_CONFIG_KEY=None
def config():
    global _CONFIG_CACHE,_CONFIG_KEY
    stat=CONFIG.stat();key=(str(CONFIG),stat.st_mtime_ns,stat.st_size)
    if key!=_CONFIG_KEY:
        _CONFIG_CACHE=yaml.safe_load(CONFIG.read_text());_CONFIG_KEY=key
    return _CONFIG_CACHE


def paused():
    return DELETE_ACTIVE or (DATA/'purge-request.json').exists() or read_json(DATA/'purge-status.json', {}).get('state') in ('pending', 'running')


def can_record():
    try:
        policy, targets = destination_targets(DATA)
        return not paused() and policy.get('backup_enabled', True) and (policy.get('local_enabled', True) or bool(targets))
    except (ValueError, OSError, KeyError):
        return False


def ffmpeg(source):
    return ['ffmpeg', '-hide_banner', '-loglevel', 'error', '-nostdin', '-threads', '1', '-filter_threads','1','-filter_complex_threads','1',
            '-rtsp_transport', 'tcp', '-timeout', str(STREAM_IO_TIMEOUT * 1000000), '-i', f'{RTSP}/{source}']


async def spawn(args, pipe=False):
    return await asyncio.create_subprocess_exec(*args, stdout=asyncio.subprocess.PIPE if pipe else asyncio.subprocess.DEVNULL,
                                                stderr=asyncio.subprocess.DEVNULL)


async def stop(proc, drain=False):
    # A stopped raw-video producer can still have a full stdout pipe. Drain it
    # while waiting, otherwise asyncio's process transport never finishes closing.
    if proc.returncode is None:
        with contextlib.suppress(ProcessLookupError): proc.terminate()
    try:
        await asyncio.wait_for(proc.communicate() if drain else proc.wait(),5)
    except asyncio.TimeoutError:
        if proc.returncode is None:
            with contextlib.suppress(ProcessLookupError): proc.kill()
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(proc.communicate() if drain else proc.wait(),3)


def hit(camera, kind, score):
    at = time.time()
    INDEX.event(camera, at, kind, float(score))
    STATUS[camera]['last_'+kind] = at


async def motion(camera):
    proc = await spawn(ffmpeg(camera+'__compact')+['-an', '-vf', 'fps=3,scale=320:180', '-pix_fmt', 'bgr24','-threads','1', '-f', 'rawvideo', 'pipe:1'], True)
    detector=MotionDetector()
    try:
        while True:
            raw=await asyncio.wait_for(proc.stdout.readexactly(320*180*3),FRAME_TIMEOUT)
            frame=np.frombuffer(raw,np.uint8).reshape(180,320,3)
            STATUS[camera]['last_frame']=time.time()
            STATUS[camera].pop('motion_error',None)
            STATUS[camera]['frame']=frame.copy()
            triggered,score=detector.feed(frame)
            STATUS[camera].update(detector.metrics)
            STATUS[camera]['motion_checked_at']=time.time()
            if triggered and selected_mode(config()['cameras'][camera])[0] and can_record():
                hit(camera,'motion',score)
    finally:
        await stop(proc,drain=True)


class CryModel:
    def __init__(self):
        from tflite_runtime.interpreter import Interpreter
        self.model = Interpreter(model_path=str(MODEL), num_threads=1)
        initial=self.model.get_input_details()[0]
        if initial.get('shape_signature',np.array([])).tolist()==[-1]:
            self.model.resize_tensor_input(initial['index'],[15600])
        self.model.allocate_tensors()
        self.input = self.model.get_input_details()[0]
        self.output = next(x for x in self.model.get_output_details() if x['shape'][-1] == 521)
        self.samples = int(np.prod(self.input['shape']))
        if self.input['dtype'] != np.float32 or self.samples < 15000:
            raise ValueError('unsupported cry model')
        labels = list(csv.DictReader((MODEL.parent/'yamnet_class_map.csv').open()))
        self.cry = next(int(x['index']) for x in labels if x['mid'] == '/t/dd00002')

    def score(self, audio):
        self.model.set_tensor(self.input['index'], audio.reshape(self.input['shape']))
        self.model.invoke()
        return float(np.max(self.model.get_tensor(self.output['index'])[..., self.cry]))


async def crying(camera):
    model = await asyncio.to_thread(CryModel)
    proc = await spawn(ffmpeg(camera)+['-vn', '-ac', '1', '-ar', '16000','-threads','1', '-f', 's16le', 'pipe:1'], True)
    consecutive = 0
    try:
        while True:
            raw = await asyncio.wait_for(proc.stdout.readexactly(model.samples*2), FRAME_TIMEOUT)
            audio = np.frombuffer(raw, '<i2').astype(np.float32)/32768
            STATUS[camera]['last_audio'] = time.time()
            # Feed original audio to the classifier; listening denoise is separate.
            score = await asyncio.to_thread(model.score, audio) if np.sqrt(np.mean(audio**2)) > .002 else 0
            STATUS[camera]['cry_score'] = score
            consecutive = consecutive+1 if score >= .35 else 0
            if consecutive >= 2 and can_record():
                hit(camera, 'crying', score)
                consecutive = 0
    finally:
        await stop(proc,drain=True)


async def remux_clip(playlist, temporary, audio_options):
    proc = await asyncio.create_subprocess_exec(
        'ffmpeg', '-hide_banner', '-loglevel', 'error', '-nostdin', '-y',
        '-f', 'concat', '-safe', '0', '-i', str(playlist),
        '-map', '0:v:0', '-c:v', 'copy', *audio_options,
        '-movflags', '+faststart', '-f', 'mp4', str(temporary),
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
    )
    try:
        _, stderr = await asyncio.wait_for(proc.communicate(), 60)
    finally:
        await stop(proc, drain=True)
    return proc.returncode, stderr


async def export_segments(camera, rows):
    if not rows or paused():
        return
    async with EXPORT_LOCK:
        output = ROOT/recording_path(rows[0]['start'],camera,DATA)
        output.parent.mkdir(parents=True, exist_ok=True)
        playlist = SPOOL/(uuid.uuid4().hex+'.concat')
        temporary = output.with_suffix('.working')
        playlist.write_text(''.join(f"file '{r['path']}'\n" for r in rows))
        try:
            audio_map = ['-map', '0:a:0?']
            code, stderr = await remux_clip(playlist, temporary, [*audio_map, '-c:a', 'copy'])
            if code and b'sample rate not set' in stderr.lower():
                temporary.unlink(missing_ok=True)
                code, stderr = await remux_clip(playlist, temporary, [*audio_map, '-c:a', 'aac', '-ar', '48000'])
                if code == 0:
                    print(f'collector: recovered audio for {camera}', flush=True)
                elif b'error setting option time_base to value 1/0' in stderr.lower():
                    temporary.unlink(missing_ok=True)
                    code, _ = await remux_clip(playlist, temporary, ['-an'])
                    if code == 0:
                        print(f'collector: recovered video without unreadable audio for {camera}', flush=True)
            if code or not temporary.exists() or temporary.stat().st_size == 0:
                raise RuntimeError('clip export failed')
            # Do not overwrite an existing archive at a clock collision.
            if output.exists():
                temporary.unlink()
            else:
                temporary.replace(output)
            duration = sum(r['end']-r['start'] for r in rows)
            relative = await asyncio.to_thread(INDEX.register, output, ROOT, camera, rows[0]['start'], duration)
            with INDEX.connect() as db:
                db.executemany("UPDATE segments SET state='done',clip=? WHERE path=?", [(relative,r['path']) for r in rows])
        finally:
            playlist.unlink(missing_ok=True)
            temporary.unlink(missing_ok=True)


async def export_pending(camera, rows):
    global COLLECTOR_AT
    try:
        await export_segments(camera, rows)
    except (OSError, RuntimeError, asyncio.TimeoutError) as error:
        print(f'collector: clip pending for {camera} ({type(error).__name__})', flush=True)
    finally:
        COLLECTOR_AT = time.time()


async def recording_audio_available(camera):
    proc = await spawn(ffmpeg(camera)+['-map','0:a:0','-vn','-frames:a','1',
        '-c:a','pcm_s16le','-f','s16le','pipe:1'], pipe=True)
    try:
        audio = await asyncio.wait_for(proc.stdout.read(2), RECORD_AUDIO_PROBE_TIMEOUT)
        return bool(audio)
    except asyncio.TimeoutError:
        return False
    finally:
        await stop(proc, drain=True)


def set_recording_audio(camera, available):
    status = STATUS[camera]
    if status.get('recording_audio') != available:
        state = 'audio recovered' if available else 'audio unavailable; recording video only'
        print(f'capture: {camera}: {state}', flush=True)
    status['recording_audio'] = available
    status['audio_recheck_at'] = time.monotonic() + RECORD_AUDIO_RECHECK


async def capture(camera):
    status = STATUS[camera]
    enabled = can_record()
    if not enabled or shutil.disk_usage(SPOOL).free < 2*1024**3:
        status['record_status'] = 'paused' if not enabled else 'disk_full'
        return
    if 'recording_audio' not in status:
        set_recording_audio(camera, await recording_audio_available(camera))
    with_audio = status['recording_audio']
    audio_args = ['-map','0:a:0?','-c:a','aac','-b:a','48k','-ac','1'] if with_audio else ['-an']
    directory = SPOOL/camera/uuid.uuid4().hex
    directory.mkdir(parents=True)
    began = time.time()
    (directory/'session.json').write_text(json.dumps({'camera': camera, 'at': began}))
    status['capture_session'] = directory.name
    status.pop('capture_restart', None)
    last_write = 0
    last_progress = time.monotonic()
    proc = await spawn(ffmpeg(camera)+['-map','0:v:0','-c:v','copy',*audio_args,'-threads','1',
        '-f','segment','-segment_time','5','-segment_format','mpegts','-reset_timestamps','1',
        '-segment_list',str(directory/'segments.csv'),str(directory/'%09d.ts')])
    audio_probe = None
    try:
        while proc.returncode is None:
            enabled = can_record()
            if not enabled or shutil.disk_usage(SPOOL).free < 2*1024**3:
                status['record_status'] = 'paused' if not enabled else 'disk_full'
                return
            status['record_status'] = 'buffering'
            if status.get('capture_restart') == directory.name:
                raise RuntimeError('recording timestamp advanced beyond wall clock')
            if not with_audio:
                if audio_probe is not None and audio_probe.done():
                    recovered = audio_probe.result()
                    audio_probe = None
                    set_recording_audio(camera, recovered)
                    if recovered:
                        return  # Start a new segment session with audio.
                elif audio_probe is None and time.monotonic() >= status['audio_recheck_at']:
                    audio_probe = asyncio.create_task(recording_audio_available(camera))
            latest = last_write
            for file in directory.glob('*.ts'):
                try:latest=max(latest,file.stat().st_mtime_ns)
                except FileNotFoundError:pass
            if latest != last_write:
                last_write = latest
                last_progress = time.monotonic()
                status.pop('capture_error', None)
            if time.monotonic() - last_progress >= CAPTURE_STALL_TIMEOUT:
                if with_audio:
                    set_recording_audio(camera, False)
                raise RuntimeError('recording stream stalled')
            await asyncio.sleep(1)
        if proc.returncode:
            if with_audio:
                set_recording_audio(camera, False)
            raise RuntimeError('recording process exited with an error')
    finally:
        if audio_probe is not None:
            audio_probe.cancel()
            await asyncio.gather(audio_probe, return_exceptions=True)
        await stop(proc)


async def supervise(camera, worker):
    delay = 1
    while True:
        started=time.monotonic()
        try:
            if worker == capture and not can_record():
                STATUS[camera]['record_status'] = 'paused'
                await asyncio.sleep(1)
                continue
            await worker(camera)
        except asyncio.CancelledError:
            raise
        except Exception:
            STATUS[camera][worker.__name__+'_error'] = int(time.time())
        if time.monotonic()-started>=30: delay=1
        await asyncio.sleep(delay)
        delay = min(WORKER_MAX_RETRY, delay*2)


def segment_times(session_at, offsets, modified):
    start, end = (session_at + float(value) for value in offsets)
    if not (math.isfinite(start) and math.isfinite(end) and start <= end):
        raise ValueError('invalid recording timestamps')
    if end <= modified + CAPTURE_STALL_TIMEOUT:
        return start, end, False
    # A forward PTS jump can put hours of footage in the future. The closed
    # file's write time provides a wall-clock anchor for the affected segment.
    return modified - min(end-start, CAPTURE_STALL_TIMEOUT), modified, True


def continues_clip(previous, following):
    return (Path(previous['path']).parent == Path(following['path']).parent
            and following['start'] - previous['end'] <= 2)


def ready_clip_batches(selected, buffered, now):
    batch = []
    for row in selected:
        if batch and (not continues_clip(batch[-1], row) or row['end']-batch[0]['start'] > CLIP_MAX_LENGTH):
            yield batch
            batch = []
        batch.append(row)
    if not batch:
        return

    start = batch[0]['start']
    last = batch[-1]
    if last['end'] - start >= CLIP_MAX_LENGTH:
        yield batch
        return

    # A closed, contiguous segment can still be waiting for its event check.
    # Wait for that decision unless including it would exceed the clip limit.
    for row in buffered:
        if last['start'] <= row['start'] and last['end'] < row['end'] <= now + CAPTURE_STALL_TIMEOUT and continues_clip(last, row):
            if row['end'] - start > CLIP_MAX_LENGTH:
                yield batch
            return
    if now - last['end'] >= CLIP_IDLE_DELAY:
        yield batch


async def collect():
    global COLLECTOR_AT
    """CSV contains only closed TS segments. Recover these sessions after a restart."""
    while True:
        try:
            COLLECTOR_AT=time.time()
            if paused():await asyncio.sleep(.5);continue
            now = time.time()
            for file in SPOOL.glob('*/*/segments.csv'):
                session = read_json(file.parent/'session.json', {})
                camera = session.get('camera')
                if not camera or not ID.fullmatch(camera):
                    continue
                for row in list(csv.reader(file.open())):
                    if len(row) != 3:
                        continue
                    path = Path(row[0])
                    if not path.is_absolute(): path = file.parent/path
                    if path.parent != file.parent: continue
                    try:
                        start, end, jumped = segment_times(session['at'], row[1:], path.stat().st_mtime)
                    except (FileNotFoundError, KeyError, ValueError, TypeError):
                        continue
                    status = STATUS.get(camera, {})
                    if jumped and status.get('capture_session') == file.parent.name and status.get('capture_restart') != file.parent.name:
                        status['capture_restart'] = file.parent.name
                        print(f'collector: corrected timestamp and restarting capture for {camera}', flush=True)
                    with INDEX.connect() as db:
                        db.execute('INSERT OR IGNORE INTO segments(path,camera,start,end) VALUES(?,?,?,?)', (str(path),camera,start,end))
            with INDEX.connect() as db:
                cameras = [r[0] for r in db.execute("SELECT DISTINCT camera FROM segments WHERE state IN ('buffer','selected')")]
            for camera in cameras:
                with INDEX.connect() as db:
                    rows = db.execute("SELECT * FROM segments WHERE camera=? AND state='buffer' AND end<? ORDER BY start", (camera,now-SEGMENT_DECISION_DELAY)).fetchall()
                    for row in rows:
                        if INDEX.active(camera,row['start'],row['end'],kinds=tuple(k for k,on in zip(('motion','crying'),selected_mode(config()['cameras'].get(camera,{}))) if on)):
                            db.execute("UPDATE segments SET state='selected' WHERE path=?",(row['path'],))
                        else:
                            Path(row['path']).unlink(missing_ok=True)
                            db.execute("DELETE FROM segments WHERE path=?",(row['path'],))
                    selected = [dict(r) for r in db.execute("SELECT * FROM segments WHERE camera=? AND state='selected' ORDER BY start,end,path", (camera,))]
                    buffered = db.execute("SELECT path,start,end FROM segments WHERE camera=? AND state='buffer' ORDER BY start,end,path", (camera,)).fetchall()
                for batch in ready_clip_batches(selected, buffered, now):
                    await export_pending(camera,batch)
            with INDEX.connect() as db:
                for row in db.execute("SELECT path FROM segments WHERE state='done'").fetchall():
                    Path(row['path']).unlink(missing_ok=True)
                    db.execute('DELETE FROM segments WHERE path=?',(row['path'],))
                db.execute('DELETE FROM events WHERE at<?',(now-86400*7,))
            # Remove only empty completed session dirs, never erase pending segments.
            for f in SPOOL.glob('*/*/session.json'):
                if now-f.stat().st_mtime>120 and not list(f.parent.glob('*.ts')):
                    (f.parent/'segments.csv').unlink(missing_ok=True);f.unlink();f.parent.rmdir()
        except asyncio.CancelledError:
            raise
        except Exception as error:
            print(f'collector: retrying pending segments ({type(error).__name__})',flush=True)
        await asyncio.sleep(2)


def cloud_command(remote, args):
    cmd=['rclone','--config',remote['config'],'--contimeout','5s','--timeout','12s','--retries','1','--low-level-retries','2']
    if remote['target'].startswith('drive:'):
        cmd += ['--tpslimit','1','--tpslimit-burst','1','--drive-pacer-min-sleep','1s','--drive-pacer-burst','1','--drive-chunk-size','32M']
    return cmd+args


class CloudError(RuntimeError):pass
class NetworkCloudError(CloudError):pass

def network_cloud_failure(stderr):
    text=stderr.decode(errors="replace").lower()
    return any(term in text for term in ("no such host","temporary failure in name resolution","network is unreachable","no route to host","connection refused","connection reset","connection timed out","i/o timeout","tls handshake timeout","context deadline exceeded","unexpected eof","broken pipe"))

def safe_cloud_error(stderr):
    text=stderr.decode(errors='replace').lower()
    if any(x in text for x in ['ratelimitexceeded','rate_limit_exceeded','rate limit','429']):
        return 'Google Drive đang giới hạn API; hệ thống sẽ tự chờ và thử lại.'
    if 'storagequotaexceeded' in text:return 'Google Drive đã hết dung lượng.'
    if any(x in text for x in ['invalid_grant','invalid_client']):return 'Cần kết nối lại Google Drive.'
    return 'Kho lưu trữ chưa xác nhận tác vụ; sẽ tự thử lại.'

async def cloud(remote,args,source,timeout=300):
    proc=await asyncio.create_subprocess_exec(*cloud_command(remote,args),env={**os.environ,**remote['env']},
                                             stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
    work=asyncio.create_task(proc.communicate())
    deadline = time.monotonic() + timeout
    try:
        while not work.done():
            await asyncio.wait({work}, timeout=min(.5, max(0, deadline-time.monotonic())))
            _,targets=destination_targets(DATA)
            if paused() or source not in targets or targets[source]['target']!=remote['target']:
                raise RuntimeError('backup paused')
            if not work.done() and time.monotonic() >= deadline:
                raise NetworkCloudError('Mất kết nối kho lưu trữ; tự thử lại khi kết nối phục hồi.')
        result,stderr=await work
        if proc.returncode:
            if network_cloud_failure(stderr):
                raise NetworkCloudError('Mất kết nối kho lưu trữ; tự thử lại khi kết nối phục hồi.')
            raise CloudError(safe_cloud_error(stderr))
        return result
    finally:
        await stop(proc)
        if not work.done():
            work.cancel()
            with contextlib.suppress(asyncio.CancelledError): await work


async def transfer(source,row,remote,targets):
    target=remote['target']+'/'+row['path']
    metadata=None
    r2=targets.get('r2')
    if source=='drive' and r2 and INDEX.confirmed(row['path'],[('r2',r2['target'])]):
        # One rclone process streams R2 -> Drive. No full-file local download.
        origin=r2['target']+'/'+row['path']
        source_stat=json.loads(await cloud(r2,['lsjson',origin,'--stat','--hash'],'r2'))
        if source_stat.get('Size')!=row['size']:raise RuntimeError('R2 original verification failed')
        bridge={**remote,'env':{**r2['env'],**remote['env']}}
        await cloud(bridge,['copyto',origin,target,'--checksum'],source)
        destination=json.loads(await cloud(remote,['lsjson',target,'--stat','--hash'],source))
        if destination.get('Size')!=row['size']:raise RuntimeError('Drive size verification failed')
        metadata=destination
        a={k.lower():v.lower() for k,v in source_stat.get('Hashes',{}).items() if isinstance(v,str)}
        b={k.lower():v.lower() for k,v in destination.get('Hashes',{}).items() if isinstance(v,str)}
        if a.get('md5') and b.get('md5') and a['md5']!=b['md5']:raise RuntimeError('Drive checksum verification failed')
    else:
        file=ROOT/row['path']
        if not file.exists():raise RuntimeError('original unavailable; preserving queue')
        def digest(name):
            with file.open('rb') as f:return hashlib.file_digest(f,name).hexdigest()
        if file.stat().st_size!=row['size'] or await asyncio.to_thread(digest,'sha256')!=row['sha256']:raise RuntimeError('original verification failed')
        await cloud(remote,['copyto',str(file),target,'--checksum'],source)
        stat=json.loads(await cloud(remote,['lsjson',target,'--stat','--hash'],source))
        metadata=stat
        hashes={k.lower():v.lower() for k,v in stat.get('Hashes',{}).items() if isinstance(v,str)}
        if stat.get('Size')!=row['size']:raise RuntimeError('cloud size verification failed')
        if hashes.get('md5') and hashes['md5']!=await asyncio.to_thread(digest,'md5'):raise RuntimeError('cloud checksum verification failed')
    INDEX.complete(row['path'],source,remote['target'],metadata)
    policy,current=destination_targets(DATA)
    if remove_local_after_upload(INDEX,row,ROOT,policy,current):
        message=('R2 đã xác nhận; đã xóa video tạm trên máy chủ. Drive sao lưu từ R2.'
                 if 'r2' in current and INDEX.confirmed(row['path'],[('r2',current['r2']['target'])]) else 'Google Drive đã xác nhận; đã xóa video tạm trên máy chủ.')
        (DATA/'local-retention-status').write_text(f'{message}|{int(time.time())}')



async def recover_backup(source):
    """Probe the actual destination, not the browser's online flag or a public ping."""
    while True:
        try:
            _,targets=destination_targets(DATA)
            remote=targets.get(source)
            if remote and not paused() and INDEX.retry_disconnected(source,remote['target'],probe_only=True):
                await cloud(remote,['lsjson',remote['target'],'--stat'],source,timeout=BACKUP_PROBE_TIMEOUT)
                # Recheck settings after the network await. Never revive a disabled target.
                _,current=destination_targets(DATA)
                if not paused() and source in current and current[source]['target']==remote['target']:
                    INDEX.retry_disconnected(source,remote['target'])
                    BACKUP_RETRY_AT.pop((source, remote['target']), None)
        except asyncio.CancelledError:
            raise
        except Exception:
            pass  # Keep originals and existing retry deadlines until the probe succeeds.
        await asyncio.sleep(BACKUP_PROBE_INTERVAL)


async def uploader(source, prioritize_recent=False):
    last_enqueue=0
    while True:
        row=None
        try:
            p,targets=destination_targets(DATA)
            if source in targets and not paused():
                remote=targets[source]
                cutoff=time.time()-remote['retention_seconds'] if remote['retention_seconds'] else 0
                if time.monotonic()-last_enqueue>=3:
                    INDEX.enqueue(source,remote['target'],cutoff);last_enqueue=time.monotonic()
                key=(source,remote['target'])
                if time.monotonic() >= BACKUP_RETRY_AT.get(key, 0):
                    BACKUP_RETRY_AT.pop(key, None)
                    row=INDEX.next_copy(source,remote['target'],targets['r2']['target'] if source=='drive' and 'r2' in targets else None,
                                        recent_after=time.time()-RECENT_DRIVE_WINDOW if prioritize_recent else None)
                if row:
                    ACTIVE_TRANSFERS.add(asyncio.current_task())
                    try:await transfer(source,row,remote,targets)
                    finally:ACTIVE_TRANSFERS.discard(asyncio.current_task())
                    (DATA/(source+'-status')).write_text(f'Đã xác nhận sao lưu video mới|{int(time.time())}')
        except asyncio.CancelledError:
            raise
        except Exception as error:
            if row:
                if isinstance(error, NetworkCloudError):
                    BACKUP_RETRY_AT[key] = time.monotonic() + BACKUP_NETWORK_COOLDOWN
                reason=str(error) if isinstance(error,CloudError) else 'Chưa xác nhận sao lưu; giữ video và tự thử lại.'
                INDEX.fail(row['path'],source,remote['target'],row['attempts'],reason)
                (DATA/(source+'-status')).write_text(f'{reason}|{int(time.time())}')
        await asyncio.sleep(.1 if row else 1)


async def retention():
    while True:
        try:
            p,targets=destination_targets(DATA)
            if not paused() and p.get('backup_enabled',True):
                with INDEX.connect() as db: rows=[dict(r) for r in db.execute('SELECT * FROM clips')]
                for row in rows:
                    file=ROOT/row['path']
                    p,latest=destination_targets(DATA)
                    if paused() or not p.get('backup_enabled',True): break
                    if {s:r['target'] for s,r in latest.items()}!={s:r['target'] for s,r in targets.items()}: break
                    if file.is_file() and eligible_local_delete(row,p,[(s,r['target']) for s,r in targets.items()],INDEX,file.stat().st_mtime):
                        file.unlink()
                        with INDEX.connect() as db: db.execute('UPDATE clips SET deleted_local=1 WHERE path=?',(row['path'],))
                    for source,r in targets.items():
                        if not r['retention_seconds'] or row['at']>=time.time()-r['retention_seconds']: continue
                        # R2 is the fallback original: do not expire it before Drive confirms.
                        if source=='r2' and 'drive' in targets and not INDEX.confirmed(row['path'],[('drive',targets['drive']['target'])]) and not INDEX.deleted(row['path'],'drive',targets['drive']['target']): continue
                        if not INDEX.confirmed(row['path'],[(source,r['target'])]): continue
                        await cloud(r,['deletefile',r['target']+'/'+row['path']],source)
                        with INDEX.connect() as db:
                            db.execute("UPDATE copies SET state='expired' WHERE path=? AND source=? AND target=?",(row['path'],source,r['target']))
        except asyncio.CancelledError:
            raise
        except Exception:
            print('retention: keeping unconfirmed copies',flush=True)
        await asyncio.sleep(60)


async def apply_streams(cfg):
    streams=cfg.get('go2rtc',{}).get('streams',{})
    previous=config().get('go2rtc',{}).get('streams',{})
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=5)) as client:
        existing=await client.get(GO+'/api/streams')
        names=await existing.json()
        for name in names:
            if name not in streams:
                async with client.delete(GO+'/api/streams',params={'src':name}) as r: await r.read()
        for name,urls in streams.items():
            if previous.get(name)==urls: continue
            async with client.put(GO+'/api/streams',params={'name':name,'src':urls if isinstance(urls,str) else urls}) as r:
                if r.status>=400: raise RuntimeError('stream configuration rejected')
                await r.read()


async def restart_cameras(cfg,previous=None):
    cameras=cfg.get('cameras',{})
    streams=cfg.get('go2rtc',{}).get('streams',{})
    before=(previous or {}).get('cameras',{})
    old_streams=(previous or {}).get('go2rtc',{}).get('streams',{})
    changed={camera for camera in set(cameras)|set(STATUS)
             if previous is None or camera not in cameras or camera not in before
             or cameras[camera]!=before[camera]
             or any(streams.get(name)!=old_streams.get(name) for name in (camera,camera+'__compact'))}
    stopping=[task for key,task in TASKS.items() if key[0] in changed]
    for task in stopping:task.cancel()
    await asyncio.gather(*stopping,return_exceptions=True)
    for key in list(TASKS):
        if key[0] in changed:del TASKS[key]
    for camera in changed:
        STATUS.pop(camera,None);PTZ.pop(camera,None);ONVIF_REQUESTED.pop(camera,None)
    for camera,c in cameras.items():
        if camera not in changed:continue
        if not ID.fullmatch(camera): raise ValueError('invalid camera')
        STATUS[camera]={'started_at':time.time(),'last_frame':0,'last_audio':0,'record_status':'starting'}
        TASKS[(camera,'motion')]=asyncio.create_task(supervise(camera,motion))
        TASKS[(camera,'capture')]=asyncio.create_task(supervise(camera,capture))
        if selected_mode(c)[1]: TASKS[(camera,'crying')]=asyncio.create_task(supervise(camera,crying))
        TASKS[(camera,'onvif')]=asyncio.create_task(onvif_events.monitor(camera,onvif_events.settings_for(cfg,camera),STATUS[camera]))


async def camera_health(request):
    policy,targets=destination_targets(DATA)
    return web.json_response({'at':time.time(),'cameras':pipeline.health(INDEX,STATUS,config().get('cameras',{}),policy,targets,time.time(),STARTED_AT,can_record(),MODEL_OK,COLLECTOR_AT)})

async def recheck_onvif(request):
    camera=request.match_info['camera']
    if camera not in STATUS:raise web.HTTPNotFound()
    if time.time()-ONVIF_REQUESTED.get(camera,0)<10:raise web.HTTPTooManyRequests()
    ONVIF_REQUESTED[camera]=time.time()
    task=TASKS.get((camera,'onvif'))
    if task:task.cancel();await asyncio.gather(task,return_exceptions=True)
    STATUS[camera]['onvif']={'state':'checking','requested_at':time.time()}
    TASKS[(camera,'onvif')]=asyncio.create_task(onvif_events.monitor(camera,onvif_events.settings_for(config(),camera),STATUS[camera]))
    return web.json_response({'state':'checking'},status=202)

async def stats(request):
    with INDEX.connect() as db:
        queue=[dict(r) for r in db.execute('SELECT source,state,count(*) AS count FROM copies GROUP BY source,state')]
    return web.json_response({'engine':'camerahome-native','cry_model_ready':MODEL_OK,'queue':queue,
        'sensors':[{'camera':key[0],'kind':key[1],'running':not task.done()} for key,task in TASKS.items()],
        'cameras':{k:{'camera_fps':3 if time.time()-v.get('last_frame',0)<10 else 0,
                     **{x:y for x,y in v.items() if x!='frame'}} for k,v in STATUS.items()}})


async def save_config(request):
    async with CONFIG_LOCK:
        cfg=yaml.safe_load(await request.text())
        if not isinstance(cfg,dict) or not isinstance(cfg.get('cameras'),dict): raise web.HTTPBadRequest()
        for name in cfg['cameras']:
            if not ID.fullmatch(name): raise web.HTTPBadRequest()
        previous=config()
        await apply_streams(cfg)
        tmp=CONFIG.with_suffix('.native-new');tmp.write_text(yaml.safe_dump(cfg));tmp.chmod(0o600);tmp.replace(CONFIG)
        render_go(cfg)
        await restart_cameras(cfg,previous)
        return web.json_response({'success':True})


async def snapshot(request):
    state=STATUS.get(request.match_info['camera'],{})
    frame=state.get('frame') if time.time()-state.get('last_frame',0)<20 else None
    if frame is None: raise web.HTTPServiceUnavailable()
    ok,data=cv2.imencode('.jpg',frame)
    if not ok: raise web.HTTPServiceUnavailable()
    return web.Response(body=data.tobytes(),content_type='image/jpeg')


async def catalog(request):
    source=request.query.get('source','');target=request.query.get('target','')
    files=INDEX.catalog(source,target)
    with INDEX.connect() as db:
        expired=[r[0] for r in db.execute("SELECT path FROM copies WHERE source=? AND target=? AND state IN ('expired','deleted')",(source,target))]
    return web.json_response({'target':target,'files':files,'objects':INDEX.objects(source,target),'expired':expired,'days':[],'complete':False})


PTZ={}
def ptz_services(camera):
    from onvif import ONVIFCamera
    if camera not in PTZ:
        c=config()['cameras'][camera]['onvif']
        device=ONVIFCamera(c['host'],c.get('port',2020),c['user'],c['password'])
        media=device.create_media_service();service=device.create_ptz_service()
        profile=media.GetProfiles()[0]
        if not profile.PTZConfiguration: raise ValueError('no pan tilt')
        PTZ[camera]=(service,profile.token)
    return PTZ[camera]


async def ptz_info(request):
    try:
        await asyncio.wait_for(asyncio.to_thread(ptz_services,request.match_info['camera']),4)
        return web.json_response({'features':['pt']})
    except Exception:
        return web.json_response({'features':[]})


async def ptz_ws(request):
    ws=web.WebSocketResponse();await ws.prepare(request)
    moving=set()
    async def move(camera,payload):
        service,token=await asyncio.to_thread(ptz_services,camera)
        if payload=='STOP':
            await asyncio.to_thread(service.Stop,{'ProfileToken':token,'PanTilt':True});moving.discard(camera)
        else:
            vectors={'MOVE_UP':(0,.4),'MOVE_DOWN':(0,-.4),'MOVE_LEFT':(-.4,0),'MOVE_RIGHT':(.4,0)}
            x,y=vectors[payload];moving.add(camera)
            await asyncio.to_thread(service.ContinuousMove,{'ProfileToken':token,'Velocity':{'PanTilt':{'x':x,'y':y}},'Timeout':'PT1S'})
    try:
        async for message in ws:
            if message.type!=aiohttp.WSMsgType.TEXT: continue
            data=json.loads(message.data);camera,topic=data['topic'].split('/')
            if camera not in STATUS or topic!='ptz': continue
            await asyncio.wait_for(move(camera,data['payload']),4)
    finally:
        for camera in list(moving):
            with contextlib.suppress(Exception): await move(camera,'STOP')
    return ws


class IndentedDumper(yaml.SafeDumper):
    def increase_indent(self,flow=False,indentless=False):
        return super().increase_indent(flow,False)


def render_go(cfg):
    path=DATA/'native'/'go2rtc.yaml';path.parent.mkdir(exist_ok=True)
    streams=cfg.get('go2rtc',{}).get('streams',{})
    path.write_text(yaml.dump({'api':{'listen':':1984'},'rtsp':{'listen':':8554'},'streams':streams},Dumper=IndentedDumper,sort_keys=False))
    path.chmod(0o600)


async def import_archives():
    for file in ROOT.rglob('*.mp4'):
        try:
            if file.is_symlink():continue
            parsed=parse_path(file.relative_to(ROOT).as_posix())
            if not parsed:continue
            camera,at=parsed
            with INDEX.connect() as db: known=db.execute('SELECT 1 FROM clips WHERE path=?',(file.relative_to(ROOT).as_posix(),)).fetchone()
            if not known: await asyncio.to_thread(INDEX.register,file,ROOT,camera,at,0)
        except (ValueError,OSError): continue


async def startup(app):
    global INDEX,MODEL_OK
    DATA.mkdir(parents=True,exist_ok=True);SPOOL.mkdir(parents=True,exist_ok=True);ROOT.mkdir(parents=True,exist_ok=True)
    INDEX=Index(DATA/'native-index.sqlite')
    try: CryModel();MODEL_OK=True
    except Exception: print('cry model unavailable; cry health is not ready',flush=True)
    await restart_cameras(config())
    app['workers']=[asyncio.create_task(recover_backup(s)) for s in ['r2','drive']]+[asyncio.create_task(f()) for f in [collect,retention,import_archives]]+[asyncio.create_task(uploader(s)) for s in ['r2','drive']]
    app['workers'].append(asyncio.create_task(uploader('drive', prioritize_recent=True)))


async def cleanup(app):
    for task in [*TASKS.values(),*app['workers']]: task.cancel()
    await asyncio.gather(*TASKS.values(),*app['workers'],return_exceptions=True)


if __name__=='__main__':
    os.umask(0o077)
    if '--prepare' in __import__('sys').argv:
        DATA.mkdir(parents=True,exist_ok=True);render_go(config())
    else:
        app=web.Application(client_max_size=2*1024*1024)
        import deletions,sys
        deletions.setup(app,sys.modules[__name__])
        app.router.add_get('/api/stats',stats)
        app.router.add_get('/api/health',camera_health)
        app.router.add_post('/api/{camera}/onvif/check',recheck_onvif)
        app.router.add_post('/api/config/save',save_config)
        app.router.add_get('/api/{camera}/latest.jpg',snapshot)
        app.router.add_get('/api/{camera}/ptz/info',ptz_info)
        app.router.add_get('/api/catalog',catalog)
        app.router.add_get('/ws',ptz_ws)
        app.on_startup.append(startup);app.on_cleanup.append(cleanup)
        web.run_app(app,host='0.0.0.0',port=5000,access_log=None)
