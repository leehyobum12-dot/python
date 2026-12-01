```markdown
# [06_compliance_security.md] 법률 규제 컴플라이언스, 개인정보 보호(PIPA) & 플랫폼 보안 아키텍처 명세서

> **Document Status:** Production Legal Compliance & Enterprise Security Manual  
> **Target Jurisdiction:** 대한민국 (South Korea Regulatory Standard & ISMS-P Ready)  
> **Core Regulations:** 위치정보법(KCC), 정보통신망법 제44조의2(임시조치), 전자상거래법(통신판매중개), 개인정보보호법(PIPA), 공정위 소비자분쟁해결기준

---

## 1. 5대 법률 규제 컴플라이언스 매트릭스 (Regulatory Overview)

대한민국에서 하이퍼로컬 O2O 및 외식업 예약 플랫폼을 합법적으로 영위하고 서비스 셧다운 리스크를 원천 제거하기 위한 5대 법률 준수 프레임워크입니다.


```

┌──────────────────────────────────────────────────────────────────────────────────────────────────┐
│                                 5대 핵심 법률 규제 컴플라이언스 프레임워크                           │
├──────────────────────┬──────────────────────┬──────────────────────┬─────────────────────────────┤
│ 1. 위치정보의 보호 및│ 2. 전자상거래 등에서의│ 3. 정보통신망 이용촉진│ 4. 개인정보 보호법          │
│    이용 등에 관한 법률│    소비자보호 법률   │    및 정보보호 법률  │    (PIPA)                   │
├──────────────────────┼──────────────────────┼──────────────────────┼─────────────────────────────┤
│ • 방통위 위치기반사업│ • 통신판매중개자 지위│ • 제44조의2 임시조치 │ • 주민번호/계좌번호 암호화  │
│   신고 (제9조)       │   명시 및 면책 고지  │   (30일 블라인드)    │ • AWS KMS AES-256 양방향    │
│ • 위치정보 이용/보관 │ • 사업자 정보 푸터   │ • 권리침해 신고 접수 │ • 050 가상 안심번호 마스킹  │
│   로그 6개월 의무보관│   필수 공개          │ • 게시자 이의신청 절차│ • 탈퇴 시 5일 내 파기 원칙  │
└──────────────────────┴──────────────────────┴──────────────────────┴─────────────────────────────┘

```

---

## 2. 위치기반서비스사업자(KCC) 신고 및 기술적 준수 명세

사용자의 실시간 GPS 좌표를 수집하여 내 주변 식당을 탐색·정렬하는 서비스는 **방송통신위원회(KCC)**에 신고가 법적 필수 요건입니다.

### 2-1. 신고 절차 및 필수 구비 요건
* **신고 대상:** 위치기반서비스사업 (위치정보법 제9조).
* **필수 기술적/관리적 보호조치 (법 제16조):**
  1. 위치정보 취급자 권한 최소화 및 접근통제 기록.
  2. 위치정보 데이터베이스 암호화 및 침입방지 시스템(Cloudflare WAF).
  3. 위치정보 수집·이용·제공 사실 확인자료 자동 기록 및 **6개월 이상 보관**.

### 2-2. 위치정보 로깅 및 감사 추적 DDL (`location_audit_logs`)

```sql
-- 위치정보 이용사실 확인자료 보관 테이블 (법정 의무 6개월)
CREATE TABLE location_audit_logs (
    id BIGSERIAL PRIMARY KEY,
    user_id UUID NOT NULL,
    request_type VARCHAR(50) NOT NULL,              -- 'NEARBY_SEARCH', 'HYBRID_SEMANTIC_SEARCH'
    client_ip VARCHAR(45) NOT NULL,
    user_location GEOMETRY(Point, 4326) NOT NULL,   -- 수집된 좌표
    device_os VARCHAR(20),                          -- 'ANDROID', 'IOS', 'WEB'
    created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX idx_location_logs_user_date ON location_audit_logs (user_id, created_at);

-- 6개월 경과 데이터 자동 파기 함수 (Partman / Cron)
CREATE OR REPLACE FUNCTION fn_cleanup_expired_location_logs()
RETURNS void AS $$ BEGIN     DELETE FROM location_audit_logs      WHERE created_at < NOW() - INTERVAL '6 months'; END; $$ LANGUAGE plpgsql;

```

---

## 3. 정보통신망법 제44조의2 기반 30일 임시조치(블라인드) 워크플로우

점주가 악성 리뷰에 대해 명예훼손이나 영업방해로 권리침해를 주장할 때, 플랫폼이 임의로 삭제하지 않고 **법적 중립성을 유지하며 30일간 접근을 차단하는 표준 워크플로우**입니다.

```
[점주: 권리침해 신고 접수]
             │ (소명 자료 첨부)
             ▼
┌────────────────────────────────────────────────────────────────────────┐
│ [Step 1] 관리자 검토 및 30일 임시조치(블라인드) 실행                   │
│  - reviews.is_blinded = TRUE 전이 -> 일반 사용자 피드에서 즉시 숨김   │
│  - 작성자에게 카카오 알림톡/SMS로 "임시조치 고지서" 자동 발송         │
└───────────────────────────────────┬────────────────────────────────────┘
                                    │
                    ┌───────────────┴───────────────┐
                    │ (30일 이내)                   │ (30일 경과)
                    ▼                               ▼
┌──────────────────────────────────────┐     ┌───────────────────────────┐
│ [Option A] 작성자가 이의신청(소명)   │     │ [Option B] 이의신청 없음  │
│  - 방송통신심의위원회 분쟁조정 의뢰   │     │  - 해당 리뷰 영구 블라인드│
│  - 결정 전까지 블라인드 상태 유지    │     │  - 또는 영구 삭제 처리    │
└──────────────────────────────────────┘     └───────────────────────────┘

```

### 3-1. 임시조치 이력 및 소명 관리 테이블 (`review_blind_claims`)

```sql
CREATE TABLE review_blind_claims (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    review_id UUID NOT NULL REFERENCES reviews(id) ON DELETE CASCADE,
    claimant_id UUID NOT NULL,                      -- 신고한 점주 ID
    claim_reason_type VARCHAR(50) NOT NULL,         -- 'DEFAMATION'(명예훼손), 'FALSE_FACT'(허위사실)
    claim_detail TEXT NOT NULL,
    evidence_urls TEXT[] DEFAULT '{}',
    status VARCHAR(30) DEFAULT 'BLINDED',           -- 'BLINDED', 'OBJECTION_FILED', 'RESTORED', 'PERMANENTLY_DELETED'
    blinded_at TIMESTAMPTZ DEFAULT NOW(),
    objection_deadline TIMESTAMPTZ DEFAULT (NOW() + INTERVAL '30 days'),
    objection_content TEXT,
    resolved_at TIMESTAMPTZ
);

CREATE INDEX idx_blind_claims_lookup ON review_blind_claims (review_id, status);

```

---

## 4. 공정거래위원회 외식업 위약금 기준 & 결제 환불 정책

공정거래위원회 고시 『소비자분쟁해결기준』 외식업 규정을 준수하여 노쇼(No-Show) 방지 예약금과 취소 환불 알고리즘을 시스템화합니다.

```
┌──────────────────────────────────────────────────────────────────────────────────────────────────┐
│                            공정위 고시 기반 예약금 취소/환불 기준표                              │
├─────────────────────────────────────┬────────────────────────────────────────────────────────────┤
│ 취소 시점                            │ 환불 비율 및 처리 규정                                    │
├─────────────────────────────────────┼────────────────────────────────────────────────────────────┤
│ • 방문 예정일 1일 전 취소           │ **예약금 100% 전액 환불**                                  │
│ • 방문 당일 예약시간 1시간 전 취소  │ **예약금의 50% 환불** (위약금 50% 차감)                    │
│ • 예약시간 1시간 미만 취소 / 노쇼   │ **환불 불가 (예약금 100% 위약금 귀속 및 점주 보상금 지급)│
│ • 매장 사정으로 인한 당일 취소     │ **예약금 전액 환불 + 예약금 상당액 배상(200% 보상)**       │
└─────────────────────────────────────┴────────────────────────────────────────────────────────────┘

```

### 4-1. 위약금 계산 및 보상 분배 엔진 (`src/domains/reservations/lib/refund-calculator.ts`)

```typescript
export interface RefundCalculationResult {
  refundAmount: number;
  penaltyAmount: number;
  refundRate: number; // 0.0 ~ 1.0
  reason: string;
}

export function calculateReservationRefund(
  depositAmount: number,
  slotTime: Date,
  canceledAt: Date = new Date(),
  isMerchantFault: boolean = false
): RefundCalculationResult {
  if (isMerchantFault) {
    // 매장 귀책 취소: 전액 환불 + 동액 배상 로직 대상
    return {
      refundAmount: depositAmount,
      penaltyAmount: 0,
      refundRate: 1.0,
      reason: "매장 귀책에 따른 예약 취소 (전액 환불)",
    };
  }

  const diffMs = slotTime.getTime() - canceledAt.getTime();
  const diffHours = diffMs / (1000 * 60 * 60);

  if (diffHours >= 24) {
    // 1일(24시간) 전 취소: 100% 환불
    return {
      refundAmount: depositAmount,
      penaltyAmount: 0,
      refundRate: 1.0,
      reason: "방문 24시간 전 취소 (위약금 없음)",
    };
  } else if (diffHours >= 1) {
    // 1시간~24시간 사이 취소: 50% 환불
    const refund = Math.floor(depositAmount * 0.5);
    return {
      refundAmount: refund,
      penaltyAmount: depositAmount - refund,
      refundRate: 0.5,
      reason: "방문 당일 취소 (위약금 50% 부과)",
    };
  } else {
    // 1시간 미만 또는 노쇼: 환불 불가
    return {
      refundAmount: 0,
      penaltyAmount: depositAmount,
      refundRate: 0.0,
      reason: "방문 임박 취소 또는 노쇼 (예약금 전액 위약금 처리)",
    };
  }
}

```

---

## 5. 개인정보보호법(PIPA) 준수 & 050 가상 안심번호 파이프라인

고객의 휴대전화번호 평문이 점주 화면이나 배송/알림 시스템에 영구 노출되지 않도록 **KMS AES-256 양방향 암호화**와 **050 가상 안심번호 매핑**을 적용합니다.

```
[고객 예약 완료] ──► [050 가상번호 발급 API] ──► 고객 전화번호와 1:1 매핑 (유효시간: 방문 후 24시간)
                                                      │
                                                      ▼
                                       [점주 대시보드 및 통화 연결]
                                       (실제 번호 010-****-1234 마스킹 노출)

```

### 5-1. PII 암호화 및 마스킹 유틸리티 (`src/shared/lib/crypto.ts`)

```typescript
import crypto from "crypto";

const ENCRYPTION_KEY = Buffer.from(process.env.PII_ENCRYPTION_KEY_HEX!, "hex"); // 32 bytes (256 bits)
const IV_LENGTH = 16; // 16 bytes for AES-CBC/GCM

// 1. 고객 휴대전화번호 AES-256-GCM 암호화
export function encryptPhoneNumber(plainTextPhone: string): string {
  const iv = crypto.randomBytes(IV_LENGTH);
  const cipher = crypto.createCipheriv("aes-256-gcm", ENCRYPTION_KEY, iv);
  
  let encrypted = cipher.update(plainTextPhone, "utf8", "hex");
  encrypted += cipher.final("hex");
  const authTag = cipher.getAuthTag().toString("hex");

  // IV + AuthTag + EncryptedText 포맷 결합
  return `${iv.toString("hex")}:${authTag}:${encrypted}`;
}

// 2. 고객 휴대전화번호 복호화
export function decryptPhoneNumber(cipherText: string): string {
  const [ivHex, authTagHex, encryptedHex] = cipherText.split(":");
  const iv = Buffer.from(ivHex, "hex");
  const authTag = Buffer.from(authTagHex, "hex");

  const decipher = crypto.createDecipheriv("aes-256-gcm", ENCRYPTION_KEY, iv);
  decipher.setAuthTag(authTag);

  let decrypted = decipher.update(encryptedHex, "hex", "utf8");
  decrypted += decipher.final("utf8");
  return decrypted;
}

// 3. UI 노출용 마스킹 함수
export function maskPhoneNumber(phone: string): string {
  const cleaned = phone.replace(/[^0-9]/g, "");
  if (cleaned.length === 11) {
    return cleaned.replace(/(\d{3})(\d{4})(\d{4})/, "$1-****-$3");
  } else if (cleaned.length === 10) {
    return cleaned.replace(/(\d{3})(\d{3})(\d{4})/, "$1-***-$3");
  }
  return phone;
}

```

---

## 6. 엔터프라이즈 보안 아키텍처 (Security & Access Control)

### 6-1. 역할 기반 접근 제어 (RBAC 매트릭스)

```typescript
export enum UserRole {
  GUEST = "GUEST",               // 비로그인 탐색자
  CUSTOMER = "CUSTOMER",         // 일반 예약 사용자
  MERCHANT_STAFF = "STAFF",      // 점주 알바생 (예약 조회/착석 처리 전용)
  MERCHANT_OWNER = "OWNER",      // 점주 대표 (정산/통장/메뉴/임시조치 신고)
  SUPER_ADMIN = "SUPER_ADMIN",   // 플랫폼 총괄 관리자
}

export const RBAC_PERMISSIONS: Record<UserRole, string[]> = {
  [UserRole.GUEST]: ["store:read", "review:read"],
  [UserRole.CUSTOMER]: ["store:read", "review:read", "reservation:create", "review:create"],
  [UserRole.MERCHANT_STAFF]: ["store:read", "reservation:read", "reservation:seat_checkin"],
  [UserRole.MERCHANT_OWNER]: [
    "store:read", "store:update", "reservation:read", "reservation:manage",
    "settlement:read", "review:claim_blind"
  ],
  [UserRole.SUPER_ADMIN]: ["*"],
};

```

### 6-2. Cloudflare Layer 7 WAF & Rate Limiting 방어 규칙

* **DDoS 방어:** Cloudflare Under Attack 모드 활성화로 비정상 TCP 플러딩 차단.
* **오픈런 매크로 차단:** `/api/reservations/hold` 엔드포인트에 `IP/User당 초당 5회` 초과 시 HTTP 429 Too Many Requests 반환.
* **인증번호 연타 방어:** 휴대폰 본인인증 API에 `분당 3회 / 일일 10회` 발송 제한 규칙 강제화.

---

## 7. 법적 고지 필수 UI 템플릿 (전자상거래법 통신판매중개 명세)

앱과 웹의 모든 페이지 하단(Footer)에 필수로 포함되어야 하는 법적 문구 규격입니다.

```tsx
// src/shared/ui/LegalFooter.tsx
import React from "react";

export const LegalFooter: React.FC = () => {
  return (
    <footer className="bg-gray-100 text-gray-500 text-xs py-8 px-4 border-t">
      <div className="max-w-4xl mx-auto space-y-2">
        <p className="font-bold text-gray-700">(주)미식탐색 플랫폼 사업자 정보</p>
        <p>대표자: 홍길동 | 사업자등록번호: 123-45-67890 | 통신판매업신고: 제2026-서울강남-0000호</p>
        <p>위치기반서비스사업 신고번호: 제2026-00호 | 호스팅서비스 제공자: Cloudflare Inc.</p>
        <p>주소: 서울특별시 강남구 테헤란로 123 | 고객센터: 1588-0000 (평일 09:00~18:00)</p>
        <div className="py-2 text-[11px] text-gray-400 leading-relaxed border-t border-gray-200 mt-2">
          (주)미식탐색은 통신판매중개자로서 통신판매의 당사자가 아니며, 입점 매장이 등록한 상품, 거래 정보 및 거래에 대하여 책임을 지지 않습니다. 
          단, 플랫폼 서비스 이용 과정에서 발생한 시스템 오류 및 결제 분쟁은 공정거래위원회 소비자분쟁해결기준에 따라 처리됩니다.
        </div>
        <p className="text-[11px]">Copyright © 2026 GourmetSearch Inc. All rights reserved.</p>
      </div>
    </footer>
  );
};

```

```

---

### 전체 시스템 아키텍처 문서화 완료 현황 (Total 7 Modular Specifications)


```

📦 docs/
├── ✅ 00_master_overview.md          # [총괄 청사진] 6대 Bounded Context, 5단계 스케일링, 유닛 이코노믹스
├── ✅ 01_data_pipeline_etl.md        # [Python ETL] 80만 공공데이터 정제, 좌표 변환, 지점명 정규화
├── ✅ 02_database_postgis.md         # [DB/PostGIS] 4대 인증 비트마스크, 7중 필터 인덱스, pgvector
├── ✅ 03_concurrency_booking.md      # [고동시성 백엔드] Redis Lua 분산 락, Inngest 3분 TTL, 결제 멱등성
├── ✅ 04_frontend_app_capacitor.md   # [클라이언트/앱] Next.js 15 FSD, Capacitor.js 하이브리드 브릿지
├── ✅ 05_ai_vision_analytics.md      # [AI/분석/어드민] Gemini 1.5 Flash OCR, PostHog 분석, Refine 백오피스
└── ✅ 06_compliance_security.md      # [보안/법률] 방통위 위치신고, 30일 임시조치, 050 안심번호, 공정위 약관

```

```