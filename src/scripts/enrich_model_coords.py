"""
모범음식점 좌표 보강 스크립트 (진입점)
====================================
- Silver 계층의 GeocodeService를 호출하여 좌표 보강
- 아키텍처 원칙 준수: Scripts는 진입점만, 비즈니스 로직은 Silver에 위임
- 병렬 처리, 캐시 관리, 이상치 탐지는 silver/enrich/geocode.py에서 담당

위치: scripts/enrich_model_coords.py
사용법: python scripts/enrich_model_coords.py --province 서울특별시
"""

import argparse
import asyncio
import sys
from pathlib import Path

# 프로젝트 루트 추가
PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT / 'src'))

from bareun_pipeline.adapters.model_restaurant import ModelRestaurantAdapter
from bareun_pipeline.silver.enrich.geocode import enrich_coordinates


def main():
    parser = argparse.ArgumentParser(description='모범음식점 좌표 보강')
    parser.add_argument('--province', type=str, default='서울특별시', help='시도명')
    parser.add_argument('--force', action='store_true', help='캐시 무시하고 강제 재지오코딩')
    args = parser.parse_args()

    print('=' * 70)
    print('모범음식점 좌표 보강 (Phase 9-E)')
    print('=' * 70)

    # 1. 모범음식점 수집
    print(f'\n[1] 모범음식점 수집 중... (province={args.province})')
    model_adapter = ModelRestaurantAdapter()
    records = model_adapter.collect(province=args.province)
    print(f'  ✅ 수집 완료: {len(records)}건')

    # 2. 좌표 없는 항목 통계
    no_coords = sum(1 for r in records if not r.has_coordinate())
    print(f'  좌표 없음: {no_coords}건')

    if no_coords == 0 and not args.force:
        print('  ✅ 모든 레코드에 좌표가 있습니다.')
        return

    # 3. Silver 계층 서비스 호출 (위임)
    print('\n[2] 좌표 보강 시작 (Silver 서비스 호출)')
    print('-' * 70)
    print('  📡 Silver/Enrich/GeocodeService로 위임...')
    print('  ✅ 병렬 처리 (asyncio.Semaphore, 3 동시)')
    print('  ✅ 캐시 관리 (200건마다 중간 저장)')
    print('  ✅ 이상치 탐지 (도심/외곽 반경 기반)')
    print()

    # 🆕 Silver 계층의 enrich_coordinates 호출
    enriched_records = asyncio.run(enrich_coordinates(records, force=args.force))

    # 4. 결과 집계
    with_coords = sum(1 for r in enriched_records if r.has_coordinate())
    still_missing = len(enriched_records) - with_coords

    print('\n[3] 보강 완료')
    print('-' * 70)
    print(f'  총 레코드: {len(enriched_records)}건')
    print(f'  좌표 보유: {with_coords}건 ({with_coords / len(enriched_records) * 100:.1f}%)')
    print(f'  좌표 없음: {still_missing}건')

    # 5. 다음 단계 안내
    print('\n' + '=' * 70)
    if still_missing > 0:
        print(f'📌 {still_missing}건은 주소 불명확 또는 API 미응답')
        print('💡 내일 재실행하거나 --force 옵션 사용')
    else:
        print('🎉 모든 좌표 보강이 완료되었습니다!')
    print('=' * 70)


if __name__ == '__main__':
    main()
