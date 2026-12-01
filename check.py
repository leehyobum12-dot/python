import gzip
import json
from pathlib import Path

paths = sorted(Path('data/raw/general_restaurant').glob('제주*.jsonl.gz'))
if not paths:
    print('파일을 찾을 수 없습니다.')
else:
    path = paths[0]
    print(f'확인 중인 파일: {path}\n')

    with gzip.open(path, 'rt', encoding='utf-8') as f:
        for i, line in enumerate(f):
            if i >= 5:
                break
            row = json.loads(line)
            name = row.get('BPLC_NM', '')
            road = row.get('ROAD_NM_ADDR', '')
            lot = row.get('LOTNO_ADDR', '')

            print(f'[{i}] name: {name}')
            print(f'    ROAD_NM_ADDR: {road}')
            print(f'    LOTNO_ADDR:   {lot}')
            print()
