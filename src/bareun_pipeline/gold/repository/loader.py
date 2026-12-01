"""
Bareun Pipeline: Gold Repository Orchestrator (v2.2)
=====================================================
- CertRecord 배치 적재 오케스트레이션
- 🆕 동적 청크 크기 계산 (Payload 5MB 임계값 기반)
- 🆕 ANALYZE 실행 (GiST/GiN 인덱스 통계 갱신)
- 🆕 JSON 직렬화: date/datetime 객체 자동 변환
- 트랜잭션 경계 관리 및 부분 실패 대응
위치: src/bareun_pipeline/gold/repository/loader.py
"""

from __future__ import annotations

import json
from datetime import date, datetime
from typing import TYPE_CHECKING, Any

from ...observability.logging import get_logger
from .client import SupabaseClient, SupabaseClientError
from .mapper import to_db_rows

if TYPE_CHECKING:
    from ...domain.record import CertRecord

logger = get_logger(__name__)


def _json_default(obj: Any) -> Any:
    """JSON 직렬화 시 date/datetime 객체를 ISO 형식 문자열로 변환"""
    if isinstance(obj, date | datetime):
        return obj.isoformat()
    raise TypeError(f'Object of type {obj.__class__.__name__} is not JSON serializable')


class SupabaseLoader:
    """
    Gold Layer Supabase 적재 오케스트레이터

    v2.2 변경:
    - 동적 청크 크기 계산 (_calculate_chunk_size)
    - 🆕 _analyze() 메서드 추가 (supabase_loader.py에서 이관)
    - 🆕 JSON 직렬화: date/datetime 객체 자동 변환
    - Supabase PostgREST 5MB Payload 제한 자동 방어
    """

    MAX_PAYLOAD_SIZE = 5 * 1024 * 1024
    MIN_CHUNK_SIZE = 50
    MAX_CHUNK_SIZE = 1000
    DEFAULT_CHUNK_SIZE = 100

    def __init__(self, client: SupabaseClient | None = None):
        self.client = client or SupabaseClient()

    def _calculate_chunk_size(self, rows: list[dict[str, Any]]) -> int:
        """payload 크기에 따른 동적 청크 크기 계산"""
        if not rows:
            return self.DEFAULT_CHUNK_SIZE

        sample_payload = rows[0]
        # 🆕 default=_json_default로 date/datetime 객체 직렬화
        sample_size = len(
            json.dumps(sample_payload, ensure_ascii=False, default=_json_default).encode('utf-8')
        )

        if sample_size == 0:
            return self.DEFAULT_CHUNK_SIZE

        estimated_chunk = self.MAX_PAYLOAD_SIZE // sample_size
        chunk_size = max(self.MIN_CHUNK_SIZE, min(estimated_chunk, self.MAX_CHUNK_SIZE))

        logger.debug(
            'dynamic_chunk_size_calculated',
            sample_size_bytes=sample_size,
            estimated_chunk=estimated_chunk,
            final_chunk_size=chunk_size,
        )
        return chunk_size

    def _analyze(self) -> None:
        """
        ANALYZE 실행 (GiST/GiN 인덱스 통계 갱신)

        대량 적재 후 PostgreSQL 쿼리 플래너가 최적 실행 계획을
        선택할 수 있도록 인덱스 통계를 갱신합니다.
        """
        try:
            self.client.client.rpc('analyze_restaurants').execute()
            logger.info('supabase_analyze_complete')
        except Exception as e:
            logger.warning('supabase_analyze_failed', error=str(e))

    def load_batch(
        self,
        records: list[CertRecord],
        batch_size: int | None = None,
        run_analyze: bool = True,
    ) -> int:
        """
        배치 적재 수행 (동적 청크 크기 지원)

        Args:
            records: 적재할 CertRecord 목록
            batch_size: 고정 청크 크기 (None이면 동적 계산)
            run_analyze: 적재 후 ANALYZE 실행 여부

        Returns:
            성공적으로 적재된 레코드 수
        """
        if not records:
            return 0

        all_rows = to_db_rows(records)
        if not all_rows:
            logger.warning('supabase_load_skip_no_valid_rows')
            return 0

        chunk_size = batch_size or self._calculate_chunk_size(all_rows)

        total_success = 0
        total_failed = 0

        logger.info(
            'supabase_load_start',
            total_records=len(all_rows),
            chunk_size=chunk_size,
        )

        for i in range(0, len(all_rows), chunk_size):
            chunk = all_rows[i : i + chunk_size]
            try:
                success_count = self.client.upsert_rows(chunk)
                total_success += success_count

                logger.debug(
                    'supabase_load_chunk_success',
                    chunk_idx=(i // chunk_size) + 1,
                    affected=success_count,
                )

            except SupabaseClientError as e:
                total_failed += len(chunk)
                logger.error('supabase_load_chunk_failed', chunk_start=i, error=str(e))
                if 'Circuit breaker is open' in str(e):
                    logger.critical('supabase_circuit_open_abort', remaining=len(all_rows) - i)
                    break

            except Exception as e:
                total_failed += len(chunk)
                logger.error(
                    'supabase_load_chunk_unexpected_error',
                    chunk_start=i,
                    error=str(e),
                    error_type=type(e).__name__,
                )

        # ANALYZE 실행 (인덱스 통계 갱신)
        if run_analyze and total_success > 0:
            self._analyze()

        logger.info(
            'supabase_load_complete',
            total=len(all_rows),
            success=total_success,
            failed=total_failed,
        )
        return total_success


def load_to_supabase(records: list[CertRecord], run_analyze: bool = True) -> int:
    """기존 진입점 호환용 래퍼"""
    loader = SupabaseLoader()
    return loader.load_batch(records, run_analyze=run_analyze)
