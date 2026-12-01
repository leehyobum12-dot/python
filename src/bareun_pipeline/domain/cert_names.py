"""
인증 이름 표준화 + 공개 연락처 정책
=====================================
앱(bareun-app src/shared/constants/cert.js CERT_OPTIONS)과 DB(normalize_certs)가
쓰는 표준 인증 이름으로 파이프라인 cert_type 을 변환한다.

스펙: bareun-app/docs/superpowers/specs/2026-12-01-schema-alignment-design.md §4.2
"""

from __future__ import annotations

import re

# 표준 순서 = 앱 CERT_OPTIONS 순서
CERT_TYPE_TO_NAME: dict[str, str] = {
    'food_safety': '식품안심업소',
    'model_restaurant': '모범음식점',
    'low_sodium': '나트륨 줄이기 실천음식점',
    'safe_restaurant': '안심식당',
}
_ORDER = list(CERT_TYPE_TO_NAME.values())


def canonical_certs(cert_types: list[str] | None) -> str | None:
    """파이프라인 cert_type 목록 → 표준 인증 이름 쉼표 문자열.

    general_restaurant, tourist_info, hygiene_grade_* 등 인증 배지가 아닌 값은 버린다.
    """
    names = {CERT_TYPE_TO_NAME[c] for c in (cert_types or []) if c in CERT_TYPE_TO_NAME}
    if not names:
        return None
    return ','.join(n for n in _ORDER if n in names)


def public_phone(phone: str | None) -> str | None:
    """손님에게 보여 줄 가게 연락처.

    010 등 휴대전화(01x)는 개인 번호일 수 있어 저장하지 않는다.
    """
    if not phone or not phone.strip():
        return None
    digits = re.sub(r'\D', '', phone)
    if digits.startswith('01'):
        return None
    return phone.strip()
