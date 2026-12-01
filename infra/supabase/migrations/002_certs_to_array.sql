-- ============================================================
-- Migration: certs 컬럼 text → text[] (v4.9)
-- 목적: 파이프라인과 DB 타입 통일, GIN 인덱스 활용 가능
-- ============================================================

-- Step 1: 기존 certs 데이터를 text[]로 변환하는 임시 컬럼 추가
ALTER TABLE public.restaurants
  ADD COLUMN certs_new text[] DEFAULT '{}';

-- Step 2: 기존 comma-separated text를 text[]로 변환
UPDATE public.restaurants
SET certs_new = CASE
  WHEN certs IS NULL OR certs = '' THEN '{}'::text[]
  ELSE string_to_array(certs, ',')
END;

-- Step 3: 기존 certs 컬럼 삭제
ALTER TABLE public.restaurants
  DROP COLUMN certs;

-- Step 4: 새 컬럼 이름 변경
ALTER TABLE public.restaurants
  RENAME COLUMN certs_new TO certs;

-- Step 5: GIN 인덱스 추가 (배열 검색 최적화)
CREATE INDEX idx_restaurants_certs ON public.restaurants USING GIN (certs);

-- Step 6: bulk_upsert_restaurants 함수 수정 (certs를 text[]로 처리)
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
    phone text, biz_type text,
    certs text[],  -- text[]로 변경
    data_source text, designated_at date, dedup_key text,
    cuisine_tags text[], nutrient_tags text[], cooking_tags text[],
    ingredient_tags text[], regional_tags text[], allergen_tags text[],
    occasion_tags text[], avoid_tags text[]
  );

  INSERT INTO public.restaurants AS r (
    store_name, province, municipality, emd,
    address_road, address_lotnum,
    main_menu, main_menu_source,
    menus, menus_source,
    quality_score,
    lat, lng, phone, biz_type, certs, data_source, designated_at, dedup_key,
    cuisine_tags, nutrient_tags, cooking_tags, ingredient_tags,
    regional_tags, allergen_tags, occasion_tags, avoid_tags,
    is_verified, is_closed, last_verified_at
  )
  SELECT store_name, province, municipality, emd,
         address_road, address_lotnum,
         main_menu, main_menu_source,
         COALESCE(menus, '{}'), menus_source,
         COALESCE(quality_score, 0),
         lat, lng, phone, biz_type,
         COALESCE(certs, '{}'), data_source, designated_at, dedup_key,
         COALESCE(cuisine_tags, '{}'), COALESCE(nutrient_tags, '{}'),
         COALESCE(cooking_tags, '{}'), COALESCE(ingredient_tags, '{}'),
         COALESCE(regional_tags, '{}'), COALESCE(allergen_tags, '{}'),
         COALESCE(occasion_tags, '{}'), COALESCE(avoid_tags, '{}'),
         true, false, now()
  FROM tmp_rests
  ON CONFLICT (dedup_key) WHERE dedup_key IS NOT NULL
  DO UPDATE SET
    -- certs는 text[]이므로 ARRAY 결합
    certs = (SELECT ARRAY(SELECT DISTINCT unnest(COALESCE(r.certs,'{}') || COALESCE(EXCLUDED.certs,'{}')))),
    cuisine_tags    = (SELECT ARRAY(SELECT DISTINCT unnest(COALESCE(r.cuisine_tags,'{}')    || COALESCE(EXCLUDED.cuisine_tags,'{}')))),
    nutrient_tags   = (SELECT ARRAY(SELECT DISTINCT unnest(COALESCE(r.nutrient_tags,'{}')   || COALESCE(EXCLUDED.nutrient_tags,'{}')))),
    cooking_tags    = (SELECT ARRAY(SELECT DISTINCT unnest(COALESCE(r.cooking_tags,'{}')    || COALESCE(EXCLUDED.cooking_tags,'{}')))),
    ingredient_tags = (SELECT ARRAY(SELECT DISTINCT unnest(COALESCE(r.ingredient_tags,'{}') || COALESCE(EXCLUDED.ingredient_tags,'{}')))),
    regional_tags   = (SELECT ARRAY(SELECT DISTINCT unnest(COALESCE(r.regional_tags,'{}')   || COALESCE(EXCLUDED.regional_tags,'{}')))),
    allergen_tags   = (SELECT ARRAY(SELECT DISTINCT unnest(COALESCE(r.allergen_tags,'{}')   || COALESCE(EXCLUDED.allergen_tags,'{}')))),
    occasion_tags   = (SELECT ARRAY(SELECT DISTINCT unnest(COALESCE(r.occasion_tags,'{}')   || COALESCE(EXCLUDED.occasion_tags,'{}')))),
    avoid_tags      = (SELECT ARRAY(SELECT DISTINCT unnest(COALESCE(r.avoid_tags,'{}')      || COALESCE(EXCLUDED.avoid_tags,'{}')))),
    menus = (SELECT ARRAY(SELECT DISTINCT unnest(COALESCE(r.menus,'{}') || COALESCE(EXCLUDED.menus,'{}')))),
    menus_source = COALESCE(EXCLUDED.menus_source, r.menus_source),
    phone = COALESCE(EXCLUDED.phone, r.phone),
    main_menu = CASE
                  WHEN EXCLUDED.main_menu IS NULL THEN r.main_menu
                  WHEN r.main_menu IS NULL THEN EXCLUDED.main_menu
                  WHEN length(EXCLUDED.main_menu) > length(r.main_menu) THEN EXCLUDED.main_menu
                  ELSE r.main_menu
                END,
    main_menu_source = CASE
      WHEN EXCLUDED.main_menu IS NULL THEN r.main_menu_source
      WHEN r.main_menu IS NULL THEN EXCLUDED.main_menu_source
      WHEN length(EXCLUDED.main_menu) > length(r.main_menu) THEN EXCLUDED.main_menu_source
      ELSE r.main_menu_source
    END,
    quality_score = GREATEST(COALESCE(EXCLUDED.quality_score, 0), COALESCE(r.quality_score, 0)),
    biz_type = COALESCE(EXCLUDED.biz_type, r.biz_type),
    address_road = COALESCE(EXCLUDED.address_road, r.address_road),
    address_lotnum = COALESCE(EXCLUDED.address_lotnum, r.address_lotnum),
    lat = EXCLUDED.lat, lng = EXCLUDED.lng,
    last_verified_at = now()
  WHERE r.certs IS DISTINCT FROM EXCLUDED.certs
     OR r.lat IS DISTINCT FROM EXCLUDED.lat
     OR r.lng IS DISTINCT FROM EXCLUDED.lng
     OR r.main_menu IS DISTINCT FROM EXCLUDED.main_menu
     OR r.main_menu_source IS DISTINCT FROM EXCLUDED.main_menu_source
     OR r.menus IS DISTINCT FROM EXCLUDED.menus
     OR r.quality_score IS DISTINCT FROM EXCLUDED.quality_score
     OR r.address_road IS DISTINCT FROM EXCLUDED.address_road
     OR r.address_lotnum IS DISTINCT FROM EXCLUDED.address_lotnum
     OR r.avoid_tags IS DISTINCT FROM EXCLUDED.avoid_tags;

  GET DIAGNOSTICS affected = ROW_COUNT;
  RETURN affected;
END; $$;

GRANT EXECUTE ON FUNCTION public.bulk_upsert_restaurants(jsonb) TO service_role;

-- Step 7: ANALYZE
ANALYZE public.restaurants;