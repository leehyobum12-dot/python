# """
# 메뉴 Enrichment 파이프라인 — Prefect 워크플로우 (v4.0)
# ========================================================
# - 매일 새벽 1시 실행 (쿼터 리셋 후)
# - menu_missing 레코드만 NER+LLM enrich

# Prefect Server 실행 필요 (별도 터미널):
#     prefect server start

# 데몬 모드 실행:
#     python flows/menu_enrich_flow.py

# 주의:
# - Prefect 3.8.1은 timezone 파라미터 미지원 → UTC 기준 크론 표현
# - KST 01:00 = UTC 16:00 (전날)
# """
# from __future__ import annotations

# import asyncio
# import gzip
# import json
# import os
# import sys
# from pathlib import Path
# from typing import Any, Dict, TypedDict

# # 경로 설정
# FLOW_DIR = os.path.dirname(os.path.abspath(__file__))
# ROOT_DIR = os.path.dirname(FLOW_DIR)
# SRC_DIR = os.path.join(ROOT_DIR, 'src')

# if SRC_DIR not in sys.path:
#     sys.path.insert(0, SRC_DIR)

# from prefect import flow, task

# from bareun_pipeline.domain.record import CertRecord
# from bareun_pipeline.observability.logging import get_logger
# from bareun_pipeline.settings import get_settings
# from bareun_pipeline.silver.menu_extract import MenuExtractor


# logger = get_logger(__name__)


# class EnrichResult(TypedDict):
#     """Enrichment 결과"""
#     status: str
#     processed: int
#     errors: int


# def _load_candidate_records() -> list[CertRecord]:
#     settings = get_settings()
#     raw_root = Path(settings.raw_dir)
#     if not raw_root.exists():
#         return []

#     records: list[CertRecord] = []
#     for source_dir in sorted(raw_root.iterdir()):
#         if not source_dir.is_dir():
#             continue
#         for file_path in sorted(source_dir.glob('*.jsonl*')):
#             opener = gzip.open if file_path.suffix == '.gz' else open
#             try:
#                 with opener(file_path, 'rt', encoding='utf-8') as handle:
#                     for line in handle:
#                         if not line.strip():
#                             continue
#                         try:
#                             row = json.loads(line)
#                         except json.JSONDecodeError:
#                             continue
#                         if not isinstance(row, dict):
#                             continue
#                         name = row.get('raw_name') or row.get('store_name') or row.get('name') or ''
#                         address = row.get('raw_address') or row.get('address') or row.get('addr') or ''
#                         if not name or not address:
#                             continue
#                         records.append(
#                             CertRecord(
#                                 source=row.get('source') or source_dir.name,
#                                 cert_type=row.get('cert_type') or source_dir.name,
#                                 raw_name=name,
#                                 raw_address=address,
#                                 province=row.get('province'),
#                                 municipality=row.get('municipality'),
#                                 emd=row.get('emd'),
#                                 road_name=row.get('road_name') or row.get('address_road'),
#                                 lot_num=row.get('lot_num') or row.get('address_lotnum'),
#                                 phone=row.get('phone'),
#                                 biz_type=row.get('biz_type'),
#                                 main_menu=row.get('main_menu'),
#                                 main_menu_source=row.get('main_menu_source') or 'public_api',
#                                 menus=row.get('menus') or [],
#                                 menus_source=row.get('menus_source'),
#                                 certs=row.get('certs') or [],
#                                 designated_at=row.get('designated_at'),
#                                 data_source=row.get('data_source') or source_dir.name,
#                                 raw=row,
#                             )
#                         )
#             except OSError:
#                 continue
#     return records


# def _filter_enrichment_candidates(records: list[CertRecord]) -> list[CertRecord]:
#     """메뉴가 비어 있거나 대표 메뉴가 없는 레코드만 대상으로 제한한다."""
#     candidates: list[CertRecord] = []
#     for record in records:
#         if not record.raw_name or not record.raw_address:
#             continue
#         if record.main_menu and str(record.main_menu).strip():
#             continue
#         menu_values = [m for m in (record.menus or []) if isinstance(m, str) and m.strip()]
#         if menu_values:
#             continue
#         candidates.append(record)
#     return candidates


# @task(name='run-menu-enrichment')
# def run_enrichment_task() -> EnrichResult:
#     """메뉴 enrichment 실행"""
#     records = _filter_enrichment_candidates(_load_candidate_records())
#     if not records:
#         logger.info('menu_enrichment_skipped_empty_dataset')
#         return {'status': 'skipped', 'processed': 0, 'errors': 0}

#     extractor = MenuExtractor()
#     enriched = asyncio.run(extractor.extract_for_records(records))
#     processed = sum(1 for record in enriched if record.main_menu and str(record.main_menu).strip())
#     logger.info('menu_enrichment_complete', processed=processed)
#     return {'status': 'ok', 'processed': processed, 'errors': 0}


# @flow(name='menu-enrich-daily', log_prints=True)
# def menu_enrich_flow() -> None:
#     """매일 쿼터 리셋 후 이어서 enrichment"""
#     result = run_enrichment_task()
#     logger.info('menu_enrichment_complete', result=result)


# if __name__ == '__main__':
#     # 매일 새벽 1시 (KST)
#     # UTC 16:00 = KST 다음날 01:00
#     menu_enrich_flow.serve(
#         name='menu-enrich-daily-daemon',
#         cron='0 16 * * *',  # UTC 기준
#     )