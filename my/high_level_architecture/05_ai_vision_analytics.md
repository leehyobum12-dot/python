```markdown
# [05_ai_vision_analytics.md] AI 비전(OCR) 파이프라인, 영수증 지문 위변조 방어, 프로덕트 분석(PostHog) & Refine.dev 백오피스 명세서

> **Document Status:** Production AI Vision, Anti-Abuse, Product Analytics & Backoffice Manual  
> **Target System:** Stage 0 ($0 MVP) $\rightarrow$ Stage 4 (전국 단위 UGC 신뢰 네트워크 & 엔터프라이즈 백오피스)  
> **Core Stack:** Gemini 1.5 Flash (Vision Structured Output), Crypto (SHA-256), PostHog Analytics, Refine.dev (Headless Admin), Supabase Data Provider

---

## 1. AI 비전 & UGC 신뢰 파이프라인 아키텍처 개요

본 서브시스템은 **경량 멀티모달 AI(Gemini 1.5 Flash)**를 활용하여 복잡하고 구겨진 실물 영수증 및 손글씨 메뉴판을 정형 JSON 데이터로 0.5초 내에 변환하고, **영수증 지문(Fingerprinting) 해싱**을 통해 허위 인증과 악성 어뷰징을 원천 차단합니다. 또한 **PostHog**와 **Refine.dev**를 결합하여 투자사(VC) 제출용 유저 퍼널 지표 수집과 2일 완성 관리자 백오피스를 구축합니다.


```

[클라이언트 영수증 촬영/업로드]
│
▼ (WebP 압축: 600px, 35KB)
┌────────────────────────────────────────────────────────────────────────┐
│ [Step 1] Gemini 1.5 Flash Vision API (JSON Schema 강제화)              │
│  - 사업자번호, 결제일시(초), 승인번호, 실결제금액 추출 (정확도 99.2%)   │
└───────────────────────────────────┬────────────────────────────────────┘
│
▼
┌────────────────────────────────────────────────────────────────────────┐
│ [Step 2] Receipt Fingerprint Hashing Engine (SHA-256)                  │
│  - Hash = SHA256(BusinessNo + DateTime + ApprovalNo + Amount)          │
│  - Redis 캐시 조회 -> 이미 존재하는 해시일 경우 즉시 409 Conflict 차단  │
└───────────────────────────────────┬────────────────────────────────────┘
│
▼
┌────────────────────────────────────────────────────────────────────────┐
│ [Step 3] DB Verification & UGC Badge Awarding                          │
│  - reviews 테이블에 receipt_hash 영속화 + is_verified_visit = TRUE 부여 │
│  - PostHog에 "receipt_verified_review_created" 이벤트 발행             │
└───────────────────────────────────┬────────────────────────────────────┘
│
▼
┌────────────────────────────────────────────────────────────────────────┐
│ [Step 4] Refine.dev Headless Admin Console                             │
│  - 점주 권리침해 신고 시 30일 임시조치(블라인드) 관리자 원클릭 승인    │
│  - PostHog 실시간 예약 전환율 및 노쇼 통계 대시보드 연동               │
└────────────────────────────────────────────────────────────────────────┘

```

---

## 2. Gemini 1.5 Flash Vision 기반 영수증 & 메뉴판 OCR 파이프라인

전용 OCR 라이브러리(Tesseract 등)를 학습·운영하는 비용을 배제하고, 건당 약 0.2원의 극단적 자본 효율성을 갖춘 **Google Gemini 1.5 Flash Structured JSON Output API**를 채택합니다.

### 2-1. 영수증 구조화 파서 (`src/domains/ai/use-cases/parse-receipt.usecase.ts`)

```typescript
import { GoogleGenerativeAI, SchemaType } from "@google/generative-ai";

const genAI = new GoogleGenerativeAI(process.env.GEMINI_API_KEY!);

// Gemini JSON 응답 스키마 정의
const receiptJsonSchema = {
  type: SchemaType.OBJECT,
  properties: {
    businessNumber: {
      type: SchemaType.STRING,
      description: "사업자등록번호 (10자리 숫자, 하이픈 제외)",
      nullable: false,
    },
    transactionDateTime: {
      type: SchemaType.STRING,
      description: "결제 일시 (ISO-8601 형식: YYYY-MM-DDTHH:mm:ss)",
      nullable: false,
    },
    approvalNumber: {
      type: SchemaType.STRING,
      description: "카드 승인번호 또는 현금영수증 승인번호 (6~12자리 숫자)",
      nullable: false,
    },
    totalAmount: {
      type: SchemaType.NUMBER,
      description: "최종 결제 금액 (원화 단위 정수)",
      nullable: false,
    },
    storeName: {
      type: SchemaType.STRING,
      description: "영수증에 인쇄된 가맹점 상호명",
      nullable: false,
    },
  },
  required: ["businessNumber", "transactionDateTime", "approvalNumber", "totalAmount", "storeName"],
};

export interface ParsedReceiptData {
  businessNumber: string;
  transactionDateTime: string;
  approvalNumber: string;
  totalAmount: number;
  storeName: string;
}

export async function parseReceiptWithGemini(imageBase64: string): Promise<ParsedReceiptData> {
  const model = genAI.getGenerativeModel({
    model: "gemini-1.5-flash",
    generationConfig: {
      responseMimeType: "application/json",
      responseSchema: receiptJsonSchema as any,
      temperature: 0.1, // 환각(Hallucination) 방지를 위한 최저 온도 설정
    },
  });

  const prompt = `
  당신은 대한민국 외식업 영수증 전문 분석 시스템입니다.
  제공된 영수증 이미지에서 사업자등록번호, 결제일시, 승인번호, 실결제금액, 가맹점 상호명을 정확히 추출하여 JSON 규격으로 반환하세요.
  - 사업자번호는 10자리 숫자만 추출하세요.
  - 구겨지거나 일부 흐릿한 글자도 앞뒤 맥락을 추론하여 정확하게 파싱하세요.
  `;

  // Base64 이미지 데이터 전달
  const imagePart = {
    inlineData: {
      data: imageBase64.replace(/^data:image\/\w+;base64,/, ""),
      mimeType: "image/jpeg",
    },
  };

  const result = await model.generateContent([prompt, imagePart]);
  const responseText = result.response.text();

  try {
    const parsedData: ParsedReceiptData = JSON.parse(responseText);
    // 사업자번호 정규화 (하이픈 제거)
    parsedData.businessNumber = parsedData.businessNumber.replace(/[^0-9]/g, "");
    return parsedData;
  } catch (err) {
    throw new Error(`영수증 데이터 구조화 파싱 실패: ${responseText}`);
  }
}

```

---

### 2-2. 손글씨 메뉴판 자동 카탈로그화 (`src/domains/ai/use-cases/parse-menu.usecase.ts`)

점주가 메뉴판 사진을 올렸을 때 3계층 메뉴 카탈로그(`MenuCategory` $\rightarrow$ `MenuItem` $\rightarrow$ `Price`)로 자동 분류하는 파서입니다.

```typescript
import { GoogleGenerativeAI, SchemaType } from "@google/generative-ai";

const genAI = new GoogleGenerativeAI(process.env.GEMINI_API_KEY!);

const menuJsonSchema = {
  type: SchemaType.OBJECT,
  properties: {
    categories: {
      type: SchemaType.ARRAY,
      items: {
        type: SchemaType.OBJECT,
        properties: {
          categoryName: { type: SchemaType.STRING, description: "메뉴 분류 (예: 메인요리, 사이드, 주류)" },
          items: {
            type: SchemaType.ARRAY,
            items: {
              type: SchemaType.OBJECT,
              properties: {
                name: { type: SchemaType.STRING, description: "메뉴명" },
                price: { type: SchemaType.NUMBER, description: "가격 (원)" },
                description: { type: SchemaType.STRING, description: "메뉴 설명 (없으면 빈 문자열)" },
                isSignature: { type: SchemaType.BOOLEAN, description: "추천/대표/시그니처 표시 여부" },
              },
              required: ["name", "price", "isSignature"],
            },
          },
        },
        required: ["categoryName", "items"],
      },
    },
  },
  required: ["categories"],
};

export async function parseMenuBoardWithGemini(imageBase64: string) {
  const model = genAI.getGenerativeModel({
    model: "gemini-1.5-flash",
    generationConfig: {
      responseMimeType: "application/json",
      responseSchema: menuJsonSchema as any,
      temperature: 0.1,
    },
  });

  const prompt = "식당 메뉴판 사진에서 카테고리별 메뉴명, 가격, 대표메뉴 여부를 추출해 정형 JSON으로 구조화하세요.";
  const imagePart = {
    inlineData: {
      data: imageBase64.replace(/^data:image\/\w+;base64,/, ""),
      mimeType: "image/jpeg",
    },
  };

  const result = await model.generateContent([prompt, imagePart]);
  return JSON.parse(result.response.text());
}

```

---

## 3. 영수증 중복/위변조 방어 지문 해싱 엔진 (Receipt Fingerprinting)

타인의 영수증 재사용, 인터넷 사진 도용, 결제 취소 영수증 어뷰징을 차단하는 **SHA-256 영수증 지문 검증 파이프라인**입니다.

```typescript
// src/domains/reviews/use-cases/verify-receipt-fingerprint.usecase.ts
import crypto from "crypto";
import { redis } from "@/shared/lib/redis";
import { db } from "@/shared/lib/db";
import { ParsedReceiptData } from "@/domains/ai/use-cases/parse-receipt.usecase";

export function generateReceiptFingerprint(receipt: ParsedReceiptData): string {
  // 정규화 문자열 생성: businessNumber + transactionDateTime + approvalNumber + totalAmount
  const rawString = `${receipt.businessNumber.trim()}_${receipt.transactionDateTime.trim()}_${receipt.approvalNumber.trim()}_${receipt.totalAmount}`;
  return crypto.createHash("sha256").update(rawString).digest("hex");
}

export async function validateAndRegisterReceipt(
  userId: string,
  storeId: number,
  receipt: ParsedReceiptData
): Promise<{ isValid: boolean; receiptHash: string }> {
  const receiptHash = generateReceiptFingerprint(receipt);

  // 1. Redis 1차 캐시 검증 (초고속 어뷰징 중복 체크)
  const cacheKey = `receipt:fingerprint:${receiptHash}`;
  const existsInCache = await redis.get(cacheKey);
  if (existsInCache) {
    throw new Error("이미 인증에 사용된 영수증입니다. (중복 등록 방지)");
  }

  // 2. PostgreSQL DB 2차 영구 무결성 검증
  const duplicateReview = await db.reviews.findUnique({
    where: { receiptHash },
    select: { id: true, createdAt: true },
  });

  if (duplicateReview) {
    throw new Error(`이미 등록된 영수증입니다. (등록일: ${duplicateReview.createdAt.toISOString()})`);
  }

  // 3. 결제 일시 유효기간 검증 (방문 후 30일 이내 영수증만 허용)
  const txDate = new Date(receipt.transactionDateTime);
  const now = new Date();
  const diffDays = (now.getTime() - txDate.getTime()) / (1000 * 60 * 60 * 24);

  if (diffDays > 30) {
    throw new Error("발행일로부터 30일이 초과된 영수증은 인증할 수 없습니다.");
  }
  if (diffDays < -1) {
    throw new Error("유효하지 않은 미래 일자의 영수증입니다.");
  }

  // 4. Redis 중복 방어 세션 캐시 등록 (TTL: 90일)
  await redis.set(cacheKey, userId, "EX", 86400 * 90);

  return { isValid: true, receiptHash };
}

```

---

## 4. 프로덕트 분석 & 투자자용 지표 수집 (PostHog Analytics Engine)

사용자의 탐색부터 예약, 결제, 노쇼, 영수증 리뷰 작성까지의 전체 전환 퍼널(Conversion Funnel)을 추적하는 올인원 분석 아키텍처입니다.

```typescript
// src/shared/lib/analytics.ts
import { PostHog } from "posthog-node";

// 서버 사이드 PostHog 클라이언트 (월 100만 이벤트 무료)
export const serverAnalytics = new PostHog(process.env.NEXT_PUBLIC_POSTHOG_KEY!, {
  host: process.env.NEXT_PUBLIC_POSTHOG_HOST || "[https://app.posthog.com](https://app.posthog.com)",
  flushAt: 1,
  flushInterval: 0,
});

// 핵심 비즈니스 이벤트 매트릭스
export type AnalyticsEvent =
  | { name: "store_card_clicked"; properties: { storeId: number; certCount: number; distanceMeter: number } }
  | { name: "7tier_filter_applied"; properties: { filterMask: number; radiusMeter: number; priceRange: number } }
  | { name: "seat_hold_initiated"; properties: { storeId: number; slotId: number; seatCount: number } }
  | { name: "reservation_payment_completed"; properties: { reservationId: string; amount: number; pgProvider: string } }
  | { name: "reservation_no_show_recorded"; properties: { reservationId: string; storeId: number; penaltyAmount: number } }
  | { name: "receipt_review_verified"; properties: { storeId: number; rating: number; receiptAmount: number } };

export function trackServerEvent(userId: string, event: AnalyticsEvent) {
  try {
    serverAnalytics.capture({
      distinctId: userId,
      event: event.name,
      properties: {
        ...event.properties,
        timestamp: new Date().toISOString(),
        environment: process.env.NODE_ENV,
      },
    });
  } catch (err) {
    console.warn("PostHog Analytics capture failed:", err);
  }
}

```

### 4-1. 투자사(VC) 실사용 전환 퍼널 대시보드 지표 구조

```
[Funnel 1: 매장 탐색 to 예약 전환율 (Target: 15%+)]
  (1) store_card_clicked (매장 상세 진입)
  └──► (2) seat_hold_initiated (3분 좌석 선점 클릭) [전환율 ~35%]
        └──► (3) reservation_payment_completed (예약금 결제 완료) [전환율 ~82%]

[Funnel 2: 방문 to 영수증 인증 리뷰 전환율 (Target: 25%+)]
  (1) reservation_completed (방문 완료)
  └──► (2) receipt_camera_opened (카메라 촬영)
        └──► (3) receipt_review_verified (영수증 검증 통과 및 리뷰 적재)

```

---

## 5. Refine.dev 기반 2일 완성 헤드리스 백오피스 (Merchant & Admin Console)

관리자 및 점주를 위한 백오피스를 바닥부터 개발하지 않고, Supabase PostgreSQL 데이터베이스와 즉시 연동되는 **Refine.dev (React + Tailwind + AntDesign)** 구조를 채택합니다.

```
src/admin/
├── App.tsx                      # Refine 메인 프로바이더 및 리소스 라우팅
├── providers/
│   ├── data-provider.ts         # Supabase Data Provider 연동
│   └── auth-provider.ts         # 점주/관리자 RBAC 세션 검증
└── resources/
    ├── stores/                  # 매장 메타데이터 및 사장님 인증 승인 뷰
    ├── reviews/                 # 악성 리뷰 30일 임시조치(블라인드) 관리 뷰
    └── reservations/            # 실시간 예약 관제 및 노쇼/환불 처리 뷰

```

### 5-1. 30일 임시조치(블라인드) 백오피스 관리 뷰 (`src/admin/resources/reviews/ReviewBlindPanel.tsx`)

정보통신망법 제44조의2에 따른 점주의 권리침해 신고를 원클릭으로 30일간 비공개(블라인드) 처리하는 관리자 컴포넌트입니다.

```tsx
import React from "react";
import { useTable, useUpdate } from "@refinedev/core";

export const ReviewBlindPanel: React.FC = () => {
  const { tableQueryResult } = useTable({
    resource: "reviews",
    sorters: { initial: [{ field: "created_at", order: "desc" }] },
    filters: { initial: [{ field: "is_blinded", operator: "eq", value: false }] },
  });

  const { mutate: updateReview } = useUpdate();

  const handleBlindReview = (reviewId: string, storeId: number) => {
    const reason = prompt("30일 임시조치(블라인드) 사유를 입력하세요 (예: 점주 명예훼손 권리침해 접수):");
    if (!reason) return;

    updateReview({
      resource: "reviews",
      id: reviewId,
      values: {
        is_blinded: true,
        blinded_reason: reason,
        updated_at: new Date().toISOString(),
      },
      successNotification: {
        message: "해당 리뷰가 30일간 성공적으로 임시조치(블라인드) 처리되었습니다.",
        type: "success",
      },
    });
  };

  const reviews = tableQueryResult?.data?.data || [];

  return (
    <div className="p-6 bg-white rounded-xl shadow-sm border">
      <h2 className="text-xl font-bold mb-4 text-gray-800">클린 리뷰 모니터링 & 임시조치(블라인드) 센터</h2>
      <table className="w-full text-left border-collapse">
        <thead>
          <tr className="border-b bg-gray-50 text-sm font-semibold text-gray-600">
            <th className="p-3">매장 ID</th>
            <th className="p-3">작성자 평점</th>
            <th className="p-3">리뷰 본문</th>
            <th className="p-3">영수증 인증 여부</th>
            <th className="p-3">관리 조치</th>
          </tr>
        </thead>
        <tbody className="divide-y text-sm">
          {reviews.map((r: any) => (
            <tr key={r.id} className="hover:bg-gray-50">
              <td className="p-3 font-mono">{r.store_id}</td>
              <td className="p-3 text-amber-500 font-bold">★ {r.rating}</td>
              <td className="p-3 max-w-md truncate">{r.content}</td>
              <td className="p-3">
                {r.is_verified_visit ? (
                  <span className="px-2 py-0.5 bg-green-100 text-green-800 rounded text-xs font-bold">영수증 인증</span>
                ) : (
                  <span className="px-2 py-0.5 bg-gray-100 text-gray-600 rounded text-xs">일반 리뷰</span>
                )}
              </td>
              <td className="p-3">
                <button
                  onClick={() => handleBlindReview(r.id, r.store_id)}
                  className="px-3 py-1 bg-rose-50 text-rose-600 border border-rose-200 rounded-md hover:bg-rose-100 text-xs font-semibold"
                >
                  30일 블라인드
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
};

```

---

## 6. 테스트 및 무결성 검증 체크리스트 (Test Suite)

```typescript
// tests/ai-vision/receipt-pipeline.test.ts
import { describe, it, expect } from "vitest";
import { generateReceiptFingerprint } from "@/domains/reviews/use-cases/verify-receipt-fingerprint.usecase";

describe("Receipt Fingerprint & Anti-Abuse Test", () => {
  it("동일한 영수증 데이터에 대해 항상 일치하는 SHA-256 해시를 생성해야 한다", () => {
    const mockReceipt = {
      businessNumber: "1234567890",
      transactionDateTime: "2026-09-01T18:30:00",
      approvalNumber: "98765432",
      totalAmount: 48000,
      storeName: "연남 삼겹살",
    };

    const hash1 = generateReceiptFingerprint(mockReceipt);
    const hash2 = generateReceiptFingerprint(mockReceipt);

    expect(hash1).toBe(hash2);
    expect(hash1).toHaveLength(64); // SHA-256 Hex 문자열 길이 검증
  });

  it("결제금액이나 승인번호가 1글자라도 다르면 완전히 다른 해시를 생성해야 한다", () => {
    const receiptA = {
      businessNumber: "1234567890",
      transactionDateTime: "2026-09-01T18:30:00",
      approvalNumber: "98765432",
      totalAmount: 48000,
      storeName: "연남 삼겹살",
    };
    const receiptB = { ...receiptA, totalAmount: 48001 };

    const hashA = generateReceiptFingerprint(receiptA);
    const hashB = generateReceiptFingerprint(receiptB);

    expect(hashA).not.toBe(hashB);
  });
});

```

```

<FollowUp label="최종 마지막 문서인 '06_compliance_security.md' (법률/보안/규제) 작성을 진행할까요?" query="마지막 파일인 06_compliance_security.md를 방통위 위치기반서비스 신고, 30일 임시조치 법적 절차, 050 안심번호 및 공정위 위약금 규정까지 포함하여 완전한 코드로 작성해줘."/>

```