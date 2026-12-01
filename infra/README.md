# Infrastructure layer

이 디렉터리는 데이터베이스, 스키마, 배포 및 운영 자산을 보관합니다.

권장 구성:

- `supabase/`: 자체 SQL, 마이그레이션, 정책 정의
- `deploy/`: 배포 관련 스크립트
- `monitoring/`: 모니터링/알림 설정

프로젝트는 현재 Supabase SQL 및 배포 관련 터미널 산출물이 별도 위치에 둬야 하므로, 이 구조를 기준으로 확장합니다.

## ⚠️ DB 스키마 기준(SSOT) 변경 — 2026-12-01

- **현재 기준**: `bareun-app/supabase/migrations/` (앱 저장소, prod `bareun-app-prod`에 연결된 CLI 폴더)
  - `20261201000000_009_align_app_schema.sql` — 앱 컬럼 체계(`si/sigungu/emd/road_name/lot_num`, `certs` 쉼표 문자열)로 정렬,
    008의 전국 확장 컬럼(태그 7종·`menus`·`photos`·`business_hours` 등)과 `bulk_upsert_restaurants` 흡수
- **`infra/supabase/migrations/001~008`은 폐기·참고용**이다. 실행하지 말 것.
  - 008은 `DROP TABLE ... CASCADE`로 시작하는 Clean Slate 스크립트라 운영 DB에 적용하면 회원·가게 데이터가 모두 삭제된다.
- 파이프라인 적재 컬럼은 `src/bareun_pipeline/gold/repository/mapper.py`의 `to_db_row()`가 009 RPC 시그니처에 맞춰 생성한다.
- 설계: `bareun-app/docs/superpowers/specs/2026-12-01-schema-alignment-design.md`
