"""process_gold 가 loader 에 CertRecord(원본)를 넘기는지 검증

버그: transform 결과(GoldRestaurant)를 CertRecord 전용 loader(to_db_rows → is_valid())에
넘겨 AttributeError 로 적재가 항상 실패했다.
"""

from bareun_pipeline.domain.record import CertRecord
from bareun_pipeline.gold.pipeline import process_gold


class FakeLoader:
    def __init__(self):
        self.received = None

    def load_batch(self, records, run_analyze=True):
        self.received = records
        return len(records)


def _record() -> CertRecord:
    return CertRecord(
        source='safe_restaurant',
        cert_type='safe_restaurant',
        raw_name='곽지곤지암해장국',
        raw_address='제주특별자치도 제주시 애월읍 곽지1길 4',
        province='제주특별자치도',
        municipality='제주시',
        emd='애월읍',
        road_name='제주특별자치도 제주시 애월읍 곽지1길 4',
        certs=['safe_restaurant'],
    )


def test_process_gold_passes_cert_records_with_dedup_key_to_loader():
    loader = FakeLoader()
    result = process_gold([_record()], skip_export=True, run_analyze=False, loader=loader)

    assert result['loaded_count'] == 1
    assert loader.received is not None and len(loader.received) == 1
    sent = loader.received[0]
    assert isinstance(sent, CertRecord)
    assert sent.dedup_key
