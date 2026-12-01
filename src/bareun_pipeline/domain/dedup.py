"""
dedup_key 생성 모듈 (salted SHA-256)
======================================
- 전화번호 평문 노출 방지 (개인정보보호법 준수)
- 동일한 식당의 중복 삽입 방지
- 결정론적 해시 (같은 입력 → 같은 출력)

기존 참고:
- pipeline.py의 make_dedup_key() 함수
- 기존 로직의 의도 보존: 상호명 + 주소 + 전화번호/상세주소 기반 키 생성

보안 개선:
- 기존: 전화번호 평문을 dedup_key에 포함
- 개선: 전화번호를 salted SHA-256으로 해시화
"""

from __future__ import annotations

import hashlib
import os
import re

from ..settings import get_settings


def _settings_salt() -> str:
    """pydantic settings(.env)의 dedup_salt. 설정 로드 실패 시 빈 문자열."""
    try:
        return (getattr(get_settings(), 'dedup_salt', None) or '').strip()
    except Exception:
        return ''


def _get_salt() -> str:
    """salt 로드: 환경변수 → .env(settings) 순 (기본 placeholder는 금지)

    .env 값은 pydantic settings 에만 로드되고 os.environ 에는 없으므로 settings 도 확인해야 한다.
    그렇지 않으면 실행 폴더 경로 해시가 salt 가 되어 dedup_key 가 실행 위치마다 달라진다.
    """
    value = (
        os.environ.get('DEDUP_SALT')
        or os.environ.get('dedup_salt')  # noqa: SIM112 — 구 소문자 키 호환
        or _settings_salt()
        or ''
    ).strip()
    if value == 'bareun_default_salt_change_me':
        raise ValueError('DEDUP_SALT 또는 dedup_salt는 기본 placeholder 값을 사용할 수 없습니다.')
    if not value:
        if os.environ.get('APP_ENV', '').lower() == 'production':
            raise ValueError(
                '프로덕션 환경에서는 DEDUP_SALT 또는 dedup_salt를 반드시 설정해야 합니다.'
            )
        return hashlib.sha256(os.getcwd().encode('utf-8')).hexdigest()[:32]
    return value


def normalize_name(name: str) -> str:
    """
    상호명 정규화

    기존 pipeline.py의 norm_name() 함수 보존
    - 특수문자 제거
    - 소문자 변환
    """
    if not name:
        return ''
    return re.sub(r'[^가-힣a-zA-Z0-9]', '', str(name)).lower()


def normalize_address(address: str) -> str:
    """
    주소 정규화

    기존 pipeline.py의 norm_addr() 함수 보존
    - 괄호 내용 제거
    - 공백 제거
    - 소문자 변환
    """
    if not address:
        return ''
    s = re.sub(r'\([^)]*\)', '', str(address))
    return re.sub(r'\s+', '', s).lower()


def hash_phone(phone: str) -> str:
    """
    전화번호 해시화 (평문 저장 방지)

    보안:
    - salted SHA-256 사용
    - 원본 전화번호 복원 불가능 (단방향 해시)
    - 통계/중복 제거 용도로만 사용 가능

    Args:
        phone: 전화번호 (숫자만)

    Returns:
        16자리 해시 문자열 (빈 문자열이면 유효하지 않은 번호)
    """
    if not phone:
        return ''

    cleaned = re.sub(r'\D', '', str(phone))
    if not cleaned or len(cleaned) < 9:
        return ''

    salt = _get_salt()
    hash_input = f'{salt}:{cleaned}'
    return hashlib.sha256(hash_input.encode('utf-8')).hexdigest()


def generate_dedup_key(
    raw_name: str,
    raw_address: str,
    phone: str | None = None,
    detail_address: str | None = None,
) -> str:
    """
    중복 제거 키 생성

    기존 pipeline.py의 make_dedup_key() 로직 보존:
    1. 전화번호가 있으면: name + address + phone_hash
    2. 전화번호가 없으면: name + address + detail_hash

    보안 개선:
    - 기존: phone_norm을 평문으로 키에 포함
    - 개선: phone_hash(salted SHA-256)를 키에 포함

    Args:
        raw_name: 상호명
        raw_address: 주소
        phone: 전화번호 (선택)
        detail_address: 상세 주소 (선택)

    Returns:
        32자리 해시 문자열 (빈 문자열이면 생성 실패)
    """
    name = normalize_name(raw_name)
    addr = normalize_address(raw_address)

    if not name or not addr:
        return ''

    # 상세 주소 해시 (기존 로직 보존)
    detail = str(detail_address or '')
    detail_hash = hashlib.md5(detail.encode('utf-8'), usedforsecurity=False).hexdigest()[:8]

    # 전화번호 해시 (보안 개선)
    phone_hash = hash_phone(phone) if phone else ''

    # 전화번호가 있으면 phone_hash, 없으면 detail_hash 사용
    key_material = f'{name}|{addr}|{phone_hash or detail_hash}'

    return hashlib.sha256(key_material.encode('utf-8')).hexdigest()[:32]
