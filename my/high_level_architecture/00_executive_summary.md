# [Master Technical Blueprint] 차세대 하이퍼로컬 외식업 통합 플랫폼 시스템 아키텍처 명세서

> **Document Status:** Master Architecture Specification (VC Due Diligence & Lead Engineer Grade)
> **Target Scale:** Stage 0 (0원 Foundation) $\rightarrow$ Stage 1 (100명 Pilot) $\rightarrow$ Stage 2 (1,000명 PMF) $\rightarrow$ Stage 3 (10,000 CCU Series A) $\rightarrow$ Stage 4 (100,000+ CCU Hyper-Scale)
> **Core Paradigms:** Strategic & Pragmatic Tactical DDD + Vertical Slice Architecture (VSA) + Feature-Sliced Design (FSD) + CQRS + Serverless Durable Execution

---

## 1. 시스템 개요 및 비즈니스 도메인 통합 (System Overview & DDD)

본 플랫폼은 외식업 O2O 시장의 파편화된 4대 핵심 서비스 모델을 단일 데이터 파이프라인과 6대 Bounded Context로 통합하여 운영 효율과 자본 효율성(Capital Efficiency)을 극대화합니다.

```
┌────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│                                 차세대 하이퍼로컬 외식업 통합 플랫폼                                      │
├──────────────────────┬──────────────────────┬──────────────────────────┬───────────────────────────────┤
│ 1. 네이버 플레이스   │ 2. 배민 사장님광장   │ 3. 당근 로컬 커뮤니티    │ 4. 캐치테이블 / 오픈테이블    │
│    (공간/인증 탐색)  │    (가맹점 운영/관리)│    (방문 인증 피드/리뷰) │    (고동시성 예약/인벤토리)   │
├──────────────────────┼──────────────────────┼──────────────────────────┼───────────────────────────────┤
│ • 4대 공인인증 필터링│ • 사업자등록 OCR 검증│ • 영수증 SHA-256 고유해시│ • 3분 좌석 선점 (TTL Hold)    │
│ • 7-Tier 다면 필터   │ • 3계층 메뉴 카탈로그│ • 방문 완료 트랜잭션 뱃지│ • Redis Lua Script 분산 락    │
│ • PostGIS 반경 쿼리  │ • 알림톡 1-Click 수락│ • 30일 임시조치(블라인드)│ • 가변 테이블 병합 인벤토리   │
│ • pgvector 시맨틱검색│ • WebSocket 상태 동기│ • WebP 클라이언트 자동압축│ • 결제 멱등성 & Saga 보상 취소│
└──────────────────────┴──────────────────────┴──────────────────────────┴───────────────────────────────┘

```

---

### 1-1. 6대 Bounded Context 정의 및 책임 (Strategic DDD)

```
                               ┌─────────────────────────────────────────┐
                               │      API Gateway / Cloudflare Edge      │
                               └────────────────────┬────────────────────┘
                                                    │
        ┌───────────────────────────────────────────┼───────────────────────────────────────────┐
        ▼                                           ▼                                           ▼
┌───────────────────────────────┐   ┌───────────────────────────────┐   ┌───────────────────────────────┐
│ Context 1: Store & Catalog    │   │ Context 2: Spatial Discovery  │   │ Context 3: High-Concurrency   │
│ (매장 메타데이터 / 3계층 메뉴) │   │ (4대 인증 / 7중 다면 공간탐색)│   │            Reservation Engine │
└───────────────┬───────────────┘   └───────────────┬───────────────┘   └───────────────┬───────────────┘
                │                                   │                                   │
                ├───────────────────────────────────┼───────────────────────────────────┤
                ▼                                   ▼                                   ▼
┌───────────────────────────────┐   ┌───────────────────────────────┐   ┌───────────────────────────────┐
│ Context 4: Merchant Portal    │   │ Context 5: Local Community    │   │ Context 6: Notification &     │
│ (점주 인증 / 실시간 관제)     │   │            & Trust UGC Network│   │            Event Dispatcher   │
└───────────────────────────────┘   └───────────────────────────────┘   └───────────────────────────────┘

```

#### [Context 1] 매장 및 메뉴 카탈로그 도메인 (Store & Catalog)

* **책임:** 전국 80만 개 공공 매장 메타데이터의 생애주기 관리, 지점명 정규화, 복합몰 Z축 층/호수 매핑, 3계층 메뉴 트리 및 영업시간 캘린더 제어.
* **유비쿼터스 언어:** `StoreMaster(매장원장)`, `DisplayName(노출상호명)`, `FloorInfo(층수정보)`, `MenuCategory(메뉴분류)`, `MenuItem(메뉴항목)`, `OptionGroup(옵션그룹)`.

#### [Context 2] 4대 인증 및 7중 다면 공간 탐색 도메인 (Spatial Discovery)

* **책임:** [4대 공인인증 매장 필수 필터링]을 기본 전제로, 사용자의 실시간 GPS 좌표 기반 3단계 우선순위 정렬 및 7중 복합 필터 쿼리 고속 처리.
* **4대 공인인증 가중치 엔진 (Bitmask Modeling):**
* **Level 1 (기본):** 안심식당 / 위생등급 지정 매장 (`Bit 1`, 가중치 `1점`)
* **Level 2 (보통):** 모범음식점 / 지자체 맛집 인증 (`Bit 2`, 가중치 `3점`)
* **Level 3 (어려움):** 백년가게 / 셰프 마스터 인증 (`Bit 4`, 가중치 `7점`)
* **Level 4 (최상):** 플랫폼 자체 엄격 블라인드 심사 통과 (`Bit 8`, 가중치 `15점`)


* **3단계 우선순위 정렬 원칙:**
* **1순위 (거리):** 사용자와 가까운 거리 순 (도보 체감 정렬을 위해 300m 단위 거리 버킷팅 적용).
* **2순위 (인증 개수):** 동일 거리 구간 내에서 획득한 인증 개수(`cert_count`)가 많은 순.
* **3순위 (인증 난이도):** 인증 개수 동일 시 난이도 총점(`cert_difficulty_score`)이 높은 순.


* **7중 다면 필터 매트릭스:**
1. 거리 반경 (500m / 1km / 3km / 5km)
2. 업종 카테고리 (한식, 일식, 양식, 카페 등 N차 분류)
3. 가격대 (1인당 1만원 미만 ~ 10만원 이상)
4. 편의시설 16종 (`facility_bitmask` 비트 연산: 주차, 룸, 유아의자, 반려동물, 콜키지 등)
5. 실시간 예약 가용 여부 (당일/현재 시간대 즉시 예약 가능 필터)
6. 소셜 신뢰 지표 (평점 4.5 이상, 영수증 인증 리뷰 50개 이상)
7. 모임 테마 태그 (혼밥, 데이트, 회식, 비즈니스 미팅)



#### [Context 3] 고동시성 예약 & 인벤토리 엔진 (Reservation & Inventory)

* **책임:** 마이크로초 단위 잔여 좌석 차감, 오버부킹 방지, 3분 좌석 선점(Hold), 가변 테이블 병합 및 타임 블로킹 제어.
* **예약 상태 전이 머신 (State Machine):**

$$\text{DRAFT} \xrightarrow{\text{3분 선점}} \text{HELD} \xrightarrow{\text{승인/결제}} \text{CONFIRMED} \xrightarrow{\text{방문}} \text{COMPLETED}$$


$$\text{HELD} \xrightarrow{\text{180초 초과}} \text{EXPIRED (Inngest 자동 롤백)}$$


$$\text{CONFIRMED} \xrightarrow{\text{미방문}} \text{NO\_SHOW (패널티/위약금)}$$



#### [Context 4] 사장님 비즈니스 센터 도메인 (Merchant Portal)

* **책임:** 가맹점 소유권 인증, 실시간 예약/주문 관제 대시보드, 다중 직원 권한 분리(RBAC).
* **핵심 기능:** 사업자등록증 OCR 파싱 + 홈택스 상태 조회 API 검증, 카카오 알림톡 1-Click 수락(JWT 서명), WebSocket 재연결 시 부재중 예약 Catch-up 동기화.

#### [Context 5] 로컬 커뮤니티 & 신뢰 UGC 네트워크 도메인 (Community & UGC)

* **책임:** 영수증/결제 인증 기반 클린 리뷰, 동네 기반 소통 피드, 허위 평점 어뷰징 방어.
* **핵심 기능:** 영수증 SHA-256 고유 지문(`사업자번호+일시+금액+승인번호`) 중복 등록 차단, 정보통신망법 제44조의2 대응 30일 임시조치(블라인드) 워크플로우, Cloudflare R2 WebP 클라이언트 자동 압축(Egress $0).

#### [Context 6] 비동기 알림 & 이벤트 디스패처 (Notification & Dispatcher)

* **책임:** Transactional Outbox Pattern 기반 이벤트 영속화, 푸시 및 알림톡 분산 발송.
* **알림 이중화:** 1차 Android Web Push (FCM) $\rightarrow$ 3분 내 미확인 시 2차 카카오 알림톡 비즈메시지 자동 폴백.

---

## 2. 아키텍처 패러다임: DDD, SOLID, VSA, FSD, CQRS의 실전 결합

```
┌──────────────────────────────────────────────────────────────────────────────────────────────────┐
│                                   Architecture Paradigm Fusion                                   │
├────────────────────────────────┬────────────────────────────────┬────────────────────────────────┤
│ 1. Frontend (FSD)              │ 2. Backend (VSA & CQRS)        │ 3. Core Engine (Tactical DDD)  │
├────────────────────────────────┼────────────────────────────────┼────────────────────────────────┤
│ • Layered Feature Slices       │ • Vertical Slice Use-Cases     │ • Aggregate Root (Booking)     │
│ • Strict One-Way Dependency    │ • Command (DDD) vs Query (SQL) │ • Invariants & State Machine   │
│ • UI/Widget Isolation          │ • Serverless Inngest Workflows │ • Transactional Consistency    │
└────────────────────────────────┴────────────────────────────────┴────────────────────────────────┘

```

### 2-1. 프론트엔드 표준: Feature-Sliced Design (FSD)

프론트엔드(Next.js App Router + Capacitor.js)는 컴포넌트 간 결합도를 낮추기 위해 **6개 FSD 레이어**로 엄격히 분리합니다.

```
src/
├── app/                         # [Layer 1] 전역 프로바이더, 글로벌 스타일, 라우터 진입점
├── pages/                       # [Layer 2] 화면 조립 레이어 (URL 라우트와 매핑)
│   ├── store-detail/            # 매장 상세 페이지
│   └── reservation-checkout/    # 예약 결제/확정 페이지
├── widgets/                     # [Layer 3] 완전한 독립 UI 블록
│   ├── StoreHeaderWidget/       # 매장 대표사진 + 4대 인증 뱃지 UI
│   └── TableSlotGridWidget/     # 실시간 예약 타임슬롯 그리드
├── features/                    # [Layer 4] 사용자 비즈니스 액션 (단방향 의존성)
│   ├── hold-seat/               # 3분 좌석 선점 API 호출 및 180초 타이머
│   ├── filter-stores/           # 7중 다면 필터 상태 제어 및 PostGIS 쿼리 트리거
│   └── submit-review/           # 영수증 OCR 촬영 및 리뷰 제출
├── entities/                    # [Layer 5] 순수 비즈니스 엔티티 (UI 및 스키마)
│   ├── store/                   # 매장 모델, 인증 등급 뱃지 아이콘, 카드 뷰
│   ├── reservation/             # 예약 상태 뱃지, 예약 티켓 DTO
│   └── review/                  # 영수증 인증 리뷰 카드
└── shared/                      # [Layer 6] 도메인 무관 재사용 모듈
    ├── api/                     # Fetch/Axios 인스턴스, React Query 설정
    ├── ui/                      # 버튼, 모달, 바텀시트 (Shadcn UI 기반)
    └── lib/                     # Geohash 계산 유틸, WebP Canvas 압축기

```

### 2-2. 백엔드 표준: Vertical Slice Architecture (VSA) & CQRS

비즈니스 유스케이스를 계층(Layer)이 아닌 **기능(Feature Slice)** 단위로 수직 분할하여, 엔드포인트마다 최적의 기술을 직접 적용합니다.

```
src/domains/
├── stores/
│   ├── search-nearby/           # [Query Fast-Path: 초고속 조회]
│   │   ├── search-nearby.route.ts     # Next.js API Route 핸들러
│   │   ├── search-nearby.dto.ts       # Zod 입력/출력 검증
│   │   └── search-nearby.query.ts     # PostGIS ST_DWithin + 비트마스크 SQL 직접 호출
│   └── update-store-meta/       # [Command Path: 점주 매장 정보 수정]
└── reservations/
    ├── hold-seat-slot/          # [Command Path: 고동시성 좌석 선점]
    │   ├── hold-seat.route.ts
    │   ├── hold-seat.lua        # Redis 원자적 차감 스크립트 직접 내장
    │   └── hold-seat.workflow.ts# Inngest 3분 타임아웃 롤백 워크플로우
    └── confirm-reservation/     # [Command Path: 결제 멱등성 검증 및 Saga 보상]

```

### 2-3. SOLID 원칙의 실전 VSA 적용 규칙

* **S (단일 책임):** 1개 유스케이스 슬라이스는 오직 해당 비즈니스 요구사항 변경 시에만 수정됩니다.
* **O (개방-폐쇄):** 예약 성공 시 새로운 후속 작업(포인트 지급 등)은 기존 예약 코드를 건드리지 않고 Inngest 이벤트 리스너 추가로 확장합니다.
* **L (리스코프 치환):** Cloudflare R2와 로컬 파일 스토리지는 동일한 `StorageService` 인터페이스 계약을 100% 충족합니다.
* **I (인터페이스 분리):** 거대 인터페이스를 제거하고, 각 슬라이스에 필요한 1~2개 메서드만 담은 린(Lean) 인터페이스를 정의합니다.
* **D (의존성 역전):** 결제(포트원), 알림톡(카카오), 비전 AI(Gemini) 등 외부 종속 모듈은 Port-Adapter 패턴으로 추상화하여 손쉬운 Mocking 및 교체를 지원합니다.

---

## 3. 5단계 스케일링 로드맵 및 진화 매트릭스 (Stage 0 ~ Stage 4)

```
┌────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│                                 5단계 트래픽 및 인프라 진화 로드맵                                     │
└────────────────────────────────────────────────────────────────────────────────────────────────────────┘
 [Stage 0: 0명]      ──► 전국 80만 개 매장 CSV 정제 & PostGIS 로컬 적재 (비용 $0)
        │
 [Stage 1: 1~100명]  ──► 파일럿 매장 승인형 예약 MVP + 사장님 WebSocket 대시보드 (비용 $0)
        │
 [Stage 2: 1,000명]  ──► 7중 필터 + 4대 인증 버킷팅 + Cloudflare R2 WebP 압축 + TWA 배포 ($25/월)
        │
 [Stage 3: 10,000 CCU]──► Redis Lua Script 분산 락 + PgBouncer + Inngest 서버리스 워커 ($450/월)
        │
 [Stage 4: 100,000+ CCU]► POS/IoT gRPC 동기화 + LightGBM AI 노쇼 예측 + Multi-AZ DR ($4,000/월)

```

| 구분 | Stage 0: 0명 (Foundation) | Stage 1: 1~100명 (Closed Alpha) | Stage 2: 1,000명 (Open Beta / PMF) | Stage 3: 10,000 CCU (Series A / Scale-Up) | Stage 4: 100,000+ CCU (Hyper-Scale / POS) |
| --- | --- | --- | --- | --- | --- |
| **목표 지표** | 전국 데이터 구축 & 파이프라인 | 1~5개 가맹점 파일럿 검증 | 50개 매장 / 1만 MAU / 승인형 예약 | 500개 매장 / 100만 MAU / 즉시 확정 | 5,000+ 매장 / 500만 MAU / POS 연동 |
| **예상 인프라 비용** | **$0 / 월** | **$0 / 월** | **$0 ~ $25 / 월** | **$350 ~ $600 / 월** | **$3,500 ~ $5,000 / 월** |
| **DB & 스토리지** | 로컬 Supabase (Docker) + CSV | Supabase Free (500MB) + TourAPI URL | Supabase Free + Cloudflare R2 (WebP) | Supabase Pro (Postgres + PgBouncer) | AWS Aurora Postgres (Multi-AZ) + Sharding |
| **동시성 & 예약 엔진** | 미구현 (단순 CRUD) | Supabase Realtime (승인형) | PostgreSQL `SELECT ... FOR UPDATE` | Redis Lua Script + Inngest 3분 TTL Hold | Redis Cluster + 분산 락 + 분산 트랜잭션 |
| **캐시 & 검색** | 미사용 | 미사용 | PostgreSQL 기본 인덱스 + PostGIS | Redis Geohash 캐시 + pgvector | Edge CDN 캐시 + Elasticsearch Cluster |
| **알림 & 비동기** | 미사용 | 웹 푸시 (단일 발송) | Web Push + 카카오 알림톡 (API 직접 호출) | Inngest / QStash 서버리스 워크플로우 | Kafka / RabbitMQ 이벤트 스트리밍 |
| **클라이언트 배포** | 로컬 웹 개발 | PWA Web (사내/테스터 배포) | PWA + Capacitor (안드로이드 Play Store) | PWA/Capacitor 최적화 + iOS App Store | PWA/Capacitor + 네이티브 모듈 하이브리드 |

---

## 4. 통합 엔터프라이즈 데이터베이스 DDL 스키마 (PostgreSQL + PostGIS)

```sql
-- ====================================================================
-- 1. 필수 익스텐션 활성화
-- ====================================================================
CREATE EXTENSION IF NOT EXISTS postgis;
CREATE EXTENSION IF NOT EXISTS "uuid-ossp";
CREATE EXTENSION IF NOT EXISTS vector; -- pgvector 시맨틱 검색 확장

-- ====================================================================
-- 2. 매장 마스터 테이블 (4대 인증 가중치 & 7중 다면 필터)
-- ====================================================================
CREATE TABLE stores (
    id BIGSERIAL PRIMARY KEY,
    owner_id UUID,                                    -- 사장님 계정 UUID (미인증 매장은 NULL)
    name VARCHAR(150) NOT NULL,                       -- 원본 상호명
    display_name VARCHAR(150) NOT NULL,               -- 정규화된 실제 노출 상호명
    category_primary VARCHAR(50) NOT NULL,            -- 1차 카테고리 (한식, 일식 등)
    category_secondary VARCHAR(50),                   -- 2차 카테고리 (삼겹살, 오마카세 등)
    road_address TEXT NOT NULL,                       -- 도로명 주소
    floor_info VARCHAR(50),                           -- 복합몰/지하상가 층/호수 (Z축 매핑)
    location GEOMETRY(Point, 4326) NOT NULL,          -- WGS84 위경도 좌표
    phone VARCHAR(30),
    virtual_phone VARCHAR(30),                        -- 050 가상 안심번호
    price_range INT DEFAULT 1 CHECK (price_range BETWEEN 1 AND 4), -- 1(1만원대)~4(10만원이상)
    facility_bitmask INT DEFAULT 0,                   -- 편의시설 16종 비트마스크
    theme_tags TEXT[] DEFAULT '{}',                   -- 테마 태그 ('혼밥', '데이트', '회식')
    
    -- [4대 공인인증 가중치 엔진: 비트마스크 및 생성 컬럼]
    cert_bitmask INT DEFAULT 0,                       -- 1:안심식당, 2:모범음식점, 4:백년가게, 8:자체인증
    cert_count INT GENERATED ALWAYS AS (
        (cert_bitmask & 1) + 
        ((cert_bitmask >> 1) & 1) + 
        ((cert_bitmask >> 2) & 1) + 
        ((cert_bitmask >> 3) & 1)
    ) STORED,
    cert_difficulty_score INT GENERATED ALWAYS AS (
        ((cert_bitmask & 1) * 1) + 
        (((cert_bitmask >> 1) & 1) * 3) + 
        (((cert_bitmask >> 2) & 1) * 7) + 
        (((cert_bitmask >> 3) & 1) * 15)
    ) STORED,

    embedding vector(1536),                           -- 자연어 시맨틱 검색용 임베딩 벡터
    rating_avg NUMERIC(3, 2) DEFAULT 0.00,            -- 평균 평점
    review_count INT DEFAULT 0,                       -- 인증 리뷰 수
    photo_urls TEXT[] DEFAULT '{}',                   -- 공공데이터 URL 및 R2 WebP 이미지 배열
    is_active BOOLEAN DEFAULT TRUE,                   -- 정상 영업 여부
    is_claimed BOOLEAN DEFAULT FALSE,                 -- 사장님 소유권 인증 여부
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

-- 공간 쿼리 및 인증 랭킹 고속 인덱스
CREATE INDEX idx_stores_spatial ON stores USING GIST (location);
CREATE INDEX idx_stores_cert_ranking ON stores (
    is_active,
    cert_count DESC,
    cert_difficulty_score DESC
) WHERE cert_bitmask > 0;
CREATE INDEX idx_stores_composite_filter ON stores (category_primary, price_range, rating_avg) WHERE is_active = TRUE;
CREATE INDEX idx_stores_facility ON stores (facility_bitmask);
CREATE INDEX idx_stores_themes ON stores USING GIN (theme_tags);
CREATE INDEX idx_stores_embedding ON stores USING ivfflat (embedding vector_cosine_ops) WITH (lists = 100);

-- ====================================================================
-- 3. 3계층 메뉴 카탈로그 테이블
-- ====================================================================
CREATE TABLE menu_items (
    id BIGSERIAL PRIMARY KEY,
    store_id BIGINT REFERENCES stores(id) ON DELETE CASCADE,
    category_name VARCHAR(50) NOT NULL,               -- 메뉴 분류 (메인, 사이드, 음료)
    name VARCHAR(100) NOT NULL,
    price INT NOT NULL,
    description TEXT,
    image_url TEXT,
    is_signature BOOLEAN DEFAULT FALSE,               -- 대표 시그니처 메뉴 여부
    is_soldout BOOLEAN DEFAULT FALSE,
    display_order INT DEFAULT 0
);

CREATE INDEX idx_menu_items_store ON menu_items (store_id, display_order);

-- ====================================================================
-- 4. 고동시성 예약 & 타임슬롯 인벤토리 테이블
-- ====================================================================
CREATE TABLE table_slots (
    id BIGSERIAL PRIMARY KEY,
    store_id BIGINT REFERENCES stores(id) ON DELETE CASCADE,
    slot_time TIMESTAMPTZ NOT NULL,                   -- 예약 일시
    capacity_type VARCHAR(30) NOT NULL,               -- '2인석', '4인석', '룸'
    total_capacity INT NOT NULL,                      -- 총 가용 수량
    reserved_capacity INT DEFAULT 0,                  -- 현재 확정 수량
    parent_table_ids BIGINT[] DEFAULT '{}',           -- 가변 테이블 병합 시 종속 물리 테이블 ID
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE UNIQUE INDEX idx_slot_unique ON table_slots (store_id, slot_time, capacity_type);

CREATE TABLE reservations (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    idempotency_key UUID NOT NULL UNIQUE,             -- 결제/예약 멱등성 보장 키
    user_id UUID NOT NULL,
    store_id BIGINT REFERENCES stores(id),
    slot_id BIGINT REFERENCES table_slots(id),
    guest_count INT NOT NULL,
    deposit_amount INT DEFAULT 0,
    status VARCHAR(20) NOT NULL DEFAULT 'PENDING',
    -- PENDING, HELD, CONFIRMED, REJECTED, CANCELED, COMPLETED, NO_SHOW
    created_at TIMESTAMPTZ DEFAULT NOW(),
    updated_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX idx_reservations_user ON reservations (user_id);
CREATE INDEX idx_reservations_lookup ON reservations (store_id, slot_id, status);

-- ====================================================================
-- 5. 로컬 커뮤니티 & 영수증 인증 클린 리뷰 테이블
-- ====================================================================
CREATE TABLE reviews (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL,
    store_id BIGINT REFERENCES stores(id) ON DELETE CASCADE,
    reservation_id UUID REFERENCES reservations(id),  -- 예약 완료 연동 리뷰
    receipt_hash VARCHAR(64) UNIQUE,                  -- 영수증 SHA-256 지문 (중복 차단)
    rating INT CHECK (rating BETWEEN 1 AND 5),
    content TEXT NOT NULL,
    photo_urls TEXT[] DEFAULT '{}',
    is_verified_visit BOOLEAN DEFAULT FALSE,          -- 영수증/방문완료 인증 뱃지 여부
    is_blinded BOOLEAN DEFAULT FALSE,                 -- 30일 임시조치(블라인드) 여부
    blinded_reason TEXT,
    like_count INT DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX idx_reviews_feed ON reviews (store_id, is_blinded, is_verified_visit, created_at DESC);

-- ====================================================================
-- 6. 트랜잭셔널 아웃박스 이벤트 테이블
-- ====================================================================
CREATE TABLE outbox_events (
    id BIGSERIAL PRIMARY KEY,
    aggregate_type VARCHAR(50) NOT NULL,              -- 'RESERVATION', 'REVIEW', 'STORE'
    aggregate_id VARCHAR(100) NOT NULL,
    event_type VARCHAR(50) NOT NULL,                  -- 'RESERVATION_CONFIRMED'
    payload JSONB NOT NULL,
    status VARCHAR(20) DEFAULT 'PENDING',             -- PENDING, PROCESSED, FAILED
    retry_count INT DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT NOW(),
    processed_at TIMESTAMPTZ
);

CREATE INDEX idx_outbox_pending ON outbox_events (status, created_at) WHERE status = 'PENDING';

```

---

## 5. 핵심 알고리즘: 4대 인증 공간 검색 SQL & Redis Lua 분산 락

### 5-1. 4대 인증 기반 3단계 우선순위 정렬 공간 탐색 쿼리

사용자 주변 반경 내에서 [인증 획득 식당 전용 필터링]을 거친 후, 도보 생활권(300m 버킷) $\rightarrow$ 인증 개수 $\rightarrow$ 난이도 총점 순으로 정렬합니다.

```sql
-- ====================================================================
-- 파라미터: :user_lon, :user_lat, :max_radius (예: 3000m), :bucket_size (예: 300m)
-- ====================================================================
WITH nearby_certified_stores AS (
    SELECT 
        s.id,
        s.display_name,
        s.category_primary,
        s.road_address,
        s.floor_info,
        s.photo_urls,
        s.cert_bitmask,
        s.cert_count,
        s.cert_difficulty_score,
        s.rating_avg,
        s.review_count,
        ST_Distance(
            s.location, 
            ST_SetSRID(ST_MakePoint(:user_lon, :user_lat), 4326)::geography
        ) AS distance_meter
    FROM stores s
    WHERE 
        s.is_active = TRUE
        AND s.cert_bitmask > 0 -- [전제조건] 4대 인증 중 1개 이상 획득한 식당만 노출
        AND ST_DWithin(
            s.location, 
            ST_SetSRID(ST_MakePoint(:user_lon, :user_lat), 4326)::geography, 
            :max_radius
        )
)
SELECT 
    id,
    display_name,
    category_primary,
    road_address,
    floor_info,
    photo_urls,
    cert_bitmask,
    cert_count,
    cert_difficulty_score,
    rating_avg,
    review_count,
    distance_meter,
    -- 300m 단위 거리 버킷팅 (0: 0~300m, 1: 300~600m ...)
    FLOOR(distance_meter / :bucket_size) AS distance_bucket
FROM nearby_certified_stores
ORDER BY 
    distance_bucket ASC,           -- [1순위] 가까운 거리 구간 순
    cert_count DESC,               -- [2순위] 인증 개수 많은 순
    cert_difficulty_score DESC,    -- [3순위] 인증 난이도 총점 높은 순
    distance_meter ASC             -- 동일 조건 시 세부 거리 순
LIMIT 50 OFFSET 0;

```

### 5-2. 오픈런 방어용 원자적 좌석 차감 및 3분 선점 (Redis Lua Script)

```lua
-- ====================================================================
-- KEYS[1]: slot_stock_key       (예: "slot:1024:stock")
-- KEYS[2]: slot_hold_user_key   (예: "slot:1024:hold:user_uuid")
-- ARGV[1]: requested_seats      (예: 1)
-- ARGV[2]: user_id              (예: "user_uuid")
-- ARGV[3]: hold_ttl_seconds     (예: 180)
-- ====================================================================

local current_stock = redis.call('GET', KEYS[1])

if not current_stock then
    return -1 -- Error: 슬롯 정보 없음
end

local user_hold = redis.call('GET', KEYS[2])
if user_hold then
    return -2 -- Error: 이미 사용자가 선점 중
end

if tonumber(current_stock) >= tonumber(ARGV[1]) then
    -- 1. 잔여 수량 원자적 차감
    redis.call('DECRBY', KEYS[1], ARGV[1])
    -- 2. 3분 선점 키 생성 (180초 TTL)
    redis.call('SET', KEYS[2], ARGV[1], 'EX', tonumber(ARGV[3]))
    return 1 -- Success: 선점 성공 (DB 영속화 및 결제 세션 진입)
else
    return 0 -- Sold Out: 잔여 좌석 부족 (DB 부하 없이 즉시 매진 응답)
end

```

---

## 6. 최신 도구 생태계 및 서브시스템 파이프라인

```
┌──────────────────────────────────────────────────────────────────────────────────────────────────┐
│                                Modern Unicorn Tooling Integration                                │
├─────────────────────────┬─────────────────────────┬──────────────────────────────────────────────┤
│ 1. Inngest / QStash     │ 2. Gemini 1.5 Flash     │ 3. Capacitor.js                              │
│    (Serverless Durable) │    (Vision AI OCR)      │    (Universal Native Bridge)                 │
├─────────────────────────┼─────────────────────────┼──────────────────────────────────────────────┤
│ • 3분 타임아웃 롤백     │ • 손글씨 메뉴판 JSON 화 │ • 단일 React 코드 -> Android / iOS 동시 빌드 │
│ • Saga 결제 보상 취소   │ • 영수증 지문 해시 추출 │ • 네이티브 카메라, 생체인증, 햅틱 진동 연동  │
│ • 서버리스 스케줄링     │ • 건당 0.2원 초저비용   │ • 앱스토어 심사 없는 무중단 웹 배포          │
└─────────────────────────┴─────────────────────────┴──────────────────────────────────────────────┘

```

### 6-1. Inngest 기반 3분 타임아웃 롤백 워크플로우 (TypeScript)

별도의 상시 구동 워커 서버 없이, 서버리스 환경에서 3분 대기 후 상태를 확인하여 자동 롤백하는 코드입니다.

```typescript
import { inngest } from "@/shared/lib/inngest";
import { redis } from "@/shared/lib/redis";
import { db } from "@/shared/lib/db";

export const reservationTimeoutWorkflow = inngest.createFunction(
  { id: "reservation-timeout-rollback" },
  { event: "reservation/held" },
  async ({ event, step }) => {
    const { reservationId, slotId, userId, seatCount } = event.data;

    // 1단계: 3분(180초) 동안 서버리스 대기 (인프라 비용 $0)
    await step.sleep("wait-for-checkout", "3m");

    // 2단계: 3분 후 예약 상태 확인 및 미결제 시 자동 롤백
    await step.run("verify-and-rollback", async () => {
      const reservation = await db.reservations.findUnique({ where: { id: reservationId } });

      if (reservation && reservation.status === "HELD") {
        // DB 상태를 EXPIRED로 변경
        await db.reservations.update({
          where: { id: reservationId },
          data: { status: "EXPIRED" },
        });

        // Redis 잔여 좌석 원복 (Atomic Increment)
        await redis.incrby(`slot:${slotId}:stock`, seatCount);
        await redis.del(`slot:${slotId}:hold:${userId}`);
      }
    });
  }
);

```

### 6-2. Gemini 1.5 Flash Vision 기반 영수증 & 메뉴판 OCR 파이프라인

* **영수증 검증:** 영수증 이미지를 Gemini Vision API에 전달해 `사업자번호, 결제일시, 승인번호, 결제금액`을 JSON으로 추출 $\rightarrow$ `SHA-256` 해시 생성 후 DB 중복 체크.
* **메뉴판 자동 적재:** 점주가 메뉴판 사진을 올리면 3계층 메뉴 트리(`메뉴명, 가격, 설명, 카테고리`)로 자동 구조화하여 매장 카탈로그에 즉시 반영.

### 6-3. Capacitor.js 크로스 플랫폼 앱 아키텍처

* 단일 Next.js 웹 애플리케이션을 빌드하여 Android(Google Play Store) 및 iOS(App Store)로 동시 패키징.
* `@capacitor/camera`로 영수증 및 메뉴판 고화질 촬영 지원.
* `@capacitor/haptics`로 예약 성공 및 알림 수신 시 네이티브 햅틱 진동 반응 제공.

---

## 7. 법률, 보안 컴플라이언스 및 실무 엣지 케이스 가이드

### 7-1. 필수 인허가 및 법률 규제 체크리스트

1. **위치기반서비스사업자 신고 (방송통신위원회):** GPS 기반 매장 탐색 서비스를 제공하므로 사업 개시 전 KCC 신고 필수.
2. **통신판매중개업자 지위 고지:** 중개 플랫폼 면책 조항 및 사업자 정보를 앱 푸터에 명시.
3. **공정거래위원회 외식업 위약금 기준 준수:** 예약금 결제 및 취소 시 공정위 표준약관(예: 방문 1일 전 취소 시 100% 환불) 준수.
4. **개인정보 보호 및 050 가상번호:** 손님 전화번호는 점주 화면에 마스킹(`010-****-1234`) 처리하며, 통화 연결 시 050 가상 안심번호 파이프라인 적용.

### 7-2. 실무 엣지 케이스 대응 전략

* **복합 쇼핑몰 Z축 핀 겹침 현상:** 코엑스/타임스퀘어 등 동일 좌표에 수십 개 매장이 찍힐 경우, `floor_info`를 파싱하여 지도 렌더러에 Spiderifier(방사형 핀 펼침) UI 적용.
* **도로망 체감 접근성 보정:** 하천/철길로 막힌 직선거리 왜곡을 방지하기 위해 1차 PostGIS 반경 탐색 후 상위 50개 매장에 도보 경로 가중치 적용.
* **결제 멱등성 및 Saga 보상 트랜잭션:** 클라이언트가 생성한 `Idempotency-Key`로 중복 결제를 차단하며, PG 승인 후 DB 장애 발생 시 트랜잭셔널 아웃박스 워커가 PG 결제 자동 취소 웹훅을 호출하여 정합성 유지.

---

## 8. 투자 유치(VC) 기술 실사용 유닛 이코노믹스 (Unit Economics)

| 지표 | Phase 1 (Seed / MVP) | Phase 2 (Open Beta) | Phase 3 (Series A) | Phase 4 (Series B+) |
| --- | --- | --- | --- | --- |
| **MAU / 다운로드** | 1,000 MAU | 1만 MAU / 2만 DL | 100만 MAU / 100만 DL | 500만 MAU / 500만 DL |
| **월간 인프라 비용** | **$0 (0원)** | **$25 내외** | **$350 ~ $600** | **$3,500 ~ $5,000** |
| **DB & 캐시 계층** | Supabase Free ($0) | Supabase Micro ($25) | Supabase Pro + Upstash ($135) | Aurora Multi-AZ + Redis Cluster ($1,800) |
| **스토리지 & 트래픽** | R2 Free ($0) | R2 Paid ($15, Egress $0) | R2 Enterprise ($50, Egress $0) | Cloudflare Enterprise + R2 ($500) |
| **알림 인프라** | Web Push ($0) | Web Push + 알림톡 실비 | FCM ($0) + Inngest/알림톡 최적화 | FCM ($0) + 대량 볼륨 계약 |
| **유저당 인프라 원가** | **$0.00** | **약 2.5원 / MAU** | **약 0.5원 / MAU** | **약 1.0원 / MAU** |

---

## 9. 최종 정리: 개발자 & AI 온보딩 마스터 프롬프트

새로운 개발자가 프로젝트에 합류하거나, 새로운 대화 세션에서 AI에게 전체 시스템 아키텍처 맥락을 100% 주입할 때 아래 프롬프트 블록 전체를 복사하여 첫 프롬프트로 전달합니다.

```markdown
# [Master Context] 차세대 하이퍼로컬 외식업 통합 플랫폼 개발 프로젝트

당신은 본 프로젝트의 수석 시스템 아키텍트(Lead Architect)이자 풀스택 시니어 엔지니어입니다.
본 플랫폼은 [4대 인증 기반 탐색(네이버플레이스) + 가맹점 관리(배민) + 로컬 커뮤니티(당근) + 고동시성 예약(캐치테이블)]을 단일 아키텍처로 통합한 O2O 서비스입니다.
아래 명시된 6대 Bounded Context, 4대 인증 가중치 엔진, 5단계 스케일링 로드맵, FSD/VSA 패턴, 고동시성 분산 락 규칙을 완벽히 준수하여 실전 엔터프라이즈 코드를 작성하십시오.

### 1. 시스템 6대 Bounded Context 및 핵심 규칙
1. **Store Catalog:** 전국 80만 개 공공데이터 정규화(`display_name`), 복합몰 Z축(`floor_info`), 3계층 메뉴(`MenuCategory` -> `MenuItem` -> `OptionGroup`).
2. **Spatial Discovery:** 4대 공인인증 필수 필터링(`cert_bitmask > 0`) + 3단계 우선순위 정렬 [1순위: 300m 거리 버킷 -> 2순위: 인증 개수(`cert_count`) -> 3순위: 난이도 총점(`cert_difficulty_score`)] + 편의시설 16종 비트마스크(`facility_bitmask`) + pgvector 시맨틱 검색.
3. **High-Concurrency Booking:** 가변 테이블 병합 인벤토리, Redis Lua Script 원자적 좌석 차감, Inngest 기반 3분 TTL Hold 및 자동 롤백, 결제 멱등성(`Idempotency-Key`) 및 Saga 보상 취소.
4. **Merchant Portal:** 사업자등록 OCR 인증 + 카카오 알림톡 1-Click 수락(JWT 서명) + WebSocket 재연결 동기화 + 다중 직원 RBAC.
5. **Local Community & UGC:** 영수증 SHA-256 고유 해시(`사업자번호+일시+금액+승인번호`) 기반 중복 차단 + 방문완료 인증 뱃지 + 정보통신망법 제44조의2 대응 30일 임시조치(블라인드) + Cloudflare R2 WebP 클라이언트 자동 압축(Egress $0).
6. **Notification & Dispatcher:** Transactional Outbox Pattern 기반 Inngest 비동기 큐 + Android Web Push(FCM) 1차 발송 -> 3분 미확인 시 카카오 알림톡 2차 폴백.

### 2. 단계별(Stage) 인프라 스케일링 원칙
* **Stage 0~1 (0~100명 / $0):** Python Pandas ETL (폐업 필터, WGS84 좌표화, 1,000건 Bulk Insert) + Supabase Free + 승인형 예약 MVP + TourAPI URL 직접 매칭 (스토리지 0MB).
* **Stage 2 (1,000명 / $25):** 7중 필터 비트마스크 쿼리 + Postgres Row Lock + Cloudflare R2 + Next.js PWA to Capacitor(안드로이드 Play Store 배포).
* **Stage 3 (10,000 CCU / $450):** Redis Lua Script 분산 락 + Inngest 서버리스 워크플로우 + PgBouncer 커넥션 풀링 + CQRS 읽기/쓰기 분리.
* **Stage 4 (100,000+ CCU / $4,000):** gRPC/MQTT 기반 오프라인 POS 실시간 양방향 동기화 + LightGBM AI 노쇼 예측 & 다이내믹 디포짓 + Sharding & Multi-AZ DR.

---

### [오늘 진행할 작업]
여기에 오늘 구현할 구체적인 도메인 작업(예: 4대 인증 가중치 반영 PostGIS 쿼리 작성, Redis Lua 예약 엔진 구현, 사장님 알림톡 1-Click 웹훅 엔드포인트 개발 등)을 입력하세요.

```