-- ============================================================
-- Migration: operational_status 및 검증 필드 추가 (v5.x 수정본)
-- ============================================================

ALTER TABLE public.restaurants
  ADD COLUMN IF NOT EXISTS operational_status text DEFAULT 'operational'
    CHECK (operational_status IN ('operational', 'temporarily_closed', 'permanently_closed')),
  ADD COLUMN IF NOT EXISTS store_name_quality text;

CREATE INDEX IF NOT EXISTS idx_restaurants_operational
  ON public.restaurants(operational_status)
  WHERE operational_status = 'operational' AND is_verified = true;

CREATE INDEX IF NOT EXISTS idx_restaurants_needs_verify
  ON public.restaurants(store_name_quality)
  WHERE store_name_quality = 'needs_verify';