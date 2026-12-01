-- ============================================================
-- 바른인증식당 — 통합 초기 스키마 (Clean Slate, v1.0 ~ v5.3 통합본)
-- 기존 001~007 모든 마이그레이션 내용 + 008 보안/일관성 패치 모두 포함
-- 작성일: 2026-08-29
-- ============================================================

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS postgis;

-- ─────────────── 1. 기존 객체 완전 초기화 (Clean up) ───────────────
DROP VIEW IF EXISTS public.restaurants_public CASCADE;
DROP VIEW IF EXISTS public.change_detection_stats CASCADE;
DROP TABLE IF EXISTS public.raw_certifications CASCADE;
DROP TABLE IF EXISTS public.owner_verifications CASCADE;
DROP TABLE IF EXISTS public.restaurants CASCADE;
DROP TABLE IF EXISTS public.standard_food_db CASCADE;
DROP TABLE IF EXISTS public.user_health CASCADE;
DROP TABLE IF EXISTS public.profiles CASCADE;
DROP TABLE IF EXISTS public.device_tokens CASCADE;
DROP TABLE IF EXISTS public.notifications CASCADE;

DROP FUNCTION IF EXISTS public.handle_new_user() CASCADE;
DROP FUNCTION IF EXISTS public.protect_privilege_change() CASCADE;
DROP FUNCTION IF EXISTS public.is_admin() CASCADE;
DROP FUNCTION IF EXISTS public.get_jwt_uid() CASCADE;
DROP FUNCTION IF EXISTS public.get_nearby_restaurants CASCADE;
DROP FUNCTION IF EXISTS public.match_foods_by_embedding CASCADE;
DROP FUNCTION IF EXISTS public.auto_create_verification_request() CASCADE;
DROP FUNCTION IF EXISTS public.restrict_restaurant_update() CASCADE;
DROP FUNCTION IF EXISTS public.claim_restaurant CASCADE;
DROP FUNCTION IF EXISTS public.disconnect_store CASCADE;
DROP FUNCTION IF EXISTS public.approve_restaurant CASCADE;
DROP FUNCTION IF EXISTS public.reject_restaurant CASCADE;
DROP FUNCTION IF EXISTS public.cancel_claim CASCADE;
DROP FUNCTION IF EXISTS public.update_restaurant_meta() CASCADE;
DROP FUNCTION IF EXISTS public.set_updated_at() CASCADE;
DROP FUNCTION IF EXISTS public.bulk_upsert_restaurants(jsonb) CASCADE;
DROP FUNCTION IF EXISTS public.analyze_restaurants() CASCADE;


-- ─────────────── 2. 테이블 생성 (001, 002, 003, 005, 006, 007 통합) ───────────────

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

CREATE TABLE public.restaurants (
   id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
   dedup_key text UNIQUE,
   
   -- 기본 정보
   store_name text,
   province text,
   municipality text,
   emd text,
   region text GENERATED ALWAYS AS (
     btrim(COALESCE(province, '') || ' ' || COALESCE(municipality, '') || ' ' || COALESCE(emd, ''))
   ) STORED,
   address_road text,
   address_lotnum text,
   phone text,
   biz_type text,
   
   -- 지리 좌표
   lat double precision,
   lng double precision,
   geog geography(Point, 4326),
   
   -- 메뉴 및 출처
   main_menu text,
   main_menu_source text CHECK (main_menu_source IN ('public_api','cross_source','naver_api','kakao_api', NULL)),
   menus text[] DEFAULT '{}',
   menus_source text DEFAULT NULL,
   
   -- 인증 및 태그 (002 적용: certs는 text[])
   certs text[] DEFAULT '{}',
   cuisine_tags text[] DEFAULT '{}',
   nutrient_tags text[] DEFAULT '{}',
   cooking_tags text[] DEFAULT '{}',
   ingredient_tags text[] DEFAULT '{}',
   regional_tags text[] DEFAULT '{}',
   allergen_tags text[] DEFAULT '{}',
   occasion_tags text[] DEFAULT '{}',
   avoid_tags text[] DEFAULT '{}',
   
   -- 부가 정보
   quality_score smallint DEFAULT 0 CHECK (quality_score BETWEEN 0 AND 100),
   low_sodium_menu text,
   naver_url text,
   mapped_food_code text REFERENCES public.standard_food_db(food_code),
   est_sodium_mg double precision,
   confidence_score double precision,
   is_measurable boolean DEFAULT false,
   
   -- 구버전 호환용 시간 정보
   business_days text[],
   open_time time,
   close_time time,
   closed_days text,
   
   -- v5.x 신규 필드 (003, 005 적용)
   hygiene_grade text,
   closed_at date,
   business_hours jsonb DEFAULT '{}',
   photos jsonb DEFAULT '[]',
   operational_status text DEFAULT 'operational' CHECK (operational_status IN ('operational', 'temporarily_closed', 'permanently_closed')),
   is_verified boolean DEFAULT false,
   is_closed boolean DEFAULT false,
   
   -- v5.2 변경 검증 필드 (006 적용)
   store_name_quality text,
   name_changed boolean DEFAULT false,
   address_changed boolean DEFAULT false,
   phone_changed boolean DEFAULT false,
   last_verified_source text,
   last_verified_at timestamptz DEFAULT now(),
   
   -- 메타 및 Audit
   data_source text,
   designated_at date,
   owner_id uuid REFERENCES auth.users(id) ON DELETE SET NULL,
   created_at timestamptz DEFAULT now(),
   updated_at timestamptz DEFAULT now()
);

-- 인덱스
CREATE INDEX restaurants_owner_idx ON public.restaurants(owner_id);
CREATE INDEX restaurants_geo_idx ON public.restaurants(province, municipality, emd);
CREATE UNIQUE INDEX restaurants_dedup_key_uq ON public.restaurants(dedup_key) WHERE dedup_key IS NOT NULL;
CREATE INDEX restaurants_geog_idx ON public.restaurants USING GIST (geog);

CREATE INDEX idx_restaurants_certs ON public.restaurants USING GIN (certs);
CREATE INDEX idx_restaurants_avoid_tags ON public.restaurants USING GIN (avoid_tags);
CREATE INDEX idx_restaurants_cuisine_tags ON public.restaurants USING GIN (cuisine_tags);
CREATE INDEX idx_restaurants_nutrient_tags ON public.restaurants USING GIN (nutrient_tags);
CREATE INDEX idx_restaurants_cooking_tags ON public.restaurants USING GIN (cooking_tags);
CREATE INDEX idx_restaurants_ingredient_tags ON public.restaurants USING GIN (ingredient_tags);
CREATE INDEX idx_restaurants_regional_tags ON public.restaurants USING GIN (regional_tags);
CREATE INDEX idx_restaurants_allergen_tags ON public.restaurants USING GIN (allergen_tags);
CREATE INDEX idx_restaurants_occasion_tags ON public.restaurants USING GIN (occasion_tags);
CREATE INDEX idx_restaurants_menus ON public.restaurants USING GIN (menus);

CREATE INDEX restaurants_updated_at_idx ON public.restaurants(updated_at DESC);
CREATE INDEX idx_restaurants_address_road ON public.restaurants(address_road);
CREATE INDEX idx_restaurants_main_menu_source ON public.restaurants(main_menu_source);
CREATE INDEX idx_restaurants_quality_score ON public.restaurants(quality_score DESC);
CREATE INDEX restaurants_verified_closed_idx ON public.restaurants(is_verified, is_closed) WHERE is_verified = true AND is_closed = false;
CREATE INDEX idx_restaurants_operational ON public.restaurants(operational_status) WHERE operational_status = 'operational' AND is_verified = true;
CREATE INDEX idx_restaurants_needs_verify ON public.restaurants(store_name_quality) WHERE store_name_quality = 'needs_verify';

CREATE TABLE public.raw_certifications (
   id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
   source text NOT NULL,
   batch_id text NOT NULL,
   source_key text NOT NULL,
   raw jsonb NOT NULL,
   collected_at timestamptz DEFAULT now(),
   CONSTRAINT raw_cert_uq UNIQUE (source, source_key, batch_id) -- (007 적용)
);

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


-- ─────────────── 3. 공통 유틸리티 함수 및 트리거 ───────────────

CREATE OR REPLACE FUNCTION public.set_updated_at()
RETURNS trigger LANGUAGE plpgsql SET search_path = public AS $$
BEGIN
   NEW.updated_at := now();
   RETURN NEW;
END; $$;

CREATE TRIGGER tr_restaurants_updated_at
   BEFORE UPDATE ON public.restaurants
   FOR EACH ROW EXECUTE FUNCTION public.set_updated_at();

CREATE OR REPLACE FUNCTION public.get_jwt_uid()
RETURNS uuid LANGUAGE sql SECURITY DEFINER SET search_path = public AS $$
   SELECT (NULLIF(current_setting('request.jwt.claims', true), '')::json->>'sub')::uuid;
$$;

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

-- [보안 패치 008] 사장님(Owner)의 시스템 컬럼 임의 수정 방지 트리거
CREATE OR REPLACE FUNCTION public.restrict_restaurant_update()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER AS $$
BEGIN
  IF NOT public.is_admin() THEN
    NEW.quality_score := OLD.quality_score;
    NEW.is_verified := OLD.is_verified;
    NEW.dedup_key := OLD.dedup_key;
    NEW.data_source := OLD.data_source;
    NEW.owner_id := OLD.owner_id;
  END IF;
  RETURN NEW;
END; $$;

CREATE TRIGGER tr_restrict_restaurant_update
  BEFORE UPDATE ON public.restaurants
  FOR EACH ROW EXECUTE FUNCTION public.restrict_restaurant_update();

-- [보안 패치 008] 권한 승격 방어 로직 정상화 (관리자는 자유롭게 변경 가능)
CREATE OR REPLACE FUNCTION public.protect_privilege_change()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE 
  v_uid uuid := public.get_jwt_uid();
  v_is_admin boolean := public.is_admin();
BEGIN
  IF NEW.user_type IS DISTINCT FROM OLD.user_type THEN
    IF v_is_admin THEN RETURN NEW; END IF;
    IF NEW.user_type = 'admin' OR OLD.user_type = 'admin' THEN
      IF v_uid IS NOT NULL THEN NEW.user_type := OLD.user_type; END IF;
      RETURN NEW;
    END IF;
    IF OLD.user_type = 'owner' AND NEW.user_type = 'member' THEN RETURN NEW; END IF;
    IF OLD.user_type = 'member' AND NEW.user_type = 'owner' THEN
      IF v_uid IS NOT NULL THEN NEW.user_type := OLD.user_type; END IF;
      RETURN NEW;
    END IF;
  END IF;
  RETURN NEW;
END; $$;

CREATE TRIGGER protect_privilege_change
   BEFORE UPDATE ON public.profiles FOR EACH ROW EXECUTE FUNCTION public.protect_privilege_change();


-- ─────────────── 4. 비즈니스 로직 및 RPC 함수 ───────────────

-- [업데이트됨] 반환 테이블에 신규 필드 (hygiene_grade, business_hours 등) 추가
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
   main_menu text, main_menu_source text, menus text[], menus_source text,
   quality_score smallint, est_sodium_mg double precision, is_measurable boolean, 
   certs text[], naver_url text,
   business_days text[], open_time time, close_time time, closed_days text,
   hygiene_grade text, business_hours jsonb, photos jsonb, operational_status text,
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
          r.main_menu, r.main_menu_source, r.menus, r.menus_source,
          r.quality_score, r.est_sodium_mg, r.is_measurable, r.certs, r.naver_url,
          r.business_days, r.open_time, r.close_time, r.closed_days,
          r.hygiene_grade, r.business_hours, r.photos, r.operational_status,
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
     AND (p_biz IS NULL OR r.biz_type ILIKE '%' || p_biz || '%')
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

-- [일관성 패치 008 포함] 파이프라인 데이터 삽입 로직 통합
CREATE OR REPLACE FUNCTION public.bulk_upsert_restaurants(payload jsonb)
RETURNS integer LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
DECLARE affected integer;
BEGIN
   CREATE TEMP TABLE tmp_rests ON COMMIT DROP AS
   SELECT * FROM jsonb_to_recordset(payload) AS x(
     store_name text, province text, municipality text, emd text,
     address_road text, address_lotnum text,
     main_menu text, main_menu_source text, menus text[], menus_source text, quality_score smallint,
     lat double precision, lng double precision, phone text, biz_type text, certs text[],
     data_source text, designated_at date, dedup_key text,
     cuisine_tags text[], nutrient_tags text[], cooking_tags text[], ingredient_tags text[],
     regional_tags text[], allergen_tags text[], occasion_tags text[], avoid_tags text[],
     hygiene_grade text, closed_at date, business_hours jsonb, photos jsonb
   );

   INSERT INTO public.restaurants AS r (
     store_name, province, municipality, emd, address_road, address_lotnum,
     main_menu, main_menu_source, menus, menus_source, quality_score,
     lat, lng, phone, biz_type, certs, data_source, designated_at, dedup_key,
     cuisine_tags, nutrient_tags, cooking_tags, ingredient_tags, regional_tags, allergen_tags, occasion_tags, avoid_tags,
     hygiene_grade, closed_at, business_hours, photos,
     is_verified, is_closed, last_verified_at
   )
   SELECT 
     store_name, province, municipality, emd, address_road, address_lotnum,
     main_menu, main_menu_source, COALESCE(menus, '{}'), menus_source, COALESCE(quality_score, 0),
     lat, lng, phone, biz_type, COALESCE(certs, '{}'), data_source, designated_at, dedup_key,
     COALESCE(cuisine_tags, '{}'), COALESCE(nutrient_tags, '{}'), COALESCE(cooking_tags, '{}'), COALESCE(ingredient_tags, '{}'),
     COALESCE(regional_tags, '{}'), COALESCE(allergen_tags, '{}'), COALESCE(occasion_tags, '{}'), COALESCE(avoid_tags, '{}'),
     hygiene_grade, closed_at, COALESCE(business_hours, '{}'), COALESCE(photos, '[]'),
     true, (closed_at IS NOT NULL), now()
   FROM tmp_rests
   ON CONFLICT (dedup_key) WHERE dedup_key IS NOT NULL
   DO UPDATE SET
     certs = (SELECT ARRAY(SELECT DISTINCT unnest(COALESCE(r.certs,'{}') || COALESCE(EXCLUDED.certs,'{}')))),
     cuisine_tags = (SELECT ARRAY(SELECT DISTINCT unnest(COALESCE(r.cuisine_tags,'{}') || COALESCE(EXCLUDED.cuisine_tags,'{}')))),
     nutrient_tags = (SELECT ARRAY(SELECT DISTINCT unnest(COALESCE(r.nutrient_tags,'{}') || COALESCE(EXCLUDED.nutrient_tags,'{}')))),
     cooking_tags = (SELECT ARRAY(SELECT DISTINCT unnest(COALESCE(r.cooking_tags,'{}') || COALESCE(EXCLUDED.cooking_tags,'{}')))),
     ingredient_tags = (SELECT ARRAY(SELECT DISTINCT unnest(COALESCE(r.ingredient_tags,'{}') || COALESCE(EXCLUDED.ingredient_tags,'{}')))),
     regional_tags = (SELECT ARRAY(SELECT DISTINCT unnest(COALESCE(r.regional_tags,'{}') || COALESCE(EXCLUDED.regional_tags,'{}')))),
     allergen_tags = (SELECT ARRAY(SELECT DISTINCT unnest(COALESCE(r.allergen_tags,'{}') || COALESCE(EXCLUDED.allergen_tags,'{}')))),
     occasion_tags = (SELECT ARRAY(SELECT DISTINCT unnest(COALESCE(r.occasion_tags,'{}') || COALESCE(EXCLUDED.occasion_tags,'{}')))),
     avoid_tags = (SELECT ARRAY(SELECT DISTINCT unnest(COALESCE(r.avoid_tags,'{}') || COALESCE(EXCLUDED.avoid_tags,'{}')))),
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
     hygiene_grade = COALESCE(EXCLUDED.hygiene_grade, r.hygiene_grade),
     closed_at = EXCLUDED.closed_at,
     
     -- [보안/일관성 패치 008] 폐업 복구 로직 (closed_at이 사라지면 is_closed=false)
     is_closed = CASE WHEN EXCLUDED.closed_at IS NOT NULL THEN true ELSE false END,
     business_hours = CASE WHEN jsonb_array_length(COALESCE(EXCLUDED.business_hours, '[]'::jsonb)) > 0 
                           THEN EXCLUDED.business_hours ELSE r.business_hours END,
     photos = CASE WHEN jsonb_array_length(COALESCE(EXCLUDED.photos, '[]'::jsonb)) > 0 
                   THEN EXCLUDED.photos ELSE r.photos END,
     last_verified_at = now();

   GET DIAGNOSTICS affected = ROW_COUNT;
   RETURN affected;
END; $$;

CREATE OR REPLACE FUNCTION public.analyze_restaurants()
RETURNS void LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
BEGIN
   ANALYZE public.restaurants;
END; $$;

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


-- ─────────────── 5. 뷰 (Views) 생성 ───────────────

-- [일관성 패치 008 포함] 클라이언트 제공용 최신 View 생성
CREATE OR REPLACE VIEW public.restaurants_public WITH (security_invoker = true) AS
SELECT id, store_name, biz_type, phone,
       address_road, address_lotnum,
       province, municipality, emd, region,
       lat, lng, main_menu, main_menu_source,
       menus, menus_source,
       quality_score,
       est_sodium_mg, is_measurable, certs, naver_url,
       -- 구버전 호환용
       business_days, open_time, close_time, closed_days,
       -- v5.x 신규 필드
       hygiene_grade, closed_at, business_hours, photos, operational_status,
       cuisine_tags, nutrient_tags, cooking_tags, ingredient_tags,
       regional_tags, allergen_tags, occasion_tags,
       dedup_key, data_source, designated_at,
       created_at, updated_at, last_verified_at
FROM public.restaurants
WHERE is_verified = true AND is_closed = false;

-- 변경 감지 통계 뷰 (006 적용)
CREATE OR REPLACE VIEW public.change_detection_stats AS
SELECT 
     COUNT(*) FILTER (WHERE name_changed) as name_changed_count,
     COUNT(*) FILTER (WHERE address_changed) as address_changed_count,
     COUNT(*) FILTER (WHERE phone_changed) as phone_changed_count,
     COUNT(*) FILTER (WHERE store_name_quality = 'needs_verify') as needs_verify_count
FROM public.restaurants;


-- ─────────────── 6. 권한 부여 (Grants) 및 RLS 정책 ───────────────

GRANT SELECT ON public.restaurants_public TO anon, authenticated;
GRANT SELECT ON public.change_detection_stats TO service_role, authenticated;
GRANT EXECUTE ON FUNCTION public.bulk_upsert_restaurants(jsonb) TO service_role;
GRANT EXECUTE ON FUNCTION public.analyze_restaurants() TO service_role;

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


-- ─────────────── 7. 전체 스키마 주석 (004 내용 + PII 가이드) ───────────────

COMMENT ON TABLE public.restaurants IS '식당 마스터 (Gold SSOT)';
COMMENT ON COLUMN public.restaurants.id IS '고유 ID';
COMMENT ON COLUMN public.restaurants.store_name IS '상호명';
COMMENT ON COLUMN public.restaurants.province IS '시도';
COMMENT ON COLUMN public.restaurants.municipality IS '시군구';
COMMENT ON COLUMN public.restaurants.emd IS '읍면동';
COMMENT ON COLUMN public.restaurants.region IS '지역 통합키 (Generated, 자동)';
COMMENT ON COLUMN public.restaurants.address_road IS '도로명주소';
COMMENT ON COLUMN public.restaurants.address_lotnum IS '지번주소';
COMMENT ON COLUMN public.restaurants.phone IS '전화번호 (클라이언트 노출을 위한 평문/암호화 저장. 위치 기반 수집 시 개인정보 활용 정책 검증 필수)';
COMMENT ON COLUMN public.restaurants.biz_type IS '업종';
COMMENT ON COLUMN public.restaurants.lat IS '위도 (WGS84)';
COMMENT ON COLUMN public.restaurants.lng IS '경도 (WGS84)';
COMMENT ON COLUMN public.restaurants.geog IS 'PostGIS 지리좌표 (트리거 자동)';
COMMENT ON COLUMN public.restaurants.main_menu IS '대표메뉴';
COMMENT ON COLUMN public.restaurants.main_menu_source IS '대표메뉴 출처';
COMMENT ON COLUMN public.restaurants.menus IS '메뉴 목록 배열';
COMMENT ON COLUMN public.restaurants.menus_source IS '메뉴 출처';
COMMENT ON COLUMN public.restaurants.certs IS '인증 배지 텍스트 배열';
COMMENT ON COLUMN public.restaurants.cuisine_tags IS '요리 태그';
COMMENT ON COLUMN public.restaurants.nutrient_tags IS '영양 태그';
COMMENT ON COLUMN public.restaurants.cooking_tags IS '조리법 태그';
COMMENT ON COLUMN public.restaurants.ingredient_tags IS '재료 태그';
COMMENT ON COLUMN public.restaurants.regional_tags IS '지역 태그';
COMMENT ON COLUMN public.restaurants.allergen_tags IS '알레르기 태그';
COMMENT ON COLUMN public.restaurants.occasion_tags IS '상황 태그';
COMMENT ON COLUMN public.restaurants.avoid_tags IS '회피 태그 (알레르기 기반)';
COMMENT ON COLUMN public.restaurants.quality_score IS '품질점수 0~100';
COMMENT ON COLUMN public.restaurants.low_sodium_menu IS '저나트륨 메뉴';
COMMENT ON COLUMN public.restaurants.naver_url IS '네이버 플레이스 URL';
COMMENT ON COLUMN public.restaurants.mapped_food_code IS '매핑된 표준식품 코드';
COMMENT ON COLUMN public.restaurants.est_sodium_mg IS '추정 나트륨(mg)';
COMMENT ON COLUMN public.restaurants.confidence_score IS '매핑 신뢰도';
COMMENT ON COLUMN public.restaurants.is_measurable IS '나트륨 측정 가능 여부';
COMMENT ON COLUMN public.restaurants.dedup_key IS '중복제거 키 (Unique)';
COMMENT ON COLUMN public.restaurants.data_source IS '수집 소스';
COMMENT ON COLUMN public.restaurants.designated_at IS '인증 지정일';
COMMENT ON COLUMN public.restaurants.owner_id IS '연동된 사장님 ID';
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
COMMENT ON COLUMN public.restaurants.operational_status IS '운영 상태 (operational/temporarily_closed/permanently_closed)';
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
COMMENT 사ON COLUMN public.user_health.stages IS '질환 단계 jsonb';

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


-- ─────────────── 8. 초기 데이터 설정 및 마무리 ───────────────

-- 기존 가입된 유저 프로필 복구
INSERT INTO public.profiles (id, email, nickname, provider, user_type, onboarding_completed)
SELECT id, email,
   COALESCE(raw_user_meta_data->>'name', raw_user_meta_data->>'full_name',
            raw_user_meta_data->>'preferred_username', '어르신'),
   COALESCE(raw_app_meta_data->>'provider', raw_user_meta_data->>'provider', 'email'),
   'member', false
FROM auth.users
WHERE NOT EXISTS (SELECT 1 FROM public.profiles WHERE profiles.id = auth.users.id)
ON CONFLICT (id) DO NOTHING;

-- 관리자 권한 부여 (필요 시 유지)
UPDATE public.profiles SET user_type = 'admin', updated_at = now() WHERE email = 'leehyobum12@gmail.com';

ANALYZE public.restaurants;
ANALYZE public.raw_certifications;

NOTIFY pgrst, 'reload schema';