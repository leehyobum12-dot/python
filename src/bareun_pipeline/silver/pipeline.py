# src/bareun_pipeline/silver/pipeline.py
"""
Silver Layer Orchestrator
==========================
Bronze에서 수집된 CertRecord를 정제, 병합, 보강, 분류하여 Gold Layer로 전달할 준비를 합니다.

Flow:
1. Normalize (주소/전화/메뉴 정규화)
2. Merge (dedup_key 기반 병합 + TouristInfo 매칭)
3. Enrich (지오코딩, 가게명 검증, 메뉴 보강 - Async)
4. Classify (7차원 태그 분류 및 avoid_tags 생성)

수정 사항 (v1.1):
- 🆕 asyncio.run() 중첩 크래시 방지 (이벤트 루프 감지 + 스레드 폴백)
- 🆕 분류 단계에서 기존 태그 병합 (덮어쓰기 제거)
- 🆕 enrich() 파라미터 전달 (세부 보강 제어 가능)
- 🆕 __init__.py 노출 준비 (process_silver 진입점)
"""

from __future__ import annotations

import asyncio
import concurrent.futures
from typing import TYPE_CHECKING

from ..domain.avoid_tags import assess_store_name_quality, generate_avoid_tags
from ..observability.logging import get_logger
from .classify import TaxonomyClassifier
from .enrich import SilverEnricher
from .merge import Merger
from .normalize import normalize_records, recover_damaged_names

if TYPE_CHECKING:
    from ..domain.record import CertRecord

logger = get_logger(__name__)

# 병합에 사용할 태그 필드 목록
_TAG_FIELDS = [
    'cuisine_tags',
    'nutrient_tags',
    'cooking_tags',
    'ingredient_tags',
    'regional_tags',
    'allergen_tags',
    'occasion_tags',
]


def _run_async_enrich(
    enricher: SilverEnricher,
    records: list[CertRecord],
    **enrich_kwargs,
) -> list[CertRecord]:
    """
    이벤트 루프 감지 후 비동기 보강 실행.

    - 이벤트 루프가 이미 실행 중이면 별도 스레드에서 실행 (중첩 크래시 방지)
    - 이벤트 루프가 없으면 asyncio.run() 직접 실행
    """
    try:
        asyncio.get_running_loop()
        # 이미 이벤트 루프가 실행 중 → 별도 스레드에서 실행
        logger.debug('silver_enrich_thread_fallback')
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(
                asyncio.run,
                enricher.enrich(records, **enrich_kwargs),
            )
            return future.result()
    except RuntimeError:
        # 이벤트 루프 없음 → asyncio.run() 안전
        return asyncio.run(enricher.enrich(records, **enrich_kwargs))


def process_silver(
    records: list[CertRecord],
    skip_enrich: bool = False,
    verify_store_names: bool = True,
    enrich_menus: bool = True,
    enrich_store_info: bool = True,
    force_geocoding: bool = False,
) -> tuple[list[CertRecord], list[dict]]:
    """
    Silver Layer 전체 파이프라인 실행

    Args:
        records: Bronze에서 로드된 CertRecord 목록
        skip_enrich: True이면 API 비용이 발생하는 보강을 건너뜀
        verify_store_names: 가게명 검증 수행 여부
        enrich_menus: 메뉴 보강 수행 여부
        enrich_store_info: 가게 정보 보강 수행 여부
        force_geocoding: 강제 지오코딩 여부

    Returns:
        (정제된 레코드 목록, 오탐지 차단 사례)
    """
    if not records:
        logger.warning('silver_process_skip_empty')
        return [], []

    logger.info('silver_process_start', count=len(records))

    # Step 1: 정규화 (Normalize)
    records = normalize_records(records)
    recovered = recover_damaged_names(records)
    logger.info('silver_normalize_complete', recovered_names=recovered)

    # Step 2: 병합 (Merge)
    merger = Merger(matching_radius_m=500)
    records, filtered_cases = merger.merge(records)
    logger.info('silver_merge_complete', merged_count=len(records), filtered=len(filtered_cases))

    # Step 3: 보강 (Enrich) - Async
    if not skip_enrich:
        logger.info('silver_enrich_start_async')
        try:
            enricher = SilverEnricher()
            records = _run_async_enrich(
                enricher,
                records,
                verify_store_names=verify_store_names,
                enrich_menus=enrich_menus,
                enrich_store_info=enrich_store_info,
                force_geocoding=force_geocoding,
            )
            logger.info('silver_enrich_complete')
        except Exception as e:
            logger.error('silver_enrich_failed', error=str(e), error_type=type(e).__name__)
            # 보강 실패해도 파이프라인은 계속 진행 (데이터 손실 방지)
    else:
        logger.info('silver_enrich_skipped')

    # Step 4: 분류 및 최종 품질 평가 (Classify & Quality)
    classifier = TaxonomyClassifier()
    for record in records:
        # 7차원 태그 분류
        text = record.main_menu or record.raw_name
        if text:
            tags = classifier.classify(text, record.biz_type or '')
            for field_name in _TAG_FIELDS:
                new_tags = tags.get(field_name, [])
                if new_tags:
                    # 🆕 기존 태그와 병합 (덮어쓰기 방지)
                    existing = getattr(record, field_name, None) or []
                    merged = sorted(set(existing + new_tags))
                    setattr(record, field_name, merged)

        # avoid_tags 재생성
        if record.allergen_tags:
            record.avoid_tags = generate_avoid_tags(
                allergen_tags=record.allergen_tags,
                biz_type=record.biz_type,
                main_menu=record.main_menu,
                menus=record.menus,
            )

        # store_name_quality 최종 평가
        if record.store_name_quality != 'verified':
            record.store_name_quality = assess_store_name_quality(
                record.raw_name, record.province, record.municipality
            )

    logger.info('silver_process_complete', final_count=len(records))
    return records, filtered_cases
