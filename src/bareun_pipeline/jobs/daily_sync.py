"""
Bareun Pipeline: 일일 Delta Sync 잡
====================================
- 매일 자정 실행되는 크론잡
- 변경분만 수집 (CHNG_DT 파라미터)
- Delta 지원 어댑터만 실행
- 전체 재수집은 --full 옵션으로 실행

사용법:
    python src/bareun_pipeline/jobs/daily_sync.py --province 서울특별시
    python src/bareun_pipeline/jobs/daily_sync.py --province 서울특별시 --days-back 3
    python src/bareun_pipeline/jobs/daily_sync.py --province 서울특별시 --full

모듈 실행:
    PowerShell:
        $env:PYTHONPATH="src"
        python -m bareun_pipeline.jobs.daily_sync --province 서울특별시
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta
from pathlib import Path

# 직접 실행 시에도 src 패키지를 찾도록 보정
SRC_ROOT = Path(__file__).resolve().parents[2]
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from bareun_pipeline.bronze.collect import BronzeCollector, NationwideResult, ProvinceResult
from bareun_pipeline.observability.logging import get_logger

logger = get_logger(__name__)


def run_daily_sync(
    province: str | None = None,
    days_back: int = 1,
    force_full: bool = False,
    # ✅ 수정: 반환 타입을 실제 TypedDict 유니온으로 명시
) -> ProvinceResult | NationwideResult:
    """일일 Delta Sync 실행.

    Args:
        province: 시도명. None이면 전국.
        days_back: 며칠 전 변경분부터 볼지.
        force_full: True면 전체 재수집.

    Returns:
        BronzeCollector 수집 결과 (ProvinceResult 또는 NationwideResult).
    """
    if force_full:
        chng_dt = None
        sync_mode = 'full'
    else:
        target_date = datetime.now() - timedelta(days=days_back)
        chng_dt = target_date.strftime('%Y%m%d')
        sync_mode = 'delta'

    logger.info(
        'daily_sync_start',
        mode=sync_mode,
        chng_dt=chng_dt or 'all',
        province=province or 'nationwide',
        days_back=days_back,
    )

    collector = BronzeCollector()

    if province:
        result = collector.collect_province(
            province=province,
            force=True,
            chng_dt=chng_dt,
        )
        total_records = result['total_records']
        adapters = result['adapters']
    else:
        result = collector.collect_nationwide(
            force=True,
            chng_dt=chng_dt,
        )
        total_records = result['total_records']
        adapters = {p: r.get('adapters', {}) for p, r in result.get('provinces', {}).items()}

    logger.info(
        'daily_sync_complete',
        mode=sync_mode,
        chng_dt=chng_dt or 'all',
        province=province or 'nationwide',
        total_records=total_records,
    )

    print()
    print('=' * 70)
    print('✅ 일일 Delta Sync 완료')
    print('=' * 70)
    print(f'  모드: {sync_mode}')
    print(f"  변경일자: {chng_dt or '전체'}")
    print(f"  시도: {province or '전국'}")
    print(f'  수집 건수: {total_records:,}건')
    print('-' * 70)

    if province and isinstance(adapters, dict):
        for adapter_name, adapter_result in adapters.items():
            status = adapter_result.get('status')
            count = adapter_result.get('records', 0)
            print(f'  - {adapter_name}: {count:,}건 ({status})')

    print('=' * 70)

    return result


def main() -> None:
    parser = argparse.ArgumentParser(description='Bareun 일일 Delta Sync')
    parser.add_argument('--province', type=str, default=None, help='시도명. 예: 서울특별시')
    parser.add_argument('--days-back', type=int, default=1, help='며칠 전부터 수집할지')
    parser.add_argument('--full', action='store_true', help='전체 재수집')
    args = parser.parse_args()

    try:
        run_daily_sync(
            province=args.province,
            days_back=args.days_back,
            force_full=args.full,
        )
        sys.exit(0)
    except Exception as e:
        logger.error(
            'daily_sync_failed',
            error=str(e),
            error_type=type(e).__name__,
            exc_info=True,
        )
        sys.exit(1)


if __name__ == '__main__':
    main()
