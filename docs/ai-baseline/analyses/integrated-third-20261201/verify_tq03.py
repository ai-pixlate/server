"""표준 라이브러리만으로 ZIP·입력·원문 파싱·재개·집계를 검증. 모델 실행 없음."""
from pathlib import Path
import collections, hashlib, importlib.util, io, json, re, zipfile
ROOT=Path(__file__).resolve().parent
E=ROOT/'evidence/tq03'
sha=lambda b:hashlib.sha256(b).hexdigest()
digest=lambda v:sha(json.dumps(v,ensure_ascii=False,sort_keys=True).encode())
def rows(b):return [json.loads(x) for x in b.decode('utf-8-sig').splitlines() if x.strip()]
checks=[]
def check(label,ok):
    assert ok,label
    checks.append(label)
files=json.loads((E/'files.json').read_text(encoding='utf8'))
for n,h in files.items():check('source hash:'+n,sha((E/n).read_bytes())==h)
spec=importlib.util.spec_from_file_location('tq03_protocol',E/'protocol.py')
protocol=importlib.util.module_from_spec(spec);spec.loader.exec_module(protocol)
z=zipfile.ZipFile(E/'received-results.zip'); names=z.namelist()
p=zipfile.ZipFile(E/'prepared-inputs.zip')
b=zipfile.ZipFile(io.BytesIO(z.read('input-bundle.zip')))
check('ZIP CRC/unique paths',z.testzip() is None and len(names)==len(set(names)))
check('prepared input file set',set(p.namelist())==set(b.namelist()))
for n in b.namelist():check('prepared bytes:'+n,b.read(n)==p.read(n))
check('trusted parser bytes',b.read('protocol.py')==(E/'protocol.py').read_bytes())
targets=rows(b.read('targets.jsonl'));tm={r['evaluation_key']:r for r in targets}
results=rows(z.read('results.jsonl'));rm={r['evaluation_key']:r for r in results}
exp=json.loads(z.read('experiment.json')); config=json.loads(b.read('validated-run-config.json')); manifest=json.loads(b.read('extraction-validation.json'))
fingerprint=digest({'files':manifest['files'],'config':config,'runner':sha(b.read('full_runner.py'))})
check('config/manifest/fingerprint',exp['config']==config and exp['manifest']==manifest and exp['fingerprint']==fingerprint)
for n,h in manifest['files'].items():check('manifest:'+n,sha(b.read(n))==h)
check('target/result set686',len(targets)==len(tm)==len(results)==len(rm)==686 and set(tm)==set(rm))
items={n:json.loads(z.read(n)) for n in names if n.startswith('items/') and n.endswith('.json')}
attempts={n:json.loads(z.read(n)) for n in names if n.startswith('attempts/') and n.endswith('.json')}
check('686 unique items and attempts',len(items)==len(attempts)==len({r['attempt_id'] for r in attempts.values()})==len({r['evaluation_key'] for r in attempts.values()})==686)
for key,row in tm.items():
    r=rm[key];item=items['items/'+digest(key)+'.json'];attempt=attempts['attempts/'+r['attempt_id']+'.json']
    check('input/metadata:'+key,all(r.get(k)==v for k,v in row.items()))
    check('input/prompt/fingerprint:'+key,r['input_sha256']==digest({k:row[k] for k in ('evaluation_key','source_ko','translation_en')}) and r['prompt_sha256']==digest(protocol.make_prompt(row)) and r['experiment_fingerprint']==fingerprint)
    check('item=attempt=export:'+key,item==attempt and all(r.get(k)==v for k,v in item.items()))
    markers=re.findall(r'\[RESULT\]\s*([1-5])(?!\d)',r['raw_output'])
    reported=int(markers[0]) if len(markers)==1 else None
    try:parsed=protocol.parse_feedback(r['raw_output']);strict=True
    except ValueError:parsed={};strict=False
    status='output_limit' if r['output_tokens']>=384 else ('ok' if strict else 'format_error')
    check('token bounds:'+key,r['input_tokens']<=2048 and len(r['output_token_ids'])==r['output_tokens']<=384)
    check('raw parsing/status:'+key,r['reported_score']==reported and r['status']==status and all(r.get(k)==(parsed.get(k) if status=='ok' else None) for k in ('score','reason','issues','improvement_direction')))
    check('no body score:'+key,r.get('body_only_score') is None)
def aggregate(group):
    scores=[r['reported_score'] for r in group if r['status'] in ('ok','format_error') and r['reported_score'] is not None]
    return {'total':len(group),'attempted':len(group),'scored':len(scores),'unscored':len(group)-len(scores),'sum':sum(scores),'mean':sum(scores)/len(scores),'coverage':len(scores)/len(group),'distribution':{str(i):scores.count(i) for i in range(1,6)},'statuses':dict(collections.Counter(r['status'] for r in group)),'strict_format_ok':sum(r['status']=='ok' for r in group),'missing_marker':sum(r['status']=='format_error' and r['reported_score'] is None for r in group)}
summary=json.loads((E/'summary.json').read_text(encoding='utf8'))
check('overall aggregate',summary['overall']==aggregate(results))
provided=json.loads(z.read('third-summary.json'))
for name,group in [('overall',results)]+[(g,[r for r in results if r['product_id']==g]) for g in ['GS-01','GS-02','GS-03']]:
    actual=aggregate(group);saved=provided['overall'] if name=='overall' else provided['by_product'][name]
    check('provided aggregate:'+name,actual['mean']==saved['marker_mean'] and actual['sum']==saved['marker_score_sum'] and actual['distribution']==saved['marker_distribution'] and actual['scored']==saved['scored_success'] and actual['statuses']==saved['status_counts'])
    if name!='overall':check('product aggregate:'+name,actual==summary['by_product'][name])
sessions=[(n,json.loads(z.read(n))) for n in sorted(names) if n.startswith('sessions/') and n.endswith('.json')]
check('resume pending/completed',[(s['pending'],s['completed_this_session']) for _,s in sessions]==[(686,588),(98,98)])
for n,s in sessions:
    date=n.split('/')[1][:8];date=date[:4]+'-'+date[4:6]+'-'+date[6:8]
    group=[r for r in results if r['at'].startswith(date)]
    check('session condition:'+n,s['fingerprint']==fingerprint and s['versions']==config['versions'] and s['effective_generation']==config['effective_generation_config'])
    check('session result coverage:'+n,len(group)==s['completed_this_session'] and max(group,key=lambda r:r['at'])['evaluation_key']==s['last_key'])
for n in names:
    if n.startswith('download-'):check('download revision:'+n,json.loads(z.read(n))['revision']==config['revision'])
check('environment T4','Tesla T4' in z.read('environment.txt').decode())
check('GPU correction recorded',json.loads((E/'environment-correction.json').read_text(encoding='utf8'))['date']=='2026-12-02')
first=json.loads((E/'first-round-summary.json').read_text(encoding='utf8'))['overall']
check('first-round preserved',first['marker_score_n']==449 and first['total']==491 and first['marker_mean']==970/449 and first['marker_distribution']==summary['comparison_first']['distribution'])
check('comparison arithmetic',summary['comparison_first']['mean_difference']==summary['overall']['mean']-970/449 and summary['comparison_first']['coverage_difference_pp']==(631/686-449/491)*100)
out={'status':'passed','check_count':len(checks),'checks':checks,'source_zip_sha256':sha((E/'received-results.zip').read_bytes()),'summary':summary,'network_calls':0,'model_calls':0,'scope':'보존 ZIP·준비본·파서·설정·재개 기록·집계 재검증. GPU 전항목 독립 계측이나 토큰 재추론은 하지 않음. 원본 산출물 포인터 대조는 initial-audit-summary.json의 로컬8963개 검증 기록 참조.'}
(ROOT/'tq03-validation.json').write_text(json.dumps(out,ensure_ascii=False,indent=2)+'\n',encoding='utf8')
print(json.dumps({'TQ03':'passed','checks':len(checks)},ensure_ascii=False))
