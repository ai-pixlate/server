"""r5 섹션 제외 경로의 일회성 비과금 검증. 실행/복구 기능 없음."""
import hashlib, json, os, shutil, subprocess, sys
from pathlib import Path
from unittest.mock import patch
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

ROOT=Path('C:/Users/Yeram/Documents/pixlate-server')
SRC=ROOT/'.cache/gs03-supplement-20261127-baseline-reuse-r5'
OUT=ROOT/'.cache/gs03-r5-exclude016-preparation'
RUN=ROOT/'.cache/gs03-supplement-20261127-r5-exclude016'
PRODUCT=ROOT/'.cache/baseline-release'
TOOLS=ROOT/'.cache/gs03-baseline-reuse-20261127/runner'
PG=ROOT/'.cache/baseline-local/pgsql/bin'
URLFILE=ROOT/'.cache/gs03-db-20261127-baseline-reuse-r5/database-url.txt'
CLONE='px_baseline_gs03_r5_exclude016'
PROBE='px_baseline_gs03_r5_exclude016_probe'

def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()
def save(p,value):
    with Path(p).open('x',encoding='utf-8') as f:json.dump(value,f,ensure_ascii=False,indent=2,default=str)
def tree(p):return {str(x.relative_to(p)):sha(x) for x in p.rglob('*') if x.is_file()}
def snapshot(url):
    e=create_engine(url,connect_args={'connect_timeout':5})
    try:
        with e.connect() as c:
            c.execute(text('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY'))
            names=c.execute(text("SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename")).scalars()
            return {n:[dict(r) for r in c.execute(text('SELECT * FROM "'+n+'"')).mappings()] for n in names}
    finally:e.dispose()
def fingerprint(d):
    normalized={k:sorted([json.dumps(r,sort_keys=True,default=str,ensure_ascii=False) for r in rows]) for k,rows in d.items()}
    return hashlib.sha256(json.dumps(normalized,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
def command(name,url,*args):
    r=subprocess.run([str(PG/name),'-h',url.host,'-p',str(url.port),'-U',url.username,*args],env={**os.environ,'PGPASSWORD':url.password or ''},capture_output=True)
    assert r.returncode==0, name+' failed; no automatic retry'
def clone(url,dump):
    admin=create_engine(url.set(database='postgres'),isolation_level='AUTOCOMMIT')
    with admin.connect() as c:
        assert not c.execute(text('SELECT 1 FROM pg_database WHERE datname=:n'),{'n':url.database}).scalar(),'DB exists'
        c.execute(text('CREATE DATABASE '+url.database))
    admin.dispose()
    command('pg_restore.exe',url,'-d',url.database,'--exit-on-error','--no-owner','--no-privileges',str(dump))

def main():
    assert not OUT.exists() and not RUN.exists(),'준비 결과 덮어쓰기 금지'
    OUT.mkdir();RUN.mkdir()
    original_files=tree(SRC)
    src=make_url(URLFILE.read_text('utf-8').strip())
    assert src.database=='px_baseline_gs03_supplement_20261126_r5'
    before=snapshot(src);original_db=fingerprint(before)
    assert len(before['job'])==1 and before['job'][0]['status']=='failed' and before['job'][0]['current_step']=='N4'
    target=[s for s in before['section'] if s['source_image_id']==16]
    assert len(target)==1 and target[0]['id']==27 and target[0]['bucket']=='include'
    save(OUT/'source-hashes.json',{'files':original_files,'database':original_db})
    dump=OUT/'r5-readonly.dump';command('pg_dump.exe',src,'-d',src.database,'-Fc','-f',str(dump))
    urls={}
    for name in (CLONE,PROBE):
        url=src.set(database=name);clone(url,dump)
        assert fingerprint(snapshot(url))==original_db,'복원 불일치'
        secret=ROOT/'.cache'/('db-'+name);secret.mkdir()
        (secret/'database-url.txt').write_text(url.render_as_string(hide_password=False),'utf-8')
        urls[name]=url
    shutil.copytree(SRC/'objects',RUN/'objects')
    shutil.copyfile(SRC/'usage.jsonl',RUN/'usage.jsonl')
    save(RUN/'preparation.json',{'parent':str(SRC),'parent_database_sha256':original_db,'execution_approved':False,'database':CLONE,'exclude_section':27,'source_key':'GS-03-IMG-016','new_n4_only':True,'human_intervention':'selection_changed','n5':'예람 직접 확인','official_baseline':False})
    sys.path.insert(0,str(TOOLS))
    from tools.baseline.path_preflight import check_paths
    os.environ['PADDLE_PDX_CACHE_HOME']=str(ROOT/'.cache/baseline-connection-check-20261028/paddlex-cache')
    save(OUT/'worker-path-check.json',check_paths(SRC))
    os.environ['DATABASE_URL']=urls[PROBE].render_as_string(hide_password=False)
    os.environ['AWS_EC2_METADATA_DISABLED']='true'
    os.environ['PIXLATE_PIPELINE_CONFIG']=str(SRC/'config-120.toml')
    sys.path.insert(0,str(PRODUCT))
    from app import db,execution
    from app.routers.jobs import abort_job
    from app.routers.sections import update_section,SectionAction,proceed
    from fastapi import Response
    from google.genai.models import Models
    assert Path(db.__file__).resolve()==PRODUCT/'app/db.py'
    assert db.engine.url==urls[PROBE]
    def forbidden(*a,**k):raise AssertionError('비과금 검증 중 외부 호출 금지')
    with patch.object(execution,'dispatch') as dispatch, patch.object(Models,'generate_content',side_effect=forbidden) as model, patch('socket.create_connection',side_effect=forbidden):
        with db.SessionLocal() as s:a=abort_job(1,db=s,seller_id=1)
        assert a=={'returnTo':'N3','jobId':1}
        with db.SessionLocal() as s:x=update_section(1,27,SectionAction(action='exclude'),db=s,seller_id=1)
        middle=snapshot(urls[PROBE])
        old={s['id']:s['bucket'] for s in before['section']};new={s['id']:s['bucket'] for s in middle['section']}
        assert [k for k in old if old[k]!=new[k]]==[27]
        assert x['bucket']=='exclude' and x['exclusionReason']=='user_manual'
        with db.SessionLocal() as s:first=proceed(1,Response(),db=s,seller_id=1)
        after=snapshot(urls[PROBE])
        with db.SessionLocal() as s:second=proceed(1,Response(),db=s,seller_id=1)
        assert first==second and fingerprint(after)==fingerprint(snapshot(urls[PROBE]))
        dispatch.assert_called_once();model.assert_not_called()
    new_tasks=[t for t in after['job_async_task'] if t['parent_task_id']==first['taskId']]
    assert len(new_tasks)==37 and all(t['stage']=='label' and t['unit_id']!=27 and t['status']=='pending' for t in new_tasks)
    assert {t['unit_id'] for t in new_tasks}=={k for k,v in new.items() if v=='include'}
    assert set(dispatch.call_args.args[0])=={t['id'] for t in new_tasks}
    # N2의 원본·OCR·판정 근거를 비교하며, 의도한 선택과 N4 파생값만 분리한다.
    assert before['source_image']==after['source_image'] and before['section_verdict']==after['section_verdict']
    for table,keys in [('section',('id','source_image_id','section_order','bbox','image_key','original_verdict','analysis_task_id')),('text_block',('id','section_id','source_ko','source_lines','bbox','ocr_confidence'))]:
        project=lambda d: {r['id']:{k:r[k] for k in keys} for r in d[table]}
        assert project(before)==project(after)
    prior={t['id']:t for t in before['job_async_task']};current={t['id']:t for t in after['job_async_task']}
    for tid,t in prior.items():
        if t['status'] in ('done','failed'):assert t==current[tid]
    assert current[42]['status']=='cancelled'
    for table in ('task_handoff','task_artifact'):
        assert fingerprint({table:before[table]})==fingerprint({table:after[table]})
    assert all(b['trans_1'] is None for b in after['text_block'])
    assert all(s['render_image_key'] is None for s in after['section'])
    assert fingerprint(snapshot(src))==original_db and tree(SRC)==original_files
    assert fingerprint(snapshot(urls[CLONE]))==original_db
    assert tree(RUN/'objects')==tree(SRC/'objects') and sha(RUN/'usage.jsonl')==sha(SRC/'usage.jsonl')
    result={'model_calls':0,'source_unchanged':True,'execution_clone_unchanged':True,'job07':a,'sec03':x,'sec04':first,'n4_label_tasks':37,'excluded_sections':[27,39],'only_section27_changed':True,'n2_preserved':True,'old_artifacts_preserved':True,'old_run_cancelled_by_product':42,'duplicate_dispatch_blocked':True,'new_outputs_not_mixed':True,'paid_execution_approved':False}
    save(OUT/'probe-result.json',result)
    print(json.dumps(result,ensure_ascii=False));db.engine.dispose()

def verify_existing():
    """DB 반환 행 순서와 무관하게 이미 수행한 비과금 전이를 재검증한다."""
    src=make_url(URLFILE.read_text('utf-8').strip());proof=json.loads((OUT/'source-hashes.json').read_text('utf-8'))
    before=snapshot(src);after=snapshot(src.set(database=PROBE))
    assert fingerprint(before)==proof['database'] and tree(SRC)==proof['files']
    assert fingerprint(snapshot(src.set(database=CLONE)))==proof['database']
    assert tree(RUN/'objects')==tree(SRC/'objects') and sha(RUN/'usage.jsonl')==sha(SRC/'usage.jsonl')
    for table in before:
        if table not in ('job','section','text_block','job_async_task'):
            assert fingerprint({table:before[table]})==fingerprint({table:after[table]}),table
    old={r['id']:r for r in before['section']};new={r['id']:r for r in after['section']}
    assert [k for k in old if old[k]['bucket']!=new[k]['bucket']]==[27]
    assert new[27]['bucket']=='exclude' and new[27]['exclusion_reason']=='user_manual' and new[27]['excluded_stage']=='N3'
    assert new[39]['bucket']=='exclude' and new[39]['exclusion_reason']==old[39]['exclusion_reason']
    for table,keys in [('section',('id','source_image_id','section_order','bbox','image_key','original_verdict','analysis_task_id')),('text_block',('id','section_id','source_ko','source_lines','bbox','ocr_confidence'))]:
        project=lambda d:{r['id']:{k:r[k] for k in keys} for r in d[table]}
        assert project(before)==project(after)
    prior={r['id']:r for r in before['job_async_task']};now={r['id']:r for r in after['job_async_task']}
    for k,t in prior.items():
        if t['status'] in ('done','failed'):assert t==now[k]
    assert now[42]['status']=='cancelled'
    roots=[r for k,r in now.items() if k not in prior and r['parent_task_id'] is None]
    assert len(roots)==1 and roots[0]['run_kind']=='downstream'
    tasks=[t for t in now.values() if t['parent_task_id']==roots[0]['id']]
    assert len(tasks)==37 and all(t['stage']=='label' and t['status']=='pending' for t in tasks)
    assert {t['unit_id'] for t in tasks}=={k for k,v in new.items() if v['bucket']=='include'}
    assert all(b['trans_1'] is None for b in after['text_block'])
    assert all(s['render_image_key'] is None for s in after['section'])
    assert (after['job'][0]['status'],after['job'][0]['current_step'])==('processing','N4')
    os.environ['DATABASE_URL']=src.set(database=PROBE).render_as_string(hide_password=False)
    os.environ['AWS_EC2_METADATA_DISABLED']='true';sys.path.insert(0,str(PRODUCT))
    from app import db,execution
    from app.routers.sections import proceed
    from fastapi import Response
    from google.genai.models import Models
    with patch.object(execution,'dispatch') as dispatch,patch.object(Models,'generate_content',side_effect=AssertionError('모델 호출 금지')) as model:
        with db.SessionLocal() as s:duplicate=proceed(1,Response(),db=s,seller_id=1)
        assert duplicate['taskId']==roots[0]['id']
        dispatch.assert_not_called();model.assert_not_called()
    assert fingerprint(snapshot(src.set(database=PROBE)))==fingerprint(after)
    db.engine.dispose()
    result={'model_calls':0,'source_unchanged':True,'execution_clone_unchanged':True,'job07_return':'N3','sec03_section':27,'sec03_reason':'user_manual','sec04':duplicate,'n4_label_tasks':37,'excluded_sections':[27,39],'only_section27_changed':True,'n2_preserved':True,'old_artifacts_preserved':True,'old_run_cancelled_by_product':42,'duplicate_dispatch_blocked':True,'new_outputs_not_mixed':True,'paid_execution_approved':False,'verification_note':'첫 검증의 DB 행 순서 비교를 기본키 기반 비교로 수정; 실제 행 변경 없음'}
    save(OUT/'probe-result.json',result);print(json.dumps(result,ensure_ascii=False))

if __name__=='__main__':
    if '--verify-existing' in sys.argv:verify_existing()
    else:main()
