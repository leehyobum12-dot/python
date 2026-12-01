# ==============================================================================
# 파일: src/bareun_pipeline/adapters/food_safety/adapter.py
# v3: 동시성 버그 수정 및 Bronze 아카이빙 누락 방지
# ==============================================================================
from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import ClassVar

from ...domain.record import CertRecord
from ...observability.logging import get_logger
from ..base import BaseAdapter
from .client import FoodSafetyClient
from .mapper import map_to_cert_records

logger = get_logger(__name__)


class FoodSafetyAdapter(BaseAdapter):
    """
    식품안심업소(위생등급) 어댑터

    멀티 벤더 페일오버 전략:
    1순위: data.go.kr 미러
    2순위: 식약처 원본 (MFDS)
    3순위: 로컬 원본 리플레이 (Bronze Layer)

    v3 변경 (동시성 핫픽스):
    - _execute_vendor() 내부의 self.raw_rows.extend() 제거 (워커 스레드 경쟁 상태 해결)
    - collect() 메인 스레드에서 raw_rows 할당 (datago 벤더 승리 시 Bronze 누락 방지)
    """

    source = 'food_safety'
    cert_type = 'food_safety'
    quota_provider = None

    pii_fields: ClassVar[set[str]] = {'PRSDNT_NM', 'WRKR_REG_NO'}
    MAX_CONSECUTIVE_FAILURES = 5

    def __init__(self, snapshot_first: bool = False):
        super().__init__()
        self.client = FoodSafetyClient(
            settings=self.settings,
            api_caller=self._safe_request,
        )
        self.snapshot_first = snapshot_first

    def collect(
        self,
        province: str | None = None,
        chng_dt: str | None = None,
    ) -> list[CertRecord]:
        """데이터 수집 (BaseAdapter 시그니처 준수)"""
        if not self.settings.foodsafety_korea_key and not self.settings.data_go_kr_key:
            logger.warning('food_safety_skip_no_api_key')
            return []

        logger.info(
            'food_safety_collect_start',
            province=province,
            chng_dt=chng_dt or 'all',
        )

        # 1. 스냅샷 모드 (로컬 리플레이 우선)
        if self.snapshot_first and province and not chng_dt:
            records = self._replay_from_raw(province)
            if records:
                logger.info(
                    'food_safety_snapshot_loaded',
                    count=len(records),
                    province=province,
                )
                return records

        # 2. 벤더 전략 수립
        strategies: list[tuple[str, str | None]] = []

        if not chng_dt:
            env_url = os.getenv('FOOD_SAFETY_DATAGO_URL', '').strip()
            if self.client.datago_key and env_url:
                strategies.append(('datago', env_url))

        if self.client.mfds_key:
            strategies.append(('mfds', None))

        if not strategies:
            logger.error('food_safety_no_strategies_available')
            return []

        # 3. 벤더 간 경쟁 (Race) 실행
        logger.info(
            'food_safety_vendor_race_start',
            vendors=[s[0] for s in strategies],
        )

        with ThreadPoolExecutor(max_workers=len(strategies)) as executor:
            futures = {
                executor.submit(self._execute_vendor, kind, url, province, chng_dt): kind
                for kind, url in strategies
            }

            for future in as_completed(futures):
                vendor_kind = futures[future]
                try:
                    rows = future.result()
                    if rows:
                        # ✅ v3 핵심 수정: 메인 스레드에서 raw_rows 할당
                        # 1. 워커 스레드 경쟁 상태(Race Condition) 원천 차단
                        # 2. datago 벤더가 승리했을 때 Bronze 아카이빙이 0건이 되던 버그 수정
                        self.raw_rows.extend(rows)

                        records = map_to_cert_records(rows, province, self.source, self.cert_type)
                        logger.info(
                            'food_safety_vendor_success',
                            vendor=vendor_kind,
                            count=len(records),
                            raw_count=len(rows),
                            chng_dt=chng_dt or 'all',
                        )
                        # 나머지 벤더 취소 (Best-Effort)
                        for f in futures:
                            if not f.done():
                                f.cancel()
                        return records

                except Exception as e:
                    logger.error(
                        'food_safety_vendor_failed',
                        vendor=vendor_kind,
                        error=str(e),
                        error_type=type(e).__name__,
                    )

        # 4. 모든 벤더 실패 시 로컬 리플레이 (Fallback)
        if not chng_dt:
            logger.warning('food_safety_all_vendors_failed_trying_replay')
            records = self._replay_from_raw(province)
            if records:
                logger.info(
                    'food_safety_replay_success',
                    count=len(records),
                )
                return records

        logger.error(
            'food_safety_all_failed',
            chng_dt=chng_dt or 'all',
        )
        return []

    def _execute_vendor(
        self,
        kind: str,
        url: str | None,
        province: str | None,
        chng_dt: str | None = None,
    ) -> list[dict]:
        """벤더별 수집 실행 (순수 데이터 반환, 상태 변이 없음)"""
        if kind == 'datago' and url:
            return self.client.fetch_datago(url)

        if kind == 'mfds':
            # ✅ v3 수정: self.raw_rows.extend() 제거 (메인 스레드로 위임)
            return self.client.fetch_mfds(province=province, chng_dt=chng_dt)

        return []

    def _replay_from_raw(self, province: str | None) -> list[CertRecord]:
        """로컬 원본 파일(Bronze)에서 리플레이"""
        try:
            from ...bronze.raw_archiver import RawArchiver

            archiver = RawArchiver()
            rows = archiver.load_latest(self.source, province or 'nationwide')
            if not rows:
                return []
            return map_to_cert_records(rows, province, self.source, self.cert_type)
        except Exception as e:
            logger.error('food_safety_replay_error', error=str(e))
            return []

    @classmethod
    def map_to_cert_records(cls, rows: list[dict], province: str | None = None) -> list[CertRecord]:
        """Bronze 원본 데이터를 CertRecord로 변환 (리플레이용)"""
        records = []
        for item in rows:
            if not isinstance(item, dict):
                continue
            use_yn = (item.get('RELAX_USE_YN') or '').strip()
            cancel_dt = (item.get('RELAX_RSTRNT_CNCL_DT') or '').strip()

            record = CertRecord(
                source=cls.source,
                cert_type=cls.cert_type,
                raw_name=(item.get('RELAX_RSTRNT_NM') or '').strip(),
                raw_address=(item.get('RELAX_ADD1') or '').strip(),
                province=(item.get('RELAX_SI_NM') or '').strip(),
                municipality=(item.get('RELAX_SIDO_NM') or '').strip(),
                phone=(item.get('RELAX_RSTRNT_TEL') or '').strip(),
                biz_type=(item.get('RELAX_GUBUN_DETAIL') or '').strip(),
                designated_at=(item.get('RELAX_RSTRNT_REG_DT') or '').strip(),
                cancelled_at=cancel_dt or None,
                is_active=(use_yn == 'Y' and not cancel_dt),
                raw=item,
            )
            if record.is_valid():
                records.append(record)
        return records
