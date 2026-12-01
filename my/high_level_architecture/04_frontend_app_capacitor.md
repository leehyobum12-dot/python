```markdown
# [04_frontend_app_capacitor.md] Next.js FSD 프론트엔드 아키텍처 & Capacitor.js 크로스 플랫폼 앱 패키징 명세서

> **Document Status:** Production Client Architecture & Native Bridge Manual  
> **Target Platforms:** Mobile Web (PWA), Android (Google Play Store), iOS (Apple App Store)  
> **Core Stack:** Next.js 15+ (App Router), React 19, TypeScript, Tailwind CSS, Shadcn UI, Capacitor.js 6+, PortOne V2 SDK, TanStack Query v5, Zustand

---

## 1. 프론트엔드 & 크로스 플랫폼 클라이언트 아키텍처 개요

본 플랫폼은 **단일 React/Next.js 코드베이스**를 유지하면서 웹(PWA), 안드로이드, iOS에 동시 배포하는 **Universal Hybrid Runtime**을 구축합니다. 컴포넌트 간 결합도를 최소화하고 대규모 기능 확장을 지원하기 위해 **피처 슬라이스드 디자인(Feature-Sliced Design, FSD)**을 채택합니다.


```

┌────────────────────────────────────────────────────────────────────────────────────────┐
│                              Universal Client Layer (FSD)                              │
│  [Next.js 15 App Router] + [Tailwind CSS] + [Shadcn UI] + [TanStack Query v5]          │
└───────────────────────────────────┬────────────────────────────────────────────────────┘
│
┌───────────────┴───────────────┐
▼                               ▼
┌────────────────────────┐      ┌─────────────────────────────────┐
│ Browser Runtime (PWA)  │      │ Capacitor.js 6+ Native Bridge   │
│  - Service Worker      │      │  ├── @capacitor/camera (OCR 촬영)│
│  - Web Push API        │      │  ├── @capacitor/haptics (진동)  │
│  - HTML5 Geolocation   │      │  ├── @capacitor/push-notif (FCM)│
│  - Canvas WebP Worker  │      │  └── App Tracking & Deep Links  │
└────────────────────────┘      └────────┬────────────────────────┘
│
┌───────────────┴───────────────┐
▼                               ▼
┌────────────────────────┐      ┌────────────────────────┐
│ Android Play Store AAB │      │ iOS App Store IPA      │
└────────────────────────┘      └────────────────────────┘

```

---

## 2. Feature-Sliced Design (FSD) 디렉터리 구조 및 단방향 의존성 규칙


```

src/
├── app/                         # [Layer 1] 라우팅 진입점, 글로벌 프로바이더, 앱 레이아웃
│   ├── (customer)/              # 사용자 화면 라우트 그룹
│   ├── (merchant)/              # 사장님 대시보드 라우트 그룹
│   ├── layout.tsx
│   └── providers.tsx
├── pages/                       # [Layer 2] 화면 조립 단위 (Page Composition)
│   ├── store-detail/ui/         # 매장 상세 페이지 컴포넌트
│   └── reservation-checkout/ui/ # 예약 결제 및 선점 페이지
├── widgets/                     # [Layer 3] 독립적으로 완결된 복합 UI 블록
│   ├── store-header/            # 매장 대표사진 + 4대 인증 뱃지 스택 위젯
│   ├── table-slot-grid/         # 실시간 예약 타임슬롯 그리드 위젯
│   └── cert-ranking-list/       # 3단계 우선순위 정렬 매장 리스트 위젯
├── features/                    # [Layer 4] 사용자 비즈니스 인터랙션 액션
│   ├── hold-seat/               # 3분 좌석 선점 API 호출 및 타이머 상태 관리
│   ├── filter-7tier/            # 7중 다면 필터 상태 및 PostGIS 쿼리 디스패처
│   ├── verify-receipt/          # 영수증 카메라 촬영 및 OCR 제출
│   └── auth-kakao-sync/         # 카카오 싱크 1초 회원가입 트리거
├── entities/                    # [Layer 5] 순수 비즈니스 엔티티 모델 (UI & Schema)
│   ├── store/                   # 매장 모델, 4대 인증 뱃지 아이콘, 카드 뷰
│   ├── reservation/             # 예약 티켓 UI, 상태별 컬러 매핑
│   └── review/                  # 영수증 인증 리뷰 카드 UI
└── shared/                      # [Layer 6] 도메인 무관 재사용 인프라 모듈
├── api/                     # Fetch/Axios 인스턴스, 에러 핸들러
├── ui/                      # 버튼, 모달, 바텀시트, 토스트 (Shadcn UI)
├── lib/                     # Geohash 유틸, WebP Canvas 압축기, Capacitor 브릿지
└── config/                  # 환경변수 및 상수 정의

```

* **FSD 단방향 의존성 규칙 (Strict One-Way Dependency):**
  * `app` $\rightarrow$ `pages` $\rightarrow$ `widgets` $\rightarrow$ `features` $\rightarrow$ `entities` $\rightarrow$ `shared` 순서로만 하향 참조 가능.
  * **동일 레이어 간 참조 금지:** `features/hold-seat`는 `features/filter-7tier`를 직접 참조할 수 없으며, 상위 `widgets` 또는 `pages`에서 조립해야 합니다.

---

## 3. 핵심 UI 및 비즈니스 기능 구현 소스코드

### 3-1. 4대 인증 뱃지 스택 엔티티 (`entities/store/ui/CertBadgeStack.tsx`)

```tsx
import React from "react";

interface CertBadgeStackProps {
  certBitmask: number;
  certCount: number;
  certDifficultyScore: number;
}

const CERT_CONFIG = [
  { bit: 1, label: "안심식당", bg: "bg-blue-50 text-blue-700 border-blue-200", icon: "🛡️" },
  { bit: 2, label: "모범음식점", bg: "bg-emerald-50 text-emerald-700 border-emerald-200", icon: "🏅" },
  { bit: 4, label: "백년가게", bg: "bg-amber-50 text-amber-800 border-amber-200", icon: "🏛️" },
  { bit: 8, label: "블라인드검증", bg: "bg-purple-50 text-purple-700 border-purple-200", icon: "👑" },
];

export const CertBadgeStack: React.FC<CertBadgeStackProps> = ({ certBitmask, certCount, certDifficultyScore }) => {
  if (certBitmask === 0) return null;

  return (
    <div className="flex flex-wrap items-center gap-1.5 py-1">
      {CERT_CONFIG.map((cert) => {
        const isCertified = (certBitmask & cert.bit) === cert.bit;
        if (!isCertified) return null;

        return (
          <span
            key={cert.bit}
            className={`inline-flex items-center gap-1 px-2 py-0.5 text-xs font-semibold rounded-md border ${cert.bg}`}
          >
            <span>{cert.icon}</span>
            <span>{cert.label}</span>
          </span>
        );
      })}
      {certCount >= 2 && (
        <span className="text-[11px] font-bold text-gray-500 ml-1">
          인증 {certCount}개 획득 (점수: {certDifficultyScore}점)
        </span>
      )}
    </div>
  );
};

```

---

### 3-2. 3분 좌석 선점 & 카운트다운 타이머 피처 (`features/hold-seat/ui/HoldSeatButton.tsx`)

```tsx
"use client";

import React, { useState, useEffect } from "react";
import { useMutation } from "@tanstack/react-query";
import { triggerHapticFeedback } from "@/shared/lib/capacitor";

interface HoldSeatButtonProps {
  storeId: string;
  slotId: string;
  seatCount: number;
  onHoldSuccess: (reservationId: string) => void;
}

export const HoldSeatButton: React.FC<HoldSeatButtonProps> = ({
  storeId,
  slotId,
  seatCount,
  onHoldSuccess,
}) => {
  const [timeLeft, setTimeLeft] = useState<number | null>(null);
  const [reservationId, setReservationId] = useState<string | null>(null);

  // 3분 좌석 선점 API 호출
  const holdMutation = useMutation({
    mutationFn: async () => {
      const res = await fetch(`/api/reservations/hold`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ storeId, slotId, seatCount }),
      });
      if (!res.ok) {
        const err = await res.json();
        throw new Error(err.message || "좌석 선점에 실패했습니다.");
      }
      return res.json();
    },
    onSuccess: async (data) => {
      await triggerHapticFeedback("heavy"); // 네이티브 햅틱 진동 트리거
      setReservationId(data.reservationId);
      setTimeLeft(180); // 180초(3분) 카운트다운 시작
      onHoldSuccess(data.reservationId);
    },
    onError: async (error: Error) => {
      await triggerHapticFeedback("error");
      alert(error.message);
    },
  });

  // 180초 자동 카운트다운 타이머
  useEffect(() => {
    if (timeLeft === null || timeLeft <= 0) return;

    const timer = setInterval(() => {
      setTimeLeft((prev) => {
        if (prev === null || prev <= 1) {
          clearInterval(timer);
          alert("3분 선점 시간이 만료되어 좌석이 자동 반환되었습니다.");
          return 0;
        }
        return prev - 1;
      });
    }, 1000);

    return () => clearInterval(timer);
  }, [timeLeft]);

  const formatTime = (seconds: number) => {
    const mins = Math.floor(seconds / 60);
    const secs = seconds % 60;
    return `${mins}:${secs < 10 ? "0" : ""}${secs}`;
  };

  if (timeLeft !== null && timeLeft > 0) {
    return (
      <div className="flex flex-col items-center gap-1 w-full">
        <button
          disabled
          className="w-full py-3.5 bg-amber-500 text-white font-bold rounded-xl shadow-lg flex items-center justify-center gap-2"
        >
          <span>좌석 선점 중 (결제 대기)</span>
          <span className="bg-amber-700 px-2 py-0.5 rounded-md text-sm font-mono">{formatTime(timeLeft)}</span>
        </button>
        <span className="text-xs text-gray-500">시간 내 미결제 시 좌석이 자동 취소됩니다.</span>
      </div>
    );
  }

  return (
    <button
      onClick={() => holdMutation.mutate()}
      disabled={holdMutation.isPending}
      className="w-full py-3.5 bg-indigo-600 hover:bg-indigo-700 active:scale-[0.98] transition text-white font-bold rounded-xl shadow-lg disabled:bg-gray-400"
    >
      {holdMutation.isPending ? "좌석 선점 중..." : "즉시 예약하기 (3분 선점)"}
    </button>
  );
};

```

---

### 3-3. 클라이언트 고성능 WebP 이미지 압축기 (`shared/lib/image-compressor.ts`)

사용자 및 점주가 사진을 업로드할 때 모바일 브라우저 환경에서 즉시 가로 600px, 35KB 내외의 WebP로 압축하는 유틸리티입니다.

```typescript
export async function compressImageToWebP(file: File, maxWidth = 600, quality = 0.8): Promise<Blob> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.readAsDataURL(file);

    reader.onload = (event) => {
      const img = new Image();
      img.src = event.target?.result as string;

      img.onload = () => {
        const canvas = document.createElement("canvas");
        let width = img.width;
        let height = img.height;

        // 가로 너비 기준 비율 조정
        if (width > maxWidth) {
          height = Math.round((height * maxWidth) / width);
          width = maxWidth;
        }

        canvas.width = width;
        canvas.height = height;

        const ctx = canvas.getContext("2d");
        if (!ctx) {
          reject(new Error("Canvas Context를 생성할 수 없습니다."));
          return;
        }

        // 이미지 렌더링
        ctx.drawImage(img, 0, 0, width, height);

        // WebP 포맷으로 Blob 변환
        canvas.toBlob(
          (blob) => {
            if (blob) {
              resolve(blob);
            } else {
              reject(new Error("WebP 변환에 실패했습니다."));
            }
          },
          "image/webp",
          quality
        );
      };

      img.onerror = () => reject(new Error("이미지 로드 실패"));
    };

    reader.onerror = () => reject(new Error("파일 읽기 실패"));
  });
}

```

---

## 4. Capacitor.js 6+ 네이티브 브릿지 및 SDK 연동

### 4-1. 네이티브 기능 래퍼 (`shared/lib/capacitor.ts`)

```typescript
import { Capacitor } from "@capacitor/core";
import { Haptics, ImpactStyle, NotificationType } from "@capacitor/haptics";
import { Camera, CameraResultType, CameraSource } from "@capacitor/camera";
import { PushNotifications } from "@capacitor/push-notifications";

// 플랫폼 환경 판별
export const isNativePlatform = Capacitor.isNativePlatform();

// 1. 네이티브 햅틱 진동 제어
export async function triggerHapticFeedback(type: "light" | "medium" | "heavy" | "success" | "error") {
  if (!isNativePlatform) return;
  try {
    if (type === "success") {
      await Haptics.notification({ type: NotificationType.Success });
    } else if (type === "error") {
      await Haptics.notification({ type: NotificationType.Error });
    } else {
      const styleMap = {
        light: ImpactStyle.Light,
        medium: ImpactStyle.Medium,
        heavy: ImpactStyle.Heavy,
      };
      await Haptics.impact({ style: styleMap[type] });
    }
  } catch (e) {
    console.warn("Haptics not supported", e);
  }
}

// 2. 고화질 영수증/메뉴판 네이티브 카메라 촬영
export async function takeReceiptPhoto(): Promise<string | null> {
  if (!isNativePlatform) return null;
  try {
    const photo = await Camera.getPhoto({
      quality: 85,
      allowEditing: false,
      resultType: CameraResultType.Base64,
      source: CameraSource.Camera,
    });
    return photo.base64String ? `data:image/jpeg;base64,${photo.base64String}` : null;
  } catch (err) {
    console.error("Camera access failed", err);
    return null;
  }
}

// 3. 네이티브 푸시 알림(FCM) 권한 요청 및 토큰 등록
export async function registerNativePushNotifications(onTokenReceived: (token: string) => void) {
  if (!isNativePlatform) return;

  let permStatus = await PushNotifications.checkPermissions();
  if (permStatus.receive === "prompt") {
    permStatus = await PushNotifications.requestPermissions();
  }

  if (permStatus.receive !== "granted") {
    console.warn("Push notification permission denied");
    return;
  }

  await PushNotifications.register();

  PushNotifications.addListener("registration", (token) => {
    onTokenReceived(token.value);
  });

  PushNotifications.addListener("pushNotificationReceived", (notification) => {
    triggerHapticFeedback("medium");
    console.log("Push Received: ", notification);
  });
}

```

---

### 4-2. 포트원(PortOne V2) 간편결제 SDK 연동 (`shared/lib/payment.ts`)

```typescript
import * as PortOne from "@portone/browser-sdk/v2";

interface RequestPaymentParams {
  reservationId: string;
  storeName: string;
  orderName: string;
  amount: number;
  userEmail: string;
  userName: string;
  userPhone: string;
}

export async function requestReservationPayment(params: RequestPaymentParams) {
  const paymentId = `pay_${params.reservationId}_${Date.now()}`;

  const response = await PortOne.requestPayment({
    storeId: process.env.NEXT_PUBLIC_PORTONE_STORE_ID!,
    channelKey: process.env.NEXT_PUBLIC_PORTONE_CHANNEL_KEY!,
    paymentId,
    orderName: `[예약금] ${params.storeName} - ${params.orderName}`,
    totalAmount: params.amount,
    currency: "CURRENCY_KRW",
    payMethod: "EASY_PAY", // 카카오페이, 토스페이, 네이버페이 등 간편결제 우선 호출
    customer: {
      fullName: params.userName,
      phoneNumber: params.userPhone,
      email: params.userEmail,
    },
    customData: {
      reservationId: params.reservationId,
    },
  });

  if (response.code != null) {
    // 결제 고객 취소 또는 승인 실패
    throw new Error(response.message || "결제가 취소되었습니다.");
  }

  // 백엔드 결제 멱등성 검증 및 예약 확정 엔드포인트 호출
  const verifyRes = await fetch("/api/reservations/confirm", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      reservationId: params.reservationId,
      paymentId: response.paymentId,
      idempotencyKey: crypto.randomUUID(),
      expectedAmount: params.amount,
    }),
  });

  if (!verifyRes.ok) {
    const errorData = await verifyRes.json();
    throw new Error(errorData.message || "예약 확정 검증에 실패했습니다.");
  }

  return verifyRes.json();
}

```

---

## 5. Capacitor 환경 설정 파일 (`capacitor.config.ts`)

단일 웹 번들을 네이티브 앱 번들로 패키징하기 위한 공식 설정 파일입니다.

```typescript
import { CapacitorConfig } from "@capacitor/cli";

const config: CapacitorConfig = {
  appId: "com.hyperlocal.diningapp",
  appName: "미식탐색",
  webDir: "out", // Next.js 정적 빌드 출력 디렉터리
  server: {
    androidScheme: "https",
    iosScheme: "https",
    // 개발 환경 핫 리로딩 시 로컬 IP 바인딩 (배포 시 제거)
    // url: "[http://192.168.0.10:3000](http://192.168.0.10:3000)",
    // cleartext: true
  },
  plugins: {
    PushNotifications: {
      presentationOptions: ["badge", "sound", "alert"],
    },
    SplashScreen: {
      launchShowDuration: 1500,
      backgroundColor: "#4F46E5",
      showSpinner: false,
    },
  },
  android: {
    buildOptions: {
      keystorePath: "./release-key.keystore",
      keystoreAlias: "dining_alias",
    },
  },
  ios: {
    contentInset: "always",
  },
};

export default config;

```

---

## 6. 네이티브 빌드 & 배포 파이프라인 (Build & Sync Commands)

```bash
# 1. Next.js 정적 익스포트 빌드 (next build -> out/ 폴더 생성)
npm run build

# 2. Capacitor 네이티브 플랫폼에 웹 에셋 및 플러그인 동기화
npx cap sync

# 3. Android Studio 열기 및 AAB 번들 생성
npx cap open android

# 4. iOS Xcode 열기 및 IPA 아카이브 빌드 (Mac 환경)
npx cap open ios

```

```

<FollowUp label="다음 단계인 '05_ai_vision_analytics.md' (Gemini 비전 OCR, PostHog 분석, Refine 백오피스) 작성을 진행할까요?" query="다음 파일인 05_ai_vision_analytics.md를 Gemini 1.5 Flash Vision OCR 파이프라인, 영수증 SHA-256 지문 검증, PostHog 전환 퍼널 분석, Refine.dev 백오피스까지 포함하여 완전한 코드로 작성해줘."/>

```