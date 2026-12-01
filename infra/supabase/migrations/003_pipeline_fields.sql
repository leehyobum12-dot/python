-- ============================================================
-- Migration: 파이프라인 신규 필드 추가 (v5.0)
-- 목적: Tourist Info(영업시간, 사진) 및 General(위생등급, 폐업) 데이터 저장
-- ============================================================

-- Step 1: 신규 컬럼 추가
ALTER TABLE public.restaurants
  ADD COLUMN IF NOT EXISTS hygiene_grade text,
  ADD COLUMN IF NOT EXISTS closed_at date,
  ADD COLUMN IF NOT EXISTS business_hours jsonb DEFAULT '{}',
  ADD COLUMN IF NOT EXISTS photos jsonb DEFAULT '[]';

-- Step 2: bulk_upsert_restaurants 함수 업데이트 (신규 필드 병합 로직 추가)
CREATE OR REPLACE FUNCTION public.bulk_upsert_restaurants(payload jsonb)
RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE affected integer;
BEGIN
  CREATE TEMP TABLE tmp_rests ON COMMIT DROP AS
  SELECT * FROM jsonb_to_recordset(payload) AS x(
    store_name text, province text, municipality text, emd text,
    address_road text, address_lotnum text,
    main_menu text, main_menu_source text,
    menus text[], menus_source text,
    quality_score smallint,
    lat double precision, lng double precision,
    phone text, biz_type text, certs text[],
    data_source text, designated_at date, dedup_key text,
    cuisine_tags text[], nutrient_tags text[], cooking_tags text[],
    ingredient_tags text[], regional_tags text[], allergen_tags text[],
    occasion_tags text[], avoid_tags text[],
    -- 🆕 신규 필드
    hygiene_grade text,
    closed_at date,
    business_hours jsonb,
    photos jsonb
  );

  INSERT INTO public.restaurants AS r (
    store_name, province, municipality, emd, address_road, address_lotnum,
    main_menu, main_menu_source, menus, menus_source, quality_score,
    lat, lng, phone, biz_type, certs, data_source, designated_at, dedup_key,
    cuisine_tags, nutrient_tags, cooking_tags, ingredient_tags,
    regional_tags, allergen_tags, occasion_tags, avoid_tags,
    hygiene_grade, closed_at, business_hours, photos,
    is_verified, is_closed, last_verified_at
  )
  SELECT store_name, province, municipality, emd, address_road, address_lotnum,
         main_menu, main_menu_source, COALESCE(menus, '{}'), menus_source, COALESCE(quality_score, 0),
         lat, lng, phone, biz_type, COALESCE(certs, '{}'), data_source, designated_at, dedup_key,
         COALESCE(cuisine_tags, '{}'), COALESCE(nutrient_tags, '{}'), COALESCE(cooking_tags, '{}'), 
         COALESCE(ingredient_tags, '{}'), COALESCE(regional_tags, '{}'), COALESCE(allergen_tags, '{}'),
         COALESCE(occasion_tags, '{}'), COALESCE(avoid_tags, '{}'),
         hygiene_grade, closed_at, COALESCE(business_hours, '{}'), COALESCE(photos, '[]'),
         true, false, now()
  FROM tmp_rests
  ON CONFLICT (dedup_key) WHERE dedup_key IS NOT NULL
  DO UPDATE SET
    certs = (SELECT ARRAY(SELECT DISTINCT unnest(COALESCE(r.certs,'{}') || COALESCE(EXCLUDED.certs,'{}')))),
    cuisine_tags    = (SELECT ARRAY(SELECT DISTINCT unnest(COALESCE(r.cuisine_tags,'{}') || COALESCE(EXCLUDED.cuisine_tags,'{}')))),
    nutrient_tags   = (SELECT ARRAY(SELECT DISTINCT unnest(COALESCE(r.nutrient_tags,'{}') || COALESCE(EXCLUDED.nutrient_tags,'{}')))),
    cooking_tags    = (SELECT ARRAY(SELECT DISTINCT unnest(COALESCE(r.cooking_tags,'{}') || COALESCE(EXCLUDED.cooking_tags,'{}')))),
    ingredient_tags = (SELECT ARRAY(SELECT DISTINCT unnest(COALESCE(r.ingredient_tags,'{}') || COALESCE(EXCLUDED.ingredient_tags,'{}')))),
    regional_tags   = (SELECT ARRAY(SELECT DISTINCT unnest(COALESCE(r.regional_tags,'{}') || COALESCE(EXCLUDED.regional_tags,'{}')))),
    allergen_tags   = (SELECT ARRAY(SELECT DISTINCT unnest(COALESCE(r.allergen_tags,'{}') || COALESCE(EXCLUDED.allergen_tags,'{}')))),
    occasion_tags   = (SELECT ARRAY(SELECT DISTINCT unnest(COALESCE(r.occasion_tags,'{}') || COALESCE(EXCLUDED.occasion_tags,'{}')))),
    avoid_tags      = (SELECT ARRAY(SELECT DISTINCT unnest(COALESCE(r.avoid_tags,'{}') || COALESCE(EXCLUDED.avoid_tags,'{}')))),
    menus = (SELECT ARRAY(SELECT DISTINCT unnest(COALESCE(r.menus,'{}') || COALESCE(EXCLUDED.menus,'{}')))),
    menus_source = COALESCE(EXCLUDED.menus_source, r.menus_source),
    phone = COALESCE(EXCLUDED.phone, r.phone),
    main_menu = CASE WHEN EXCLUDED.main_menu IS NULL THEN r.main_menu
                     WHEN r.main_menu IS NULL THEN EXCLUDED.main_menu
                     WHEN length(EXCLUDED.main_menu) > length(r.main_menu) THEN EXCLUDED.main_menu ELSE r.main_menu END,
    main_menu_source = CASE WHEN EXCLUDED.main_menu IS NULL THEN r.main_menu_source
                            WHEN r.main_menu IS NULL THEN EXCLUDED.main_menu_source
                            WHEN length(EXCLUDED.main_menu) > length(r.main_menu) THEN EXCLUDED.main_menu_source ELSE r.main_menu_source END,
    quality_score = GREATEST(COALESCE(EXCLUDED.quality_score, 0), COALESCE(r.quality_score, 0)),
    biz_type = COALESCE(EXCLUDED.biz_type, r.biz_type),
    address_road = COALESCE(EXCLUDED.address_road, r.address_road),
    address_lotnum = COALESCE(EXCLUDED.address_lotnum, r.address_lotnum),
    lat = COALESCE(EXCLUDED.lat, r.lat), 
    lng = COALESCE(EXCLUDED.lng, r.lng),
    -- 🆕 신규 필드 병합 (우선순위: General Restaurant 폐업 정보 > 기존)
    hygiene_grade = COALESCE(EXCLUDED.hygiene_grade, r.hygiene_grade),
    closed_at = COALESCE(EXCLUDED.closed_at, r.closed_at),
    is_closed = CASE WHEN EXCLUDED.closed_at IS NOT NULL THEN true ELSE r.is_closed END,
    business_hours = CASE WHEN jsonb_array_length(COALESCE(EXCLUDED.business_hours, '{}')) > 0 
                          THEN EXCLUDED.business_hours ELSE r.business_hours END,
    photos = CASE WHEN jsonb_array_length(COALESCE(EXCLUDED.photos, '[]')) > 0 
                  THEN EXCLUDED.photos ELSE r.photos END,
    last_verified_at = now()
  WHERE r.certs IS DISTINCT FROM EXCLUDED.certs
     OR r.lat IS DISTINCT FROM EXCLUDED.lat OR r.lng IS DISTINCT FROM EXCLUDED.lng
     OR r.main_menu IS DISTINCT FROM EXCLUDED.main_menu
     OR r.menus IS DISTINCT FROM EXCLUDED.menus
     OR r.quality_score IS DISTINCT FROM EXCLUDED.quality_score
     OR r.avoid_tags IS DISTINCT FROM EXCLUDED.avoid_tags
     OR r.hygiene_grade IS DISTINCT FROM EXCLUDED.hygiene_grade
     OR r.closed_at IS DISTINCT FROM EXCLUDED.closed_at;

  GET DIAGNOSTICS affected = ROW_COUNT;
  RETURN affected;
END; $$;

GRANT EXECUTE ON FUNCTION public.bulk_upsert_restaurants(jsonb) TO service_role;
ANALYZE public.restaurants;