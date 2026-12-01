```markdown
# [03_concurrency_booking.md] 고동시성 예약 분산 락 엔진 & 서버리스 듀러블 워크플로우(Inngest) 명세서

> **Document Status:** Production High-Concurrency Engine & Distributed Transactions Manual  
> **Target System:** Stage 0 ($0 MVP) $\rightarrow$ Stage 3 (10,000 CCU / 100만 MAU) $\rightarrow$ Stage 4 (100,000+ CCU / Multi-Region DR)  
> **Core Stack:** Redis Cluster / Upstash, Lua Scripting, Inngest (Serverless Durable Execution), PostgreSQL 15+ (PgBouncer), TypeScript / Node.js

---

## 1. 고동시성 예약 아키텍처 개요 (Concurrency Engine Overview)

인기 맛집의 '오픈런(초당 수천 건의 동시 예약 요청)' 상황에서 데이터베이스 커넥션 고갈(Connection Starvation)과 오버부킹(Overbooking)을 원천 차단하기 위해 **2단계 트래픽 필터링(Two-Phase Gatekeeping)**과 **트랜잭셔널 아웃박스(Transactional Outbox)**를 채택합니다.


```

[10,000 CCU 동시 예약 요청]
│
▼
┌────────────────────────────────────────────────────────────────────────┐
│ [Gate 1] API Gateway & Idempotency Manager (UUID 멱등성 검증)           │
└───────────────────────────────────┬────────────────────────────────────┘
│
▼
┌────────────────────────────────────────────────────────────────────────┐
│ [Gate 2] Redis Lua Script 분산 락 (인메모리 원자적 좌석 차감: 0.001초)  │
│  - 잔여 좌석 부족 시 DB 접근 없이 즉시 409 Sold Out 컷오프              │
│  - 선점 성공 트래픽(1%)만 3분 TTL Key 생성 후 통과                     │
└───────────────────┬────────────────────────────────┬───────────────────┘
│ (선점 성공)                     │ (실패 99%)
▼                                ▼
┌──────────────────────────────────────┐     ┌───────────────────────────┐
│ PostgreSQL Primary (Write Transaction)│     │ 즉시 매진 응답 (Latency < 5ms)│
│  - reservations 레코드 HELD 생성     │     └───────────────────────────┘
│  - outbox_events 발행                │
└───────────────────┬──────────────────┘
│
▼
┌────────────────────────────────────────────────────────────────────────┐
│ [Durable Engine] Inngest Serverless Workflow (3분 타이머 & Saga 보상) │
│  ├── Step 1: step.sleep('3m') (인프라 비용 $0 무중단 대기)             │
│  ├── Step 2: 결제 완료 여부 검증 (CONFIRMED vs HELD)                   │
│  └── Step 3: 미결제 시 Redis 좌석 원복 및 DB EXPIRED 처리               │
└────────────────────────────────────────────────────────────────────────┘

```

---

## 2. 인벤토리 모델링: 가변 테이블 병합 & 타임 블로킹

실제 외식업 환경의 복잡한 좌석 운영 변수를 처리하기 위한 핵심 인벤토리 알고리즘입니다.

### 2-1. 가변 테이블 병합 (Variable Table Combinations)
* **문제 상황:** 2인석 테이블(T1, T2)을 붙여서 4인 단체(T_Group) 1팀을 받는 경우.
* **해결 알고리즘:**
  * 상위 가상 슬롯(Virtual Slot)과 하위 물리 테이블(Physical Tables) 간의 **원자적 다중 락(Multi-Key Lock)**을 실행합니다.
  * 4인 슬롯 선점 시 `T_Group`뿐 아니라 종속된 물리 테이블 키(`physical:table:T1`, `physical:table:T2`)를 동일 트랜잭션 내에서 일괄 잠금 처리하여 2인 단독 손님의 중복 선점을 방어합니다.

### 2-2. 타임 블로킹 (Dynamic Time-Slot Blocking)
* **문제 상황:** 18:00에 1시간 30분 이용 예약이 확정되면, 18:30 및 19:00의 중첩 타임슬롯 수량이 연쇄적으로 감소해야 함.
* **인덱싱 구조:**
  * 매장의 `default_meal_duration`(예: 90분)과 슬롯 간격(예: 30분)을 기반으로, 예약 생성 시 영향받는 슬롯 배열(`[18:00, 18:30, 19:00]`) 전체의 가용 좌석을 계산합니다.

---

## 3. 프로덕션 Redis Lua 분산 락 스크립트

수천 개의 요청 중 잔여 수량만큼만 원자적으로 통과시키고, 3분(180초) TTL을 부여하는 고성능 Lua 스크립트입니다.

### 3-1. 좌석 원자적 선점 (`atomic_hold_seat.lua`)

```lua
-- ====================================================================
-- KEYS[1]: slot_stock_key       (예: "store:12:slot:20260901_1800:stock")
-- KEYS[2]: slot_hold_user_key   (예: "store:12:slot:20260901_1800:hold:usr_abc")
-- ARGV[1]: requested_seats      (예: 1)
-- ARGV[2]: user_id              (예: "usr_abc")
-- ARGV[3]: hold_ttl_seconds     (예: 180)
-- ====================================================================

-- 1. 슬롯 데이터 존재 확인
local current_stock = redis.call('GET', KEYS[1])
if not current_stock then
    return -1 -- [Error] 슬롯이 초기화되지 않음
end

-- 2. 이미 동일 슬롯을 선점 중인지 확인 (중복 클릭 방어)
local existing_hold = redis.call('GET', KEYS[2])
if existing_hold then
    return -2 -- [Error] 이미 해당 슬롯을 선점 중인 사용자
end

-- 3. 잔여 좌석 검증 및 차감
local remaining = tonumber(current_stock)
local requested = tonumber(ARGV[1])

if remaining >= requested then
    -- 잔여 좌석 원자적 차감
    redis.call('DECRBY', KEYS[1], requested)
    
    -- 3분(180초) 자동 만료 선점 키 생성
    redis.call('SET', KEYS[2], requested, 'EX', tonumber(ARGV[3]))
    
    -- 활성 선점자 목록에 추가
    redis.call('SADD', KEYS[1] .. ':holders', ARGV[2])
    
    return 1 -- [Success] 선점 성공 (DB 트랜잭션 진행)
else
    return 0 -- [Sold Out] 좌석 부족 (즉시 컷오프)
end

```

### 3-2. 좌석 원자적 수동 롤백 (`atomic_release_seat.lua`)

```lua
-- ====================================================================
-- KEYS[1]: slot_stock_key
-- KEYS[2]: slot_hold_user_key
-- ARGV[1]: user_id
-- ====================================================================

local held_seats = redis.call('GET', KEYS[2])

if held_seats then
    -- 1. 잔여 좌석 복구
    redis.call('INCRBY', KEYS[1], tonumber(held_seats))
    
    -- 2. 선점 키 및 선점자 세트 제거
    redis.call('DEL', KEYS[2])
    redis.call('SREM', KEYS[1] .. ':holders', ARGV[1])
    
    return 1 -- [Success] 롤백 완료
else
    return 0 -- [Notice] 이미 TTL 만료로 삭제되었거나 존재하지 않음
end

```

---

## 4. Inngest 기반 서버리스 듀러블 워크플로우 (Durable Execution)

상시 가동 워커 서버(EC2) 없이, Next.js / Node.js 서버리스 함수 내에서 3분 대기 및 장애 복구를 코드로 제어하는 TypeScript 명세입니다.

```typescript
// src/domains/reservations/workflows/reservation-lifecycle.workflow.ts
import { inngest } from "@/shared/lib/inngest";
import { redis } from "@/shared/lib/redis";
import { db } from "@/shared/lib/db";
import { portonePaymentClient } from "@/shared/lib/payment";

export const reservationLifecycleWorkflow = inngest.createFunction(
  {
    id: "reservation-lifecycle-engine",
    retries: 3, // 실패 시 최대 3회 지수 백오프 자동 재시도
    concurrency: { limit: 50 }, // 동시 실행 제어
  },
  { event: "reservation/seat.held" },
  async ({ event, step }) => {
    const { reservationId, slotId, storeId, userId, seatCount, idempotencyKey } = event.data;

    // ------------------------------------------------------------------
    // Step 1: 3분(180초) 동안 서버리스 슬립 대기 (인프라 비용 $0)
    // ------------------------------------------------------------------
    await step.sleep("wait-for-checkout-window", "3m");

    // ------------------------------------------------------------------
    // Step 2: 3분 후 예약 상태 검증 및 만료 처리
    // ------------------------------------------------------------------
    const rollbackResult = await step.run("verify-and-auto-rollback", async () => {
      // DB 트랜잭션을 통해 현재 예약 상태 확인
      return await db.$transaction(async (tx) => {
        const reservation = await tx.reservations.findUnique({
          where: { id: reservationId },
        });

        // 3분이 지났는데도 여전히 HELD(선점 대기) 상태인 경우
        if (reservation && reservation.status === "HELD") {
          // 1. DB 상태를 EXPIRED로 변경
          await tx.reservations.update({
            where: { id: reservationId },
            data: { status: "EXPIRED", updatedAt: new Date() },
          });

          // 2. Outbox 이벤트 적재 (알림톡 전송용)
          await tx.outboxEvents.create({
            data: {
              aggregateType: "RESERVATION",
              aggregateId: reservationId,
              eventType: "RESERVATION_EXPIRED",
              payload: { userId, storeId, slotId },
            },
          });

          return { rolledBack: true };
        }
        return { rolledBack: false, currentStatus: reservation?.status };
      });
    });

    // ------------------------------------------------------------------
    // Step 3: Redis 인메모리 좌석 원복 (롤백 대상인 경우)
    // ------------------------------------------------------------------
    if (rollbackResult.rolledBack) {
      await step.run("restore-redis-stock", async () => {
        const stockKey = `store:${storeId}:slot:${slotId}:stock`;
        const holdKey = `store:${storeId}:slot:${slotId}:hold:${userId}`;

        // Redis 좌석 원복
        await redis.incrby(stockKey, seatCount);
        await redis.del(holdKey);
        await redis.srem(`${stockKey}:holders`, userId);
      });
    }
  }
);

```

---

## 5. 결제 멱등성 & Saga 패턴 보상 트랜잭션 (Idempotency & Compensating Tx)

네트워크 장애나 PG사 타임아웃 발생 시 데이터 불일치를 해결하는 멱등성 및 보상 취소 파이프라인입니다.

```typescript
// src/domains/reservations/use-cases/confirm-payment.usecase.ts
import { db } from "@/shared/lib/db";
import { redis } from "@/shared/lib/redis";
import { portonePaymentClient } from "@/shared/lib/payment";

interface ConfirmReservationInput {
  reservationId: string;
  paymentId: string;
  idempotencyKey: string;
  expectedAmount: number;
}

export async function confirmReservationUseCase(input: ConfirmReservationInput) {
  const { reservationId, paymentId, idempotencyKey, expectedAmount } = input;

  // 1. 멱등성 검증 (Redis SetNX 기반 30초 락)
  const lockKey = `idempotency:payment:${idempotencyKey}`;
  const acquired = await redis.set(lockKey, "PROCESSING", "EX", 30, "NX");
  if (!acquired) {
    throw new Error("중복 결제 요청입니다. 잠시 후 다시 시도해주세요.");
  }

  // 2. PG사 결제 단건 조회 및 실결제 금액 검증
  const paymentData = await portonePaymentClient.getPayment(paymentId);
  if (paymentData.amount !== expectedAmount || paymentData.status !== "PAID") {
    throw new Error("결제 금액 불일치 또는 미결제 상태입니다.");
  }

  try {
    // 3. DB 로컬 트랜잭션: 예약 확정 & 아웃박스 이벤트 적재
    const confirmedReservation = await db.$transaction(async (tx) => {
      const reservation = await tx.reservations.findUnique({
        where: { id: reservationId },
        include: { slot: true },
      });

      if (!reservation || (reservation.status !== "HELD" && reservation.status !== "PENDING")) {
        throw new Error("선점 시간이 만료되었거나 유효하지 않은 예약입니다.");
      }

      // 상태 변경
      const updated = await tx.reservations.update({
        where: { id: reservationId },
        data: {
          status: "CONFIRMED",
          depositAmount: expectedAmount,
          updatedAt: new Date(),
        },
      });

      // 타임슬롯 확정 수량 증가
      await tx.tableSlots.update({
        where: { id: reservation.slotId },
        data: { reservedCapacity: { increment: 1 } },
      });

      // 트랜잭셔널 아웃박스 이벤트 영속화
      await tx.outboxEvents.create({
        data: {
          aggregateType: "RESERVATION",
          aggregateId: reservationId,
          eventType: "RESERVATION_CONFIRMED",
          payload: {
            reservationId,
            userId: reservation.userId,
            storeId: reservation.storeId,
            slotTime: reservation.slot.slotTime,
            guestCount: reservation.guestCount,
          },
        },
      });

      return updated;
    });

    // 4. Redis 선점 키 정상 제거
    await redis.del(`store:${confirmedReservation.storeId}:slot:${confirmedReservation.slotId}:hold:${confirmedReservation.userId}`);
    await redis.set(lockKey, "COMPLETED", "EX", 86400); // 24시간 멱등성 유지

    return { success: true, reservation: confirmedReservation };

  } catch (error) {
    // ------------------------------------------------------------------
    // [Saga 패턴 보상 트랜잭션 (Compensating Transaction)]
    // DB 트랜잭션 실패 시 결제된 PG 금액 즉시 전액 자동 환불
    // ------------------------------------------------------------------
    await portonePaymentClient.cancelPayment({
      paymentId,
      reason: "DB 예약 확정 실패에 따른 시스템 자동 결제 취소",
    });

    await redis.del(lockKey);
    throw new Error(`예약 확정 실패로 인해 결제가 자동 취소되었습니다: ${error.message}`);
  }
}

```

---

## 6. 트랜잭셔널 아웃박스 워커 명세 (Transactional Outbox Dispatcher)

DB 커밋 완료 후 푸시 알림 및 카카오 알림톡을 100% 무손실 발송하는 백그라운드 디스패처입니다.

```typescript
// src/domains/notifications/workers/outbox-dispatcher.worker.ts
import { db } from "@/shared/lib/db";
import { sendFCMWebPush } from "@/shared/lib/fcm";
import { sendKakaoAlimtalk } from "@/shared/lib/kakao";

export async function processOutboxEvents() {
  // PENDING 상태의 이벤트 50건 조회 (배치 폴링)
  const pendingEvents = await db.outboxEvents.findMany({
    where: { status: "PENDING" },
    orderBy: { createdAt: "asc" },
    take: 50,
  });

  for (const event of pendingEvents) {
    try {
      if (event.eventType === "RESERVATION_CONFIRMED") {
        const { userId, storeId, slotTime, guestCount } = event.payload as any;

        // 1차: Web Push (FCM) 전송
        const pushSuccess = await sendFCMWebPush(userId, {
          title: "예약이 확정되었습니다!",
          body: `일시: ${slotTime} / 인원: ${guestCount}명`,
        });

        // 2차 백업: 푸시 실패 또는 미확인 시 카카오 알림톡 발송
        if (!pushSuccess) {
          await sendKakaoAlimtalk({
            templateCode: "BOOKING_CONFIRMED_V1",
            userId,
            params: { storeId, slotTime, guestCount },
          });
        }
      }

      // 이벤트 처리 완료 마킹
      await db.outboxEvents.update({
        where: { id: event.id },
        data: { status: "PROCESSED", processedAt: new Date() },
      });

    } catch (err) {
      // 재시도 횟수 증가 및 실패 로깅
      await db.outboxEvents.update({
        where: { id: event.id },
        data: {
          status: event.retryCount >= 5 ? "FAILED" : "PENDING",
          retryCount: { increment: 1 },
        },
      });
    }
  }
}

```

---

## 7. 장애 복구 및 엣지 케이스 방어 전략 (Failure Recovery)

| 장애 시나리오 | 발생 가능한 위험 | 아키텍처 방어 메커니즘 |
| --- | --- | --- |
| **Redis 노드 일시 다운** | 실시간 선점 불가 | PostgreSQL 비관적 락(`SELECT ... FOR UPDATE`)으로 자동 폴백 |
| **결제 후 사용자 앱 강제 종료** | 웹훅 수신 실패 | PG사 Webhook 비동기 수신 엔드포인트가 독립적으로 Saga 보상/확정 처리 |
| **3분 슬롯 만료와 결제 승인 충돌** | 결제되었으나 좌석 롤백됨 | 결제 타임스탬프와 슬롯 만료 시간 비교 후 자동 환불(Compensating Tx) |
| **클라이언트 시계 오차 (Clock Drift)** | 180초 타이머 왜곡 | 프론트엔드 시간이 아닌 **서버/Redis TTL 절대 시간**만 기준으로 판단 |

```

<FollowUp label="다음 단계인 '04_frontend_app_capacitor.md' (Next.js FSD & Capacitor.js 앱) 작성을 진행할까요?" query="다음 파일인 04_frontend_app_capacitor.md를 Next.js App Router FSD 구조, Capacitor.js 하이브리드 앱 패키징, 카메라 OCR 및 Web Push 연동까지 포함하여 완전한 코드로 작성해줘."/>

```