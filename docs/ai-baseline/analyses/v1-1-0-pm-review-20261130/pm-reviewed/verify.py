"""보존 원장 기반 재집계 검증. 제품/모델 실행 및 파일 쓰기 없음."""
from pathlib import Path
import collections
import hashlib
import json
import re

HERE = Path(__file__).resolve().parent
BASE = HERE.parent
def rows(path):
    return [json.loads(s) for s in path.read_text(encoding='utf-8').splitlines() if s.strip()]

for path, digest in json.loads((HERE/'original-hashes.json').read_text(encoding='utf-8')).items():
    assert hashlib.sha256((BASE/path).read_bytes()).hexdigest() == digest, path
original = {r['reference_unit_id']: r for r in rows(BASE/'evidence/session/evaluations.jsonl')
            if r['case_id']=='GS-02' and r['metric_id']=='H04' and r['checkpoint']=='machine_snapshot'}
updated = rows(HERE/'h04.jsonl')
assert set(original) == {r['reference_unit_id'] for r in updated}
changed = []
for row in updated:
    before = original[row['reference_unit_id']]
    assert row['evaluation_status'] == before['evaluation_status']
    assert row['expected_value'] == before['expected_value']
    if row['observed_value'] != before['observed_value']:
        changed.append(row['reference_unit_id'])
assert changed == ['GS-02_006-REF-001']
measured = [r for r in updated if r['evaluation_status']=='measured']
passed = sum(r['observed_value']['accurate'] and r['observed_value']['readable'] for r in measured)
assert (passed, len(measured)) == (69, 81)
assert sum(r['evaluation_status']=='no_output' for r in updated) == 2
defects = rows(HERE/'h02-defects.jsonl')
assert collections.Counter(d['severity'] for d in defects) == {'critical':11,'major':13,'minor':2}
assert all(d['source_key'] != 'GS-02-IMG-006' for d in defects)
grades = {}
for n in range(3,15):
    if n==6: continue
    source = f'GS-02-IMG-{n:03}'
    ss = [d['severity'] for d in defects if d['source_key']==source]
    grades[source] = 'C' if 'critical' in ss else 'B' if 'major' in ss else 'A'
assert collections.Counter(grades.values()) == {'A':1,'B':3,'C':7}
diagnostics = rows(HERE/'gs02-006-diagnostics.jsonl')
assert len(diagnostics)==3 and all(d['included_in_H02'] is False for d in diagnostics)
assert collections.Counter(d['severity'] for d in diagnostics)=={'critical':1,'major':2}
notes = [r['reference_unit_id'] for r in updated if 'Codex 최초 관찰' in r['reason']]
assert notes == ['GS-02_008-REF-004']
aggregate = json.loads((HERE/'aggregates.json').read_text(encoding='utf-8'))
assert aggregate['H02']['grades']==grades
assert aggregate['H04']['rate']==round(passed/len(measured)*100,2)
for doc in HERE.glob('*.md'):
    for target in re.findall(r'\]\(([^)]+)\)',doc.read_text(encoding='utf-8')):
        if target.startswith(('http://','https://','#')): continue
        assert (doc.parent/target.split('#')[0]).is_file(), (doc.name,target)
print('PASS: original hashes; H04 69/81; H02 A1/B3/C7; defects 26; diagnostics 3; local links')
