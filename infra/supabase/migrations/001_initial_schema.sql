-- ============================================================
-- 바른인증식당 — 초기 스키마 (v4.8 기반)
-- 작성일: 2026-08-09
--
-- [핵심 사항]
-- 1. Generated Column region: btrim + COALESCE (immutable)
-- 2. PostGIS GiST 인덱스
-- 3. GIN 인덱스 (태그 배열)
-- 4. RLS 정책 전체
-- 5. bulk_upsert_restaurants RPC
-- ============================================================

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS postgis;

-- ─────────────── 기존 객체 정리 ───────────────
DROP TRIGGER IF EXISTS on_auth_user_created ON auth.users;
DROP TRIGGER IF EXISTS protect_privilege_change ON public.profiles;
DROP TRIGGER IF EXISTS tr_auto_create_verification ON public.restaurants;
DROP TRIGGER IF EXISTS tr_update_restaurant_geog ON public.restaurants;
DROP TRIGGER IF EXISTS tr_update_restaurant_meta ON public.restaurants;
DROP TRIGGER IF EXISTS tr_restaurants_updated_at ON public.restaurants;
DROP POLICY IF EXISTS "business_docs_access" ON storage.objects;

DROP FUNCTION IF EXISTS public.handle_new_user() CASCADE;
DROP FUNCTION IF EXISTS public.protect_privilege_change() CASCADE;
DROP FUNCTION IF EXISTS public.is_admin() CASCADE;
DROP FUNCTION IF EXISTS public.get_jwt_uid() CASCADE;
DROP FUNCTION IF EXISTS public.get_nearby_restaurants CASCADE;
DROP FUNCTION IF EXISTS public.match_foods_by_embedding CASCADE;
DROP FUNCTION IF EXISTS public.auto_create_verification_request() CASCADE;
DROP FUNCTION IF EXISTS public.claim_restaurant CASCADE;
DROP FUNCTION IF EXISTS public.disconnect_store CASCADE;
DROP FUNCTION IF EXISTS public.approve_restaurant CASCADE;
DROP FUNCTION IF EXISTS public.reject_restaurant CASCADE;
DROP FUNCTION IF EXISTS public.cancel_claim CASCADE;
DROP FUNCTION IF EXISTS public.update_restaurant_meta() CASCADE;
DROP FUNCTION IF EXISTS public.set_updated_at() CASCADE;
DROP FUNCTION IF EXISTS public.bulk_upsert_restaurants(jsonb) CASCADE;
DROP FUNCTION IF EXISTS public.analyze_restaurants() CASCADE;

DROP VIEW IF EXISTS public.restaurants_public CASCADE;
DROP TABLE IF EXISTS public.raw_certifications CASCADE;
DROP TABLE IF EXISTS public.owner_verifications CASCADE;
DROP TABLE IF EXISTS public.restaurants CASCADE;
DROP TABLE IF EXISTS public.standard_food_db CASCADE;
DROP TABLE IF EXISTS public.user_health CASCADE;
DROP TABLE IF EXISTS public.profiles CASCADE;
DROP TABLE IF EXISTS public.device_tokens CASCADE;
DROP TABLE IF EXISTS public.notifications CASCADE;

-- ─────────────── 테이블 ───────────────

CREATE TABLE public.profiles (
  id uuid PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
  email text,
  nickname text,
  provider text,
  user_type text NOT NULL DEFAULT 'member' CHECK (user_type IN ('member','owner','admin')),
  onboarding_completed boolean DEFAULT false,
  terms_agreed boolean DEFAULT false,
  location_agreed boolean DEFAULT false,
  privacy_agreed boolean DEFAULT false,
  disclaimer_agreed boolean DEFAULT false,
  agreed_version text DEFAULT 'v2.0',
  agreed_at timestamptz,
  created_at timestamptz DEFAULT now(),
  updated_at timestamptz DEFAULT now()
);

CREATE TABLE public.user_health (
  id uuid PRIMARY KEY REFERENCES auth.users(id) ON DELETE CASCADE,
  diseases text[],
  stages jsonb,
  health_data_agreed boolean DEFAULT false,
  created_at timestamptz DEFAULT now(),
  updated_at timestamptz DEFAULT now()
);

CREATE TABLE public.standard_food_db (
  food_code text PRIMARY KEY,
  food_name text NOT NULL,
  sodium_mg double precision,
  phosphorus_mg double precision,
  potassium_mg double precision,
  protein_g double precision,
  sugars_g double precision,
  serving_size_g double precision,
  food_embedding vector(1536)
);

CREATE INDEX idx_food_embedding ON public.standard_food_db
  USING hnsw (food_embedding vector_cosine_ops)
  WITH (m = 16, ef_construction = 64);

-- [v4.8] restaurants — region에 btrim 사용 (immutable)
CREATE TABLE public.restaurants (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  store_name text,
  province text,
  municipality text,
  emd text,
  -- [v4.8] btrim은 immutable 함수 (Generated Column 가능)
  region text GENERATED ALWAYS AS (
    btrim(COALESCE(province, '') || ' ' || COALESCE(municipality, '') || ' ' || COALESCE(emd, ''))
  ) STORED,
  address_road text,
  address_lotnum text,
  main_menu text,
  main_menu_source text DEFAULT NULL,
  CHECK (main_menu_source IN ('public_api','cross_source','naver_api','kakao_api', NULL)),
  menus text[] DEFAULT '{}',
  menus_source text DEFAULT NULL,
  quality_score smallint DEFAULT 0 CHECK (quality_score BETWEEN 0 AND 100),
  low_sodium_menu text,
  biz_type text,
  lat double precision,
  lng double precision,
  geog geography(Point, 4326),
  certs text,  -- Phase 2에서 text[]로 마이그레이션
  cuisine_tags text[] DEFAULT '{}',
  nutrient_tags text[] DEFAULT '{}',
  cooking_tags text[] DEFAULT '{}',
  ingredient_tags text[] DEFAULT '{}',
  regional_tags text[] DEFAULT '{}',
  allergen_tags text[] DEFAULT '{}',
  occasion_tags text[] DEFAULT '{}',
  avoid_tags text[] DEFAULT '{}',
  naver_url text,
  mapped_food_code text REFERENCES public.standard_food_db(food_code),
  est_sodium_mg double precision,
  confidence_score double precision,
  is_measurable boolean DEFAULT false,
  dedup_key text,
  data_source text,
  designated_at date,
  owner_id uuid REFERENCES auth.users(id) ON DELETE SET NULL,
  phone text,
  business_days text[],
  open_time time,
  close_time time,
  closed_days text,
  is_verified boolean DEFAULT false,
  is_closed boolean DEFAULT false,
  created_at timestamptz DEFAULT now(),
  updated_at timestamptz DEFAULT now(),
  last_verified_at timestamptz DEFAULT now()
);

CREATE INDEX restaurants_owner_idx ON public.restaurants(owner_id);
CREATE INDEX restaurants_geo_idx ON public.restaurants(province, municipality, emd);
CREATE UNIQUE INDEX restaurants_dedup_key_uq ON public.restaurants(dedup_key) WHERE dedup_key IS NOT NULL;
CREATE INDEX idx_restaurants_avoid_tags ON public.restaurants USING GIN (avoid_tags);
CREATE INDEX idx_restaurants_cuisine_tags ON public.restaurants USING GIN (cuisine_tags);
CREATE INDEX idx_restaurants_nutrient_tags ON public.restaurants USING GIN (nutrient_tags);
CREATE INDEX idx_restaurants_cooking_tags ON public.restaurants USING GIN (cooking_tags);
CREATE INDEX idx_restaurants_ingredient_tags ON public.restaurants USING GIN (ingredient_tags);
CREATE INDEX idx_restaurants_regional_tags ON public.restaurants USING GIN (regional_tags);
CREATE INDEX idx_restaurants_allergen_tags ON public.restaurants USING GIN (allergen_tags);
CREATE INDEX idx_restaurants_occasion_tags ON public.restaurants USING GIN (occasion_tags);
CREATE INDEX restaurants_geog_idx ON public.restaurants USING GIST (geog);
CREATE INDEX restaurants_verified_closed_idx
  ON public.restaurants(is_verified, is_closed)
  WHERE is_verified = true AND is_closed = false;
CREATE INDEX restaurants_updated_at_idx ON public.restaurants(updated_at DESC);
CREATE INDEX idx_restaurants_address_road ON public.restaurants(address_road);
CREATE INDEX idx_restaurants_main_menu_source ON public.restaurants(main_menu_source);
CREATE INDEX idx_restaurants_quality_score ON public.restaurants(quality_score DESC);
CREATE INDEX idx_restaurants_menus ON public.restaurants USING GIN (menus);

CREATE TABLE public.raw_certifications (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  source text NOT NULL,
  batch_id text NOT NULL,
  source_key text NOT NULL,
  raw jsonb NOT NULL,
  collected_at timestamptz DEFAULT now()
);

CREATE UNIQUE INDEX raw_cert_uq ON public.raw_certifications(source, source_key, batch_id);
CREATE INDEX raw_cert_batch_idx ON public.raw_certifications(source, batch_id);
CREATE INDEX raw_cert_collected_at_idx ON public.raw_certifications(collected_at DESC);

CREATE TABLE public.owner_verifications (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  restaurant_id bigint REFERENCES public.restaurants(id) ON DELETE CASCADE,
  owner_id uuid REFERENCES auth.users(id) ON DELETE CASCADE,
  biz_reg_number text NOT NULL,
  biz_reg_url text,
  cert_paths jsonb DEFAULT '{
    "food_safety": null, "model_restaurant": null,
    "low_sodium": null, "safe_restaurant": null
  }'::jsonb,
  reject_reason text,
  status text DEFAULT 'pending' CHECK (status IN ('pending','approved','rejected')),
  created_at timestamptz DEFAULT now(),
  updated_at timestamptz DEFAULT now(),
  UNIQUE (restaurant_id, owner_id)
);

CREATE INDEX verifications_status_idx ON public.owner_verifications(status);

CREATE TABLE public.device_tokens (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
  token text NOT NULL,
  platform text NOT NULL CHECK (platform IN ('web','android','ios')),
  keys jsonb,
  created_at timestamptz DEFAULT now(),
  updated_at timestamptz DEFAULT now(),
  UNIQUE (user_id, token, platform)
);

CREATE TABLE public.notifications (
  id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id uuid NOT NULL REFERENCES auth.users(id) ON DELETE CASCADE,
  title text NOT NULL,
  body text NOT NULL,
  deeplink text,
  is_read boolean DEFAULT false,
  created_at timestamptz DEFAULT now()
);

-- ─────────────── 유틸리티 함수 ───────────────

CREATE OR REPLACE FUNCTION public.set_updated_at()
RETURNS trigger LANGUAGE plpgsql SET search_path = public AS $$
BEGIN
  NEW.updated_at := now();
  RETURN NEW;
END; $$;

CREATE OR REPLACE FUNCTION public.get_jwt_uid()
RETURNS uuid LANGUAGE sql SECURITY DEFINER SET search_path = public AS $$
  SELECT (NULLIF(current_setting('request.jwt.claims', true), '')::json->>'sub')::uuid;
$$;

REVOKE EXECUTE ON FUNCTION public.get_jwt_uid() FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.get_jwt_uid() TO authenticated, service_role;

CREATE OR REPLACE FUNCTION public.is_admin()
RETURNS boolean LANGUAGE sql SECURITY DEFINER SET search_path = public AS $$
  SELECT EXISTS (
    SELECT 1 FROM public.profiles
    WHERE id = public.get_jwt_uid() AND user_type = 'admin'
  );
$$;

CREATE OR REPLACE FUNCTION public.handle_new_user()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE v_provider text; v_nickname text;
BEGIN
  v_provider := COALESCE(new.raw_app_meta_data->>'provider', new.raw_user_meta_data->>'provider', 'email');
  v_nickname := COALESCE(new.raw_user_meta_data->>'name', new.raw_user_meta_data->>'full_name',
                         new.raw_user_meta_data->>'preferred_username', '어르신');
  INSERT INTO public.profiles (id, email, nickname, provider, user_type, onboarding_completed)
  VALUES (new.id, new.email, v_nickname, v_provider, 'member', false)
  ON CONFLICT (id) DO NOTHING;
  RETURN new;
END; $$;

CREATE TRIGGER on_auth_user_created
  AFTER INSERT ON auth.users FOR EACH ROW EXECUTE FUNCTION public.handle_new_user();

-- [v4.8] region 할당 제거 (Generated Column이 자동 처리)
CREATE OR REPLACE FUNCTION public.update_restaurant_meta()
RETURNS trigger LANGUAGE plpgsql SET search_path = public AS $$
BEGIN
  IF NEW.lat IS NOT NULL AND NEW.lng IS NOT NULL THEN
    NEW.geog = ST_SetSRID(ST_MakePoint(NEW.lng, NEW.lat), 4326)::geography;
  ELSE
    NEW.geog = NULL;
  END IF;
  RETURN NEW;
END; $$;

CREATE TRIGGER tr_update_restaurant_meta
  BEFORE INSERT OR UPDATE OF lat, lng ON public.restaurants
  FOR EACH ROW EXECUTE FUNCTION public.update_restaurant_meta();

CREATE TRIGGER tr_restaurants_updated_at
  BEFORE UPDATE ON public.restaurants
  FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();

CREATE OR REPLACE FUNCTION public.protect_privilege_change()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE v_uid uuid := public.get_jwt_uid();
BEGIN
  IF NEW.user_type IS DISTINCT FROM OLD.user_type THEN
    IF NEW.user_type = 'admin' OR OLD.user_type = 'admin' THEN
      IF v_uid IS NOT NULL THEN NEW.user_type := OLD.user_type; END IF;
      RETURN NEW;
    END IF;
    IF OLD.user_type = 'owner' AND NEW.user_type = 'member' THEN RETURN NEW; END IF;
    IF OLD.user_type = 'member' AND NEW.user_type = 'owner' THEN
      IF NOT public.is_admin() AND v_uid IS NOT NULL THEN NEW.user_type := OLD.user_type; END IF;
      RETURN NEW;
    END IF;
  END IF;
  RETURN NEW;
END; $$;

CREATE TRIGGER protect_privilege_change
  BEFORE UPDATE ON public.profiles FOR EACH ROW EXECUTE FUNCTION public.protect_privilege_change();

CREATE OR REPLACE FUNCTION public.auto_create_verification_request()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
BEGIN
  IF NEW.owner_id IS NOT NULL THEN
    INSERT INTO public.owner_verifications (restaurant_id, owner_id, biz_reg_number, status)
    VALUES (NEW.id, NEW.owner_id, '미입력(사업자번호확인필요)', 'pending')
    ON CONFLICT DO NOTHING;
  END IF;
  RETURN NEW;
END; $$;

CREATE TRIGGER tr_auto_create_verification
  AFTER INSERT ON public.restaurants FOR EACH ROW EXECUTE FUNCTION public.auto_create_verification_request();

-- ─────────────── 비즈니스 RPC ───────────────

CREATE OR REPLACE FUNCTION public.get_nearby_restaurants(
  user_lat double precision,
  user_lng double precision,
  p_radius_meters integer DEFAULT 3000,
  p_province text DEFAULT NULL,
  p_municipality text DEFAULT NULL,
  p_emd text DEFAULT NULL,
  p_biz text DEFAULT NULL,
  p_avoid text[] DEFAULT NULL,
  p_keyword text DEFAULT NULL,
  p_min_quality smallint DEFAULT 0
) RETURNS TABLE (
  id bigint, store_name text, biz_type text, phone text,
  address_road text, address_lotnum text,
  province text, municipality text, emd text, region text,
  lat double precision, lng double precision,
  main_menu text, main_menu_source text,
  menus text[], menus_source text,
  quality_score smallint,
  est_sodium_mg double precision, is_measurable boolean, certs text, naver_url text,
  business_days text[], open_time time, close_time time, closed_days text,
  distance_meters double precision,
  cuisine_tags text[], nutrient_tags text[], cooking_tags text[],
  ingredient_tags text[], regional_tags text[], allergen_tags text[], occasion_tags text[],
  updated_at timestamptz, last_verified_at timestamptz
)
LANGUAGE plpgsql STABLE SET search_path = public AS $$
BEGIN
  RETURN QUERY
  SELECT r.id, r.store_name, r.biz_type, r.phone,
         r.address_road, r.address_lotnum,
         r.province, r.municipality, r.emd, r.region,
         r.lat, r.lng,
         r.main_menu, r.main_menu_source,
         r.menus, r.menus_source,
         r.quality_score,
         r.est_sodium_mg, r.is_measurable, r.certs, r.naver_url,
         r.business_days, r.open_time, r.close_time, r.closed_days,
         ST_Distance(r.geog, ST_SetSRID(ST_MakePoint(user_lng, user_lat), 4326)::geography),
         r.cuisine_tags, r.nutrient_tags, r.cooking_tags,
         r.ingredient_tags, r.regional_tags, r.allergen_tags, r.occasion_tags,
         r.updated_at, r.last_verified_at
  FROM public.restaurants r
  WHERE r.is_verified = true AND r.is_closed = false AND r.geog IS NOT NULL
    AND r.quality_score >= p_min_quality
    AND ST_DWithin(r.geog, ST_SetSRID(ST_MakePoint(user_lng, user_lat), 4326)::geography, p_radius_meters)
    AND (p_province IS NULL OR r.province = p_province)
    AND (p_municipality IS NULL OR r.municipality = p_municipality)
    AND (p_emd IS NULL OR r.emd = p_emd)
    AND (p_biz IS NULL OR r.biz_type LIKE '%' || p_biz || '%')
    AND (p_avoid IS NULL OR r.avoid_tags IS NULL OR NOT (r.avoid_tags && p_avoid))
    AND (p_keyword IS NULL
         OR r.store_name ILIKE '%' || p_keyword || '%'
         OR r.main_menu ILIKE '%' || p_keyword || '%'
         OR EXISTS (SELECT 1 FROM unnest(r.menus) m WHERE m ILIKE '%' || p_keyword || '%'))
  ORDER BY r.quality_score DESC,
           r.geog <-> ST_SetSRID(ST_MakePoint(user_lng, user_lat), 4326)::geography ASC;
END; $$;

CREATE OR REPLACE FUNCTION public.match_foods_by_embedding(
  query_embedding vector,
  match_threshold float,
  match_count int
) RETURNS TABLE (food_code text, food_name text, similarity float)
LANGUAGE plpgsql STABLE SET search_path = public AS $$
BEGIN
  match_count := LEAST(match_count, 100);
  RETURN QUERY
  SELECT s.food_code, s.food_name, 1 - (s.food_embedding <=> query_embedding) AS similarity
  FROM public.standard_food_db s
  WHERE s.food_embedding IS NOT NULL AND 1 - (s.food_embedding <=> query_embedding) > match_threshold
  ORDER BY s.food_embedding <=> query_embedding LIMIT match_count;
END; $$;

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
    phone text, biz_type text, certs text,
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
    certs = (SELECT NULLIF(array_to_string(ARRAY(
              SELECT DISTINCT u FROM unnest(
                string_to_array(COALESCE(r.certs,''),',') ||
                string_to_array(EXCLUDED.certs,',')
              ) AS t(u) WHERE u <> ''), ','), '')),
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

CREATE OR REPLACE FUNCTION public.analyze_restaurants()
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
BEGIN
  ANALYZE public.restaurants;
END; $$;

GRANT EXECUTE ON FUNCTION public.analyze_restaurants() TO service_role;

-- ─────────────── Claim/Verification RPC ───────────────

CREATE OR REPLACE FUNCTION public.claim_restaurant(p_restaurant_id bigint)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE v_uid uuid := public.get_jwt_uid();
BEGIN
  IF v_uid IS NULL THEN RAISE EXCEPTION '로그인이 필요합니다.'; END IF;
  IF NOT EXISTS (SELECT 1 FROM public.restaurants WHERE id = p_restaurant_id AND owner_id = v_uid) THEN
    UPDATE public.restaurants SET owner_id = v_uid
     WHERE id = p_restaurant_id AND owner_id IS NULL AND is_closed = false;
    IF NOT FOUND THEN RAISE EXCEPTION '이미 다른 사장님이 연동했거나 존재하지 않는 가게입니다.'; END IF;
  END IF;
  INSERT INTO public.owner_verifications (restaurant_id, owner_id, biz_reg_number, status)
  VALUES (p_restaurant_id, v_uid, '미입력(사업자번호확인필요)', 'pending')
  ON CONFLICT (restaurant_id, owner_id) DO UPDATE
    SET status = 'pending', updated_at = now()
    WHERE public.owner_verifications.status = 'rejected';
END; $$;

CREATE OR REPLACE FUNCTION public.disconnect_store(p_store_id bigint, p_action text)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE v_uid uuid := public.get_jwt_uid();
BEGIN
  IF v_uid IS NULL THEN RAISE EXCEPTION '로그인이 필요합니다.'; END IF;
  IF p_action = 'unlink' THEN
    UPDATE public.restaurants SET owner_id = NULL WHERE id = p_store_id AND owner_id = v_uid;
  ELSIF p_action = 'close' THEN
    UPDATE public.restaurants SET is_closed = true WHERE id = p_store_id AND owner_id = v_uid;
  ELSE
    RAISE EXCEPTION '허용되지 않는 작업입니다: %', p_action;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM public.restaurants WHERE owner_id = v_uid AND is_closed = false) THEN
    UPDATE public.profiles SET user_type = 'member', updated_at = now() WHERE id = v_uid AND user_type = 'owner';
  END IF;
END; $$;

CREATE OR REPLACE FUNCTION public.approve_restaurant(p_verification_id uuid)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE v_restaurant_id bigint; v_owner_id uuid;
BEGIN
  IF NOT public.is_admin() THEN RAISE EXCEPTION '관리자만 승인할 수 있습니다.'; END IF;
  UPDATE public.owner_verifications SET status = 'approved', updated_at = now()
   WHERE id = p_verification_id AND status = 'pending'
   RETURNING restaurant_id, owner_id INTO v_restaurant_id, v_owner_id;
  IF NOT FOUND THEN RAISE EXCEPTION '이미 처리되었거나 찾을 수 없는 심사 요청입니다.'; END IF;
  UPDATE public.restaurants SET is_verified = true WHERE id = v_restaurant_id;
  UPDATE public.profiles SET user_type = 'owner', updated_at = now() WHERE id = v_owner_id AND user_type = 'member';
  DELETE FROM public.owner_verifications WHERE restaurant_id = v_restaurant_id AND owner_id = v_owner_id AND status = 'pending' AND id <> p_verification_id;
END; $$;

CREATE OR REPLACE FUNCTION public.reject_restaurant(p_verification_id uuid, p_reason text DEFAULT NULL)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE v_restaurant_id bigint; v_owner_id uuid; v_is_public boolean;
BEGIN
  IF NOT public.is_admin() THEN RAISE EXCEPTION '관리자만 반려할 수 있습니다.'; END IF;
  UPDATE public.owner_verifications SET status = 'rejected', reject_reason = p_reason, updated_at = now()
   WHERE id = p_verification_id AND status = 'pending'
   RETURNING restaurant_id, owner_id INTO v_restaurant_id, v_owner_id;
  IF NOT FOUND THEN RAISE EXCEPTION '이미 처리되었거나 찾을 수 없는 심사 요청입니다.'; END IF;
  SELECT is_verified INTO v_is_public FROM public.restaurants WHERE id = v_restaurant_id;
  IF v_is_public = true THEN
    UPDATE public.restaurants SET owner_id = NULL WHERE id = v_restaurant_id AND owner_id = v_owner_id;
  END IF;
END; $$;

CREATE OR REPLACE FUNCTION public.cancel_claim(p_restaurant_id bigint)
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE v_owner uuid := public.get_jwt_uid(); v_is_verified boolean;
BEGIN
  IF v_owner IS NULL THEN RAISE EXCEPTION '로그인이 필요합니다.'; END IF;
  IF EXISTS (SELECT 1 FROM public.owner_verifications
              WHERE restaurant_id = p_restaurant_id AND owner_id = v_owner AND status = 'approved') THEN
    RAISE EXCEPTION '승인된 가게는 [가게 정보 수정]에서 연동 해제하세요.';
  END IF;
  SELECT is_verified INTO v_is_verified
    FROM public.restaurants WHERE id = p_restaurant_id AND owner_id = v_owner;
  IF NOT FOUND THEN RAISE EXCEPTION '본인 가게가 아니거나 이미 해제되었습니다.'; END IF;
  IF v_is_verified = false THEN
    DELETE FROM public.restaurants WHERE id = p_restaurant_id AND owner_id = v_owner;
  ELSE
    UPDATE public.restaurants SET owner_id = NULL WHERE id = p_restaurant_id AND owner_id = v_owner;
    DELETE FROM public.owner_verifications
     WHERE restaurant_id = p_restaurant_id AND owner_id = v_owner AND status IN ('pending','rejected');
  END IF;
END; $$;

-- ─────────────── VIEW + RLS ───────────────

CREATE OR REPLACE VIEW public.restaurants_public WITH (security_invoker = true) AS
SELECT id, store_name, biz_type, phone,
       address_road, address_lotnum,
       province, municipality, emd, region,
       lat, lng, main_menu, main_menu_source,
       menus, menus_source,
       quality_score,
       est_sodium_mg, is_measurable, certs, naver_url,
       business_days, open_time, close_time, closed_days,
       cuisine_tags, nutrient_tags, cooking_tags, ingredient_tags,
       regional_tags, allergen_tags, occasion_tags,
       dedup_key, data_source, designated_at,
       created_at, updated_at, last_verified_at
FROM public.restaurants
WHERE is_verified = true AND is_closed = false;

GRANT SELECT ON public.restaurants_public TO anon, authenticated;

ALTER TABLE public.profiles ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.user_health ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.restaurants ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.owner_verifications ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.standard_food_db ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.device_tokens ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.notifications ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.raw_certifications ENABLE ROW LEVEL SECURITY;

CREATE POLICY "profiles_select" ON public.profiles FOR SELECT USING (public.get_jwt_uid() = id OR public.is_admin());
CREATE POLICY "profiles_insert" ON public.profiles FOR INSERT WITH CHECK (public.get_jwt_uid() = id);
CREATE POLICY "profiles_update" ON public.profiles FOR UPDATE USING (public.get_jwt_uid() = id) WITH CHECK (public.get_jwt_uid() = id);

CREATE POLICY "user_health_all" ON public.user_health FOR ALL USING (public.get_jwt_uid() = id) WITH CHECK (public.get_jwt_uid() = id);

CREATE POLICY "restaurants_select" ON public.restaurants FOR SELECT USING ((is_verified = true AND is_closed = false) OR public.get_jwt_uid() = owner_id OR public.is_admin());
CREATE POLICY "restaurants_insert" ON public.restaurants FOR INSERT WITH CHECK (public.get_jwt_uid() = owner_id AND is_verified = false AND is_closed = false);
CREATE POLICY "restaurants_update" ON public.restaurants FOR UPDATE USING (public.get_jwt_uid() = owner_id OR public.is_admin()) WITH CHECK (public.get_jwt_uid() = owner_id OR public.is_admin());

CREATE POLICY "verifications_select" ON public.owner_verifications FOR SELECT USING (public.get_jwt_uid() = owner_id OR public.is_admin());
CREATE POLICY "verifications_insert" ON public.owner_verifications FOR INSERT WITH CHECK (public.get_jwt_uid() = owner_id);
CREATE POLICY "verifications_update" ON public.owner_verifications FOR UPDATE USING (public.is_admin() OR (public.get_jwt_uid() = owner_id AND status = 'pending')) WITH CHECK (public.is_admin() OR (public.get_jwt_uid() = owner_id AND status = 'pending'));
CREATE POLICY "verifications_delete" ON public.owner_verifications FOR DELETE USING (public.is_admin());

CREATE POLICY "business_docs_access" ON storage.objects
  FOR ALL USING (
    bucket_id = 'business_docs'
    AND name ~ '^[0-9a-f-]+/(biz|certs)/.+'
    AND (public.get_jwt_uid()::text = (string_to_array(name, '/'))[1] OR public.is_admin())
  );

CREATE POLICY "food_db_select" ON public.standard_food_db FOR SELECT USING (true);
CREATE POLICY "food_db_write" ON public.standard_food_db FOR ALL USING (public.is_admin()) WITH CHECK (public.is_admin());

CREATE POLICY "device_tokens_all" ON public.device_tokens FOR ALL USING (public.get_jwt_uid() = user_id) WITH CHECK (public.get_jwt_uid() = user_id);

CREATE POLICY "notifications_all" ON public.notifications FOR ALL USING (public.get_jwt_uid() = user_id) WITH CHECK (public.get_jwt_uid() = user_id);

CREATE POLICY "raw_cert_select" ON public.raw_certifications FOR SELECT USING (public.is_admin());
CREATE POLICY "raw_cert_write" ON public.raw_certifications FOR ALL USING (public.is_admin()) WITH CHECK (public.is_admin());

REVOKE EXECUTE ON FUNCTION public.get_jwt_uid() FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.get_jwt_uid() TO authenticated, service_role;
REVOKE EXECUTE ON FUNCTION public.get_nearby_restaurants(double precision, double precision, integer, text, text, text, text, text[], text, smallint) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.get_nearby_restaurants(double precision, double precision, integer, text, text, text, text, text[], text, smallint) TO authenticated;
REVOKE EXECUTE ON FUNCTION public.match_foods_by_embedding(vector, float, int) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.match_foods_by_embedding(vector, float, int) TO authenticated;
REVOKE EXECUTE ON FUNCTION public.claim_restaurant(bigint) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.claim_restaurant(bigint) TO authenticated;
REVOKE EXECUTE ON FUNCTION public.disconnect_store(bigint, text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.disconnect_store(bigint, text) TO authenticated;
REVOKE EXECUTE ON FUNCTION public.cancel_claim(bigint) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.cancel_claim(bigint) TO authenticated;
REVOKE EXECUTE ON FUNCTION public.approve_restaurant(uuid) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.approve_restaurant(uuid) TO authenticated;
REVOKE EXECUTE ON FUNCTION public.reject_restaurant(uuid, text) FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.reject_restaurant(uuid, text) TO authenticated;
REVOKE EXECUTE ON FUNCTION public.is_admin() FROM PUBLIC, anon;
GRANT EXECUTE ON FUNCTION public.is_admin() TO authenticated;

INSERT INTO public.profiles (id, email, nickname, provider, user_type, onboarding_completed)
SELECT id, email,
  COALESCE(raw_user_meta_data->>'name', raw_user_meta_data->>'full_name',
           raw_user_meta_data->>'preferred_username', '어르신'),
  COALESCE(raw_app_meta_data->>'provider', raw_user_meta_data->>'provider', 'email'),
  'member', false
FROM auth.users
WHERE NOT EXISTS (SELECT 1 FROM public.profiles WHERE profiles.id = auth.users.id)
ON CONFLICT (id) DO NOTHING;

UPDATE public.profiles SET user_type = 'admin', updated_at = now() WHERE email = 'leehyobum12@gmail.com';

ANALYZE public.restaurants;

NOTIFY pgrst, 'reload schema';