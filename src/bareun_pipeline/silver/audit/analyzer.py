"""
Silver Layer: 품질 감사 분석기 (SSOT)
======================================
- CertRecord 기반 데이터 품질 종합 진단
- 랜덤 샘플링으로 통계적 유의성 확보 (seed=42 재현 가능)
- 7차원 분석: 폐업 / 신규 / 변경 / 검증 / 상세정보 / 품질 / 인증
- 🆕 오탐지 차단 사례 추적 (merge.py에서 전달)
- 마크다운 리포트 생성 (GitHub 이슈 첨부 가능)

위치: src/bareun_pipeline/silver/audit/analyzer.py
"""

from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any, ClassVar

from ...observability.logging import get_logger

if TYPE_CHECKING:
    from ...domain.record import CertRecord

logger = get_logger(__name__)


@dataclass
class FieldCoverage:
    """필드별 채움률 통계"""

    field_name: str
    filled: int = 0
    empty: int = 0

    @property
    def total(self) -> int:
        return self.filled + self.empty

    @property
    def rate(self) -> float:
        return (self.filled / self.total * 100) if self.total > 0 else 0.0


@dataclass
class QualityReport:
    """품질 감사 종합 리포트"""

    sample_size: int
    total_population: int

    # 7차원 분석 결과
    closed_count: int = 0
    newly_added: int = 0
    updated_records: int = 0
    duplicates_found: int = 0
    verified_count: int = 0

    # 필드별 채움률
    field_coverage: dict[str, FieldCoverage] = field(default_factory=dict)

    # 인증 분포
    cert_distribution: dict[str, int] = field(default_factory=dict)
    multi_cert_count: int = 0

    # 품질 분포
    quality_distribution: dict[str, int] = field(default_factory=dict)

    # 메뉴 소스 분포
    menu_source_dist: dict[str, int] = field(default_factory=dict)

    # 샘플 레코드 (검증용)
    sample_records: list[CertRecord] = field(default_factory=list)

    # 🆕 오탐지 차단 사례 (merge.py에서 전달)
    filtered_cases: list[dict] = field(default_factory=list)
    filtered_total_count: int = 0


class QualityAuditor:
    """품질 감사 수행자"""

    AUDIT_FIELDS: ClassVar[list[str]] = [
        # 기본 정보
        'raw_name',
        'raw_address',
        'phone',
        'biz_type',
        # 주소 계층
        'province',
        'municipality',
        'emd',
        'road_name',
        'lot_num',
        # 좌표
        'lat',
        'lng',
        # 메뉴
        'main_menu',
        'menus',
        # 인증
        'cert_type',
        'certs',
        # 메타
        'designated_at',
        'quality_score',
        'hygiene_grade',
    ]

    def __init__(self, seed: int = 42):
        self.rng = random.Random(seed)
        self.audit_time = datetime.now()

    def audit(
        self,
        records: list[CertRecord],
        sample_size: int = 1000,
        filtered_cases: list[dict] | None = None,
    ) -> QualityReport:
        """품질 감사 실행

        Args:
            records: 전체 레코드
            sample_size: 샘플 크기
            filtered_cases: merge.py에서 전달된 오탐지 차단 사례
        """
        sample = self.rng.sample(records, sample_size) if len(records) > sample_size else records

        logger.info(
            'quality_audit_start',
            sample_size=len(sample),
            population=len(records),
            seed=self.rng.getstate()[1][0],
        )

        report = QualityReport(
            sample_size=len(sample),
            total_population=len(records),
            sample_records=sample,
            filtered_cases=filtered_cases or [],
            filtered_total_count=len(filtered_cases or []),
        )

        for fld in self.AUDIT_FIELDS:
            report.field_coverage[fld] = FieldCoverage(field_name=fld)

        for record in sample:
            self._analyze_record(record, report)

        logger.info(
            'quality_audit_complete',
            closed=report.closed_count,
            verified=report.verified_count,
            multi_cert=report.multi_cert_count,
            filtered_cases=report.filtered_total_count,
        )

        return report

    def _analyze_record(self, record: CertRecord, report: QualityReport) -> None:
        """단일 레코드 분석"""
        if not record.is_active or record.closed_at or record.cancelled_at:
            report.closed_count += 1

        if not record.last_verified_at:
            report.newly_added += 1
        else:
            report.updated_records += 1

        if record.store_name_quality in ('valid', 'verified'):
            report.verified_count += 1

        for fld in self.AUDIT_FIELDS:
            cov = report.field_coverage[fld]
            value = getattr(record, fld, None)
            if self._is_filled(value, fld):
                cov.filled += 1
            else:
                cov.empty += 1

        if record.certs:
            cert_count = len(record.certs)
            if cert_count >= 2:
                report.multi_cert_count += 1
            for cert in record.certs:
                report.cert_distribution[cert] = report.cert_distribution.get(cert, 0) + 1

        quality = record.store_name_quality or 'unknown'
        report.quality_distribution[quality] = report.quality_distribution.get(quality, 0) + 1

        if record.main_menu:
            src = record.main_menu_source or 'unknown'
            report.menu_source_dist[src] = report.menu_source_dist.get(src, 0) + 1

    def _is_filled(self, value: Any, field_name: str) -> bool:
        """필드 채움 여부 판별"""
        if value is None:
            return False
        if isinstance(value, str):
            return len(value.strip()) > 0
        if isinstance(value, list):
            return len(value) > 0
        if isinstance(value, int | float):
            return value != 0
        return True

    def render_markdown(self, report: QualityReport) -> str:
        """마크다운 리포트 생성"""
        n = report.sample_size

        def pct(part: int, whole: int) -> str:
            # 비율 문자열 (기존 형식 '12.3%' 유지, 분모 0 이면 0.0%)
            return f'{part / whole * 100:.1f}%' if whole else '0.0%'

        lines = [
            '# 🔍 Bareun Pipeline 품질 감사 리포트',
            '',
            f"**생성 시각**: {self.audit_time.strftime('%Y-%m-%d %H:%M:%S')}",
            f'**샘플 크기**: {report.sample_size:,} / {report.total_population:,}건 '
            f'({pct(report.sample_size, report.total_population)})',
            '**시드**: 42 (재현 가능)',
            '',
            '---',
            '',
            '## 📊 1. 상태 분포 (7차원)',
            '',
            '| 차원 | 건수 | 비율 | 상태 |',
            '|------|------|------|------|',
            f'| 🟢 **검증 완료** | {report.verified_count:,} | '
            f'{pct(report.verified_count, n)} | valid/verified |',
            f'| 🟡 **검증 필요** | {n - report.verified_count:,} | '
            f'{pct(n - report.verified_count, n)} | needs_verify |',
            f'| 🔴 **폐업** | {report.closed_count:,} | '
            f'{pct(report.closed_count, n)} | is_active=False |',
            f'| 🆕 **신규 등록** | {report.newly_added:,} | '
            f'{pct(report.newly_added, n)} | last_verified_at 없음 |',
            f'| 🔄 **업데이트됨** | {report.updated_records:,} | '
            f'{pct(report.updated_records, n)} | last_verified_at 있음 |',
            f'| 🏆 **다중 인증** | {report.multi_cert_count:,} | '
            f'{pct(report.multi_cert_count, n)} | 2개 이상 |',
            '',
            '---',
            '',
            '## 📋 2. 필드별 채움률',
            '',
            '| 필드 | 채움 | 비움 | 채움률 | 평가 |',
            '|------|------|------|--------|------|',
        ]

        for fld in self.AUDIT_FIELDS:
            cov = report.field_coverage[fld]
            grade = self._grade_rate(cov.rate)
            lines.append(
                f'| `{fld}` | {cov.filled:,} | {cov.empty:,} | {cov.rate:.1f}% | {grade} |'
            )

        lines.extend(
            [
                '',
                '---',
                '',
                '## 🏷️ 3. 인증 타입 분포',
                '',
                '| 인증 타입 | 건수 | 비율 |',
                '|-----------|------|------|',
            ]
        )

        for cert, count in sorted(report.cert_distribution.items(), key=lambda x: -x[1]):
            lines.append(f'| `{cert}` | {count:,} | {count / report.sample_size * 100:.1f}% |')

        lines.extend(
            [
                '',
                '---',
                '',
                '## 🎯 4. 메뉴 소스 분포',
                '',
                '| 소스 | 건수 | 비율 |',
                '|------|------|------|',
            ]
        )

        for src, count in sorted(report.menu_source_dist.items(), key=lambda x: -x[1]):
            lines.append(f'| `{src}` | {count:,} | {count / report.sample_size * 100:.1f}% |')

        lines.extend(
            [
                '',
                '---',
                '',
                '## 📝 5. 품질 등급 분포',
                '',
                '| 등급 | 건수 | 비율 |',
                '|------|------|------|',
            ]
        )

        for quality, count in sorted(report.quality_distribution.items(), key=lambda x: -x[1]):
            lines.append(f'| `{quality}` | {count:,} | {count / report.sample_size * 100:.1f}% |')

        # 🆕 섹션 6: 오탐지 차단 사례
        lines.extend(
            [
                '',
                '---',
                '',
                '## 🚫 6. 오탐지 차단 사례 (거리 필터)',
                '',
                f'**총 차단**: {report.filtered_total_count:,}건 (최대 20건 표시)',
                '',
            ]
        )

        if report.filtered_cases:
            lines.extend(
                [
                    '| Primary 식당 | General 식당 | 거리 | 이유 | 유사도 |',
                    '|----------------|-------------|------|------|--------|',
                ]
            )

            for case in report.filtered_cases[:20]:
                primary_name = case.get('primary_name', '')[:15]
                general_name = case.get('general_name', '')[:15]
                dist = f"{case.get('distance_m', 0):,.0f}m"
                filter_type = case.get('filter_type', '')
                filter_label = '🏷️ 이름만' if filter_type == 'name_only' else '📍 이름+주소'

                name_sim = case.get('name_sim', 0)
                addr_sim = case.get('addr_sim')
                if addr_sim is not None:
                    sim = f'name: {name_sim}, addr: {addr_sim}'
                else:
                    sim = f'name: {name_sim}'

                lines.append(
                    f'| {primary_name} | {general_name} | {dist} | {filter_label} | {sim} |'
                )

            lines.append('')
        else:
            lines.append('*차단된 오탐지 없음*')
            lines.append('')

        # 섹션 7: 랜덤 샘플 (기존 6번 → 7번)
        lines.extend(
            [
                '---',
                '',
                '## 🔬 7. 랜덤 샘플 5건 (검증용)',
                '',
            ]
        )

        samples = report.sample_records[:5]
        for i, r in enumerate(samples, 1):
            lines.extend(
                [
                    f'### 샘플 #{i}: {r.raw_name}',
                    f'- **dedup_key**: `{r.dedup_key}`',
                    f'- **주소**: {r.raw_address}',
                    f'- **좌표**: ({r.lat}, {r.lng})' if r.has_coordinate() else '- **좌표**: 없음',
                    f"- **메뉴**: {r.main_menu or '(없음)'}",
                    f"- **인증**: {', '.join(r.certs) if r.certs else '(없음)'}",
                    f"- **품질**: {r.store_name_quality or 'unknown'}",
                    f"- **검증시각**: {r.last_verified_at or '(없음)'}",
                    '',
                ]
            )

        return '\n'.join(lines)

    def _grade_rate(self, rate: float) -> str:
        """채움률 등급"""
        if rate >= 95:
            return '🟢 우수'
        if rate >= 80:
            return '🟡 양호'
        if rate >= 50:
            return '🟠 보통'
        return '🔴 부족'
