# src/bareun_pipeline/jobs/menu_enrich.py
"""
Bareun Pipeline: 메뉴 보강 잡 (Menu Enrichment Job)
====================================================
- 경량 크론잡 기반 메뉴 보강 오케스트레이션 (Option A: Prefect 제거)
- 시스템 크론(Windows Task Scheduler / Linux cron)으로 매일 새벽 1시 실행 권장
- 향후 NLP/LLM 파이프라인(silver/menu_extract.py) 연동을 위한 확장 가능한 구조

실행 방법:
    python -m bareun_pipeline.jobs.menu_enrich --province 제주특별자치도
    python -m bareun_pipeline.jobs.menu_enrich --use-nlp  # Phase 4 활성화 시
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# 직접 실행 시에도 src 패키지를 찾도록 보정
SRC_ROOT = Path(__file__).resolve().parents[2]
if str(SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(SRC_ROOT))

from bareun_pipeline.observability.logging import get_logger

logger = get_logger(__name__)


def run_menu_enrich(province: str | None = None, use_nlp: bool = False) -> dict[str, int]:
    """
    메뉴 보강 잡 실행

    Args:
        province: 시도명 (None이면 전국)
        use_nlp: NLP/LLM 파이프라인 사용 여부 (기본 False, 향후 활성화)

    Returns:
        처리 결과 통계
    """
    logger.info(
        'menu_enrich_job_start',
        province=province or 'nationwide',
        use_nlp=use_nlp,
    )

    processed_count = 0
    enriched_count = 0
    error_count = 0

    try:
        # ── Phase 4-A/B 구현 시 아래 로직 활성화 ──
        # 1. 타겟 레코드 조회 (예: menus가 비어있는 레코드)
        # 2. 추출 파이프라인 실행 (silver/enrich/menu.py 또는 silver/menu_extract.py)
        # 3. 결과 업데이트 (Supabase RPC 또는 Gold Layer 재적재)

        logger.info(
            'menu_enrich_job_placeholder',
            message='NLP 파이프라인 연동 대기 중 (Phase 4)',
            note='현재는 구조적 뼈대만 제공하여 아키텍처 일관성 유지',
        )

    except Exception as e:
        logger.error(
            'menu_enrich_job_failed',
            error=str(e),
            error_type=type(e).__name__,
            exc_info=True,
        )
        error_count += 1

    result = {
        'processed': processed_count,
        'enriched': enriched_count,
        'errors': error_count,
    }

    logger.info(
        'menu_enrich_job_complete',
        result=result,
    )
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description='Bareun 메뉴 보강 잡 (경량 크론용)')
    parser.add_argument('--province', type=str, default=None, help='시도명 (예: 제주특별자치도)')
    parser.add_argument('--use-nlp', action='store_true', help='NLP/LLM 파이프라인 사용 (Phase 4)')
    args = parser.parse_args()

    try:
        run_menu_enrich(province=args.province, use_nlp=args.use_nlp)
        sys.exit(0)
    except Exception as e:
        logger.error(
            'menu_enrich_job_fatal',
            error=str(e),
            error_type=type(e).__name__,
            exc_info=True,
        )
        sys.exit(1)


if __name__ == '__main__':
    main()
