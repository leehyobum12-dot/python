"""
Bareun Pipeline: 품질 감사 진입점 (Phase 10 Bronze 연동)
========================================================
- BronzeCollector로 자동 원본 보존
- 🆕 BronzeCollector 결과 직접 사용 (재수집 방지)
- 품질 감사 + Bronze 아카이빙 동시 수행
"""

import argparse
import asyncio
import sys
import time
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(PROJECT_ROOT / 'src'))

from bareun_pipeline.bronze.collect import BronzeCollector
from bareun_pipeline.silver.audit.analyzer import QualityAuditor
from bareun_pipeline.silver.enrich.geocode import enrich_coordinates
from bareun_pipeline.silver.merge import Merger

REPORTS_DIR = PROJECT_ROOT / 'data' / 'reports'


def collect_and_archive(province: str, force: bool = False) -> list:
    """BronzeCollector로 수집 + 자동 아카이빙 (재수집 방지)

    🆕 BronzeCollector가 records를 반환하므로 재수집 불필요
    """
    print(f'\n[1] Bronze 수집 + 아카이빙 (province={province})')
    print('-' * 70)

    collector = BronzeCollector()
    result = collector.collect_province(province, force=force)

    if result['skipped']:
        print('  ⏸️  체크포인트로 스킵됨')
        print(f"  💾 Bronze 원본에서 로드: {result['total_records']:,}건")

        # 🆕 BronzeCollector가 이미 records를 반환
        return result['records']

    print(f"  ✅ 총 수집: {result['total_records']:,}건")
    for adapter_name, adapter_result in result['adapters'].items():
        print(
            f"    - {adapter_name}: {adapter_result['records']:,}건 (raw: {adapter_result['raw_rows']:,}건)"
        )

    # 🆕 BronzeCollector가 이미 records를 반환
    return result['records']


def print_summary_console(report) -> None:
    """콘솔에 핵심 요약 출력"""
    print('\n' + '=' * 70)
    print('🔍 품질 감사 핵심 요약')
    print('=' * 70)

    print('\n📊 1. 상태 분포')
    print(
        f'  🟢 검증 완료:  {report.verified_count:,}건 ({report.verified_count / report.sample_size * 100:.1f}%)'
    )
    print(f'  🟡 검증 필요:  {report.sample_size - report.verified_count:,}건')
    print(f'  🔴 폐업:       {report.closed_count:,}건')
    print(f'  🆕 신규 등록:  {report.newly_added:,}건')
    print(f'  🔄 업데이트:   {report.updated_records:,}건')
    print(f'  🏆 다중 인증:  {report.multi_cert_count:,}건')

    print('\n📋 2. 주요 필드 채움률')
    key_fields = [
        ('raw_name', '이름'),
        ('raw_address', '주소'),
        ('phone', '전화번호'),
        ('lat', '좌표 (lat)'),
        ('main_menu', '대표 메뉴'),
        ('menus', '메뉴 배열'),
        ('hygiene_grade', '위생등급'),
    ]
    for fld, label in key_fields:
        cov = report.field_coverage[fld]
        grade_icon = (
            '🟢' if cov.rate >= 95 else '🟡' if cov.rate >= 80 else '🟠' if cov.rate >= 50 else '🔴'
        )
        print(f'  {grade_icon} {label:<12}: {cov.rate:5.1f}% ({cov.filled:,}/{cov.total:,})')

    print('\n🍽️  3. 메뉴 소스 분포 (TOP 5)')
    sorted_sources = sorted(report.menu_source_dist.items(), key=lambda x: -x[1])[:5]
    for src, count in sorted_sources:
        print(f'  • {src:<15}: {count:,}건')

    print('\n🏷️  4. 인증 타입 분포')
    for cert, count in sorted(report.cert_distribution.items(), key=lambda x: -x[1])[:5]:
        print(f'  • {cert:<25}: {count:,}건')

    print('\n🚫 5. 오탐지 차단 사례')
    print(f'  • 총 차단: {report.filtered_total_count:,}건')
    if report.filtered_cases:
        print('  • 샘플 (최대 5건):')
        for case in report.filtered_cases[:5]:
            primary = case.get('primary_name', '')[:12]
            general = case.get('general_name', '')[:12]
            dist = case.get('distance_m', 0)
            ftype = case.get('filter_type', '')
            print(f'    - {primary} ↔ {general}: {dist:,.0f}m ({ftype})')

    print('\n' + '=' * 70)


def main():
    parser = argparse.ArgumentParser(description='Bareun Pipeline 품질 감사 (Phase 10)')
    parser.add_argument('--province', type=str, default='서울특별시', help='시도명')
    parser.add_argument('--sample', type=int, default=1000, help='샘플 크기')
    parser.add_argument('--seed', type=int, default=42, help='랜덤 시드')
    parser.add_argument('--skip-geocode', action='store_true', help='좌표 보강 생략')
    parser.add_argument('--force', action='store_true', help='체크포인트 무시하고 강제 수집')
    args = parser.parse_args()

    print('=' * 70)
    print('Bareun Pipeline 품질 감사 (Phase 10: Bronze 연동)')
    print('=' * 70)
    print(f'  시도: {args.province}')
    print(f'  샘플: {args.sample:,}건 (seed={args.seed})')
    print(f"  시각: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print(f'  강제 수집: {args.force}')

    start_time = time.time()

    # 1. Bronze 수집 + 아카이빙 (자동)
    records = collect_and_archive(args.province, force=args.force)

    if not records:
        print('\n❌ 수집된 데이터가 없습니다.')
        return

    # 2. 좌표 보강
    if not args.skip_geocode:
        print('\n[2] 좌표 보강 (캐시 히트 활용)')
        print('-' * 70)
        records = asyncio.run(enrich_coordinates(records))
        coords = sum(1 for r in records if r.has_coordinate())
        print(f'  ✅ 좌표 보유: {coords:,}건 ({coords / len(records) * 100:.1f}%)')
    else:
        print('\n[2] 좌표 보강 생략 (--skip-geocode)')

    # 3. 병합
    print('\n[3] 병합 (Silver Merger)')
    print('-' * 70)
    merger = Merger()
    merged, filtered_cases = merger.merge(records)
    print(f'  ✅ 병합 완료: {len(records):,}건 → {len(merged):,}건')
    print(f'  📉 중복 제거: {len(records) - len(merged):,}건')
    print(f'  🚫 오탐지 차단: {len(filtered_cases):,}건')

    # 4. 품질 감사
    print(f'\n[4] 품질 감사 (샘플 {args.sample:,}건)')
    print('-' * 70)
    auditor = QualityAuditor(seed=args.seed)
    report = auditor.audit(
        merged,
        sample_size=args.sample,
        filtered_cases=filtered_cases,
    )
    markdown = auditor.render_markdown(report)

    # 5. 리포트 저장
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    report_file = REPORTS_DIR / f'quality_audit_{timestamp}.md'

    with open(report_file, 'w', encoding='utf-8') as f:
        f.write(markdown)

    print(f'  ✅ 마크다운 리포트 저장: {report_file}')

    # 6. 콘솔 요약
    print_summary_console(report)

    elapsed = time.time() - start_time
    print(f'⏱️  총 소요 시간: {elapsed:.1f}초')
    print(f'📄 상세 리포트: {report_file}')
    print('💾 Bronze 원본: data/raw/ 폴더에 자동 저장됨')
    print('=' * 70)


if __name__ == '__main__':
    main()
