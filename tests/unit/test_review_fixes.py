"""최종 리뷰 반영: dedup salt 안정성, 폐업 레코드 전송"""

from datetime import date

from bareun_pipeline.domain import dedup
from bareun_pipeline.domain.record import CertRecord
from bareun_pipeline.gold.repository.mapper import to_db_rows


def test_salt_falls_back_to_settings_not_cwd(monkeypatch):
    """.env 의 DEDUP_SALT 는 pydantic settings 에만 들어간다.
    os.environ 에 없어도 settings 값을 써야 실행 폴더가 바뀌어도 dedup_key 가 같다."""
    monkeypatch.delenv('DEDUP_SALT', raising=False)
    monkeypatch.delenv('dedup_salt', raising=False)

    class FakeSettings:
        dedup_salt = 'settings-salt-123'

    monkeypatch.setattr(dedup, 'get_settings', lambda: FakeSettings(), raising=False)
    assert dedup._get_salt() == 'settings-salt-123'


def test_closed_record_is_sent_as_permanently_closed():
    closed = CertRecord(
        source='safe_restaurant',
        cert_type='safe_restaurant',
        dedup_key='k-closed',
        raw_name='폐업한식당',
        raw_address='제주특별자치도 제주시 신산로 71',
        road_name='제주특별자치도 제주시 신산로 71',
        closed_at=date(2026, 11, 1),
        is_active=False,
    )
    rows = to_db_rows([closed])
    assert len(rows) == 1
    assert rows[0]['operational_status'] == 'permanently_closed'


def test_cancelled_certification_does_not_assert_the_cert():
    """지정 취소된 인증 레코드가 certs 합집합으로 인증을 다시 붙이면 안 된다."""
    cancelled = CertRecord(
        source='model_restaurant',
        cert_type='model_restaurant',
        dedup_key='k-cancel',
        raw_name='취소된식당',
        raw_address='제주특별자치도 제주시 서사로 1',
        road_name='제주특별자치도 제주시 서사로 1',
        certs=['model_restaurant'],
        cancelled_at=date(2026, 10, 1),
    )
    rows = to_db_rows([cancelled])
    assert rows == [] or rows[0]['certs'] is None
