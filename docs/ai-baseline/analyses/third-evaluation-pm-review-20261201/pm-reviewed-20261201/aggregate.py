"""보존된 AI 원장 + PM 코멘트로 별도 반영본 생성. 제품/원본 변경 없음."""
from pathlib import Path
import collections,copy,hashlib,json,re
HERE=Path(__file__).resolve().parent; BASE=HERE.parent; E=BASE/'evidence/step4'
def load(p):return json.loads(p.read_text(encoding='utf-8-sig'))
def save(name,v):(HERE/name).write_text(json.dumps(v,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
def write(name,s):(HERE/name).write_text(s.strip()+'\n',encoding='utf-8')
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
protected={str(p.relative_to(BASE)):sha(p) for p in BASE.rglob('*') if p.is_file() and HERE not in p.parents}
comment=load(HERE/'pm-comment.json'); URL=comment['url']
assert comment['author']=='i-dAb-i' and comment['id']==7299148732
draft=load(E/'defect-drafts.json'); defects=copy.deepcopy(draft)
index={d['id']:d for d in defects}; changes=[]
def evidence(source,tile=None):return '../review/'+source+'.md'+(f'#tile-{tile}' if tile is not None else '')
for d in defects:
    d.update(severity=d['severity_draft'],pm_status='reviewed',pm_decision='approved',reviewer='i-dAb-i',reviewed_at='2026-12-01',pm_comment=URL,evidence_link=evidence(d['source'],d['tile_index']))
    d['diagnostic_only']=d['source']=='GS-01-IMG-002'
def change(id,reason,**fields):
    d=index[id]; before={k:copy.deepcopy(d.get(k)) for k in fields};d.update(fields,pm_decision='modified',pm_reason=reason)
    changes.append({'id':id,'before':before,'after':fields,'reason':reason,'pm_comment':URL})
for id,reason in {'D016':'2차와 같은 콜라겐 생성률 → helps skin look firmer 결함; major 판정',
    'D023':'같은 원본 하단 본문·성적서에서 제품명이 읽힘',
    'D052':'각주 Skin tested non-irritating에서 같은 정보가 읽힘',
    'D026':'모공·주름 의미는 하단 해시태그에 보존. Problematic 제목 잘림은 D028 등과 같은 major'}.items():change(id,reason,severity='major')
change('D024','학명 부분은 D072 minor로 분리; rice grain·pea-sized 비유는 보존',observation='적응 단계별 표의 설명이 셀 경계·손가락 그림으로 넘친다.')
change('D025','Serum 1+는 D073 minor로 분리',observation='사용기간이 모공 깊이 수치와 겹친다.')
change('D034','동결 GS-03_002-REF-016은 모든 섹션 유지가 정답. section 77 판정 실패 제외는 품질상 판정 오류',type='decision_wrong',checkpoints=['machine_snapshot','service_final'])
change('D038','GS-03_002-REF-011 판독 실패 근거 추가',observation=index['D038']['observation']+' 효과 제목이 설명 본문과 줄마다 겹쳐 원본 없이 읽히지 않는다.',reference_unit_ids=['GS-03_002-REF-011'])
def tiles_for(source,section):
    s=(BASE/'review'/f'{source}.md').read_text(encoding='utf-8')
    return [int(t) for t,sec in re.findall(r'<a id="tile-(\d+)"></a>.*?images/comparisons/[^"/]+-s(\d+)-y',s,re.S) if int(sec)==section]
def add(id,source,section,severity,kind,obs,split=None,**extra):
    ts=tiles_for(source,section); assert ts,(source,section)
    d={'id':id,'source':source,'section':section,'severity':severity,'severity_draft':None,'type':kind,'observation':obs,
       'checkpoints':['machine_snapshot'] if source=='GS-01-IMG-002' else ['machine_snapshot','service_final'],
       'tile_index':ts[0],'evidence_link':evidence(source,ts[0]),'evidence_links':[evidence(source,t) for t in ts],
       'diagnostic_only':source=='GS-01-IMG-002','cause_stage':'undetermined','pm_status':'reviewed','pm_decision':'split' if split else 'added',
       'split_from':split,'reviewer':'i-dAb-i','reviewed_at':'2026-12-01','pm_comment':URL,**extra}
    defects.append(d);index[id]=d
    changes.append({'id':id,'before':None,'after':d,'reason':'PM 분리 요청' if split else 'PM 추가 결함','pm_comment':URL})
add('D072','GS-02-IMG-014',index['D024']['section'],'minor','semantic','rice grain·pea-sized 비유는 남아 있으나 불필요한 성분 학명이 삽입됨. #155·#176 기준.',split='D024')
add('D073','GS-02-IMG-014',index['D025']['section'],'minor','semantic','병용 제품 제목의 불필요한 Serum 1+. #176 기준.',split='D025')
add('D074','GS-03-IMG-002',79,'critical','semantic','hyperpigmentation 3곳의 대체 누락을 결함 1건으로 집계. 동결 REF-015가 RG-025 영어 변형어를 결함으로 정함.',block_ids=[846,847,855],reference_unit_ids=['GS-03_002-REF-015'])
add('D075','GS-03-IMG-005',83,'major','semantic','제목 비클리닉스 → b.clinx. #161 기준.')
add('D076','GS-03-IMG-014',96,'major','semantic','각주 비클리닉스 → b.clinix. #161 기준.')
add('D077','GS-02-IMG-005',35,'major','protected_visual','원본 BEFORE 표시 소실. #176 기준.')
add('D078','GS-02-IMG-007',40,'major','readability_or_layout','상단 제목 next-level results와 설명 본문 중첩.')
add('D079','GS-03-IMG-002',78,'major','protected_visual',"allure·MD'S PICK 배지 글자를 다시 그려 로고 훼손.")
add('D080','GS-03-IMG-011',92,'major','protected_visual','번역 대상이 아닌 사진 속 DERMATOLOGICALLY TESTED를 다시 그려 중첩.')
add('D081','GS-03-IMG-008',87,'minor','semantic','Use it 1? — 원본에 없는 1 삽입.')
add('D082','GS-01-IMG-002',4,'major','semantic','#Hypoallergenic 표현. #155 기준. 부분 N5 진단이며 H02 등급 미집계.')
add('D083','GS-01-IMG-002',4,'major','readability_or_layout','각주 리터럴 \\n 노출. #176 기준. 부분 N5 진단이며 H02 등급 미집계.')
assert len({d['id'] for d in defects})==83
decisions={
 'GS-02_007-REF-002':('preserved','2차와 같은 보존 판정'),
 **{f'GS-02_009-REF-{i:03}':('preserved','수치 보존(2차와 동일). 콜라겐 I·IV·VI·XVII로 보류 사유 정정. 그래프 제목 변경은 D016.') for i in range(2,6)},
 'GS-02_013-REF-001':('preserved','겹쳐도 읽히며 하단 본문·성적서의 제품명이 또렷함'),
 'GS-02_014-REF-015':('preserved','-14.80%가 원본 없이 읽힘'),
 'GS-03_001-REF-002':('preserved','for 2 years가 읽힘. 보류 사유의 2년 연구·개발을 2년 찐사용으로 정정'),
 'GS-03_002-REF-011':('not_preserved','효과 제목과 설명 본문이 줄마다 겹쳐 원본 없이 판독 불가. D038 근거 연결'),
 'GS-03_010-REF-002':('preserved','90.02%가 읽힘'),
 'GS-03_010-REF-005':('preserved','6.5 million과 micro tone-up capsules가 읽힘'),
 'GS-03_015-REF-004':('preserved','각주의 31 women aged 25-59가 읽힘'),
 'GS-03_018-REF-010':('preserved','2x 보존. 각주 위첨자만 풀림; 118.9%1UP와 같은 처리. 위첨자 손실은 D062')}
facts=load(E/'H04-fact-review.json'); changed_facts=[]
assert {f['reference_unit_id'] for f in facts if f['ai_status']=='undetermined'}==set(decisions)
for f in facts:
    status,reason=decisions.get(f['reference_unit_id'],(f['ai_status'],f['reason']))
    f.update(pm_status='reviewed',pm_decision=status,pm_reason=reason,reviewer='i-dAb-i',reviewed_at='2026-12-01',pm_comment=URL,evidence_link=evidence(f['source_key'],f.get('tile_index')))
    if f['reference_unit_id']=='GS-03_002-REF-011':f['defect_ids']=['D038']
    if f['ai_status']=='undetermined':changed_facts.append(f)
assert len(changed_facts)==26
images=load(E/'image-review.json'); cps={'H02':'machine_snapshot','H03':'service_final'}
for im in images:
    for metric,cp in cps.items():
        q=im['checkpoints'][metric];ds=[d for d in defects if d['source']==im['source_key'] and cp in d['checkpoints']]
        grade=None
        if q['ai_grade'] is not None:grade='C' if any(d['severity']=='critical' for d in ds) else 'B' if ds else 'A'
        q.update(ai_status=q['status'],status='pm_reviewed' if grade is not None else q['status'],pm_grade=grade,official_grade=grade,pm_status='reviewed',pm_decision='approved' if grade==q['ai_grade'] else 'modified',pm_defects=[d['id'] for d in ds],pm_comment=URL)
    if im['source_key']=='GS-02-IMG-001':im['pm_note']='섹션 27·28은 판정 실패로 제외. 동결 정답(원본 전체 제외)과 결과가 같아 비적용 유지.'
    if im['source_key']=='GS-01-IMG-002':im['pm_note']='no_output 승인. 부분 N5 진단 결함8건은 H02/H03 등급에 미집계. 별도 복구 실험 미포함.'
summary={'status':'PM 검수 반영·재집계; PR 미병합, TQ 미측정값 미확정','pm_comment':URL,'H01':{'generated':sum(i['H01_generated'] for i in images),'expected':sum(i['expected_output'] for i in images),'initial_attempt_generated':sum(i['H01_generated'] and not i['source_key'].startswith('GS-03') for i in images),'approved_rerun':'GS-03 승인 재실행 최종 상태를 원본당 한 번 반영. 최초 실패·비용 보존. PM 승인 근거는 댓글 링크이며 기존 승인 파일 무변경.'},'H04':{}}
summary['H01']['percent']=100*summary['H01']['generated']/summary['H01']['expected']
summary['H01']['initial_attempt_percent']=100*summary['H01']['initial_attempt_generated']/summary['H01']['expected']
for metric in cps:summary[metric]=dict(collections.Counter(i['checkpoints'][metric]['pm_grade'] or i['checkpoints'][metric]['status'] for i in images))
for cp in cps.values():
    fs=[f for f in facts if f['checkpoint']==cp];cnt=collections.Counter(f['pm_decision'] for f in fs);n=cnt['preserved']+cnt['not_preserved'];a=sum(f['applicable'] for f in fs)
    summary['H04'][cp]={'counts':dict(cnt),'applicable':a,'measured':n,'preserved':cnt['preserved'],'percent':100*cnt['preserved']/n,'coverage_percent':100*n/a,'by_product':{p:dict(collections.Counter(f['pm_decision'] for f in fs if f['source_key'].startswith(p))) for p in ['GS-01','GS-02','GS-03']}}
summary['defects']={'total':len(defects),'by_severity':dict(collections.Counter(d['severity'] for d in defects)),'GS01_diagnostic':sum(d['diagnostic_only'] for d in defects),'split_added':2,'new_added':10,'original':len(draft)}
expect={'A':3,'B':16,'C':11,'no_output':1,'not_applicable':3}
assert summary['H02']==expect and summary['H03']==expect,summary
assert summary['defects']['by_severity']=={'critical':23,'major':57,'minor':3}
assert summary['defects']['GS01_diagnostic']==8
for cp,n,d,no in [('machine_snapshot',147,175,3),('service_final',127,150,28)]:
    s=summary['H04'][cp];assert (s['preserved'],s['measured'],s['counts']['no_output'],s['applicable'])==(n,d,no,178)
assert summary['H01']['generated']==30 and summary['H01']['expected']==31 and summary['H01']['initial_attempt_generated']==12
assert {(i['source_key'],m) for i in images for m in cps if i['checkpoints'][m]['pm_grade']!=i['checkpoints'][m]['ai_grade']}=={(s,m) for s in ['GS-02-IMG-013','GS-02-IMG-014','GS-03-IMG-014'] for m in cps}
save('defects.json',defects);save('defect-changes.json',changes);save('H04-facts.json',facts);save('image-review.json',images);save('summary.json',summary)
def table(headers,rows):return '| '+' | '.join(headers)+' |\n| '+' | '.join(['---']*len(headers))+' |\n'+''.join('| '+' | '.join(str(v).replace('|','\\|').replace('\n','<br>') for v in row)+' |\n' for row in rows)
write('defects.md','# PM 반영 결함 83건\n\n[반영 요약](README.md) · [최초 71건](../defects.md) · [변경 원장](defect-changes.json)\n\n같은 결함의 N5/N6 전파는 한 ID로 집계. D072·D073은 분리, D074~D083은 신규입니다. GS-01 진단8건 포함.\n\n'+table(['ID','원본·근거','심각도','대상','관찰'],[(d['id'],f"[{d['source']}]({d['evidence_link']})",d['severity'],'진단만' if d['diagnostic_only'] else 'N5·N6',d['observation']) for d in defects]))
write('H04-decisions.md','# H04 불확실13건 PM 판정\n\nN5·N6에 각각 적용: 보존12·판독 실패1. AI 사유와 동결 기대값은 원본에 보존하고 정정 사유는 PM 별도 필드에 기록합니다.\n\n'+table(['사실','AI → PM','PM 근거','대조'],[(f['reference_unit_id'],f"{f['ai_status']} → {f['pm_decision']}",f['pm_reason'],f"[원본·N5·N6]({f['evidence_link']})") for f in changed_facts if f['checkpoint']=='machine_snapshot']))
write('images.md','# 이미지별 PM 반영 등급\n\n[최초 이미지별 검수 자료](../README.md) · [전체 사실 원장](H04-facts.json)\n\n'+table(['원본','H02 AI → PM','H03 AI → PM','PM 결함 ID','비고'],[(f"[{i['source_key']}]({evidence(i['source_key'])})",*[f"{i['checkpoints'][m]['ai_grade'] or i['checkpoints'][m]['status']} → {i['checkpoints'][m]['pm_grade'] or i['checkpoints'][m]['status']}" for m in cps],', '.join(i['checkpoints']['H02']['pm_defects']),i.get('pm_note','')) for i in images]))
write('exceptions-and-followups.md',f'''# 예외 승인과 별도 후속 확인

[PM 승인 댓글]({URL})을 근거로 연결하며 기존 승인 기록 파일은 수정하지 않습니다.

- H01: 승인 재실행 포함 **30/31(96.77%)**, 최초 시도만 **12/31(38.71%)**. GS-03 최초 DNS 실패와 누적 비용은 원장에 유지합니다.
- GS-01 no_output 처리 승인. 부분 N5 진단8건은 H02/H03 등급에서 제외하며 별도 글리프 복구 실험을 공식 결과에 섞지 않습니다.
- GS-03 번역 실패 경고16건: 문서 사진 속 OCR 잡음은 결함 아님. GS-03_016 HOW TO USE·018 LV.2의 D055·D062 처리 승인.
- GS-02_001 섹션27·28은 **판정 실패로 제외**됐으나 정답(원본 전체 제외)과 결과가 같아 비적용 유지.
- A 표본3장 모두 승인. GS-02_012만 번역 포함, GS-03_003은 글자 없는 사진, GS-03_017은 원래 영어 문구.
- 검수 범위: A3장·H04 불확실13건·K01~K09 타일·C등급 critical 결함·GS-03 B원본9장 원본 크기. 명시하지 않은 항목은 승인한다는 PM 회신을 적용했습니다. Codex의 새로운 육안 검수로 표시하지 않습니다.

## PR 승인 조건이 아닌 후속 확인 — 아직 수행하지 않음

1. RG-025 영문 검사에서 hyperpigmentation을 탐지하는지 별도 비과금 확인. D074 판정의 반영과 제품 검사 동작 검증을 구분합니다.
2. 녹화 상품 점검 시 GS-01 N6 오류 문자 ∗ 를 교체 조건에 포함할 것. 실제 점검·교체를 수행했다고 기록하지 않습니다. 정식 수정 방향인 미지원 개별 글리프 폰트 폴백 허용과 녹화용 점검을 구분합니다.

TQ01·TQ03의 미측정/준비 상태와 OP 비용 원장은 변경하지 않았습니다. TQ03 Colab 준비는 실행 결과가 아닙니다.
''')
write('README.md',f'''# 3차 공식 평가 — PM 검수 반영본

검수자 은다빈(@i-dAb-i), 2026-12-01. [PM 댓글]({URL}) · [댓글 보존](pm-comment.json).
기준 head `dc4eb58`의 [AI 최초 기록](../README.md)은 파일 바이트 그대로 보존했습니다. 이 폴더가 PM 반영본이며 과거 문서의 PM 대기 표기는 최초 상태입니다.

## 재집계 결과

| 항목 | PM 반영 원장 재집계 | 기대값 대조 |
| --- | --- | --- |
| H01 | 승인 재실행 포함 30/31 **96.77%** · 최초 시도만 12/31 **38.71%** | 일치 |
| H02·H03 | 각각 **A3 / B16 / C11** · 평가 가능30 · no_output1 · 비적용3 | 일치 |
| H04 N5 | **147/175 = 84.00%** · no_output3 · 평가 가능률175/178=98.31% | 일치 |
| H04 N6 | **127/150 = 84.67%** · no_output28 · 평가 가능률150/178=84.27% | 일치 |
| 결함 | **83건: critical23 / major57 / minor3** · GS-01 진단8건 포함 | 일치 |

원장으로 계산한 뒤 기대값에 assert를 적용합니다. 기대 수치를 출력에 직접 대입하지 않습니다.

- [이미지34장별 PM 등급·근거](images.md): 기존 원본·N5·N6 대조로 이동. C→B는 GS-02_013·GS-02_014·GS-03_014.
- [H04 불확실13건 판정](H04-decisions.md) · [전체 사실398행/N5·N6 원장](H04-facts.json): 12보존·1판독실패. D038에 판독 실패 근거 연결.
- [결함83건](defects.md) · [변경 전후 원장](defect-changes.json): 심각도4건 하향, D024/D025 minor 분리2건, D034 판정 오류 재분류, 신규10건.
- [예외 승인·검수 범위·별도 후속 확인](exceptions-and-followups.md): K01~K09 및 A 표본 승인, GS-03 재실행 근거, 경고16건 처리.
- [집계 JSON](summary.json) · [검증](validation.json) · [재집계 코드](aggregate.py).

## 보존과 범위

제품 코드·실측 원본·동결 정답·기존 승인 파일·AI 최초 파일을 수정하지 않았습니다. 이미지 복사·재생성 없이 기존 GitHub 자료에 연결합니다. 공식 평가와 GS-01 복구 실험을 분리합니다. TQ 미측정값·OP·비용은 변경하지 않고 PR은 병합하지 않습니다.

재현: `python -B aggregate.py` (이 폴더의 파생 결과만 갱신; 표준 라이브러리 사용, 모델·API 호출 없음).
''')
assert all(sha(BASE/p)==h for p,h in protected.items())
links=[]
for p in HERE.glob('*.md'):
    for target in re.findall(r'\]\(([^)]+)\)',p.read_text(encoding='utf-8')):
        if target.startswith('https://'):continue
        filename,_,anchor=target.partition('#');q=p.parent/filename
        assert q.exists() or (q==HERE/'validation.json' and not anchor),(p,target)
        if anchor:assert f'id="{anchor}"' in q.read_text(encoding='utf-8'),target
        links.append(target)
save('validation.json',{'passed':True,'AI_original_files_unchanged':len(protected),'AI_original_sha256':protected,'expected_counts_matched':True,'defect_unique_ids':83,'split_additions':2,'new_defects':10,'H04_changed_rows':26,'H04_unique_changed_facts':13,'image_grade_changed_rows':6,'local_links_valid':len(links),'PM_source':URL,'no_model_calls':True,'no_product_or_raw_changes':True})
save('file-sha256.json',{p.name:sha(p) for p in sorted(HERE.iterdir()) if p.is_file() and p.name!='file-sha256.json'})
print(json.dumps(summary,ensure_ascii=False,indent=2))
