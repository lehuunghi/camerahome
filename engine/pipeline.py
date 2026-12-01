"""Evidence-based pipeline status; quiet scenes are not recording failures."""
def health(index, states, cameras, policy, targets, now, started, recording, model_ready, collector_at):
    result={}
    with index.connect() as db:
        events={r['camera']:r['at'] for r in db.execute('SELECT camera,max(at) at FROM events GROUP BY camera')}
        clip_rows={r['camera']:dict(r) for r in db.execute('SELECT camera,max(at) at,max(at+duration) end FROM clips GROUP BY camera')}
        clips={k:r['at'] for k,r in clip_rows.items()}
        segments={r['camera']:dict(r) for r in db.execute("SELECT camera,max(end) at,min(CASE WHEN state='selected' THEN start END) selected FROM segments GROUP BY camera")}
        copies={}
        source_confirmed={}
        for source,remote in targets.items():
            for r in db.execute("SELECT c.camera,sum(q.state IS NULL OR q.state IN ('pending','uploading','error')) pending,sum(q.state='error') errors,min(CASE WHEN q.state IS NULL OR q.state IN ('pending','uploading','error') THEN c.at END) oldest,max(CASE WHEN q.state='done' THEN q.confirmed END) confirmed FROM clips c LEFT JOIN copies q ON c.path=q.path AND q.source=? AND q.target=? WHERE c.at>=? GROUP BY c.camera",(source,remote['target'],now-remote['retention_seconds'] if remote.get('retention_seconds') else 0)):
                copies.setdefault(r['camera'],{})[source]=dict(r)
                source_confirmed[source]=max(source_confirmed.get(source,0),r['confirmed'] or 0)
    def step(level,message,at=None):return {'level':level,'message':message,'at':at}
    for camera,cfg in cameras.items():
        s=states.get(camera,{})
        fresh=lambda key,limit=15:s.get(key,0)>0 and now-s[key]<limit
        began=s.get('started_at',started)
        grace=now-began<35
        image=step('ok','Đang nhận hình',s.get('last_frame')) if fresh('last_frame') else step('starting' if grace else 'warning','Đang kết nối' if grace else 'Không nhận được hình',s.get('last_frame'))
        motion=cfg.get('record',{}).get('motion',{}).get('days',0)>0
        cry=cfg.get('audio',{}).get('enabled',False)
        checks=[fresh('motion_checked_at') if motion else True,fresh('last_audio',25) if cry else True]
        detect=step('ok','Đang phân tích; chưa có sự kiện' if not events.get(camera) else 'Đang phân tích',events.get(camera))
        if not motion and not cry:detect=step('disabled','Chưa bật điều kiện ghi')
        elif cry and not model_ready:detect=step('warning','Mô hình tiếng khóc chưa sẵn sàng',events.get(camera))
        elif not all(checks):detect=step('starting' if grace else 'warning','Đang khởi động nhận diện' if grace else 'Bộ nhận diện không cập nhật',events.get(camera))
        seg=segments.get(camera,{})
        record=step('ok','Bộ đệm đang chạy; chờ sự kiện',clips.get(camera))
        if s.get('record_status')=='disk_full':record=step('warning','Ổ đĩa thiếu chỗ; đang dừng ghi',clips.get(camera))
        elif not recording:record=step('paused','Đang tạm dừng theo cấu hình',clips.get(camera))
        elif now-(seg.get('at') or began)>30 or (collector_at and now-collector_at>30):record=step('starting' if grace else 'warning','Đang mở luồng ghi' if grace else 'Luồng ghi/bộ gom video bị đứng',clips.get(camera))
        elif seg.get('selected') and now-seg['selected']>215:record=step('warning','Sự kiện đã chọn nhưng chưa tạo được video',clips.get(camera))
        elif events.get(camera,0)>clip_rows.get(camera,{}).get('end',0)+5 and now-events[camera]>75:record=step('warning','Có sự kiện nhưng chưa tạo được video',clips.get(camera))
        elif seg.get('selected'):record=step('ok','Đang ghép đoạn có sự kiện',clips.get(camera))
        elif clips.get(camera):record=step('ok','Đã tạo video; chờ sự kiện mới',clips[camera])
        backup=step('disabled','Không bật sao lưu đám mây')
        details=copies.get(camera,{})
        if targets:
            pending=sum(x['pending'] or 0 for x in details.values());errors=sum(x['errors'] or 0 for x in details.values())
            delayed_sources=[source for source,x in details.items() if x['oldest'] and now-x['oldest']>300]
            stalled=any(now-source_confirmed[source]>300 for source in delayed_sources)
            confirmed=max((x['confirmed'] or 0 for x in details.values()),default=0) or None
            backup=step('ok' if confirmed else 'idle','Đã xác nhận sao lưu' if confirmed else 'Chờ video để sao lưu',confirmed)
            if pending:
                message=f'{pending} lượt chờ sao lưu'
                if errors: message+=' · có lỗi, đang thử lại'
                elif stalled: message+=' · chưa xác nhận clip mới trong 5 phút'
                elif delayed_sources: message+=' · đang xử lý các clip tồn'
                backup=step('warning' if errors or stalled else 'working',message,confirmed)
        steps={'image':image,'detection':detect,'recording':record,'backup':backup}
        result[camera]={'steps':steps,'alerts':[v['message'] for v in steps.values() if v['level']=='warning'],'onvif':s.get('onvif',{'state':'checking'}),'backup_sources':{k:{key:v[key] for key in ('pending','errors','confirmed')} for k,v in details.items()}}
    return result
