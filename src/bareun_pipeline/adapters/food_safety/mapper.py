"""
Bareun Pipeline: Food Safety Mapper
====================================
- 원본 데이터(Dict) → CertRecord 도메인 모델 변환
- FIELD_CANDIDATES 기반 유연한 필드 매핑 (스키마 변경 대응)
- 🆕 "적합" 값 처리 (C004 서비스 위생등급 지정 완료 상태)
- I/O 없음, 외부 의존성 없음

위치: src/bareun_pipeline/adapters/food_safety/mapper.py
"""

from __future__ import annotations

from typing import Any

from ...domain.address import match_prefixes, parse_addr_tokens
from ...domain.record import CertRecord
from ...observability.logging import get_logger

logger = get_logger(__name__)

# 필드 후보 (스키마 변경 대응 SSOT)
FIELD_CANDIDATES: dict[str, tuple[str, ...]] = {
    'name': ('BSSH_NM', 'UPSO_NM', 'ENTRPS_NM', '업소명', '상호명', '영업소명'),
    'addr': (
        'ADDR',
        'SITE_ADDR',
        'RDNMADR',
        'ROAD_NM_ADDR',
        '도로명주소',
        '소재지도로명주소',
        '영업장소재지',
        '소재지',
    ),
    'lot': ('JIBUN_ADDR', 'LOT_ADDR', '지번주소'),
    'phone': ('TELNO', 'TEL', '전화번호', '업소전화번호'),
    'biz': ('INDUTY_NM', 'INDUTY_CD_NM', '업종명', '업태구분명'),
    'designated': ('ASGN_FROM', 'ASGN_YMD', 'PRMISN_YMD', '지정일자', '허가일자', '지정시작일자'),
    'status': ('CLSBIZ_DVS_CD_NM', '영업상태', 'BIZ_STT_CD_NM'),
    'closed': ('CLSBIZ_DT', '폐업일자', 'CLOSE_DT'),
    'cancel': ('ASGN_CANCEL_YMD', '지정취소일자'),
    'menu': ('MAIN_MENU', 'MENU_NM', '대표메뉴', '주메뉴'),
    'hygiene_status': (
        'HG_ASGN_LV',  # 식품안전나라 C004 표준 필드명
        '지정등급',
        '적합여부',
    ),
}


def get_field(item: dict[str, Any], field_name: str) -> str:
    """필드 후보 목록에서 첫 번째로 매칭되는 값 추출"""
    if not isinstance(item, dict):
        return ''
    for key in FIELD_CANDIDATES.get(field_name, ()):
        val = item.get(key)
        if val:
            return str(val).strip()
    return ''


def extract_hygiene_certification(status: str) -> tuple[bool, str | None]:
    """위생등급 인증 상태 추출

    식품안전나라 C004 = 식품접객업소 위생등급 지정 현황
    - "적합": 위생등급 지정 완료
    - "부적합" 또는 기타: 미지정

    Returns:
        (is_certified, cert_label)
    """
    if not status:
        return False, None

    status = status.strip()

    if status == '적합':
        return True, 'hygiene_grade_certified'

    logger.debug(
        'food_safety_hygiene_status_not_certified',
        original_value=status,
    )
    return False, None


def map_to_cert_records(
    rows: list[dict[str, Any]],
    province: str | None = None,
    source: str = 'food_safety',
    cert_type: str = 'food_safety',
) -> list[CertRecord]:
    """원본 데이터 리스트를 CertRecord 리스트로 변환"""
    records: list[CertRecord] = []
    prefixes = match_prefixes(province) if province else None

    hygiene_certified_count = 0
    hygiene_not_certified_count = 0

    for item in rows:
        addr = get_field(item, 'addr')
        if not addr:
            continue

        if prefixes and not addr.startswith(prefixes):
            continue

        p, m, e = parse_addr_tokens(addr)

        clsbiz_dt = get_field(item, 'closed')
        cancel_dt = get_field(item, 'cancel')
        status = get_field(item, 'status')

        is_active = '폐업' not in status and not clsbiz_dt and not cancel_dt

        raw_hygiene = get_field(item, 'hygiene_status')
        is_hygiene_certified, hygiene_cert_label = extract_hygiene_certification(raw_hygiene)

        certs = [cert_type]
        if hygiene_cert_label:
            certs.append(hygiene_cert_label)

        record = CertRecord(
            source=source,
            cert_type=cert_type,
            raw_name=get_field(item, 'name'),
            raw_address=addr,
            province=p,
            municipality=m,
            emd=e,
            road_name=addr,
            lot_num=get_field(item, 'lot') or '',
            main_menu=get_field(item, 'menu'),
            main_menu_source='public_api' if get_field(item, 'menu') else None,
            phone=get_field(item, 'phone'),
            biz_type=get_field(item, 'biz'),
            designated_at=get_field(item, 'designated'),
            cancelled_at=cancel_dt or None,
            closed_at=clsbiz_dt or None,
            is_active=is_active,
            certs=certs,
            raw=item,
        )

        if record.is_valid():
            records.append(record)
            if is_hygiene_certified:
                hygiene_certified_count += 1
            else:
                hygiene_not_certified_count += 1

    if records:
        rate = hygiene_certified_count / len(records) * 100
        logger.info(
            'food_safety_mapper_complete',
            total=len(records),
            hygiene_certified=hygiene_certified_count,
            hygiene_not_certified=hygiene_not_certified_count,
            certification_rate=f'{rate:.1f}%',
        )

    return records
