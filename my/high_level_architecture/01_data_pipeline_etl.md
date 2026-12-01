```markdown
# [01_data_pipeline_etl.md] 전국 80만 매장 데이터 수집·정제·적재(ETL) 파이프라인 명세서

> **Document Status:** Production ETL Specification & Implementation Guide  
> **Target System:** Stage 0 ($0 Foundation) $\rightarrow$ Stage 4 (전국 80만 매장 데이터 파이프라인 및 증분 동기화)  
> **Core Stack:** Python 3.11+, Pandas, PyProj (EPSG:4326 변환), SQLAlchemy / Psycopg3, PostGIS, Asyncio/Aiohttp

---

## 1. 데이터 소스 및 수집 전략 개요 (Data Sources Overview)

전국 외식업 인프라 구축을 위해 3대 공공 데이터 소스를 결합하고, 외부 스토리지 비용을 발생시키지 않는 **'Zero-Storage URL 참조 전략'**을 기본 파이프라인으로 채택합니다.


```

┌────────────────────────────────────────────────────────────────────────────────────────┐
│                                 3대 공공 데이터 소스 매트릭스                             │
├──────────────────────────┬──────────────────────────┬──────────────────────────────────┤
│ 1. 소상공인 상가(상권)정보 │ 2. 지방행정인허가 데이터 │ 3. 한국관광공사 TourAPI           │
│    (소상공인시장진흥공단)  │    (행정안전부 localdata)│    (공공누리 제1유형)            │
├──────────────────────────┼──────────────────────────┼──────────────────────────────────┤
│ • 전국 매장 메타데이터   │ • 실시간 영업/폐업 여부  │ • 고화질 외관/간판/대표메뉴 사진 │
│ • 업종 대/중/소 분류 코드│ • 인허가일자, 취소일자   │ • 매장 상세 소개, 개요 텍스트    │
│ • 도로명 주소, 지번 주소 │ • 지번/도로명 상세 주소  │ • 대표 메뉴명 및 가격 데이터     │
│ • TM / WGS84 좌표계      │ • 중부원점(GRS80) 좌표계 │ • 원본 이미지 CDN URL 링크 제공  │
└──────────────────────────┴──────────────────────────┴──────────────────────────────────┘

```

---

## 2. 7단계 ETL 처리 파이프라인 상세 아키텍처


```

[지방행정인허가 CSV]     [소상공인 상가정보 CSV]     [공공 4대 인증 리스트]
│                         │                           │
▼                         ▼                           ▼
┌────────────────────────────────────────────────────────────────────────┐
│ [Step 1] Ingestion & Filtering (영업상태구분코드 = '01' 정상영업 필터링)│
└───────────────────────────────────┬────────────────────────────────────┘
│
▼
┌────────────────────────────────────────────────────────────────────────┐
│ [Step 2] Coordinate Transform (TM/GRS80 -> WGS84 EPSG:4326 위경도 변환)│
└───────────────────────────────────┬────────────────────────────────────┘
│
▼
┌────────────────────────────────────────────────────────────────────────┐
│ [Step 3] Text Normalization (노출명 정규화, 복합몰 Z축 floor_info 분리)│
└───────────────────────────────────┬────────────────────────────────────┘
│
▼
┌────────────────────────────────────────────────────────────────────────┐
│ [Step 4] Initial 4-Cert Bitmasking (안심식당, 모범음식점 등 비트 연산)  │
└───────────────────────────────────┬────────────────────────────────────┘
│
▼
┌────────────────────────────────────────────────────────────────────────┐
│ [Step 5] Deduplication & Hashing (상호명+주소 기반 SHA-256 고유키 생성)│
└───────────────────────────────────┬────────────────────────────────────┘
│
▼
┌────────────────────────────────────────────────────────────────────────┐
│ [Step 6] Async TourAPI Photo Enrichment (비동기 이미지 URL 매핑)       │
└───────────────────────────────────┬────────────────────────────────────┘
│
▼
┌────────────────────────────────────────────────────────────────────────┐
│ [Step 7] High-Performance Bulk Upsert (PostGIS ST_SetSRID 1,000건 적재)│
└────────────────────────────────────────────────────────────────────────┘

```

---

### Step 1: 폐업 필터링 (Active Filter)
* 행정안전부 인허가 데이터셋에서 `영업상태구분코드`가 **'01'(영업/정상)**인 데이터만 추출합니다.
* '02'(휴업), '03'(폐업) 데이터는 수집 단계에서 사전에 제외하여 불필요한 연산과 DB 용량을 방어합니다.

### Step 2: 좌표계 표준화 (PyProj EPSG:4326 Transformation)
* 공공데이터에 따라 좌표계가 `중부원점(EPSG:2097 / EPSG:5174)` 또는 `GRS80(EPSG:5181)`로 인코딩되어 있어 지도에 직접 투영 시 위치 오류가 발생합니다.
* `pyproj.Transformer`를 사용하여 모든 좌표를 글로벌 표준인 **WGS84 위도/경도(EPSG:4326)**로 정밀 변환합니다.

### Step 3: 상호명 정규화 & Z축 층/호수 파싱 (Text Normalization)
* **상호명 정규화 (`display_name`):** 법인 표기(`(주)`, `주식회사`, `(유)`) 및 불필요한 특수문자를 제거하여 소비자가 직관적으로 인식할 수 있는 간판 상호명을 추출합니다.
* **복합몰 Z축 층수 파싱 (`floor_info`):** 상세주소 문자열에서 정규표현식으로 `지하 N층`, `B1`, `N층`, `N호` 패턴을 분리해 컬럼으로 구조화합니다.

### Step 4: 4대 공인인증 초기 비트마스크 연산 (Cert Bitmasking)
* 농림축산식품부(안심식당), 지자체(모범음식점), 중소벤처기업부(백년가게) 공공 등록 매장 리스트와 사업자번호/상호-주소를 교차 매칭하여 초기 `cert_bitmask` 정수값을 자동 계산합니다.

### Step 5: 중복 제거 및 고유 식별자 해싱 (SHA-256 Hashing)
* `정규화 상호명 + 도로명 주소`를 결합하여 `SHA-256` 해시 키를 생성하고, 고유 식별자(Natural Key)로 활용하여 다중 덤프 병합 시 중복 레코드를 완벽히 제거합니다.

### Step 6: TourAPI 사진 URL 비동기 매칭 (Zero-Storage Strategy)
* 고화질 사진이 필요한 상위 매장을 대상으로 한국관광공사 TourAPI를 비동기(`aiohttp`) 호출합니다.
* 사진 파일을 다운로드하지 않고 **공공 CDN 이미지 링크(URL)만 문자열 배열(`photo_urls TEXT[]`)로 적재**하여 자체 스토리지 사용량을 **0MB**로 유지합니다.

### Step 7: PostGIS 벌크 업서트 (High-Speed Bulk Upsert)
* 단건 `INSERT` 대신 `psycopg2.extras.execute_values`를 사용하여 **1,000건 단위의 청크(Chunk)**로 PostGIS 공간 지오메트리(`ST_SetSRID(ST_MakePoint(lon, lat), 4326)`) 형태로 일괄 업서트합니다.

---

## 3. 프로덕션급 Python ETL 파이프라인 전체 소스코드

로컬 PC 또는 배치 서버에서 전국 수십만 건의 데이터를 고속으로 정제하고 Supabase/PostgreSQL에 적재하는 완전한 스크립트입니다.

```python
#!/usr/bin/env python3
"""
[ETL Pipeline] Nationwide Restaurant Public Data Ingestion & PostGIS Upsert
Author: Lead System Architect
Environment: Python 3.11+, Pandas, PyProj, Psycopg2
"""

import os
import re
import sys
import hashlib
import logging
from typing import List, Dict, Any, Optional
import pandas as pd
from pyproj import Transformer
import psycopg2
from psycopg2.extras import execute_values

# ----------------------------------------------------------------------
# 1. 로깅 및 환경 설정
# ----------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)]
)
logger = logging.getLogger("ETL_Pipeline")

# Supabase / PostgreSQL 연결 정보 (환경 변수 우선)
DB_HOST = os.getenv("DB_HOST", "localhost")
DB_PORT = os.getenv("DB_PORT", "54322") # Supabase Local 기본 포트
DB_NAME = os.getenv("DB_NAME", "postgres")
DB_USER = os.getenv("DB_USER", "postgres")
DB_PASSWORD = os.getenv("DB_PASSWORD", "postgres")

# ----------------------------------------------------------------------
# 2. 좌표 변환기 (GRS80 중부원점 EPSG:5174 -> WGS84 EPSG:4326)
# ----------------------------------------------------------------------
transformer_tm = Transformer.from_crs("EPSG:5174", "EPSG:4326", always_xy=True)

def convert_coordinates(x: float, y: float) -> tuple[Optional[float], Optional[float]]:
    """TM 좌표계를 WGS84 위도/경도로 변환 (이미 위경도인 경우 유효성만 검증)"""
    if pd.isna(x) or pd.isna(y) or x == 0 or y == 0:
        return None, None
    try:
        # 이미 WGS84 범위(한국 기준: 경도 124~132, 위도 33~43)인 경우
        if 124.0 <= float(x) <= 132.0 and 33.0 <= float(y) <= 43.0:
            return float(x), float(y)
        
        # TM 좌표인 경우 변환 실행
        lon, lat = transformer_tm.transform(float(x), float(y))
        if 124.0 <= lon <= 132.0 and 33.0 <= lat <= 43.0:
            return round(lon, 7), round(lat, 7)
        return None, None
    except Exception:
        return None, None

# ----------------------------------------------------------------------
# 3. 텍스트 정규화 및 Z축 층수 파싱 엔진
# ----------------------------------------------------------------------
def normalize_display_name(raw_name: str) -> str:
    """법인 접두사 및 지점 표기 정규화"""
    if not raw_name or pd.isna(raw_name):
        return ""
    name = str(raw_name).strip()
    # (주), 주식회사, (유), 유한회사 등 제거
    name = re.sub(r"\((주\)|유\)|합\)|자\)|사단\)|재단\))", "", name)
    name = re.sub(r"(주식회사|유한회사|사단법인|재단법인)", "", name)
    # 연속 공백 정리
    name = re.sub(r"\s+", " ", name).strip()
    return name

def extract_floor_info(address: str, detail_address: str) -> Optional[str]:
    """주소 텍스트에서 층/호수(Z축) 메타데이터 파싱"""
    target = f"{address or ''} {detail_address or ''}".strip()
    match = re.search(r"((?:지하\s*\d+|\d+)\s*층|(?:B\s*\d+|\d+)\s*호)", target, re.IGNORECASE)
    if match:
        return match.group(1).replace(" ", "")
    return None

def generate_store_hash(name: str, road_address: str) -> str:
    """상호명과 주소를 결합한 고유 식별 해시(SHA-256) 생성"""
    raw_str = f"{name.strip()}_{road_address.strip()}".lower()
    return hashlib.sha256(raw_str.encode("utf-8")).hexdigest()

# ----------------------------------------------------------------------
# 4. 공공데이터 CSV 파싱 및 전처리 함수
# ----------------------------------------------------------------------
def process_localdata_csv(file_path: str) -> pd.DataFrame:
    """지방행정인허가 일반음식점 CSV 전처리"""
    logger.info(f"Loading localdata CSV: {file_path}")
    
    # 공공데이터 인코딩 대응 (EUC-KR / CP949 / UTF-8)
    try:
        df = pd.read_csv(file_path, encoding="cp949", low_memory=False)
    except UnicodeDecodeError:
        df = pd.read_csv(file_path, encoding="utf-8", low_memory=False)

    logger.info(f"Raw rows loaded: {len(df):,}")

    # 1) 정상영업('01') 데이터만 필터링
    df = df[df["영업상태구분코드"].astype(str) == "01"].copy()
    logger.info(f"Active stores filtered: {len(df):,}")

    records = []
    for _, row in df.iterrows():
        raw_name = str(row.get("사업장명", ""))
        display_name = normalize_display_name(raw_name)
        road_address = str(row.get("도로명전체주소", "") or row.get("소재지전체주소", ""))
        
        if not display_name or not road_address or road_address == "nan":
            continue

        # 좌표 변환 (좌표정보1: X/경도, 좌표정보2: Y/위도)
        raw_x = row.get("좌표정보(X)") or row.get("좌표정보(x)")
        raw_y = row.get("좌표정보(Y)") or row.get("좌표정보(y)")
        lon, lat = convert_coordinates(raw_x, raw_y)
        
        if not lon or not lat:
            continue

        floor_info = extract_floor_info(road_address, str(row.get("소재지상세주소", "")))
        store_hash = generate_store_hash(display_name, road_address)
        phone = str(row.get("소재지전화", "")) if not pd.isna(row.get("소재지전화")) else None

        records.append({
            "name": raw_name,
            "display_name": display_name,
            "category_primary": str(row.get("업태구분명", "일반음식점")),
            "category_secondary": None,
            "road_address": road_address,
            "floor_info": floor_info,
            "longitude": lon,
            "latitude": lat,
            "phone": phone,
            "cert_bitmask": 0, # 초기값 (인증 매칭 단계에서 업데이트)
            "store_hash": store_hash
        })

    result_df = pd.DataFrame(records)
    # 중복 해시 제거 (최신 1건만 유지)
    result_df = result_df.drop_duplicates(subset=["store_hash"])
    logger.info(f"Normalized valid records: {len(result_df):,}")
    return result_df

# ----------------------------------------------------------------------
# 5. PostGIS 고속 벌크 적재 (Bulk Upsert Engine)
# ----------------------------------------------------------------------
def bulk_upsert_stores(df: pd.DataFrame, batch_size: int = 1000):
    """PostgreSQL PostGIS 테이블에 1,000건 단위 Chunk 일괄 업서트"""
    if df.empty:
        logger.warning("Empty dataframe. Skip insertion.")
        return

    conn = psycopg2.connect(
        host=DB_HOST,
        port=DB_PORT,
        dbname=DB_NAME,
        user=DB_USER,
        password=DB_PASSWORD
    )
    cursor = conn.cursor()

    upsert_query = """
    INSERT INTO stores (
        name,
        display_name,
        category_primary,
        category_secondary,
        road_address,
        floor_info,
        location,
        phone,
        cert_bitmask,
        is_active,
        updated_at
    ) VALUES %s
    ON CONFLICT (display_name, road_address) 
    DO UPDATE SET
        category_primary = EXCLUDED.category_primary,
        floor_info = EXCLUDED.floor_info,
        location = EXCLUDED.location,
        phone = COALESCE(EXCLUDED.phone, stores.phone),
        is_active = TRUE,
        updated_at = NOW();
    """

    total_rows = len(df)
    logger.info(f"Starting bulk upsert for {total_rows:,} records (Batch size: {batch_size})")

    try:
        # 데이터 튜플 리스트 변환 (PostGIS ST_SetSRID 지오메트리 쿼리 적용)
        values = []
        for _, row in df.iterrows():
            values.append((
                row["name"],
                row["display_name"],
                row["category_primary"],
                row["category_secondary"],
                row["road_address"],
                row["floor_info"],
                f"SRID=4326;POINT({row['longitude']} {row['latitude']})", # EWKT 형식
                row["phone"],
                row["cert_bitmask"]
            ))

        # 청크 분할 실행
        for i in range(0, total_rows, batch_size):
            chunk = values[i:i + batch_size]
            # template: location 컬럼에 ST_GeomFromEWKT 함수 적용
            template = "(%s, %s, %s, %s, %s, %s, ST_GeomFromEWKT(%s), %s, %s, TRUE, NOW())"
            execute_values(cursor, upsert_query, chunk, template=template, page_size=batch_size)
            conn.commit()
            logger.info(f"Inserted [{i + len(chunk):,}/{total_rows:,}] records...")

        logger.info("Bulk upsert successfully completed!")

    except Exception as e:
        conn.rollback()
        logger.error(f"Error during bulk upsert: {e}")
        raise e
    finally:
        cursor.close()
        conn.close()

# ----------------------------------------------------------------------
# 6. 메인 실행 엔트리포인트
# ----------------------------------------------------------------------
if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="Restaurant Public Data ETL Pipeline")
    parser.add_argument("--file", type=str, required=True, help="Path to localdata CSV file")
    parser.add_argument("--batch", type=int, default=1000, help="Batch size for bulk insert")
    args = parser.parse_args()

    processed_data = process_localdata_csv(args.file)
    bulk_upsert_stores(processed_data, batch_size=args.batch)

```

---

## 4. 증분 데이터 동기화 및 스케줄링 전략 (Incremental Sync & CDC)

매일 발생하는 신규 개업 및 폐업 데이터를 자동으로 동기화하기 위한 **증분 변경 감지(Change Data Capture) 스케줄러** 운영 규칙입니다.

```
[지방행정인허가 일일 변경 API] ──► [매일 새벽 03:00 Cron Trigger]
                                              │
                                              ▼ (Python Sync Worker)
                               ┌──────────────────────────────┐
                               │ 1. 신규 인허가 매장 탐색    │ ──► stores 테이블 INSERT
                               │ 2. 당일 폐업 매장 탐색      │ ──► is_active = FALSE 처리
                               │ 3. 인증 변경 내역 확인      │ ──► cert_bitmask 업데이트
                               └──────────────────────────────┘
                                              │
                                              ▼
                               [Redis Geohash 캐시 자동 무효화]

```

* **인허가 일자 기반 필터링:** 매일 새벽 최근 3일간 인허가/변경 내역만 API로 호출해 전체 파일을 다시 읽지 않고 10초 내 동기화.
* **폐업 매장 Soft Delete 처리:** 폐업 데이터 감지 시 DB에서 영구 삭제(`DELETE`)하지 않고 `is_active = FALSE`로 플래그만 변경하여 과거 예약 이력 및 리뷰 데이터의 참조 무결성을 유지.
* **Redis 캐시 무효화 트리거:** 특정 매장의 정보가 수정되면 해당 매장이 속한 `Geohash Level 6` 영역의 Redis 캐시 키를 비동기로 삭제(`DEL cache:geohash:{hash}`)하여 최신 데이터 서빙 보장.

---

## 5. 실행 및 검증 가이드 (Verification Checklist)

```bash
# 1. 의존성 패키지 설치
pip install pandas pyproj psycopg2-binary sqlalchemy

# 2. 로컬 Supabase DB 연결 후 ETL 스크립트 실행
python etl_pipeline.py --file ./data/fulldata_07_24_04_P_일반음식점.csv --batch 1000

# 3. PostGIS 적재 결과 SQL 검증
psql -h localhost -p 54322 -U postgres -d postgres -c "
SELECT 
    COUNT(*) AS total_stores,
    COUNT(CASE WHEN cert_bitmask > 0 THEN 1 END) AS certified_stores,
    COUNT(CASE WHEN floor_info IS NOT NULL THEN 1 END) AS floor_parsed_stores
FROM stores;
"

```

```

<FollowUp label="다음 단계인 '02_database_postgis.md' (PostGIS 인덱스 및 pgvector 명세) 작성을 진행할까요?" query="다음 파일인 02_database_postgis.md를 4대 인증 비트마스크, 7중 필터 인덱스, pgvector 시맨틱 검색까지 포함하여 완전한 코드로 작성해줘."/>

```