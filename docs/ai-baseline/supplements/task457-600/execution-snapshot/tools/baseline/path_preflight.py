"""제품 import·DB 변경·API 호출 전에 실행하는 worker 파일 경로 검사."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tomllib


def check_paths(run):
    run=Path(run).resolve();m=json.loads((run/'manifest.json').read_text('utf-8'))
    initial=str(Path.cwd());product=Path(m['generation_config']['product_root']).resolve()
    os.chdir(product)  # 제품 설정의 레포 루트 상대경로를 실제 고정 제품 루트에서 해석한다.
    checked=[]
    def read(path,sha=None,kind='file'):
        p=Path(path).resolve();raw=p.read_bytes()
        actual=hashlib.sha256(raw).hexdigest()
        if sha is not None and actual!=sha:raise ValueError('파일 해시 불일치: '+str(p))
        checked.append({'kind':kind,'path':str(p),'bytes':len(raw),'sha256':actual})
        return raw
    original=tomllib.loads(read('pipeline/config/default.toml',kind='product_config').decode('utf-8'))
    cfg=tomllib.loads(read(run/'config-120.toml',kind='run_config').decode('utf-8'))
    original['merge']['llm_timeout_s']=120
    original['translate']['timeout_s']=600
    if cfg!=original:raise ValueError('병합120초 외 설정 변경')
    for name,stage in cfg.items():
        if isinstance(stage,dict) and stage.get('prompt_path'):
            read(stage['prompt_path'],m['supplement']['product_hashes'][stage['prompt_path']],name+'_prompt').decode('utf-8')
    # 하드코딩/module-relative 데이터와 폰트를 포함한 고정 제품 파일 전체를 읽는다.
    for path,sha in m['supplement']['product_hashes'].items():read(path,sha,'fixed_product')
    for path in ('pipeline/data/policy_rules.json','pipeline/data/content_types.json','pipeline/data/style_defaults.json'):
        json.loads(read(path,kind='data').decode('utf-8'))
    style=json.loads((product/'pipeline/data/style_defaults.json').read_text('utf-8'))
    for face in style['fonts']['faces'].values():read(product/'pipeline/data'/face['file'],face['sha256'],'font')
    assets=m['environment']['model_assets']
    for asset in assets:read(asset['path'],asset['sha256'],'model_asset')
    cache=Path(os.environ['PADDLE_PDX_CACHE_HOME']).resolve()/'official_models'
    asset_paths={str(Path(a['path']).resolve()) for a in assets}
    for key in ('det_model','rec_model'):
        folder=cache/cfg['ocr'][key]
        if not folder.is_dir() or not any(str(p).startswith(str(folder)+os.sep) for p in map(Path,asset_paths)):
            raise ValueError('OCR 실행 캐시와 검증 자산 불일치: '+str(folder))
    torch_home=Path(os.environ.get('TORCH_HOME',str(Path(os.environ.get('XDG_CACHE_HOME',str(Path.home()/'.cache')))/'torch')))
    lama=(torch_home/'hub/checkpoints/big-lama.pt').resolve()
    if str(lama) not in asset_paths:raise ValueError('LaMa 실행 캐시와 검증 자산 불일치')
    for f in m['files']:read(run/f['path'],f['sha256'],'run_file')
    for a in m['artifacts']:
        if a['kind']=='original':read(run/a['path'],a['sha256'],'original')
    # 서비스 judge/번역은 DB에서 사전·용어집을 공급한다. standalone judge.dict_dir는 사용하지 않는다.
    json.loads(read(run/'expected-references.json',kind='database_reference_snapshot').decode('utf-8'))
    return {'passed':True,'isolated':bool(sys.flags.isolated),'initial_cwd':initial,'effective_cwd':str(Path.cwd()),
            'product_root':str(product),'files_read':len(checked),'files':checked,
            'inactive_config_paths':{'judge.dict_dir':'서비스 경로는 DB 참조 묶음 사용'},'model_calls':0}
