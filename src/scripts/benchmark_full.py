"""
Phase 9-C 벤치마크: 전체 소스 통합 매칭률 측정
================================================
- 4개 소스 (model, general, safe, low_sodium) 통합
- 🆕 좌표 보강 단계 추가 (캐시 히트 활용)
- 매칭률, 다중 인증, 변경 감지 측정
"""

import argparse
import asyncio
import sys
from pathlib import Path

# 프로젝트 루트 추가
PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT / 'src'))

from bareun_pipeline.adapters.general_restaurant import GeneralRestaurantAdapter
from bareun_pipeline.adapters.low_sodium import LowSodiumAdapter
from bareun_pipeline.adapters.model_restaurant import ModelRestaurantAdapter
from bareun_pipeline.adapters.safe_restaurant import SafeRestaurantAdapter
from bareun_pipeline.silver.enrich.geocode import enrich_coordinates  # 🆕 추가
from bareun_pipeline.silver.merge import Merger


def main():
    parser = argparse.ArgumentParser(description='Phase 9-C 벤치마크')
    parser.add_argument('--province', type=str, default='서울특별시', help='시도명')
    args = parser.parse_args()

    print('=' * 70)
    print('Phase 9-C: 전체 벤치마크 (좌표 보강 포함)')
    print('=' * 70)

    # ── 1. 데이터 수집 ──
    print(f'\n[1] 데이터 수집 중... (province={args.province})')
    print('-' * 70)

    model_adapter = ModelRestaurantAdapter()
    model_records = model_adapter.collect(province=args.province)
    print(f'  ✅ model_restaurant: {len(model_records)}건')

    general_adapter = GeneralRestaurantAdapter()
    general_records = general_adapter.collect(province=args.province)
    print(f'  ✅ general_restaurant: {len(general_records)}건')

    safe_adapter = SafeRestaurantAdapter()
    safe_records = safe_adapter.collect(province=args.province)
    print(f'  ✅ safe_restaurant: {len(safe_records)}건')

    low_sodium_adapter = LowSodiumAdapter()
    low_sodium_records = low_sodium_adapter.collect(province=args.province)
    print(f'  ✅ low_sodium: {len(low_sodium_records)}건')

    all_records = model_records + general_records + safe_records + low_sodium_records
    print(f'\n  총 수집: {len(all_records)}건')

    # ── 2. 좌표 보강 (🆕 추가) ──
    print('\n[2] 좌표 보강 (캐시 히트 활용)')
    print('-' * 70)

    before_coords = sum(1 for r in all_records if r.has_coordinate())
    print(
        f'  좌표 보유 (보강 전): {before_coords}건 ({before_coords / len(all_records) * 100:.1f}%)'
    )

    # Silver 계층의 지오코딩 서비스 호출
    all_records = asyncio.run(enrich_coordinates(all_records))

    after_coords = sum(1 for r in all_records if r.has_coordinate())
    print(f'  좌표 보유 (보강 후): {after_coords}건 ({after_coords / len(all_records) * 100:.1f}%)')
    print(f'  ✅ 보강 완료: +{after_coords - before_coords}건')

    # ── 3. 병합 ──
    print('\n[3] 병합 시작')
    print('-' * 70)

    merger = Merger()
    merged, filtered_cases = merger.merge(all_records)

    print(f'  병합 결과: {len(merged)}건')
    print(
        f'  중복 제거: {len(all_records) - len(merged)}건 ({(len(all_records) - len(merged)) / len(all_records) * 100:.1f}%)'
    )
    print(f'  🚫 오탐지 차단: {len(filtered_cases)}건')

    # ── 4. 매칭 통계 ──
    print('\n[4] 매칭 통계')
    print('-' * 70)

    # 다중 인증 (2개 이상)
    multi_cert = sum(1 for r in merged if len(r.certs) >= 2)
    print(f'  다중 인증: {multi_cert}건 ({multi_cert / len(merged) * 100:.1f}%)')

    # 위생등급 보유
    with_hygiene = sum(1 for r in merged if r.hygiene_grade)
    print(f'  위생등급 보유: {with_hygiene}건 ({with_hygiene / len(merged) * 100:.1f}%)')

    # 변경 감지
    needs_verify = sum(1 for r in merged if r.store_name_quality == 'needs_verify')
    print(f'  변경 감지: {needs_verify}건 ({needs_verify / len(merged) * 100:.1f}%)')

    # 메뉴 보유
    with_menu = sum(1 for r in merged if r.main_menu or r.menus)
    print(f'  메뉴 보유: {with_menu}건 ({with_menu / len(merged) * 100:.1f}%)')

    # 좌표 보유
    with_coords = sum(1 for r in merged if r.has_coordinate())
    print(f'  좌표 보유: {with_coords}건 ({with_coords / len(merged) * 100:.1f}%)')

    # ── 5. 소스별 분포 ──
    print('\n[5] 소스별 분포')
    print('-' * 70)

    source_counts = {}
    for r in merged:
        source_counts[r.source] = source_counts.get(r.source, 0) + 1

    for source, count in sorted(source_counts.items(), key=lambda x: -x[1]):
        print(f'  {source}: {count}건 ({count / len(merged) * 100:.1f}%)')

    # ── 6. 성능 지표 ──
    print('\n[6] 성능 지표')
    print('-' * 70)
    print('  (수집/좌표 보강/병합 시간 측정 필요)')

    # ── 7. 최종 판정 ──
    print('\n' + '=' * 70)
    if multi_cert >= 50:
        print('✅ 성공: 다중 인증 50건 이상')
    else:
        print('⚠️ 부분 성공: 다중 인증 50건 미만')
    print('=' * 70)


if __name__ == '__main__':
    main()
