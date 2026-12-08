import json,hashlib,csv,shutil,html
from pathlib import Path
from collections import Counter
from decimal import Decimal
P=Path(__file__).resolve().parent.parent; E=P/'evaluation'; W=Path('C:/Users/Yeram/Documents/pixlate-server/.worktrees/gs03-supplement-preparation')
M=json.loads((P/'manifest.json').read_text(encoding='utf-8')); D=json.loads((P/'evidence/GS-03.json').read_text(encoding='utf-8')); V=json.loads((E/'visual-index.json').read_text(encoding='utf-8')); S={x['id']:x for x in D['section']}
CP=['machine_snapshot','service_final']
def save(name,obj): (E/name).write_text(json.dumps(obj,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
def lines(name,rows): (E/name).write_text(''.join(json.dumps(x,ensure_ascii=False)+'\n' for x in rows),encoding='utf-8')
def csvout(name,rows):
 with (E/name).open('w',encoding='utf-8-sig',newline='') as f:
  wr=csv.DictWriter(f,fieldnames=list(rows[0]));wr.writeheader();wr.writerows({k:json.dumps(v,ensure_ascii=False) if isinstance(v,(list,dict)) else v for k,v in x.items()} for x in rows)
RPATH=W/'docs/ai-baseline/references/gs-v1/gs02-gs03-v1-20261124/reference_units.jsonl'; R=[json.loads(l) for l in RPATH.read_text(encoding='utf-8').splitlines() if l]; R=[r for r in R if r['source_key'].startswith('GS-03')]
shutil.copyfile(RPATH,E/'frozen-reference-units.jsonl');shutil.copyfile(RPATH.parent/'pm-approval.json',E/'reference-pm-approval.json')
defects=[]
def defect(n,slug,sev,typ,origin,reason,locations,blocks=(),refs=()):
 k=f'GS-03-IMG-{n:03}'; root=f'GS03-{n:03}-{slug}'
 defects.append(dict(root_defect_id=root,source_key=k,severity=sev,defect_type=typ,origin_stage=origin,origin_evidence=('evidence/GS-03.json: text_block '+','.join(map(str,blocks))) if blocks else '중간 단계의 최초 발생 원인은 미확정; 실제 두 체크포인트 영상에서 관찰',observation=reason,source_y_ranges=locations,block_ids=list(blocks),h04_reference_ids=[f'GS-03_{n:03}-REF-{r:03}' for r in refs],manifestations=[dict(checkpoint=c,artifact_ids=[a['artifact_id'] for a in M['artifacts'] if a.get('checkpoint')==c and k in a['source_keys']],evidence=V[n-1]['tiles']) for c in CP],status='unresolved',review_status='PM_pending'))
 return root
roots={}
for n,sev,reason,loc in [
(1,'major','2 Full Years 제목이 분홍 보조 문구와 겹침. 2년/바디 의미 자체는 읽힘.',[[90,455]]),
(2,'critical','제품명·수상 내역·13.2%·9.9% 주변 텍스트가 서로 겹침. 제목이 인물과 제품 위로 확장되고 하단 문구가 캔버스에서 잘림.',[[600,1300],[2200,2600],[5311,8167],[10000,13425]]),
(5,'critical','제목·3중 효과 설명·커버 각주가 중첩되어 핵심 설명을 온전히 판독할 수 없음.',[[380,850]]),
(6,'major','대제목과 GlutaVita 캡슐 설명 첫 줄이 중첩됨.',[[195,650]]),
(8,'critical','나이아신아마이드 5% 설명 위에 제목이 겹치고 하단도 잘림.',[[1160,1576]]),
(10,'critical','제목/본문/특허 각주 중첩, 650만 캡슐 설명 중첩. 큰 효과 문구가 비교 사진과 표까지 넘어감.',[[500,1700],[2100,2700],[3900,4700]]),
(11,'critical','큰 제목이 본문에 겹쳐 끈적임 없이 매일 사용한다는 문구의 일부를 가림. DERMATOLOGICALLY TESTED도 잔상과 중복됨.',[[327,800]]),
(12,'minor','표의 일부 문장이 흰 셀 경계를 넘지만 수치와 문구 대응은 판독 가능.',[[70,520]]),
(13,'major','제목이 설명과 겹치고 향 만족도 첫 셀 문장이 다음 셀을 침범함. 96.7% 및 문구 의미는 판독 가능.',[[250,650],[1780,2180]]),
(14,'major','제목이 시험 카드 제목에 침범하고 하단 대제목이 제품 사용 사진 위로 확장됨.',[[350,750],[1850,2650]]),
(15,'major','설문 설명이 시험 각주와 겹침. 90.3/87.0/96.7%와 4주 및 인원은 판독 가능하나 사용 전 배치 수정 필요.',[[330,700]]),
(18,'critical','FAQ 제목이 5% 나이아신아마이드 답변을 가림. 취침 전 세정 권장 마지막 줄이 섹션 경계에서 잘림. 추천 목록·루틴 제목·비교표에도 중첩/넘침.',[[650,1400],[1900,2500],[4200,4500],[4900,5600],[7900,9155]])]:
 roots[(n,'layout')]=defect(n,'layout',sev,'readability_or_layout','undetermined',reason,loc)
roots[(6,'name')]=defect(6,'ingredient-name','critical','content_wrong','OCR','원본 GlutaVita™가 OCR source_lines와 source_ko에서 GlutaVitam / GlutaVitaT™로 변형되어 번역과 두 영상으로 전파됨.',[[195,440]],[119,120],[1])
for n,b in [(4,108),(9,130)]: roots[(n,'axis')]=defect(n,'axis','major','content_wrong','OCR','원본 세로축 피부톤(L*)이 OCR에서 (7)굴Ⅱ로 오인식되고 번역값이 없어 결과 영상의 축 이름이 사라짐. 원본 그래프 자체도 빈 그래프여서 선/데이터 미생성을 새 결함으로 세지 않음.',[[500,1200]] if n==4 else [[150,600]],[b])
defect(5,'decorative-three','major','protected_content_damaged','undetermined','제형으로 표현한 숫자 3 위에 평면 숫자 3이 추가되어 주요 제형 시각물을 덮음. DB Block117의 source/trans는 3이나 최초 보호 판정/렌더 책임은 미확정.',[[950,1800]],[117])
defect(7,'capsule-dash','minor','background_artifact','undetermined','텍스트 없는 캡슐 그림 중앙에 밝은 가로 직사각형이 추가됨. 전체 캡슐은 식별 가능.',[[330,410]],[121])
defect(2,'award-badges','major','protected_content_damaged','undetermined','올리브영 1위와 allure 원형 배지 안 문구가 재배치되어 배지 밖으로 나오거나 기존 글자와 중복됨.',[[6700,7500]])
defect(14,'test-documents','major','readability_or_layout','undetermined','시험 문서 삽입 이미지의 한국어 표가 남고 왼쪽 문서 영문이 중첩됨. 하단 확대 인용/각주의 30명·48시간은 별도로 읽힘.',[[680,1280]])
for n,bs,loc in [(11,[161,162],[[327,649]]),(12,[171],[[400,520]]),(14,[188],[[553,750]]),(18,[251],[[3100,3300]])]:
 roots[(n,'hypo')]=defect(n,'hypoallergenic','major','translation_meaning_error','번역·현지화','원문 저자극/저자극 테스트를 hypoallergenic으로 바꾸어 알레르기 관련 주장으로 의미를 확대함. PR155 PM의 동일 유형 major 판정과 구분 기준을 참고하되 이번 결과는 PM 미검수.',loc,bs)
roots[(16,'missing')]=defect(16,'manual-exclusion','critical','translation_missing','번역·현지화','HOW\\nTOSF 번역 실패 후 사용자 승인으로 섹션27을 실험상 수동 제외함. 정상 정책 제외가 아니며 두 체크포인트 no_output. 생성된 17장의 A/B/C에는 넣지 않음.',[[0,403]])
execution_issues=[defects.pop()]
save('execution-issues.json',execution_issues)
# H04는 사람이 실제 영상에서 판정한 각 사실을 독립 기록한다. 동일 배치 결함을 사실 수만큼 root defect로 복제하지 않는다.
FAIL={
(2,1):('layout','제품명 전체를 표시한 첫 제목 부분이 큰 2-in-1 문구에 가려져 온전히 판독하기 어려움.'),
(2,7):('layout','2024 MD’S PICK와 Body Moisturizing Category가 allure 수상 문구와 중첩되어 구분 판독 실패.'),
(2,8):('layout','2024 allure Body Lotion WINNER 문구가 앞 수상 문구/각주와 중첩됨.'),
(2,12):('layout','13.2%가 Tone/Evenness와 중첩되어 수치와 부위의 명확한 판독 실패.'),
(2,13):('layout','9.9% 및 목 뒤 부위 문구가 겹치고 Improvement가 오른쪽에서 잘림.'),
(5,1):('layout','3중 효과의 설명이 대제목과 중첩되어 전체를 명확히 읽을 수 없음.'),
(5,2):('layout','커버에 의한 효과 각주가 본문과 중첩되어 판독 실패.'),
(6,1):('name','명칭이 GlutaVitam / GlutaVitaT로 바뀜. GlutaVita와 동일 표기로 채택하지 않음.'),
(8,3):('layout','Niacinamide는 보이나 5%가 대제목에 가려짐.'),
(10,4):('layout','특허 10-2015903이 reducing skin 문구와 겹쳐 번호를 확실히 판독하기 어려움.'),
(10,5):('layout','6.5 million과 microcapsules 설명이 큰 제목에 가려져 수량/대상 전체 판독 실패.'),
(11,1):('hypo','저자극을 hypoallergenic으로 확대하여 동일 의미로 인정하지 않음.'),
(11,2):('layout','with zero stickiness가 with bursting 제목과 겹쳐 핵심 설명 판독 실패.'),
(12,4):('hypo','100%는 보이나 저자극 설문을 hypoallergenic 주장으로 변경함.'),
(18,2):('layout','5% 나이아신아마이드가 FAQ 질문과 중첩됨.'),
(18,7):('layout','48시간은 보이나 취침 전 세정 권장 문장 하단이 실제 섹션 경계에서 잘려 전체 사용 조건 판독 실패.')}
OBS={
1:['Simtol’s Pick 표기를 읽음.','A Body ... Used for 2 Full Years를 읽음. 부분 겹침은 별도 major.'],
2:['','2-in-1이 보임.','2 Weeks 기간이 보임.','Dead Skin Cells / Immediately After 문구가 보임.','Natural Tone-Up / 24 Hours와 coverage 각주를 확인.','No.1 in Olive Young Body Care Sales Ranking이 보임.','','','2025.7.11과 No.1 daily sales ranking 문구를 읽음.'],
4:['Immediate 3.98% Tone-Up on Forearm을 읽음.','24-Hour Lasting Effect를 읽음.','각주의 achieved through coverage를 읽음.','각주의 31 women aged 25–59를 읽음.','각주의 26.04.08–26.05.07을 읽음.'],
5:['','','1 bottle (300mL)를 읽음.'],
6:['','glutathione and vitamin C를 읽음.','tranexamic acid and Mandelic Acid를 읽음.'],
8:['VITAMIN C를 읽음.','GLUTATHIONE를 읽음.',''],
9:['chest (or back) / after 1 and 2 weeks를 읽음.'],
10:['93.7% / elbow / immediately after use를 읽음.','90.02% / forearm / immediately after use를 읽음. 사진 위 침범은 별도 배치 결함.','Patent No.10-1934022를 읽음.','','','1 bottle (300mL)를 읽음.','비교표 오른쪽 3.98% instant tone-up을 읽음.'],
11:['',''],
12:['Feels instantly moisturized ... 100%를 읽음.','Skin tightness improved ... 100%를 읽음.','Hydration lasts ... 100%를 읽음.','','각주 after 1 week 및 survey results를 읽음.'],
13:['Citrus Scent를 읽음.','Satisfied with the scent와96.7%를 읽음. 셀 침범은 별도 major.','comfort to both body and mind와96.7%를 읽음.','각주 after 4 weeks / survey results를 읽음.'],
14:['각주 Antioxidant in vitro test (ORAC assay)를 읽음.','각주 Skin irritation test completed를 읽음. 카드 제목의 hypoallergenic 확대는 별도 major로 남김.','30 healthy adults (2 males,28 females)를 읽음.','48-hour closed patch test를 읽음.'],
15:['90.3% / improved color in pigmented areas after4weeks를 읽음.','87.0% / skin tone concerns after4weeks를 읽음.','96.7% / even and refined skin texture after4weeks를 읽음.','확대 각주에서31 women aged25–59 / survey results를 읽음. 중첩 경계 판단은 PM 재확인.'],
17:['b3 BRIGHTENING SERUM BODY LOTION을 읽음.','Apply all over the body, gently massaging into the skin을 읽음.'],
18:['After showering / gently massage / all over the body를 읽음.','','immediately / 24-hour lasting tone-up effect를 읽음.','inside of your arm or a small area before use 조건을 읽음.','scrubs,hair removal,laser 직후 right away is not recommended를 읽음.','fully soothed / specialist’s aftercare guidance를 읽음.','','BODY WASH→BODY LOTION→BODY MIST 순서와 LV0→LV1→LV2를 확인.','up to118.9% / compared to using lotion alone를 읽음.','Niacinamide absorption doubled / when used together를 읽음.']}
h04=[]
for r in R:
 if r['unit_type']!='critical_fact':continue
 n=int(r['source_key'][-3:]);i=int(r['reference_unit_id'][-3:]);f=FAIL.get((n,i))
 for cp in CP:
  app=r['applicability']['H04'][cp];reason='동결 기준의 적용 제외: GS03_018 상품정보 고시/섹션39 기존 auto_local 제외.' if not app else (f[1] if f else (OBS.get(n,[])[i-1] if i<=len(OBS.get(n,[])) else '2-week 기간이 실제 결과 영상에 표시됨.'))
  h04.append(dict(metric_id='H04',source_key=r['source_key'],checkpoint=cp,reference_unit_id=r['reference_unit_id'],expected=r['expected_value']['text'],status='measured' if app else 'not_applicable',passed=(not bool(f)) if app else None,accuracy=False if f and f[0] in ['name','hypo'] else (True if app else None),legibility=False if f and f[0]=='layout' else (True if app else None),reason=reason,root_defect_ids=[roots[(n,f[0])]] if f else [],evidence=V[n-1]['tiles'],pm_review_status='pending'))
visual=[]
for v in V:
 n=int(v['source_key'][-3:]);ds=[x for x in defects if x['source_key']==v['source_key']]; counts=Counter(x['severity'] for x in ds)
 for cp,metric in [('machine_snapshot','H02'),('service_final','H03')]:
  exists=bool(v['previews'] if cp=='machine_snapshot' else v['finals']);grade=('C' if counts['critical'] else 'B' if counts['major'] else 'A') if exists else None
  visual.append(dict(metric_id=metric,source_key=v['source_key'],checkpoint=cp,status='measured' if exists else 'no_output',grade=grade,critical=counts['critical'] if exists else None,major=counts['major'] if exists else None,minor=counts['minor'] if exists else None,root_defect_ids=[x['root_defect_id'] for x in ds],evidence=v['tiles'],pm_review_status='pending'))
lines('h04-initial.jsonl',h04);csvout('h04-initial.csv',h04);lines('h02-h03-initial.jsonl',visual);csvout('h02-h03-initial.csv',visual);lines('defects-initial.jsonl',defects)
summary={'run_id':M['evaluation_run_id'],'scope':'GS03 별도 보완 실험 / 공식 Baseline 미합산','formal_complete':False,'assessment':'Codex 최초 시각 평가; PM 검수 전','generated_images':17,'manual_exclusion':'GS03_016 section27: 번역 실패에 따른 실험상 수동 제외·미생성','n5':'예람이 15블록 번역 실패 경고를 확인하고 무수정 계속 승인','metrics':{},'warning_blocks':15,'cost':{'family_calls':241,'family_budget_occupied_usd':'24.02973200','this_retry_api_calls':1,'this_retry_estimated_usd':'0.08466675','actual_invoice_usd':None,'budget_cap_usd':'50','additional_n6_api_calls':0},'distinct_other_series':[{'run':'r2','calls':124,'occupied_usd':'4.88021225'},{'run':'r3 후속 복제/재시도 계열 (n4restart까지; 하위회차 중복합산 안함)','calls':164,'occupied_usd':'10.25462925'},{'run':'baseline-reuse 최초 경로 실패','calls':3,'occupied_usd':'0.00621375'}]}
for metric in ['H02','H03']:
 rr=[x for x in visual if x['metric_id']==metric];cc=Counter(x['grade'] for x in rr if x['status']=='measured');summary['metrics'][metric]={'counts':dict(cc),'measured':17,'no_output':1,'coverage':'17/18','A_rate_percent':round(cc['A']/17*100,2)}
for cp in CP:
 rr=[x for x in h04 if x['checkpoint']==cp];meas=[x for x in rr if x['status']=='measured'];num=sum(x['passed'] for x in meas);summary['metrics']['H04_'+cp]={'numerator':num,'denominator':len(meas),'percent':round(num/len(meas)*100,2),'not_applicable':len(rr)-len(meas),'undetermined':0,'no_output':0,'coverage_percent':100,'note':'GS03_016에는 동결 critical_fact가 없어 이미지 미생성 1건과 H04 분모를 혼동하지 않음.'}
summary['root_defects']=dict(Counter(x['severity'] for x in defects));summary['root_note']='GS03_016 실행 실패·미생성은 execution-issues.json에 별도 보존. 실제 이미지 품질 결함만 집계하고 checkpoint manifestation은 중복 합산하지 않음.'
save('summary.json',summary)
refhash=hashlib.sha256(RPATH.read_bytes()).hexdigest();save('provenance.json',{'reference_path':str(RPATH),'reference_sha256':refhash,'generated_manifest_reference_binding':'실행 manifest의 reference_freeze가 비어 있으므로 실행기록을 고치지 않고 평가 계층에서 PM 승인 동결본을 별도 연결','model_identity':'Codex 최초 평가; 현재 세션 모델명/추론설정 메타데이터 미확인','protocol':str(W/'docs/ai-baseline/protocols/v1'),'baseline_modified':False,'raw_artifacts_modified':False,'visual_method':'원본·미리보기·최종본을 1400px 단위 비교 타일로 전수 확인하고 판독 경계는1000px 폭 원해상도 확대 확인','checkpoint_pixel_equality':'17개 원본의 section_order 순 preview 연결과 final을 픽셀 단위 비교하여 모두 일치. H02/H03 관찰과 결과는 각각 기록.','scope_note':'machine_snapshot은 이 복제 회차의 JOB06 재시도 후 N5 진입 시점. 최초 실패 회차의 무재시도 출력과 동일시하지 않음.'})
a=[x['source_key'] for x in visual if x['metric_id']=='H02' and x['grade']=='A'];chosen=min(a,key=lambda k:hashlib.sha256(f'gs-v1|baseline-a-sample-v1|{k}'.encode()).hexdigest())
save('pm-review-required.json',{'status':'pending','N5_confirmation_is_not_PM_scoring_approval':True,'regions':{'K01-K06':'GS01/02: 이번 GS03 보완 실험 범위 밖, 기존 확정 평가 변경 없음','K07':'GS03_002 y5311:8167 제품/수상 배지 및 수상 문구 중첩','K08':'GS03_018 y4499:7493 루틴·제품 이미지·118.9% 및2배 정보','K09':'GS03_018 y9155:10785 기존 auto_local 제외 및 동결11개 핵심사실 not_applicable'},'critical_major_roots':[x['root_defect_id'] for x in defects if x['severity'] in ['critical','major']],'H04':'67개 적용 사실 × 두 체크포인트의 실제 판독/의미 판정 검수. 실패16개와 경계 통과(001-002,002-009,010-001/002/003,013-002/003,015-004)를 우선 재확인.','A_sample':{'source_key':chosen,'checkpoints':CP,'rule':'SHA256(gs-v1|baseline-a-sample-v1|source_key) 최솟값','all_A_sources':a},'exceptions':['GS03_016 실험상 수동 제외·미생성','GS03_018 section39 기존 정책 제외','15블록 번역 실패 경고 보존','원인 단계 undetermined는 품질 결함의 부재가 아님'],'uncertainty':['배치/보호 훼손의 최초 원인은 현재 중간 증거만으로 확정하지 않음','hypoallergenic major 및 H04 원문 의미 보존 판정은 PM 재확인','실제 청구 금액 미확정']})
# 편의용 이미지 복사: 증거는 그대로 두고 내용 해시 일치 확인
(E/'final-images').mkdir(exist_ok=True)
for v in V:
 for a in v['finals']:shutil.copyfile(P/a['path'],E/'final-images'/f"{v['source_key']}.png")
parts=['<!doctype html><meta charset="utf-8"><title>GS03 보완 실험 최초 평가</title><style>body{font:16px sans-serif;margin:25px}img{max-width:100%;height:auto}table{border-collapse:collapse}td,th{padding:8px;border:1px solid #aaa}details{margin:20px 0}</style><h1>GS03 별도 보완 실험 — Codex 최초 평가</h1><p>PM 검수 전. 공식 Baseline에 합산하지 않음. N5 경고 15개 확인·무수정 후 최종 17장 생성. 회색 영역은 제외/미생성 표시이며 실제 이미지에 삽입한 것이 아님.</p><p><a href="summary.json">집계 JSON</a> · <a href="h04-initial.csv">핵심 정보별 CSV</a> · <a href="h02-h03-initial.csv">이미지별 등급 CSV</a> · <a href="defects-initial.jsonl">결함</a> · <a href="pm-review-required.json">PM 검수 항목</a></p>']
for v in V:
 k=v['source_key']; row=next(x for x in visual if x['source_key']==k and x['metric_id']=='H02');ds=[x for x in defects if x['source_key']==k];parts.append(f'<details><summary>{k}: H02/H03 {row["grade"] or row["status"]}</summary>')
 if v['finals']:parts.append(f'<p><a href="final-images/{k}.png">최종 이미지 원본 크기로 열기</a></p>')
 for df in ds:parts.append('<p>'+html.escape(df['severity']+' · '+df['observation'])+'</p>')
 for tile in v['tiles']:parts.append(f'<img loading="lazy" src="{tile}">')
 parts.append('</details>')
(E/'review.html').write_text('\n'.join(parts),encoding='utf-8')
# 보존/계산 검증
assert len(R)==137
assert len([x for x in M['artifacts'] if x['kind']=='final_image'])==17
assert all(v['pixels_equal'] for v in V if v['finals'])
assert len(h04)==156 and len(visual)==36
assert all(x['status']=='measured' for x in h04 if x['source_key']!='GS-03-IMG-018')
for a in M['artifacts']:
 assert hashlib.sha256((P/a['path']).read_bytes()).hexdigest()==a['sha256'],a['artifact_id']
assert D['job'][0]['status']=='done' and D['job'][0]['current_step']=='N6'
assert len(D['deliverable'])==17
assert S[27]['bucket']=='exclude' and S[39]['exclusion_reason']=='auto_local'
assert not any(x['source_key']=='GS-03-IMG-016' and x['status']=='measured' for x in visual)
save('validation.json',{'passed':True,'artifact_hashes_verified':len(M['artifacts']),'image_records':36,'critical_fact_records':156,'frozen_GS03_units':137,'no_original_mutation_by_scoring':True,'grade_rule':'critical>0:C / major>0:B / else:A; no_output 별도','H04_rule':'passed/measured; not_applicable 제외, 평가 가능률 별도','duplicate_rule':'두 체크포인트별 결과를 보존하되 root 결함/비용을 두 번 더하지 않음'})
print(json.dumps(summary,ensure_ascii=False))
