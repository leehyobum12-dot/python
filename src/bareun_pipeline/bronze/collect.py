"""
Bronze Layer: Collection Orchestration
======================================
- 어댑터 병렬 수집 (ThreadPoolExecutor)
- 시도별 체크포인트 관리 (CheckpointManager)
- 구조화 로깅 (run_id, province 컨텍스트)
- 원본 데이터 보존 (RawArchiver 연동)
- 🆕 ProvinceResult에 records 포함 (재수집 방지)

리팩토링 사항 (Autofix):
- 하드코딩된 어댑터 목록 제거 → adapters.get_all_adapters() 동적 로드 (누락 어댑터 자동 포함)
- 메모리 누수 방지 (raw_rows 명시적 초기화)
- Broad Exception 핸들링 구체화 및 exc_info=True로 스택 트레이스 보존
- ✅ 메서드 정의 순서 재배치 (forward reference 해결)
"""

from __future__ import annotations

import inspect
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import TYPE_CHECKING, TypedDict

from ..adapters import get_all_adapters
from ..io.checkpoint import CheckpointManager
from ..observability.logging import get_logger
from ..observability.quota import QuotaManager
from ..settings import get_settings
from .raw_archiver import RawArchiver

if TYPE_CHECKING:
    from ..adapters.base import BaseAdapter
    from ..domain.record import CertRecord

logger = get_logger(__name__)


# ═══════════════════════════════════════════════════════════
# 결과 타입정의 (TypedDict)
# ═══════════════════════════════════════════════════════════


class AdapterResult(TypedDict):
    """어댑터별 수집 결과"""

    records: int
    raw_rows: int
    status: str
    error: str | None


class ProvinceResult(TypedDict):
    """시도별 수집 결과"""

    province: str
    run_id: str
    batch_id: str
    adapters: dict[str, AdapterResult]
    total_records: int
    skipped: bool
    records: list[CertRecord]


class NationwideResult(TypedDict):
    """전국 수집 결과"""

    run_id: str
    provinces: dict[str, ProvinceResult]
    total_records: int
    completed: int
    skipped: int
    failed: int


class BronzeCollector:
    """
    Bronze Layer 수집 오케스트레이터

    사용법:
        collector = BronzeCollector()
        results = collector.collect_province('제주특별자치도')
        results = collector.collect_nationwide()
    """

    MAX_ADAPTER_WORKERS = 4

    def __init__(self):
        self.settings = get_settings()
        self.checkpoint = CheckpointManager(self.settings.checkpoint_dir)
        self.archiver = RawArchiver()
        self.quota = QuotaManager.get_instance()

    # ─────────────────────────────────────────────────────────────
    # Private Helper Methods (먼저 정의)
    # ─────────────────────────────────────────────────────────────

    def _collect_one_adapter(
        self,
        adapter_cls: type[BaseAdapter],
        province: str,
        batch_id: str,
        chng_dt: str | None = None,
    ) -> tuple[AdapterResult, list[CertRecord]]:
        """단일 어댑터 수집.

        Delta 모드에서는 chng_dt를 지원하는 어댑터만 실행한다.
        지원하지 않는 어댑터는 전체 재수집 방지를 위해 스킵한다.
        """
        adapter_name = adapter_cls.__name__

        try:
            adapter = adapter_cls()
            source_name = getattr(adapter, 'source', getattr(adapter_cls, 'source', adapter_name))

            collect_fn = adapter.collect
            supports_chng_dt = False

            try:
                sig = inspect.signature(collect_fn)
                supports_chng_dt = 'chng_dt' in sig.parameters
            except (TypeError, ValueError):
                supports_chng_dt = False

            # 핵심: Delta 모드인데 지원하지 않는 어댑터는 스킵
            if chng_dt and not supports_chng_dt:
                logger.info(
                    'adapter_skipped_delta_unsupported',
                    adapter=adapter_name,
                    source=source_name,
                    province=province,
                    chng_dt=chng_dt,
                )
                return (
                    {
                        'records': 0,
                        'raw_rows': 0,
                        'status': 'skipped_delta_unsupported',
                        'error': None,
                    },
                    [],
                )

            if chng_dt and supports_chng_dt:
                records = collect_fn(province=province, chng_dt=chng_dt)
            else:
                records = collect_fn(province=province)

            raw_count = len(getattr(adapter, 'raw_rows', []))

            if raw_count > 0:
                self.archiver.archive(
                    source=source_name,
                    province=province,
                    rows=adapter.raw_rows,
                    batch_id=batch_id,
                )

                if hasattr(adapter, '_clear_raw_rows'):
                    adapter._clear_raw_rows()
                else:
                    adapter.raw_rows = []

            return (
                {
                    'records': len(records),
                    'raw_rows': raw_count,
                    'status': 'success',
                    'error': None,
                },
                records,
            )

        except Exception as e:
            logger.error(
                'adapter_failed',
                adapter=adapter_name,
                province=province,
                chng_dt=chng_dt,
                error=str(e),
                error_type=type(e).__name__,
                exc_info=True,
            )
            return (
                {
                    'records': 0,
                    'raw_rows': 0,
                    'status': 'failed',
                    'error': f'{type(e).__name__}: {e!s}',
                },
                [],
            )

    def _load_from_bronze(self, province: str) -> list[CertRecord]:
        """Bronze에서 원본 로드 후 CertRecord로 변환"""
        records = []
        for adapter_cls in get_all_adapters():
            adapter = adapter_cls()
            source_name = getattr(adapter, 'source', adapter_cls.__name__)

            raw_rows = self.archiver.load_latest(source_name, province)
            if raw_rows:
                try:
                    # ✅ 모든 어댑터에 map_to_cert_records가 있으므로 바로 호출
                    if hasattr(adapter, 'map_to_cert_records'):
                        adapter_records = adapter.map_to_cert_records(raw_rows, province)
                    else:
                        # 만약을 위한 폴백 (이제 거의 실행되지 않음)
                        logger.warning(
                            'bronze_load_fallback_to_collect', adapter=adapter_cls.__name__
                        )
                        adapter_records = adapter.collect(province=province)

                    records.extend(adapter_records)
                    logger.info('bronze_loaded', source=source_name, count=len(adapter_records))
                except Exception as e:
                    logger.error('bronze_load_failed', source=source_name, error=str(e))

        return records

    # ─────────────────────────────────────────────────────────────
    # Public API Methods (의존성 순서대로 정의)
    # ─────────────────────────────────────────────────────────────

    def collect_province(
        self,
        province: str,
        force: bool = False,
        chng_dt: str | None = None,
    ) -> ProvinceResult:
        """단일 시도 수집 (어댑터 병렬 실행)

        Args:
            province: 시도명
            force: 체크포인트 무시 여부
            chng_dt: 변경일자 필터 (예: '20260827')
        """
        run_id = str(uuid.uuid4())[:8]
        batch_id = datetime.now().strftime('%Y%m%d_%H%M%S')

        log = logger.bind(
            run_id=run_id,
            province=province,
            batch_id=batch_id,
            chng_dt=chng_dt or 'all',
        )
        log.info('collect_province_start')

        result: ProvinceResult = {
            'province': province,
            'run_id': run_id,
            'batch_id': batch_id,
            'adapters': {},
            'total_records': 0,
            'skipped': False,
            'records': [],
        }

        # 체크포인트 확인 (chng_dt가 있으면 체크포인트 무시)
        if (
            chng_dt is None
            and not force
            and self.checkpoint.is_completed(
                province, max_age_hours=self.settings.checkpoint_max_age_hours
            )
        ):
            log.info('collect_province_skip_checkpoint')
            result['skipped'] = True
            result['records'] = self._load_from_bronze(province)
            result['total_records'] = len(result['records'])
            return result

        # 동적 어댑터 로드
        adapter_classes = get_all_adapters()

        with ThreadPoolExecutor(max_workers=self.MAX_ADAPTER_WORKERS) as executor:
            futures = {
                executor.submit(
                    self._collect_one_adapter, cls, province, batch_id, chng_dt
                ): cls.__name__
                for cls in adapter_classes
            }

            for future in as_completed(futures):
                adapter_name = futures[future]
                try:
                    adapter_result, records = future.result()
                    result['adapters'][adapter_name] = adapter_result
                    result['total_records'] += adapter_result['records']
                    result['records'].extend(records)

                    log.info(
                        'adapter_complete',
                        adapter=adapter_name,
                        records=adapter_result['records'],
                        status=adapter_result['status'],
                    )
                except Exception as e:
                    log.error('adapter_unexpected_error', adapter=adapter_name, error=str(e))
                    result['adapters'][adapter_name] = {
                        'records': 0,
                        'raw_rows': 0,
                        'status': 'failed',
                        'error': str(e),
                    }

        # 체크포인트 마커 저장 (chng_dt가 없으면 저장)
        if chng_dt is None:
            self.checkpoint.mark_completed(province, result['total_records'])

        log.info(
            'collect_province_complete',
            total_records=result['total_records'],
            adapters=list(result['adapters'].keys()),
        )
        return result

    def collect_nationwide(
        self,
        provinces: list[str] | None = None,
        force: bool = False,
        chng_dt: str | None = None,
    ) -> NationwideResult:
        """전국 시도 순회 수집

        Args:
            provinces: 수집할 시도 목록 (None이면 설정의 기본값 사용)
            force: 체크포인트 무시 여부
            chng_dt: 변경일자 필터 (예: '20260827')
        """
        target_provinces = provinces or self.settings.provinces
        run_id = str(uuid.uuid4())[:8]
        log = logger.bind(run_id=run_id)

        log.info(
            'collect_nationwide_start',
            provinces=target_provinces,
            count=len(target_provinces),
            chng_dt=chng_dt or 'all',
        )

        results: NationwideResult = {
            'run_id': run_id,
            'provinces': {},
            'total_records': 0,
            'completed': 0,
            'skipped': 0,
            'failed': 0,
        }

        for i, province in enumerate(target_provinces, 1):
            log.info(
                'collect_nationwide_progress',
                current=i,
                total=len(target_provinces),
                province=province,
            )

            try:
                # ✅ 수정: collect_province는 이미 위에서 정의됨
                province_result = self.collect_province(
                    province,
                    force=force,
                    chng_dt=chng_dt,
                )
                results['provinces'][province] = province_result

                if province_result['skipped']:
                    results['skipped'] += 1
                else:
                    results['completed'] += 1
                    results['total_records'] += province_result['total_records']

            except Exception as e:
                log.error('collect_province_unexpected_error', province=province, error=str(e))
                results['provinces'][province] = {
                    'province': province,
                    'run_id': run_id,
                    'batch_id': '',
                    'adapters': {},
                    'total_records': 0,
                    'skipped': False,
                    'records': [],
                }
                results['failed'] += 1

        self.quota.finalize()
        log.info(
            'collect_nationwide_complete',
            completed=results['completed'],
            skipped=results['skipped'],
            failed=results['failed'],
            total_records=results['total_records'],
            quota_summary=self.quota.summary(),
        )
        return results
