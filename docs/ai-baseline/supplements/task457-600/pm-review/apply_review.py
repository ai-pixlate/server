"""보존된 최초 채점에 PM 댓글의 명시적 변경만 적용. 모델 호출 없음."""
import copy,json,csv,hashlib
from pathlib import Path
from collections import Counter
P=Path(__file__).resolve().parent; B=P.parent; E=B/'evaluation'
def load(n):return [json.loads(x) for x in (E/n).read_text('utf-8').splitlines() if x]
def save(n,v): (P/n).write_text(json.dumps(v,ensure_ascii=False,indent=2)+'\n',encoding='utf-8',newline='\n')
def rows(n,v):
 (P/(n+'.jsonl')).write_text(''.join(json.dumps(x,ensure_ascii=False)+'\n' for x in v),encoding='utf-8',newline='\n')
 with (P/(n+'.csv')).open('w',encoding='utf-8-sig',newline='') as f:
  w=csv.DictWriter(f,fieldnames=list(v[0]));w.writeheader();w.writerows({k:json.dumps(a,ensure_ascii=False) if isinstance(a,(list,dict)) else a for k,a in r.items()} for r in v)
source=json.loads((P/'source-comment.json').read_text('utf-8-sig'));url=source['html_url']
initial={f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in E.rglob('*') if f.is_file()}
h=load('h04-initial.jsonl');g=load('h02-h03-initial.jsonl');d=load('defects-initial.jsonl');changes=[]
for r in h:
 old=copy.deepcopy(r);ref=r['reference_unit_id']
 if ref=='GS-03_002-REF-001':
  r.update(passed=True,accuracy=True,legibility=True,reason='PM: 2-in-1 Tone과 겹치지만 원본 없이도 Brightening Serum Tone Correcting Body Lotion / b.clinicx를 끝까지 읽을 수 있음.')
  r['root_defect_ids'].remove('GS03-002-layout')
 elif ref=='GS-03_014-REF-002':
  r.update(passed=False,accuracy=False,reason='PM: 각주 Skin irritation test completed는 맞지만 카드 제목 Skin Hypoallergenic Tested가 의미를 바꿈. 011·012와 동일 기준.')
  r['root_defect_ids']=['GS03-014-hypoallergenic']
 elif ref=='GS-03_002-REF-013':
  r['accuracy']=False;r['reason']+=' PM: 원본 9.9%를 OCR이 9.99 %개선으로 인식하여 최종 9.99% Improvement로 출력. 기존 겹침 실패도 유지.'
  r['root_defect_ids'].append('GS03-002-numeric-ocr')
 if old!=r:changes.append({'reference_unit_id':ref,'checkpoint':r['checkpoint'],'before':old,'after':copy.deepcopy(r)})
 r['pm_review_status']='PM_review_applied_pending_reconfirmation'
for r in d:
 r['review_status']='PM_review_applied_pending_reconfirmation'
 if r['root_defect_id']=='GS03-014-hypoallergenic':r['h04_reference_ids']=['GS-03_014-REF-002']
 if r['root_defect_id']=='GS03-002-layout':r['h04_reference_ids']=[x for x in r['h04_reference_ids'] if x!='GS-03_002-REF-001']
 # Keep observations, with explicit PM approval replacing obsolete pending claim.
 r['observation']=r['observation'].replace('이번 결과는 PM 미검수','이번 결과는 PM 심각도 동의')
def add(id,num,sev,typ,stage,blocks,obs,refs):
 template=next(r for r in d if r['source_key']==f'GS-03-IMG-{num:03}')
 d.append({'root_defect_id':id,'source_key':template['source_key'],'severity':sev,'defect_type':typ,'origin_stage':stage,'origin_evidence':f'PM 검수 {url}; records/GS-03.json text_block '+','.join(map(str,blocks)),'observation':obs,'source_y_ranges':[],'block_ids':blocks,'h04_reference_ids':refs,'manifestations':copy.deepcopy(template['manifestations']),'status':'unresolved','review_status':'PM_review_applied_pending_reconfirmation'})
add('GS03-002-numeric-ocr',2,'critical','numeric_recognition_error','OCR',[87],'PM: 원본 9.9% 개선 → OCR 9.99 %개선 → 최종 9.99% Improvement. 기존 겹침 결함과 별개 원인.',['GS-03_002-REF-013'])
add('GS03-005-brand-spelling',5,'major','translation_brand_error','번역·현지화',[114,115],"PM: 제목 b.clinix’s exclusive key ingredients와 본문 첫 줄의 브랜드가 b.clinicx가 아닌 b.clinix. 이미지별 1개 결함, H04 변경 없음.",[])
add('GS03-014-brand-spelling',14,'major','translation_brand_error','번역·현지화',[204,210,211,216],'PM: 시험 문서 요약·각주 1)의 브랜드 b.clinix 오표기. 이미지별 1개 결함, H04 변경 없음.',[])
for r in g:
 r['pm_review_status']='PM_review_applied_pending_reconfirmation'
 added=[x for x in d if x['source_key']==r['source_key'] and x['root_defect_id'] in ['GS03-002-numeric-ocr','GS03-005-brand-spelling','GS03-014-brand-spelling']]
 for x in added:
  r['root_defect_ids'].append(x['root_defect_id']);r[x['severity']]+=1
issues=json.loads((E/'execution-issues.json').read_text('utf-8'))
for r in issues:
 r['origin_stage']='OCR';r['origin_evidence']='PM: 원본 016 아래 경계에서 HOW TO USE의 TO USE가 잘린 글자를 HOW\\nTOSF로 인식. 017 상단 번역 실패 ..- (block 232)는 같은 글자의 아래쪽 절반.';r['review_status']='PM_review_applied_pending_reconfirmation'
summary=json.loads((E/'summary.json').read_text('utf-8'));summary.update(assessment='PM 검수 반영본; 재집계 재확인 대기',formal_complete=False,pm_source=url,root_defects=dict(Counter(x['severity'] for x in d)),A_grade_context='A 3장 중 003·007은 글자가 없는 이미지, 번역이 포함된 A는 017 한 장')
assert summary['root_defects']=={'critical':8,'major':16,'minor':2} and len(d)==26
for cp in ['machine_snapshot','service_final']:
 rr=[r for r in h if r['checkpoint']==cp];assert sum(r['passed'] is True for r in rr)==51 and sum(r['passed'] is False for r in rr)==16
 assert sum(r['status']=='not_applicable' for r in rr)==11
for metric in ['H02','H03']:assert Counter(r['grade'] for r in g if r['metric_id']==metric and r['status']=='measured')=={'A':3,'B':7,'C':7}
for r in h:assert set(r['root_defect_ids']) <= {x['root_defect_id'] for x in d}
rows('h04-reviewed',h);rows('h02-h03-reviewed',g);rows('defects-reviewed',d);save('execution-issues-reviewed.json',issues);save('summary.json',summary)
save('review-history.json',{'source':source,'applies_to':['machine_snapshot','service_final'],'H04_changes':changes,'new_defect_ids':[x['root_defect_id'] for x in d[-3:]],'execution_issue_change':'GS03-016 원인 OCR(원본 경계 잘림), 017 block232 연결 설명','agreements':['A/B/C·심각도 및 007 minor 유지','017 A표본','015-REF-004 보존','hypoallergenic major','K07~K09·적용제외11','016 수동제외·15블록 경고'],'reconfirmation_pending':True})
def esc(x):return str(x).replace('|','\\|').replace('\n','<br>')
def links(xs):return ' · '.join(f'[비교{i+1}](../evaluation/{p})' for i,p in enumerate(xs))
for name,title,data,headers,values in [
 ('h04-review-table.md','H04 PM 검수 반영',h,['기준','체크포인트','기대','보존','정확성','판독','근거','결함','이미지'],lambda r:[r['reference_unit_id'],r['checkpoint'],r['expected'],r['passed'],r['accuracy'],r['legibility'],r['reason'],r['root_defect_ids'],links(r['evidence'])]),
 ('defects.md','결함 PM 검수 반영',d,['ID','심각도','원인','블록','관찰','H04','이미지'],lambda r:[r['root_defect_id'],r['severity'],r['origin_stage'],r['block_ids'],r['observation'],r['h04_reference_ids'],links(r['manifestations'][0]['evidence'])]),
 ('h02-h03-review-table.md','H02·H03 PM 검수 반영',g,['원본','지표','상태','등급','critical','major','minor','결함'],lambda r:[r['source_key'],r['metric_id'],r['status'],r.get('grade'),r.get('critical'),r.get('major'),r.get('minor'),r.get('root_defect_ids')])]:
 (P/name).write_text('# '+title+'\n\nPM 의견 반영·재집계 재확인 대기. [원본·두 체크포인트](../images.md).\n\n| '+' | '.join(headers)+' |\n|'+ '|'.join(['---']*len(headers))+'|\n'+''.join('| '+' | '.join(esc(x) for x in values(r))+' |\n' for r in data),encoding='utf-8',newline='\n')
assert initial=={f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in E.rglob('*') if f.is_file()}
save('validation.json',{'initial_files_unchanged':True,'initial_file_hashes':initial,'H04_changed_rows':len(changes),'H04_each':'51/67; failed16; not_applicable11','H02_H03_each':'A3 B7 C7; no_output1','root_defects':26,'severity_counts':summary['root_defects'],'model_calls':0,'new_visual_scoring':False,'formal_complete':False,'PM_reconfirmation_pending':True})
print('PM applied: H04 51/67 each; A3 B7 C7; defects 26 = 8/16/2; initial preserved')
