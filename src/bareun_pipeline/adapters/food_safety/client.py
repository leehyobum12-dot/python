"""
Bareun Pipeline: Food Safety Adapter Client
============================================
- 식품안전나라(MFDS) HTTP 호출 전담
- 🆕 PAGE_SIZE = 1000 (공식 최대 허용치)
- 🆕 requests.get 직접 호출 (60초 타임아웃, MFDS 별도 세션 필요)
- 🆕 한글 URL 인코딩 (quote) + ADDR/CHNG_DT 필터

v2.1 변경:
- URL 필터 형식 수정: '/ADDR=x/CHNG_DT=y' → '/ADDR=x&CHNG_DT=y' (공식 문서 준수)
- PARALLEL_PAGE_WORKERS 상수 제거 (미사용 dead code)

위치: src/bareun_pipeline/adapters/food_safety/client.py
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

import requests

from ...observability.logging import get_logger

if TYPE_CHECKING:
    from collections.abc import Callable

logger = get_logger(__name__)


class NonRetryableMfdsError(Exception):
    """재시도하면 안 되는 MFDS 오류 코드 (INFO-300, INFO-320 등)"""


class FoodSafetyClient:
    """식품안전업소 API 클라이언트 (HTTP + Paging + Retry)"""

    # 공식 문서: http://openapi.foodsafetykorea.go.kr/api/인증키/서비스명/요청파일타입/시작/종료/변수명=값&변수명=값2
    MFDS_URL_TPL = 'http://openapi.foodsafetykorea.go.kr/api/{key}/C004/json/{start}/{end}'

    # 🎯 설정 (공식 문서 기반)
    PAGE_SIZE = 1000  # 1회 최대 허용치
    PAGE_MAX_RETRIES = 3
    PAGE_RETRY_DELAY = 2.0
    PAGE_DELAY_BETWEEN = 0.5  # 페이지 간 0.5초 대기 (서버 보호)
    MAX_TOTAL_PAGES = 200
    MAX_CONSECUTIVE_FAILURES = 10
    HARD_TIMEOUT = 60  # 필수 유지

    def __init__(
        self,
        settings: Any,
        api_caller: Callable[..., requests.Response | None],
    ):
        self.settings = settings
        self._api_caller = api_caller
        self.mfds_key = self._decode_key(settings.foodsafety_korea_key or '')
        self.datago_key = self._decode_key(settings.data_go_kr_key or '')

    @staticmethod
    def _decode_key(key: str) -> str:
        """URL 인코딩된 API 키 디코딩"""
        from urllib.parse import unquote

        return unquote(key) if '%' in key else key

    def fetch_datago(self, url: str) -> list[dict[str, Any]]:
        """data.go.kr 미러에서 페이징 수집"""
        all_items = []
        page = 1

        while True:
            params = {
                'serviceKey': self.datago_key,
                'pageNo': page,
                'numOfRows': self.PAGE_SIZE,
                'type': 'json',
            }

            response = self._api_caller(
                'GET',
                url,
                params=params,
                hard_timeout=self.HARD_TIMEOUT,
            )

            if response is None or response.status_code != 200:
                self._log_http_error('datago', page, response)
                break

            try:
                data = response.json()
                body = (data.get('response') or {}).get('body') or {}
                items = self._normalize_items(body.get('items'))

                if not items:
                    break

                all_items.extend(items)

                if len(items) < self.PAGE_SIZE:
                    break

                page += 1
                time.sleep(0.4)

            except Exception as e:
                logger.error('food_safety_datago_parse_error', page=page, error=str(e))
                break

        return all_items

    def fetch_mfds(
        self,
        province: str | None = None,
        chng_dt: str | None = None,
    ) -> list[dict[str, Any]]:
        """식품안전나라 순차 수집.

        Args:
            province: 시도명 필터. 예: 서울특별시
            chng_dt: 변경일자 필터. 예: 20260827
        """
        start_time = time.time()

        first_result = self._fetch_mfds_page_with_retry(
            1,
            self.PAGE_SIZE,
            province=province,
            chng_dt=chng_dt,
        )

        if not first_result:
            logger.warning(
                'food_safety_mfds_first_page_failed',
                province=province,
                chng_dt=chng_dt,
            )
            return []

        first_items, total_count = first_result

        if not first_items:
            logger.info(
                'food_safety_mfds_empty',
                province=province,
                chng_dt=chng_dt,
            )
            return []

        # total_count가 정상 제공되면 정확히 계산
        if total_count > 0:
            total_pages = min(
                max(1, (total_count + self.PAGE_SIZE - 1) // self.PAGE_SIZE),
                self.MAX_TOTAL_PAGES,
            )
        # total_count가 0이어도 첫 페이지가 PAGE_SIZE보다 작으면 1페이지로 종료 가능
        elif len(first_items) < self.PAGE_SIZE:
            total_pages = 1
        # total_count가 부정확하고 첫 페이지가 꽉 찼으면 빈 페이지 나올 때까지 진행
        else:
            total_pages = self.MAX_TOTAL_PAGES

        logger.info(
            'food_safety_mfds_start',
            total=total_count,
            pages=total_pages,
            province=province or 'nationwide',
            chng_dt=chng_dt or 'all',
            page_size=self.PAGE_SIZE,
            mode='sequential',
        )

        all_items = list(first_items)

        if total_pages <= 1:
            elapsed = time.time() - start_time
            logger.info(
                'food_safety_mfds_complete',
                items=len(all_items),
                success=1,
                failed=0,
                elapsed=round(elapsed, 1),
                province=province or 'nationwide',
                chng_dt=chng_dt or 'all',
            )
            return all_items

        success_pages = 1
        failed_pages = 0
        consecutive_failures = 0

        for page in range(2, total_pages + 1):
            time.sleep(self.PAGE_DELAY_BETWEEN)

            result = self._fetch_mfds_page_with_retry(
                page,
                self.PAGE_SIZE,
                province=province,
                chng_dt=chng_dt,
            )

            if result is None:
                failed_pages += 1
                consecutive_failures += 1

                if consecutive_failures >= self.MAX_CONSECUTIVE_FAILURES:
                    logger.warning(
                        'food_safety_mfds_early_termination',
                        consecutive_failures=consecutive_failures,
                        last_page=page,
                        remaining=total_pages - page,
                        collected=len(all_items),
                    )
                    break

                continue

            items, _ = result

            # 핵심: INFO-200 또는 빈 페이지면 더 이상 호출하지 않음
            if not items:
                logger.info(
                    'food_safety_mfds_no_more_pages',
                    page=page,
                    collected=len(all_items),
                    province=province or 'nationwide',
                    chng_dt=chng_dt or 'all',
                )
                break

            all_items.extend(items)
            success_pages += 1
            consecutive_failures = 0

            if page % 10 == 0:
                logger.info(
                    'food_safety_mfds_progress',
                    page=page,
                    total_pages=total_pages,
                    items_so_far=len(all_items),
                )

        elapsed = time.time() - start_time

        logger.info(
            'food_safety_mfds_complete',
            items=len(all_items),
            success=success_pages,
            failed=failed_pages,
            elapsed=round(elapsed, 1),
            province=province or 'nationwide',
            chng_dt=chng_dt or 'all',
        )

        return all_items

    def _fetch_mfds_page_with_retry(
        self,
        page: int,
        page_size: int,
        province: str | None = None,
        chng_dt: str | None = None,
    ) -> tuple[list, int] | None:
        """단일 페이지 수집. 재시도 가능한 오류만 재시도."""
        for attempt in range(1, self.PAGE_MAX_RETRIES + 1):
            try:
                result = self._fetch_mfds_page(
                    page,
                    page_size,
                    province=province,
                    chng_dt=chng_dt,
                )

                if result is not None:
                    return result

            except NonRetryableMfdsError as e:
                logger.warning(
                    'food_safety_mfds_non_retryable_stop',
                    page=page,
                    error=str(e),
                )
                return None

            if attempt < self.PAGE_MAX_RETRIES:
                wait_time = self.PAGE_RETRY_DELAY * (2 ** (attempt - 1))
                logger.debug(
                    'food_safety_mfds_page_retry',
                    page=page,
                    attempt=attempt,
                    wait_seconds=wait_time,
                )
                time.sleep(wait_time)

        logger.warning(
            'food_safety_mfds_page_failed',
            page=page,
            max_retries=self.PAGE_MAX_RETRIES,
        )
        return None

    def _fetch_mfds_page(
        self,
        page: int,
        page_size: int,
        province: str | None = None,
        chng_dt: str | None = None,
    ) -> tuple[list, int] | None:
        """단일 페이지 수집.

        필터 URL 형식 (v2.1 공식 문서 준수):
        /ADDR=서울특별시&CHNG_DT=20260827
        """
        start = (page - 1) * page_size + 1
        end = page * page_size

        url = self.MFDS_URL_TPL.format(
            key=self.mfds_key,
            start=start,
            end=end,
        )

        filters = []
        if province:
            filters.append(f'ADDR={quote(province)}')
        if chng_dt:
            filters.append(f'CHNG_DT={quote(chng_dt)}')

        if filters:
            # ✅ v2.1 수정: &로 연결 (공식 문서 형식 준수)
            url += '/' + '&'.join(filters)

        # 🆕 디버그: 실제 요청 URL 출력 (인증키 마스킹)
        masked_url = url.replace(self.mfds_key, '***KEY***') if self.mfds_key else url
        logger.debug(
            'food_safety_mfds_request_url',
            page=page,
            url=masked_url,
            has_province=bool(province),
            has_chng_dt=bool(chng_dt),
        )

        try:
            response = requests.get(url, timeout=self.HARD_TIMEOUT)
        except requests.exceptions.RequestException as e:
            logger.error(
                'food_safety_mfds_direct_request_error',
                page=page,
                error=str(e),
            )
            return None

        # 🆕 디버그: 응답 본문 일부 출력 (에러 시)
        if response.status_code != 200:
            self._log_http_error('mfds', page, response)
            logger.debug(
                'food_safety_mfds_response_body',
                page=page,
                status_code=response.status_code,
                body_preview=response.text[:500] if response.text else '(empty)',
            )
            return None

        try:
            response.encoding = 'utf-8'
            data = response.json()

            # 🆕 디버그: 응답 구조 확인
            logger.debug(
                'food_safety_mfds_response_structure',
                page=page,
                top_keys=list(data.keys()),
                has_c004='C004' in data,
            )

            payload = data.get('C004', {})
            result = payload.get('RESULT')

            code = ''
            if isinstance(result, list) and result:
                code = (result[0] or {}).get('CODE', '')
            elif isinstance(result, dict):
                code = result.get('CODE', '')

            if code == 'ERROR-500':
                logger.error('food_safety_mfds_error_500', page=page)
                return None

            if code == 'INFO-500':
                logger.debug('food_safety_mfds_info_500', page=page)
                return None

            if code == 'INFO-200':
                logger.debug('food_safety_mfds_no_more_data', page=page)
                return [], 0

            if code == 'INFO-300':
                logger.warning(
                    'food_safety_mfds_daily_quota_exceeded',
                    page=page,
                    message='일일 API 호출 한도 초과. 재시도하지 않고 중단.',
                )
                raise NonRetryableMfdsError('INFO-300 daily quota exceeded')

            if code == 'INFO-320':
                logger.warning(
                    'food_safety_mfds_hourly_quota_exceeded',
                    page=page,
                    message='시간당 API 호출 한도 초과. 재시도하지 않고 중단.',
                )
                raise NonRetryableMfdsError('INFO-320 hourly quota exceeded')

            if code not in (None, '', 'INFO-000'):
                logger.warning(
                    'food_safety_mfds_fatal_code',
                    page=page,
                    code=code,
                )
                return None

            rows = payload.get('row', [])
            if isinstance(rows, dict):
                rows = [rows]

            if not rows:
                return [], 0

            total_count = 0
            if page == 1:
                total_count = payload.get('TOTAL_COUNT', 0)

                if not total_count and isinstance(result, list) and result:
                    total_count = (result[0] or {}).get('TOTAL_COUNT', 0)

                if isinstance(total_count, str):
                    try:
                        total_count = int(total_count)
                    except (ValueError, TypeError):
                        total_count = 0

            return rows, total_count

        except NonRetryableMfdsError:
            raise

        except Exception as e:
            logger.error(
                'food_safety_mfds_parse_error',
                page=page,
                error=str(e),
            )
            return None

    def _normalize_items(self, items: Any) -> list:
        """items 정규화 (data.go.kr XML/JSON 응답 패턴 대응)"""
        if items in (None, '', [], {}):
            return []
        if isinstance(items, dict):
            items = items.get('item', [])
        if items in (None, ''):
            return []
        if isinstance(items, dict):
            return [items]
        return items if isinstance(items, list) else []

    def _log_http_error(
        self,
        vendor: str,
        page: int,
        response: requests.Response | None,
    ) -> None:
        """HTTP 에러 로깅"""
        if response is None:
            logger.error(
                'food_safety_request_failed',
                vendor=vendor,
                page=page,
            )
        else:
            logger.error(
                'food_safety_http_error',
                vendor=vendor,
                page=page,
                status_code=response.status_code,
                text=response.text[:200] if response.text else '',
            )
