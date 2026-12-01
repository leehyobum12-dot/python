-- ============================================================
-- Migration: 사진 카테고리 구조 확정 + 전체 컬럼 주석 (v5.1)
-- 실행 순서: 003_pipeline_fields.sql 이후
-- ============================================================

-- ─── photos jsonb 표준 구조 가이드 ─────────────────────────
-- photos: [
--   {
--     "url": "https://...",            -- 사진 URL
--     "category": "unknown",           -- exterior|interior|food|menu_board|certificate|unknown
--     "source": "tourist_info",        -- 수집 소스
--     "fetched_at": "2026-08-23T00:00" -- 수집 시각
--   }
-- ]
-- ※ API 수집 사진은 category='unknown' 저장 (추측 금지)
-- ※ 사장님 인증서 이미지는 'certificate', 업로드 시 사용자가 직접 선택

COMMENT ON TABLE public.restaurants IS '식당 마스터 (Gold SSOT)';
COMMENT ON COLUMN public.restaurants.id IS '고유 ID';
COMMENT ON COLUMN public.restaurants.store_name IS '상호명';
COMMENT ON COLUMN public.restaurants.province IS '시도';
COMMENT ON COLUMN public.restaurants.municipality IS '시군구';
COMMENT ON COLUMN public.restaurants.emd IS '읍면동';
COMMENT ON COLUMN public.restaurants.region IS '지역 통합키 (Generated, 자동)';
COMMENT ON COLUMN public.restaurants.address_road IS '도로명주소';
COMMENT ON COLUMN public.restaurants.address_lotnum IS '지번주소';
COMMENT ON COLUMN public.restaurants.main_menu IS '대표메뉴';
COMMENT ON COLUMN public.restaurants.main_menu_source IS '대표메뉴 출처';
COMMENT ON COLUMN public.restaurants.menus IS '메뉴 목록';
COMMENT ON COLUMN public.restaurants.menus_source IS '메뉴 출처';
COMMENT ON COLUMN public.restaurants.quality_score IS '품질점수 0~100';
COMMENT ON COLUMN public.restaurants.low_sodium_menu IS '저나트륨 메뉴';
COMMENT ON COLUMN public.restaurants.biz_type IS '업종';
COMMENT ON COLUMN public.restaurants.lat IS '위도 (WGS84)';
COMMENT ON COLUMN public.restaurants.lng IS '경도 (WGS84)';
COMMENT ON COLUMN public.restaurants.geog IS 'PostGIS 지리좌표 (트리거 자동)';
COMMENT ON COLUMN public.restaurants.certs IS '인증 배지 배열';
COMMENT ON COLUMN public.restaurants.cuisine_tags IS '요리 태그';
COMMENT ON COLUMN public.restaurants.nutrient_tags IS '영양 태그';
COMMENT ON COLUMN public.restaurants.cooking_tags IS '조리법 태그';
COMMENT ON COLUMN public.restaurants.ingredient_tags IS '재료 태그';
COMMENT ON COLUMN public.restaurants.regional_tags IS '지역 태그';
COMMENT ON COLUMN public.restaurants.allergen_tags IS '알레르기 태그';
COMMENT ON COLUMN public.restaurants.occasion_tags IS '상황 태그';
COMMENT ON COLUMN public.restaurants.avoid_tags IS '회피 태그 (알레르기 기반)';
COMMENT ON COLUMN public.restaurants.naver_url IS '네이버 플레이스 URL';
COMMENT ON COLUMN public.restaurants.mapped_food_code IS '매핑된 표준식품 코드';
COMMENT ON COLUMN public.restaurants.est_sodium_mg IS '추정 나트륨(mg)';
COMMENT ON COLUMN public.restaurants.confidence_score IS '매핑 신뢰도';
COMMENT ON COLUMN public.restaurants.is_measurable IS '나트륨 측정 가능 여부';
COMMENT ON COLUMN public.restaurants.dedup_key IS '중복제거 키 (Unique)';
COMMENT ON COLUMN public.restaurants.data_source IS '수집 소스';
COMMENT ON COLUMN public.restaurants.designated_at IS '인증 지정일';
COMMENT ON COLUMN public.restaurants.owner_id IS '연동된 사장님 ID';
COMMENT ON COLUMN public.restaurants.phone IS '전화번호 (salted 해시)';
COMMENT ON COLUMN public.restaurants.business_days IS '영업 요일';
COMMENT ON COLUMN public.restaurants.open_time IS '오픈 시간';
COMMENT ON COLUMN public.restaurants.close_time IS '마감 시간';
COMMENT ON COLUMN public.restaurants.closed_days IS '휴무일';
COMMENT ON COLUMN public.restaurants.is_verified IS '인증 여부';
COMMENT ON COLUMN public.restaurants.is_closed IS '폐업 여부';
COMMENT ON COLUMN public.restaurants.hygiene_grade IS '위생등급 (갑/을/병)';
COMMENT ON COLUMN public.restaurants.closed_at IS '폐업일';
COMMENT ON COLUMN public.restaurants.business_hours IS '영업시간 jsonb';
COMMENT ON COLUMN public.restaurants.photos IS '사진 배열 (카테고리 포함 jsonb)';
COMMENT ON COLUMN public.restaurants.created_at IS '생성 시각';
COMMENT ON COLUMN public.restaurants.updated_at IS '수정 시각';
COMMENT ON COLUMN public.restaurants.last_verified_at IS '최종 검증 시각';

COMMENT ON TABLE public.raw_certifications IS '원본 수집 데이터 (Bronze, 불변)';
COMMENT ON COLUMN public.raw_certifications.source IS '수집 어댑터';
COMMENT ON COLUMN public.raw_certifications.batch_id IS '배치 ID';
COMMENT ON COLUMN public.raw_certifications.source_key IS '소스 기본키';
COMMENT ON COLUMN public.raw_certifications.raw IS '원본 jsonb';
COMMENT ON COLUMN public.raw_certifications.collected_at IS '수집 시각';

COMMENT ON TABLE public.profiles IS '사용자 프로필';
COMMENT ON COLUMN public.profiles.user_type IS 'member/owner/admin';
COMMENT ON COLUMN public.profiles.nickname IS '닉네임';
COMMENT ON COLUMN public.profiles.provider IS '로그인 제공사';

COMMENT ON TABLE public.user_health IS '사용자 건강 정보';
COMMENT ON COLUMN public.user_health.diseases IS '질환 목록';
COMMENT ON COLUMN public.user_health.stages IS '질환 단계 jsonb';

COMMENT ON TABLE public.standard_food_db IS '표준 식품 DB (영양성분)';
COMMENT ON COLUMN public.standard_food_db.food_code IS '표준 식품 코드';
COMMENT ON COLUMN public.standard_food_db.sodium_mg IS '나트륨(mg)';
COMMENT ON COLUMN public.standard_food_db.food_embedding IS '임베딩 벡터(1536)';

COMMENT ON TABLE public.owner_verifications IS '사장님 인증 심사';
COMMENT ON COLUMN public.owner_verifications.biz_reg_number IS '사업자등록번호';
COMMENT ON COLUMN public.owner_verifications.cert_paths IS '인증서 경로 jsonb';
COMMENT ON COLUMN public.owner_verifications.status IS 'pending/approved/rejected';

COMMENT ON TABLE public.device_tokens IS '푸시 토큰';
COMMENT ON TABLE public.notifications IS '알림';

ANALYZE public.restaurants;