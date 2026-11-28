"""승인된 r5 복제 입력 연결. 프로세스·큐·제품 로직은 기존 실행기 재사용."""
import hashlib,json
from pathlib import Path
from .core import read,digest,write_new,now

def fingerprint(data):
    normalized={k:sorted(json.dumps(r,sort_keys=True,default=str,ensure_ascii=False) for r in rows) for k,rows in data.items()}
    return hashlib.sha256(json.dumps(normalized,sort_keys=True,ensure_ascii=False).encode()).hexdigest()

def snapshot(url):
    from sqlalchemy import create_engine,text
    engine=create_engine(url,connect_args={'connect_timeout':5})
    try:
        with engine.connect() as conn:
            conn.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY'))
            names=conn.execute(text("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename")).scalars().all()
            return {n:[dict(r) for r in conn.execute(text('SELECT * FROM "'+n+'"')).mappings()] for n in names}
    finally:engine.dispose()

def seed_meter(out,meter):
    out=Path(out);last={}
    for line in (out/'usage.jsonl').read_text('utf-8').splitlines():
        r=json.loads(line);last[r['call']]=r
    assert sorted(last)==list(range(1,241))
    amount=sum(r['cost'] if r.get('cost') is not None else 1.04 for r in last.values())
    assert abs(amount-23.94506525)<1e-9
    assert meter.budget['max_calls']==241 and meter.budget['max_amount']==50
    meter.calls=240;meter.charged=amount
    write_new(out/'meter-seed.json',{'calls':240,'occupied_usd':amount,'max_calls':241,'max_amount':50})

def verify_input(out,url,verify):
    from sqlalchemy.engine import make_url
    out=Path(out);m=read(out/'manifest.json');c=m['clone_start'];approval=read(out/'user-execution-approval.json')
    assert not verify
    expected='px_baseline_gs03_task457_600'
    assert make_url(url).database==expected==m['supplement']['database_name']
    for k,v in {'approved':True,'task_id':457,'section_id':5,'seed_calls':240,'seed_occupied_usd':23.94506525,'max_calls':241,'max_occupied_usd':50,'additional_api_calls':1,'no_job07_sec04':True,'no_successful_n4_reexecution':True}.items():assert approval[k]==v
    data=snapshot(url);assert fingerprint(data)==c['database_sha256']
    t=next(t for t in data['job_async_task'] if t['id']==457)
    assert (t['status'],t['retry_count'],t['max_retry'],t['is_current'])==('failed',1,2,True)
    assert next(s for s in data['section'] if s['id']==27)['bucket']=='exclude'
    parent=Path(c['parent'])
    for path,sha in read(c['source_hashes'])['files'].items():assert digest(parent/path)==sha
    assert digest(out/'usage.jsonl')==digest(Path(c['ledger_parent'])/'usage.jsonl')
    for obj in read(out/'clone-object-index.json').values():assert digest(out/'objects'/obj['sha256'])==obj['sha256']
    write_new(out/'clone-input-verified.json',{'database_sha256':c['database_sha256'],'task_id':457,'model_calls':0})

def verify_queued(out,query):
    out=Path(out);response=read(out/'job06-response.json');new=query('SELECT * FROM job_async_task WHERE id=:t',t=response['taskId'])[0]
    assert new['stage']=='translate' and new['unit_id']==5 and new['retry_count']==2 and new['max_retry']==2
    assert new['status']=='pending' and new['supersedes_task_id']==457 and new['target_count']==23
    assert len(query('SELECT id FROM job_async_task WHERE id>493'))==1
    parent=read(Path(read(out/'manifest.json')['clone_start']['parent'])/'evidence/GS-03.json')
    for table in ('section','text_block','task_artifact','task_handoff'):
        assert fingerprint({table:query('SELECT * FROM '+table)})==fingerprint({table:parent[table]}),table
    write_new(out/'entrypoint-verification.json',{'passed':True,'model_calls':0,'new_task_id':new['id'],'target_count':23,'existing_results_unchanged':True,'meter_seed':read(out/'meter-seed.json')})

def check_task(out,event,query):
    from .be import BudgetStop
    name=event['task'];tid=event['args'][0]
    row=query('SELECT * FROM job_async_task WHERE id=:t',t=tid)[0]
    if name=='app.tasks.run_adopt':return
    if name=='app.tasks.run_translate':
        allowed=row['unit_id']==5 and row['supersedes_task_id']==457 and row['retry_origin']=='user' and row['retry_count']==2
    elif name=='app.tasks.run_preview':allowed=row['unit_id']==5 and row['parent_task_id']==271
    elif row['stage']=='final_render':allowed=row['job_id']==1
    else:allowed=False
    if not allowed:raise BudgetStop('승인 범위 밖 작업 차단: '+name)

