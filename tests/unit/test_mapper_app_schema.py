"""Gold mapper → 앱 스키마(prod restaurants) payload 검증

스펙: bareun-app/docs/superpowers/specs/2026-12-01-schema-alignment-design.md §4.2
"""

from bareun_pipeline.domain.cert_names import canonical_certs, public_phone
from bareun_pipeline.domain.record import CertRecord
from bareun_pipeline.gold.repository.mapper import to_db_row

EXPECTED_KEYS = {
    'store_name',
    'si',
    'sigungu',
    'emd',
    'road_name',
    'lot_num',
    'lat',
    'lng',
    'phone',
    'biz_type',
    'certs',
    'main_menu',
    'menus',
    'data_source',
    'dedup_key',
    'quality_score',
    'cuisine_tags',
    'nutrient_tags',
    'cooking_tags',
    'ingredient_tags',
    'regional_tags',
    'allergen_tags',
    'occasion_tags',
    'avoid_tags',
    'hygiene_grade',
    'operational_status',
    'business_hours',
    'photos',
}


def test_canonical_certs_maps_known_and_drops_others():
    assert canonical_certs(
        ['low_sodium', 'safe_restaurant', 'tourist_info', 'hygiene_grade_A']
    ) == ('나트륨 줄이기 실천음식점,안심식당')


def test_canonical_certs_uses_standard_order_and_dedupes():
    assert (
        canonical_certs(['safe_restaurant', 'food_safety', 'safe_restaurant'])
        == '식품안심업소,안심식당'
    )


def test_canonical_certs_empty_is_none():
    assert canonical_certs([]) is None
    assert canonical_certs(None) is None


def test_public_phone_drops_mobile_numbers():
    assert public_phone('010-1234-5678') is None
    assert public_phone('01012345678') is None


def test_public_phone_keeps_store_numbers():
    assert public_phone(' 064-123-4567 ') == '064-123-4567'
    assert public_phone(None) is None


def _record(**kw) -> CertRecord:
    base = {
        'source': 'model_restaurant',
        'cert_type': 'model_restaurant',
        'dedup_key': 'k1',
        'raw_name': '가리본가',
        'raw_address': '제주특별자치도 제주시 서사로 1',
        'province': '제주특별자치도',
        'municipality': '제주시',
        'emd': '삼도일동',
        'road_name': '제주특별자치도 제주시 서사로 1',
        'lot_num': '제주특별자치도 제주시 삼도일동 1',
        'phone': '064-123-4567',
        'certs': ['model_restaurant'],
        'menus': ['국밥', ''],
        'cuisine_tags': ['한식'],
    }
    base.update(kw)
    return CertRecord(**base)


def test_to_db_row_uses_app_column_names():
    rec = _record()
    row = to_db_row(rec)
    assert set(row) == EXPECTED_KEYS
    assert row['si'] == '제주특별자치도'
    assert row['sigungu'] == '제주시'
    assert row['road_name'] == '제주특별자치도 제주시 서사로 1'
    assert row['certs'] == '모범음식점'
    assert row['menus'] == ['국밥']
    assert row['cuisine_tags'] == ['한식']
    assert rec.phone is not None
    assert row['phone'] == rec.phone  # CertRecord 가 정규화한 대표번호 그대로 (해시 아님)


def test_to_db_row_never_stores_mobile_phone():
    assert to_db_row(_record(phone='010-9999-8888'))['phone'] is None
