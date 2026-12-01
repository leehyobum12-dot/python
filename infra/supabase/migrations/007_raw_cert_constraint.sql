-- ============================================================
-- Migration: raw_certifications UNIQUE INDEX → UNIQUE CONSTRAINT
-- 목적: PostgREST on_conflict 파라미터 지원 (PGRST303 해결)
-- ============================================================

-- Step 1: 기존 UNIQUE INDEX 삭제
DROP INDEX IF EXISTS public.raw_cert_uq;

-- Step 2: UNIQUE CONSTRAINT 추가
ALTER TABLE public.raw_certifications
  ADD CONSTRAINT raw_cert_uq UNIQUE (source, source_key, batch_id);

-- Step 3: ANALYZE
ANALYZE public.raw_certifications;