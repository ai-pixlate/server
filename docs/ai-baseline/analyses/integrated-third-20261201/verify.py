"""보존 사본·산술·링크만 검증한다. 네트워크·제품·모델 실행 없음."""
from pathlib import Path
from collections import Counter
from decimal import Decimal
import hashlib
import json
import re

ROOT = Path(__file__).resolve().parent
def read(p):
    return json.loads((ROOT / p).read_text(encoding='utf-8-sig'))

checks = []
def check(label, condition):
    assert condition, label
    checks.append(label)

sources = read('inputs.json')['inputs']
for item in sources:
    check('SHA256:' + item['file'], hashlib.sha256((ROOT/item['file']).read_bytes()).hexdigest() == item['sha256'])
h = read('evidence/pm/summary.json')
images = read('evidence/pm/image-review.json')
check('H01 30/31 및 원본34', len(images)==34 and sum(x['H01_generated'] for x in images)==30 and sum(x['expected_output'] for x in images)==31)
for cp in ['H02','H03']:
    count = Counter(x['checkpoints'][cp]['pm_grade'] or x['checkpoints'][cp]['status'] for x in images)
    check(cp+' PM 원장 일치', dict(count)==h[cp]=={'A':3,'B':16,'C':11,'no_output':1,'not_applicable':3})
facts = read('evidence/pm/H04-facts.json')
for cp,expected in [('machine_snapshot',(147,175,3)),('service_final',(127,150,28))]:
    c=Counter(x['pm_decision'] for x in facts if x['checkpoint']==cp)
    measured=c['preserved']+c['not_preserved']
    check('H04 '+cp, (c['preserved'],measured,c['no_output'])==expected and dict(c)==h['H04'][cp]['counts'])
defects=read('evidence/pm/defects.json')
check('결함 ID 및 심각도83',len({x['id'] for x in defects})==len(defects)==83 and dict(Counter(x['severity'] for x in defects))=={'critical':23,'major':57,'minor':3})
check('GS01 진단8',sum(bool(x.get('diagnostic_only')) for x in defects)==8)
t=read('evidence/supplement/TQ01-summary.json')
check('고정105 / 대응98 / 미대응7',t['fixed_included']==105 and t['exact_mapped_included']==98 and len(t['missing_included'])==7)
v=t['overall']['measured_totals']
check('CER 508/14818',sum(v[k] for k in ('S','D','I'))==508 and v['N']==14818 and abs(t['overall']['measured_subset_cer_percent']-508/14818*100)<1e-10)
check('공식 CER null',t['fixed_partial_cer_percent'] is None and t['overall']['overall_cer_percent'] is None)
u=read('evidence/step4/usage-derived.json'); total=u['total']
check('API488',sum(x['API_requests'] for x in u['by_product'].values())==total['API_requests']==488)
usage=[json.loads(s) for s in (ROOT/'evidence/usage.jsonl').read_text(encoding='utf-8').splitlines() if s.strip()]
terminal={x['call']:x for x in usage if x['status'] in ('done','failed')}
priced=[x for x in terminal.values() if x['cost'] is not None]
unpriced=[x for x in terminal.values() if x['cost'] is None]
check('448건 가격확인 / 31건 부분사용량 / 9건 사용량없음',len(terminal)==488 and len(priced)==448 and len(unpriced)==40 and sum(bool(x['usage']) for x in unpriced)==31)
tokens={k:sum((x['usage'].get(k) or 0) for x in priced) for k in ('prompt_token_count','candidates_token_count','thoughts_token_count')}
check('가격확인 토큰범위',tokens=={'prompt_token_count':1000297,'candidates_token_count':115936,'thoughts_token_count':363316})
estimate=(Decimal(tokens['prompt_token_count'])*Decimal('.75')+Decimal(tokens['candidates_token_count']+tokens['thoughts_token_count'])*Decimal('3.75'))/1000000
check('당시 토큰 단가 추정',estimate==Decimal(str(total['known_estimate_USD']))==Decimal('2.54741775'))
check('예약/점유/상한',total['unresolved_requests']==40 and estimate+40*Decimal('1.04')==Decimal(str(total['budget_occupancy_USD']))==Decimal('44.14741775') and total['API_requests']<1367 and total['budget_occupancy_USD']<50)
check('실제 청구 null',total['actual_invoice_USD'] is None)
op=read('evidence/step4/operation-derived.json')
check('OP02 726',op['OP02']['logical_units']==sum(op['OP02']['status_counts'].values())==726)
o=read('evidence/supplement/OP03-summary.json')
check('자동 재시도 미산출',o['automatic_retry']['value'] is None)
for key,num,den in [('whole_source_section',0,34),('original_background',0,99),('partial_translation',10,100)]:
    check('OP03 '+key,(o['fallbacks'][key]['numerator'],o['fallbacks'][key]['denominator'])==(num,den))
check('기본 스타일 미산출',o['fallbacks']['default_style']['percent'] is None)
pending=read('TQ03-pending.json')
check('TQ03 이전 대기기록 보존',pending['status']=='Colab 평가 진행 중 · 결과 대기' and pending['target_count']==sum(pending['by_product'].values())==686 and pending['score'] is None and pending['mean'] is None)
import subprocess, sys
subprocess.run([sys.executable, '-B', str(ROOT/'verify_tq03.py')], check=True)
check('TQ03 수신결과 검증',read('tq03-validation.json')['status']=='passed')
md=(ROOT/'README.md').read_text(encoding='utf-8')
representative=f"{t['overall']['measured_subset_cer_percent']:.4f}%(98개 실측, 508/14,818자)"
tq_row=next(line for line in md.splitlines() if line.startswith('| TQ01 OCR CER |'))
comparison_row=next(line for line in md.splitlines() if line.startswith('| TQ01 |'))
scope_note=next(line for line in md.splitlines() if line.startswith('- **TQ01 측정 범위:**'))
for label,line in [('TQ표',tq_row),('회차비교표',comparison_row),('미확정범위',scope_note)]:
    check('TQ01 대표값·7개 미대응·비교불가:'+label, representative in line and '7개' in line and '개선·악화 비교 불가' in line)
for link in re.findall(r'\]\(([^)]+)\)',md):
    if link.startswith('https://'):
        continue
    check('상대 링크:'+link,link=='validation.json' or (ROOT/link.split('#')[0]).exists())
check('최초시도/실험/검증결과 구분',all(x in md for x in ['12/31','오프라인 복구 실험이며 실제 N6 파이프라인 성공이 아니다','631/686']))
result={'status':'passed','checks':checks,'check_count':len(checks),'network_calls':0,'model_calls':0,'source_files_modified':0,'scope':'사본 해시·기존 PM 원장의 산술 일치·미측정 null·로컬 링크 검증. PM 재검수/제품 회귀테스트 아님. 원격 CI 통과를 의미하지 않음.'}
(ROOT/'validation.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
print(json.dumps({'status':'passed','checks':len(checks)},ensure_ascii=False))
