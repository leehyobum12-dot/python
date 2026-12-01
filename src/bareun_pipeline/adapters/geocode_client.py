"""
Bareun Pipeline: Geocode Adapter Client
========================================
- 네이버 지오코딩 API 호출 전담 (I/O, Retry, Quota, Circuit Breaker)
- Silver 계층(silver/enrich/geocode.py)에서 의존성 주입받아 사용
- DNS Fallback: 네트워크 불안정 시 OS DNS 캐시 자동 플러시
- 🆕 연결 풀 재사용: 동기 클라이언트를 인스턴스 레벨로 유지하여 리소스 누수 방지
- 🆕 상세 로깅: 각 요청 시작/종료 로그로 디버깅 용이
- 🆕 requests.Session 지원: Windows TCP TIME_WAIT 누적 문제 방지

위치: src/bareun_pipeline/adapters/geocode_client.py
"""

from __future__ import annotations

import asyncio
import platform
import subprocess
import time
from dataclasses import dataclass
from typing import Any

import httpx
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from ..observability.logging import get_logger
from ..observability.quota import QuotaExceededError, QuotaManager
from ..settings import get_settings
from .base import CircuitBreaker

logger = get_logger(__name__)


@dataclass(frozen=True)
class GeocodeResult:
    """지오코딩 결과 불변 객체 (Silver 계층으로 전달용)"""

    province: str
    municipality: str
    emd: str
    road_name: str
    lot_num: str
    lat: float
    lng: float


def _flush_dns_cache() -> None:
    """DNS 실패 시 OS별 캐시 플러시 (Windows/Linux/macOS)"""
    system = platform.system()
    try:
        if system == 'Windows':
            subprocess.run(
                ['ipconfig', '/flushdns'],  # noqa: S603, S607 — 고정 명령, OS DNS 캐시 플러시
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
            )
        elif system == 'Linux':
            subprocess.run(
                ['systemd-resolve', '--flush-caches'],  # noqa: S603, S607 — 고정 명령, OS DNS 캐시 플러시
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
            )
        elif system == 'Darwin':
            subprocess.run(
                ['dscacheutil', '-flushcache'],  # noqa: S603, S607 — 고정 명령, OS DNS 캐시 플러시
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
            )
    except Exception:
        logger.debug('dns_flush_failed', exc_info=True)  # best-effort


class GeocodeAdapter:
    """네이버 지오코딩 어댑터

    🆕 연결 풀 재사용을 위해 동기 httpx.Client를 인스턴스 변수로 유지합니다.
    대량 배치 처리 시 `close()` 메서드를 호출하여 리소스를 정리해야 합니다.

    🆕 requests.Session 지원: Windows TCP TIME_WAIT 누적 문제를 방지합니다.
    """

    NAVER_URL: str = 'https://maps.apigw.ntruss.com/map-geocode/v2/geocode'

    def __init__(self, settings=None, quota_manager=None):
        self.settings = settings or get_settings()
        self.quota = quota_manager or QuotaManager.get_instance()
        self.circuit_breaker = CircuitBreaker(failure_threshold=5, recovery_timeout=300)
        # 🆕 동기 HTTP 클라이언트를 인스턴스 변수로 유지 (연결 풀 재사용)
        self._sync_client: httpx.Client | None = None
        # 🆕 requests.Session (TCP TIME_WAIT 문제 방지)
        self._requests_session: requests.Session | None = None

    def _get_sync_client(self) -> httpx.Client:
        """동기 HTTP 클라이언트 getter (lazy init)

        첫 호출 시 클라이언트를 생성하고, 이후 재사용합니다.
        """
        if self._sync_client is None:
            self._sync_client = httpx.Client(
                timeout=5.0,
                limits=httpx.Limits(
                    max_connections=20,
                    max_keepalive_connections=10,
                    keepalive_expiry=30,
                ),
            )
        return self._sync_client

    def _get_requests_session(self) -> requests.Session:
        """requests.Session getter (lazy init)

        Windows TCP TIME_WAIT 누적 문제를 방지하기 위해 Session을 재사용합니다.
        """
        if self._requests_session is None:
            self._requests_session = requests.Session()
            # 재시도 전략: 네트워크 에러만 재시도, 서버 오류는 재시도 안 함
            retry_strategy = Retry(
                total=3,
                backoff_factor=1,
                status_forcelist=[429],
                allowed_methods=['GET'],
                raise_on_status=False,
            )
            adapter = HTTPAdapter(
                pool_connections=10,
                pool_maxsize=10,
                max_retries=retry_strategy,
            )
            self._requests_session.mount('https://', adapter)
            self._requests_session.mount('http://', adapter)
        return self._requests_session

    def close(self) -> None:
        """클라이언트 정리 (스크립트 종료 시 호출)

        사용 예시:
            geo_adapter = GeocodeAdapter()
            try:
                # ... 지오코딩 작업 ...
            finally:
                geo_adapter.close()
        """
        if self._sync_client is not None:
            try:
                self._sync_client.close()
            except Exception as e:
                logger.warning('geocode_client_close_error', error=str(e))
            finally:
                self._sync_client = None

        # 🆕 requests.Session도 정리
        if self._requests_session is not None:
            try:
                self._requests_session.close()
            except Exception as e:
                logger.warning('geocode_requests_session_close_error', error=str(e))
            finally:
                self._requests_session = None

    def reset_client(self) -> None:
        """클라이언트 리셋 (주기적으로 호출하여 연결 풀 누적 방지)"""
        self.close()
        logger.debug('geocode_client_reset', reason='periodic_cleanup')

    async def geocode(
        self,
        address: str,
        client: httpx.AsyncClient,
        max_retries: int = 3,
    ) -> GeocodeResult | None:
        """주소 기반 지오코딩 수행 (지수 백오프 + DNS 재시도 적용)"""
        if self.circuit_breaker.is_open:
            return None

        headers = {
            'X-NCP-APIGW-API-KEY-ID': self.settings.naver_client_id,
            'X-NCP-APIGW-API-KEY': self.settings.naver_client_secret,
            'Referer': 'http://localhost',
        }

        for attempt in range(max_retries):
            try:
                self.quota.check_and_consume('naver_geo')

                response = await client.get(
                    self.NAVER_URL,
                    params={'query': address},
                    headers=headers,
                    timeout=30,
                )

                if response.status_code == 200:
                    self.circuit_breaker._on_success()
                    return self._parse_response(response.json(), address)

                if response.status_code == 429:
                    self.circuit_breaker._on_failure()
                    wait_time = 2**attempt
                    logger.warning(
                        'geocode_rate_limit', attempt=attempt + 1, wait_seconds=wait_time
                    )
                    await asyncio.sleep(wait_time)
                    continue

                self.circuit_breaker._on_failure()
                return None

            except (httpx.ConnectError, httpx.TimeoutException) as e:
                err_str = str(e).lower()
                is_dns_error = 'getaddrinfo failed' in err_str or 'nameresolutionerror' in err_str
                if is_dns_error and attempt < max_retries - 1:
                    logger.warning('dns_failure_retry', attempt=attempt + 1)
                    _flush_dns_cache()
                    await asyncio.sleep(2**attempt)
                    continue
                self.circuit_breaker._on_failure()
                return None

            except QuotaExceededError:
                raise

            except Exception as e:
                logger.error('geocode_adapter_error', address=address, error=str(e))
                self.circuit_breaker._on_failure()
                return None

        return None

    def geocode_http_sync(
        self,
        address: str,
        timeout: float = 5.0,
    ) -> GeocodeResult | None:
        """동기 지오코딩 (httpx.Client - 매 요청마다 새 클라이언트)

        🆕 연결 풀 재사용 대신 매 요청마다 새 클라이언트를 생성하여
        누적 상태 문제를 해결하려 시도했으나, 200번째에서 멈추는 문제가 발생.
        Windows 환경에서는 geocode_requests_sync() 사용을 권장합니다.
        """
        if self.circuit_breaker.is_open:
            return None

        headers = {
            'X-NCP-APIGW-API-KEY-ID': self.settings.naver_client_id,
            'X-NCP-APIGW-API-KEY': self.settings.naver_client_secret,
            'Referer': 'http://localhost',
        }

        addr_preview = (address or '')[:50]
        logger.debug('geocode_request_start', address=addr_preview)

        for attempt in range(3):
            try:
                self.quota.check_and_consume('naver_geo')

                # 매 요청마다 새 클라이언트 생성 (안전 모드)
                with httpx.Client(timeout=timeout) as client:
                    response = client.get(
                        self.NAVER_URL,
                        params={'query': address},
                        headers=headers,
                    )

                if response.status_code == 200:
                    self.circuit_breaker._on_success()
                    logger.debug('geocode_request_success', address=addr_preview)
                    return self._parse_response(response.json(), address)

                if response.status_code == 429:
                    self.circuit_breaker._on_failure()
                    wait_time = 2**attempt
                    logger.warning(
                        'geocode_rate_limit',
                        attempt=attempt + 1,
                        wait_seconds=wait_time,
                        address=addr_preview,
                    )
                    time.sleep(wait_time)
                    continue

                self.circuit_breaker._on_failure()
                logger.warning(
                    'geocode_http_error', status=response.status_code, address=addr_preview
                )
                return None

            except QuotaExceededError:
                raise
            except (httpx.ConnectError, httpx.TimeoutException) as e:
                logger.warning(
                    'geocode_timeout', address=addr_preview, error=str(e), attempt=attempt + 1
                )
                if attempt < 2:
                    time.sleep(2**attempt)
                    continue
                self.circuit_breaker._on_failure()
                return None
            except Exception as e:
                logger.error(
                    'geocode_error', address=addr_preview, error=str(e), error_type=type(e).__name__
                )
                self.circuit_breaker._on_failure()
                return None

        return None

    def geocode_requests_sync(
        self,
        address: str,
        timeout: float = 5.0,
    ) -> GeocodeResult | None:
        """동기 지오코딩 (requests.Session 기반 - TCP 소켓 안정)

        🆕 httpx 대신 requests.Session을 사용하여 TCP 연결을 안정적으로 유지합니다.
        Windows TIME_WAIT 소켓 누적 문제를 방지합니다.

        권장 사용법:
            - 대량 배치 처리 (500건 이상)
            - Windows 환경
            - 200번째 멈춤 문제 회피

        Args:
            address: 주소 문자열
            timeout: 요청 타임아웃 (초, 기본 5.0)

        Returns:
            GeocodeResult 또는 None
        """
        if self.circuit_breaker.is_open:
            return None

        headers = {
            'X-NCP-APIGW-API-KEY-ID': self.settings.naver_client_id,
            'X-NCP-APIGW-API-KEY': self.settings.naver_client_secret,
            'Referer': 'http://localhost',
        }

        addr_preview = (address or '')[:50]
        logger.debug('geocode_requests_start', address=addr_preview)

        session = self._get_requests_session()

        for attempt in range(3):
            try:
                self.quota.check_and_consume('naver_geo')

                response = session.get(
                    self.NAVER_URL,
                    params={'query': address},
                    headers=headers,
                    timeout=timeout,
                )

                if response.status_code == 200:
                    self.circuit_breaker._on_success()
                    logger.debug('geocode_requests_success', address=addr_preview)
                    return self._parse_response(response.json(), address)

                if response.status_code == 429:
                    self.circuit_breaker._on_failure()
                    wait_time = 2**attempt
                    logger.warning(
                        'geocode_rate_limit',
                        attempt=attempt + 1,
                        wait_seconds=wait_time,
                        address=addr_preview,
                    )
                    time.sleep(wait_time)
                    continue

                self.circuit_breaker._on_failure()
                logger.warning(
                    'geocode_requests_http_error',
                    status=response.status_code,
                    address=addr_preview,
                )
                return None

            except QuotaExceededError:
                raise
            except (requests.ConnectionError, requests.Timeout) as e:
                logger.warning(
                    'geocode_requests_timeout',
                    address=addr_preview,
                    error=str(e),
                    attempt=attempt + 1,
                )
                if attempt < 2:
                    time.sleep(2**attempt)
                    continue
                self.circuit_breaker._on_failure()
                return None
            except Exception as e:
                logger.error(
                    'geocode_requests_error',
                    address=addr_preview,
                    error=str(e),
                    error_type=type(e).__name__,
                )
                self.circuit_breaker._on_failure()
                return None

        return None

    def _parse_response(self, data: dict[str, Any], address: str) -> GeocodeResult | None:
        """네이버 API 응답을 불변 데이터 클래스로 파싱"""
        if not data.get('addresses'):
            return None

        a = data['addresses'][0]
        province = municipality = emd = ''

        for el in a.get('addressElements', []):
            t = el.get('types', [])
            if 'SIDO' in t:
                province = el.get('longName', '')
            elif 'SIGUGUN' in t:
                municipality = el.get('longName', '')
            elif 'DONGMYUN' in t:
                emd = el.get('longName', '')

        try:
            lat = float(a.get('y', 0))
            lng = float(a.get('x', 0))
        except (ValueError, TypeError):
            return None

        return GeocodeResult(
            province=province,
            municipality=municipality,
            emd=emd,
            road_name=a.get('roadAddress', address),
            lot_num=a.get('jibunAddress', ''),
            lat=lat,
            lng=lng,
        )

    def __del__(self):
        """소멸자에서 클라이언트 자동 정리 (안전장치)"""
        self.close()
