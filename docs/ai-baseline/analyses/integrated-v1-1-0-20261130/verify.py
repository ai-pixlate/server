"""표준 라이브러리만 사용한 보존 자료 검산. 제품 실행·모델 호출·원본 쓰기 없음."""
from pathlib import Path
from decimal import Decimal
from collections import Counter
import hashlib
import json
import re
import runpy

ROOT=Path(__file__).resolve().parent
PM=ROOT.parent/'v1-1-0-pm-review-20261130/pm-reviewed'
def read(p): return json.loads(p.read_text(encoding='utf-8-sig'))
def rows(p): return [json.loads(x) for x in p.read_text(encoding='utf-8-sig').splitlines() if x.strip()]
def dec(x): return Decimal(str(x))
def validate():
    for x in read(ROOT/'inputs.json'):
        assert hashlib.sha256((ROOT/x['published']).read_bytes()).hexdigest()==x['sha256'],x['published']
    approval=read(ROOT/'approval.json')
    assert approval['review']['state']=='APPROVED'
    assert approval['review']['commit_id']==approval['approved_head']
    # The independently verified PM ledger remains the source of H02/H04.
    runpy.run_path(str(PM/'verify.py'),run_name='__main__')
    result={'PM_scope':'H02/H04·결함·마감 범위만 PM 승인; OP/TQ 통합은 승인 확대 아님','runs':{}}
    references=[]
    for label in ('R1','R2'):
        p=ROOT/'evidence'/label
        manifest=read(p/'manifest-extract.json')
        assert manifest['product_commit']=='b04f3c37be9c1fffb88f8a7867d252e0dd1e696b'
        assert len(manifest['source_keys'])==34
        refs=rows(p/'reference_units.jsonl');assert len(refs)==339
        references.append([{k:v for k,v in x.items() if k!='evaluation_run_id'} for x in refs])
        execution=rows(p/'execution.jsonl')
        assert {x['evaluation_run_id'] for x in execution}=={manifest['evaluation_run_id']}
        attempts=[x for x in execution if x['record_kind']=='attempt' and not x.get('result_only')]
        final=[x for x in attempts if x.get('is_final_attempt')]
        assert len({x['logical_execution_id'] for x in final})==len(final)
        statuses=dict(Counter(x['execution_status'] for x in final))
        auto=[x for x in attempts if x.get('retry_origin')=='auto']
        retried=len({x['logical_execution_id'] for x in auto})
        events=[x for x in execution if x['record_kind']=='operation']
        completed=[x for x in events if x.get('event')=='stage_finished']
        regulations=[x for x in events if x.get('event')=='regulation_checked']
        assert len(regulations)==88
        passed=sum(x['values'].get('measured') and x['values'].get('findings')==0 for x in regulations)
        assert passed==72
        deliveries=[x for x in execution if x.get('result_only')]
        assert len(deliveries)==34 and all(not x['applied_to_result'] and not x['artifact_ids'] for x in deliveries)
        statuses_source=read(p/'source-status.json')
        assert len(statuses_source)==34
        assert all(x.get('deliverable_count',x.get('service_final_count'))==0 for x in statuses_source)
        assert not any(x.get('event') in ('job_saved','job_completed') for x in events)
        usage=rows(p/'usage.jsonl')
        reserved={x['call']:x for x in usage if x['status']=='reserved'}
        terminal={}
        for x in usage:
            if x['status']!='reserved':
                assert x['call'] not in terminal
                terminal[x['call']]=x
        assert reserved.keys()==terminal.keys()
        estimate=sum((dec(x['cost']) for x in terminal.values() if x.get('cost') is not None),Decimal(0))
        unknown=sum(x.get('cost') is None for x in terminal.values())
        reservation=dec('1.04')*unknown
        tokens={k:sum((x.get('usage') or {}).get(k) or 0 for x in terminal.values()) for k in ['prompt_token_count','candidates_token_count','thoughts_token_count']}
        # Per-request estimate uses the archived tariff, never today's price.
        for x in terminal.values():
            if x.get('cost') is None:continue
            u=x['usage'];expected=(dec(u['prompt_token_count'])*dec('.75')+(dec(u['candidates_token_count'])+dec(u['thoughts_token_count']))*dec('3.75'))/dec(1000000)
            assert abs(expected-dec(x['cost']))<dec('0.000000001')
        cost=read(p/'assessment/cost-reconciliation.json')
        assert len(terminal)==cost['calls'] and tokens==cost['known_tokens']
        assert abs(estimate-dec(cost.get('known_token_estimate_usd',cost.get('token_estimate_usd'))))<dec('0.000000001')
        assert abs(estimate+reservation-dec(cost['occupied_usd']))<dec('0.000000001')
        assert cost['actual_billed_usd'] is None
        assert estimate+reservation<50 and len(terminal)<1367
        # Compare to stored official-tool OP outputs without rerunning the product.
        metrics=read(p/'op-metrics-extract.json')['rows']
        def metric(mid,breakdown):
            return next(x for x in metrics if x['scope']=='all' and x['metric_id']==mid and x['breakdown']==breakdown)
        for s,n in statuses.items():
            m=metric('OP02',s);assert dec(m['numerator'])==n and dec(m['denominator'])==len(final)
        m=metric('OP03','자동 재시도 발생률');assert dec(m['numerator'])==retried and dec(m['denominator'])==len(final)
        m=metric('OP01','작업 완료율');assert dec(m['numerator'])==0 and dec(m['denominator'])==3
        m=metric('OP07','규제 판정 통과율');assert dec(m['numerator'])==passed and dec(m['denominator'])==88
        result['runs'][label]={'run_id':manifest['evaluation_run_id'],'H01':{'generated':0,'expected':31,'excluded':3},'OP01':{'completed':0,'jobs':3},'OP02':{'logical_tasks':len(final),'attempts':len(attempts),'statuses':statuses},'OP03':{'retried_logical_tasks':retried,'auto_attempts':len(auto),'percent':round(retried/len(final)*100,2)},'OP04':{'completed_stages':[{'case':x['case_id'],'stage':x['stage'],'seconds':round(x['values']['seconds'],3),'record_id':x['record_id']} for x in completed],'human_wait_seconds':round(sum(x['values'].get('seconds',0) for x in events if x.get('event')=='human_wait'),3)},'OP05':{'calls':len(terminal),'known_tokens':tokens,'known_estimate_usd':str(estimate),'unknown_requests':unknown,'reservation_usd':str(reservation),'occupied_usd':str(estimate+reservation),'actual_billed_usd':None},'OP07':{'no_findings':passed,'sections':88,'auto_excluded':sum(bool(x['values'].get('auto_excluded')) for x in regulations),'locale_unchecked':sum(bool(x['values'].get('locale_unchecked')) for x in regulations),'final_spec_result':None}}
    assert references[0]==references[1]
    result['PM_H']=read(PM/'aggregates.json')
    result['checks']=['339 references equal apart from run ID','34 inputs each','no final deliverables','original published hashes','PM approved commit','PM H02/H04 ledgers','OP logical units/retries','usage and archived pricing','no actual-bill inference']
    for doc in ROOT.glob('*.md'):
        for link in re.findall(r'\]\(([^)]+)\)',doc.read_text(encoding='utf-8')):
            if link.startswith(('http://','https://','#')):continue
            assert (doc.parent/link.split('#')[0]).exists(),(doc.name,link)
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return result
if __name__=='__main__':validate()
