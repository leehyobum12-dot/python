"""Supabase 클라이언트 (bulk_upsert_restaurants RPC 호출)

수정 사항 (v2):
- Dead Code 제거: _is_circuit_open, _on_success, _on_failure 메서드 삭제
  (호출부 없음 + 인스턴스 변수 미초기화 → 잠재적 AttributeError)
- 기존 재시도 로직은 upsert_rows 내부에 이미 존재
"""

from __future__ import annotations

import time
from typing import Any

from supabase import Client, create_client

from ...observability.logging import get_logger
from ...settings import get_settings

logger = get_logger(__name__)


class SupabaseClientError(Exception):
    pass


class SupabaseClient:
    """
    Supabase 클라이언트 래퍼
    - Connection Pool 관리
    - 지수 백오프 재시도 (upsert_rows 내부)
    """

    RPC_NAME = 'bulk_upsert_restaurants'

    def __init__(
        self,
        client: Client | None = None,
        max_retries: int = 3,
        backoff_factor: float = 2.0,
    ):
        self.settings = get_settings()
        self.client = client or self._create_client()
        self.max_retries = max_retries
        self.backoff_factor = backoff_factor

    def _create_client(self) -> Client:
        """Supabase 클라이언트 생성"""
        if not self.settings.supabase_url or not self.settings.supabase_service_role_key:
            raise SupabaseClientError('Supabase URL or Service Role Key not configured')
        return create_client(
            self.settings.supabase_url,
            self.settings.supabase_service_role_key,
        )

    def upsert_rows(self, rows: list[dict[str, Any]]) -> int:
        """bulk_upsert_restaurants RPC 호출 (지수 백오프 재시도 포함)"""
        if not rows:
            return 0

        for attempt in range(self.max_retries):
            try:
                # RPC 호출: payload는 JSONB 배열
                response = self.client.rpc(self.RPC_NAME, {'payload': rows}).execute()
                # RPC는 affected row count를 반환
                affected = response.data if isinstance(response.data, int) else len(rows)
                logger.info('supabase_rpc_success', affected=affected, payload_size=len(rows))
                return affected
            except Exception as e:
                logger.error('supabase_rpc_failed', attempt=attempt + 1, error=str(e))
                if attempt < self.max_retries - 1:
                    wait = self.backoff_factor**attempt
                    logger.debug('supabase_rpc_retry_wait', wait_seconds=wait)
                    time.sleep(wait)
                else:
                    raise SupabaseClientError(
                        f'RPC failed after {self.max_retries} retries: {e}'
                    ) from e

        return 0
