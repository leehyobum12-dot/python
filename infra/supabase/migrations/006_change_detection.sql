-- 변경 검증 필드 추가 (v5.2)
-- 실행: supabase migration new 006_change_detection

ALTER TABLE public.restaurants
ADD COLUMN IF NOT EXISTS name_changed boolean DEFAULT false,
ADD COLUMN IF NOT EXISTS address_changed boolean DEFAULT false,
ADD COLUMN IF NOT EXISTS phone_changed boolean DEFAULT false,
ADD COLUMN IF NOT EXISTS last_verified_source text,
ADD COLUMN IF NOT EXISTS last_verified_at timestamptz;

-- 변경 감지 인덱스 (검증 큐 조회용)
CREATE INDEX IF NOT EXISTS idx_restaurants_needs_verify
ON public.restaurants(store_name_quality)
WHERE store_name_quality = 'needs_verify';

-- 변경 감지 통계 뷰 (선택적)
CREATE OR REPLACE VIEW public.change_detection_stats AS
SELECT 
    COUNT(*) FILTER (WHERE name_changed) as name_changed_count,
    COUNT(*) FILTER (WHERE address_changed) as address_changed_count,
    COUNT(*) FILTER (WHERE phone_changed) as phone_changed_count,
    COUNT(*) FILTER (WHERE store_name_quality = 'needs_verify') as needs_verify_count
FROM public.restaurants;