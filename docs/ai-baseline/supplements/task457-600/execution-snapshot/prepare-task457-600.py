import copy,importlib.util,json,shutil,sys
from pathlib import Path
ROOT=Path('C:/Users/Yeram/Documents/pixlate-server');BASE=ROOT/'.cache/gs03-baseline-reuse-20261127';TOOLS=BASE/'job06-457-600-runner'
SRC=ROOT/'.cache/gs03-supplement-20261127-r5-exclude016';LEDGER=ROOT/'.cache/gs03-supplement-20261127-task457-120';OUT=ROOT/'.cache/gs03-supplement-20261127-task457-600';DB='px_baseline_gs03_task457_600'
shutil.copytree(BASE/'job06-457-120-runner',TOOLS,ignore=shutil.ignore_patterns('__pycache__'));T=TOOLS/'tools/baseline'
def edit(name,old,new):
 p=T/name;s=p.read_text('utf-8');assert old in s,(name,old);p.write_text(s.replace(old,new),'utf-8')
edit('gs03_supplement.py','px_baseline_gs03_task457_120',DB)
edit('gs03_supplement.py','max_calls=240, max_amount=23.94506525','max_calls=241, max_amount=50')
edit('gs03_supplement.py',"'translate.timeout_s': 120","'translate.timeout_s': 600")
edit('gs03_supplement.py',"r'\u005cg<1>120'","r'\u005cg<1>600'")
edit('gs03_supplement.py',"expected['translate']['timeout_s']=120","expected['translate']['timeout_s']=600")
edit('path_preflight.py',"original['translate']['timeout_s']=120","original['translate']['timeout_s']=600")
edit('clone_start.py','range(1,240)','range(1,241)')
edit('clone_start.py','22.90506525','23.94506525')
edit('clone_start.py',"meter.budget['max_calls']==240 and meter.budget['max_amount']==23.94506525","meter.budget['max_calls']==241 and meter.budget['max_amount']==50")
edit('clone_start.py','meter.calls=239','meter.calls=240')
edit('clone_start.py',"'calls':239,'occupied_usd':amount,'max_calls':240,'max_amount':23.94506525","'calls':240,'occupied_usd':amount,'max_calls':241,'max_amount':50")
edit('clone_start.py','px_baseline_gs03_task457_120',DB)
edit('clone_start.py',"'seed_calls':239,'seed_occupied_usd':23.94506525,'max_calls':240,'max_occupied_usd':23.94506525","'seed_calls':240,'seed_occupied_usd':23.94506525,'max_calls':241,'max_occupied_usd':50")
spec=importlib.util.spec_from_file_location('prep',BASE/'prepare-exclude016.py');prep=importlib.util.module_from_spec(spec);spec.loader.exec_module(prep)
url=prep.make_url((ROOT/'.cache/db-px_baseline_gs03_r5_exclude016/database-url.txt').read_text().strip());state=prep.snapshot(url);proof=json.loads((ROOT/'.cache/gs03-job06-457-check/source-hashes.json').read_text('utf-8'));assert prep.fingerprint(state)==proof['database']
t=next(t for t in state['job_async_task'] if t['id']==457);assert (t['status'],t['retry_count'],t['max_retry'],t['target_count'])==('failed',1,2,23)
OUT.mkdir();target=url.set(database=DB);prep.clone(target,ROOT/'.cache/gs03-job06-457-check/source-readonly.dump');assert prep.fingerprint(prep.snapshot(target))==proof['database']
secret=ROOT/'.cache'/('db-'+DB);secret.mkdir();(secret/'database-url.txt').write_text(target.render_as_string(hide_password=False),'utf-8')
sys.path.insert(0,str(TOOLS));from tools.baseline import protocol
from tools.baseline.core import now,digest
from tools.baseline.gs03_supplement import BUDGET,OVERRIDE,validate,override_config
shutil.copytree(SRC/'objects',OUT/'objects');shutil.copyfile(LEDGER/'usage.jsonl',OUT/'usage.jsonl');shutil.copyfile(SRC/'object-index.json',OUT/'clone-object-index.json')
m=copy.deepcopy(json.loads((LEDGER/'manifest.json').read_text('utf-8')));m['evaluation_run_id']=OUT.name;m['supplement']['database_name']=DB;m['supplement']['override']=OVERRIDE;m['generation_config']['budget']=BUDGET
m['artifacts']=[a for a in m['artifacts'] if a['kind']=='original']
for rel in [f['path'] for f in m['files']]+[a['path'] for a in m['artifacts']]+[m['dataset_manifest_path'],'reference_units.jsonl','manual-exclusion.json','exclusion-and-failures.json']:
 dst=OUT/rel;dst.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(LEDGER/rel,dst)
(OUT/'config-120.toml').write_text(override_config((ROOT/'.cache/baseline-release/pipeline/config/default.toml').read_text('utf-8')),'utf-8')
for f in m['files']:
 if f['path']=='config-120.toml':f['sha256']=digest(OUT/f['path'])
for kind,fields in protocol.FIELDS.items():
 if kind=='human_review':shutil.copyfile(SRC/'human_review.csv',OUT/'human_review.csv')
 elif kind!='reference_units':(OUT/(kind+'.jsonl')).touch(exist_ok=False)
approval={'approved':True,'actor':'예람','at':now(),'source':'현재 대화: 번역600초·누적$50·단일추가요청 승인','task_id':457,'section_id':5,'failed_blocks':23,'seed_calls':240,'seed_occupied_usd':23.94506525,'max_calls':241,'max_occupied_usd':50,'family_cap_calls':500,'family_cap_usd':50,'additional_api_calls':1,'additional_reserve_usd':1.04,'n5':'예람 직접 무수정 확인','no_job07_sec04':True,'no_successful_n4_reexecution':True,'no_extra_retry':True,'translate_timeout_s':600,'merge_timeout_s':120,'preserved_failure_branch':str(LEDGER)}
prep.save(OUT/'user-execution-approval.json',approval);m['clone_start']['ledger_parent']=str(LEDGER)
m['cost_approval']['user_execution'].update(evaluation_run_id=OUT.name,budget=BUDGET,override=OVERRIDE,approved_at=now(),evidence_ref={'path':'user-execution-approval.json','sha256':digest(OUT/'user-execution-approval.json')});prep.save(OUT/'manifest.json',m)
code=(BASE/'launch-task457-120.py').read_text('utf-8').replace('job06-457-120-runner','job06-457-600-runner').replace('gs03-supplement-20261127-task457-120','gs03-supplement-20261127-task457-600').replace('db-px_baseline_gs03_task457_120','db-px_baseline_gs03_task457_600');(BASE/'launch-task457-600.py').write_text(code,'utf-8')
assert not validate(OUT),validate(OUT)
from tools.baseline.be import Meter,BudgetStop
meter=Meter(BUDGET,lambda e:None);meter.calls=240;meter.charged=23.94506525;calls=[]
meter.call(lambda **kw:calls.append(1),model=BUDGET['model'])
try:meter.call(lambda **kw:calls.append(1),model=BUDGET['model'])
except BudgetStop:pass
else:raise AssertionError('추가 호출 차단 실패')
assert len(calls)==1
print('복제본·23블록·240회 원장·단일 호출 차단 검증 통과')
