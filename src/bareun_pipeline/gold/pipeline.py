# src/bareun_pipeline/gold/pipeline.py
"""
Gold Layer: 경량 파이프라인 오케스트레이터 (v2.1)
==================================================
Silver에서 전달된 CertRecord를 GoldRestaurant으로 변환하고,
선택적으로 파일 출력 및 Supabase 적재를 수행합니다.

Flow:
1. Transform (CertRecord → GoldRestaurant)
2. Export (선택적: NDJSON/CSV)
3. Load (선택적: Supabase bulk_upsert)

수정 사항 (v2.1):
- export_paths 타입을 dict[str, str | None]으로 수정 (Pyright 오류 해결)
  (ExportResult의 ndjson_path/csv_path가 str | None이므로)

위치: src/bareun_pipeline/gold/pipeline.py
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

from ..domain.dedup import generate_dedup_key
from ..observability.logging import get_logger
from .export import GoldExporter
from .repository import SupabaseLoader
from .transform import GoldTransformer

if TYPE_CHECKING:
    from ..domain.record import CertRecord

logger = get_logger(__name__)


def process_gold(
    records: list[CertRecord],
    *,
    skip_export: bool = False,
    export_format: str = 'dual',
    load_to_db: bool = True,
    run_analyze: bool = True,
    filename_base: str | None = None,
    loader: SupabaseLoader | None = None,
) -> dict[str, Any]:
    """
    Gold Layer 전체 파이프라인 실행

    순서:
        1. 변환 (transform): CertRecord → GoldRestaurant
        2. 내보내기 (export): NDJSON + CSV (선택)
        3. 적재 (load): Supabase bulk_upsert (선택)

    Args:
        records: Silver에서 전달된 CertRecord 목록
        skip_export: True이면 파일 출력 건너뜀
        export_format: 'ndjson' | 'csv' | 'dual' (skip_export=False일 때만)
        load_to_db: True이면 Supabase에 적재
        run_analyze: 적재 후 ANALYZE 실행 여부
        filename_base: export 파일명 기본값 (None이면 자동 생성)

    Returns:
        {
            'transformed_count': int,
            'rejected_count': int,
            'export_paths': dict | None,
            'loaded_count': int,
            'elapsed_seconds': float,
        }
    """
    start = time.monotonic()

    if not records:
        logger.warning('gold_pipeline_skip_empty')
        return {
            'transformed_count': 0,
            'rejected_count': 0,
            'export_paths': None,
            'loaded_count': 0,
            'elapsed_seconds': 0.0,
        }

    logger.info('gold_pipeline_start', count=len(records))

    # ── Step 0: dedup_key 확정 (transform 과 load 가 같은 키를 쓰도록 원본에 기록) ──
    for record in records:
        if not record.dedup_key:
            record.dedup_key = (
                generate_dedup_key(
                    raw_name=record.raw_name,
                    raw_address=record.raw_address,
                    phone=record.phone,
                    detail_address=record.lot_num or record.road_name,
                )
                or None
            )

    # ── Step 1: Transform ──
    transformer = GoldTransformer()
    gold_records = transformer.transform(records)

    # load 는 CertRecord 전용(mapper.to_db_rows) → 검증을 통과한 원본 레코드를 넘긴다
    valid_keys = {g.dedup_key for g in gold_records}
    load_records = [r for r in records if r.dedup_key and r.dedup_key in valid_keys]

    transformed_count = len(gold_records)
    rejected_count = len(records) - transformed_count

    logger.info(
        'gold_transform_complete',
        transformed=transformed_count,
        rejected=rejected_count,
    )

    if not gold_records:
        logger.error('gold_pipeline_abort_no_valid_records')
        return {
            'transformed_count': 0,
            'rejected_count': rejected_count,
            'export_paths': None,
            'loaded_count': 0,
            'elapsed_seconds': time.monotonic() - start,
        }

    # ── Step 2: Export (선택적) ──
    # 🆕 타입 수정: ExportResult의 경로가 str | None이므로 dict 값도 str | None 허용
    export_paths: dict[str, str | None] | None = None
    if not skip_export:
        try:
            exporter = GoldExporter()
            fmt = (export_format or 'dual').lower()

            if fmt == 'dual':
                result = exporter.export_dual(gold_records, filename_base=filename_base)
                export_paths = {
                    'ndjson': result['ndjson_path'],  # str | None
                    'csv': result['csv_path'],  # str | None
                }
            elif fmt == 'ndjson':
                path = exporter.export_ndjson(gold_records, filename=filename_base)
                export_paths = {'ndjson': path}
            elif fmt == 'csv':
                path = exporter.export_csv(gold_records, filename=filename_base)
                export_paths = {'csv': path}
            else:
                logger.warning('gold_pipeline_unknown_export_format', format=fmt)

            logger.info(
                'gold_export_complete',
                format=fmt,
                paths=export_paths,
            )
        except Exception as e:
            logger.error(
                'gold_export_failed',
                error=str(e),
                error_type=type(e).__name__,
            )
            # Export 실패해도 Load는 계속 진행

    # ── Step 3: Load (선택적) ──
    loaded_count = 0
    if load_to_db:
        try:
            loader = loader or SupabaseLoader()
            loaded_count = loader.load_batch(load_records, run_analyze=run_analyze)
            logger.info(
                'gold_load_complete',
                loaded=loaded_count,
                total=transformed_count,
            )
        except Exception as e:
            logger.error(
                'gold_load_failed',
                error=str(e),
                error_type=type(e).__name__,
                exc_info=True,
            )
            # Load 실패는 치명적이지만 파이프라인은 종료

    # ── 최종 통계 ──
    elapsed = time.monotonic() - start

    logger.info(
        'gold_pipeline_complete',
        input_count=len(records),
        transformed=transformed_count,
        rejected=rejected_count,
        loaded=loaded_count,
        elapsed_seconds=round(elapsed, 2),
    )

    return {
        'transformed_count': transformed_count,
        'rejected_count': rejected_count,
        'export_paths': export_paths,
        'loaded_count': loaded_count,
        'elapsed_seconds': elapsed,
    }
