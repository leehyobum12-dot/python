"""
Silver Layer: 단일 병합 로직 (SSOT)
=====================================
- dedup_key 기반 병합 (한 번만 수행)
- 멀티 키 스코어 매칭 (이름 + 주소 + 좌표)
- numpy 벡터화 + ThreadPoolExecutor 병렬 처리 (성능 최적화)
- 인증 타입 통합
- 7차원 태그 배열 통합
- 메뉴/주소/좌표 우선순위 병합
- avoid_tags / store_name_quality / quality_score 병합
- TouristInfo 독립 배지 유지
- 🆕 변경 검증 메커니즘 통합
- 🆕 거리 기반 오탐지 방지 (500m 제한)
- 🆕 오탐지 차단 사례 수집 및 반환 (품질 감사용)
"""

from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from difflib import SequenceMatcher
from math import asin, cos, radians, sin, sqrt
from typing import TYPE_CHECKING, Any, ClassVar

from ..domain.dedup import generate_dedup_key
from ..observability.logging import get_logger

if TYPE_CHECKING:
    from ..domain.record import CertRecord

# numpy 안정적 import
try:
    import numpy

    np: Any | None = numpy
    HAS_NUMPY = True
except ImportError:
    np = None
    HAS_NUMPY = False

logger = get_logger(__name__)

if not HAS_NUMPY:
    logger.warning('numpy_not_available_fallback_to_pure_python')


def haversine(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """두 좌표 사이 거리 (미터)"""
    earth_radius_m = 6371000
    lat1, lng1, lat2, lng2 = map(radians, [lat1, lng1, lat2, lng2])
    dlat = lat2 - lat1
    dlng = lng2 - lng1
    a = sin(dlat / 2) ** 2 + cos(lat1) * cos(lat2) * sin(dlng / 2) ** 2
    return earth_radius_m * 2 * asin(sqrt(a))


class Merger:
    """
    레코드 병합기 (SSOT)

    사용법:
        merger = Merger()
        merged, filtered_cases = merger.merge(records)
    """

    MENU_SOURCE_PRIORITY: ClassVar[dict[str, int]] = {
        'public_api': 4,
        'cross_source': 3,
        'llm_verified': 3,
        'tourist_info': 3,
        'naver_api': 2,
        'kakao_api': 2,
        'naver_blog': 2,
        'naver_cafe': 2,
        'llm_filled': 2,
        'naver_news': 1,
        'original': 1,
    }

    QUALITY_PRIORITY: ClassVar[dict[str, int]] = {
        'verified': 3,
        'valid': 2,
        'needs_verify': 1,
    }

    # 🆕 거리 제한 상수 (조건 A/C용)
    NAME_ADDR_MAX_DISTANCE_M: int = 500
    NAME_ONLY_MAX_DISTANCE_M: int = 500

    # 🆕 오탐지 차단 사례 최대 수집 수
    MAX_FILTERED_CASES: int = 50

    def __init__(self, matching_radius_m: int = 500):
        from .normalize import Normalizer

        self._normalizer = Normalizer()
        self.matching_radius_m = matching_radius_m

    def _normalize_name(self, name: str) -> str:
        """이름 정규화 (비교용)"""
        if not name:
            return ''
        name = re.sub(r'[^가-힣a-zA-Z0-9]', '', name)
        return name.lower()

    def _name_similarity(self, name1: str, name2: str) -> float:
        """이름 유사도 계산 (0~1)"""
        n1 = self._normalize_name(name1)
        n2 = self._normalize_name(name2)

        if not n1 or not n2:
            return 0.0

        if n1 in n2 or n2 in n1:
            return 0.9

        return SequenceMatcher(None, n1, n2).ratio()

    def _address_similarity(self, addr1: str, addr2: str) -> float:
        """주소 유사도 계산 (0~1)"""
        if not addr1 or not addr2:
            return 0.0

        a1 = re.sub(r'[^가-힣0-9]', '', addr1)
        a2 = re.sub(r'[^가-힣0-9]', '', addr2)

        if not a1 or not a2:
            return 0.0

        len_ratio = min(len(a1), len(a2)) / max(len(a1), len(a2))

        if a1 in a2 or a2 in a1:
            return 0.95 * len_ratio

        return SequenceMatcher(None, a1, a2).ratio()

    def _coordinate_proximity(self, dist_m: float) -> float:
        """좌표 근접도 계산 (0~1)"""
        if dist_m <= 0:
            return 1.0
        if dist_m >= self.matching_radius_m:
            return 0.0
        return 1.0 - (dist_m / self.matching_radius_m)

    def _extract_branch_info(self, name: str) -> tuple[str, str]:
        """브랜드명과 지점명 분리 (수정: 식당/전문점 오분류 방지)"""
        normalized = self._normalize_name(name)
        if not normalized:
            return '', ''

        # 지점 접미사 (명시적 지점만)
        branch_suffixes = ['호점', '역점', '본점', '지점', '분점']

        for suffix in branch_suffixes:
            if normalized.endswith(suffix) and len(normalized) > len(suffix) + 2:
                branch = normalized[: -len(suffix)]
                # 브랜드는 지점명 앞부분 (최소 2글자)
                brand = branch[: max(2, len(branch) - len(suffix))] if branch else ''
                return brand, branch

        return normalized, ''

    def _is_branch_mismatch(self, name1: str, name2: str) -> bool:
        """체인지점 불일치 확인 (수정: 양쪽 다 지점일 때만 비교)"""
        brand1, branch1 = self._extract_branch_info(name1)
        brand2, branch2 = self._extract_branch_info(name2)

        # 양쪽 다 지점 정보가 없으면 mismatch 아님
        if not branch1 or not branch2:
            return False

        # 양쪽 다 지점일 때만 브랜드 비교
        if brand1 and brand2 and brand1 != brand2:
            return True

        return False

    def _merge_by_fuzzy_matching(self, records: list[CertRecord]) -> list[CertRecord]:
        """멀티 키 스코어 기반 매칭 (TouristInfo → Primary)"""
        certified_sources = {'safe_restaurant', 'low_sodium', 'model_restaurant', 'food_safety'}

        tourist = [r for r in records if r.source == 'tourist_info']
        primary = [r for r in records if r.source in certified_sources]
        general = [r for r in records if r.source == 'general_restaurant']

        if not tourist or not primary:
            logger.warning(
                'fuzzy_matching_skip',
                tourist_count=len(tourist),
                primary_count=len(primary),
            )
            return records

        use_numpy = HAS_NUMPY and np is not None and len(primary) > 100
        use_parallel = len(tourist) > 50

        if use_numpy:
            primary_coords = np.array(
                [
                    [p.lat, p.lng] if p.has_coordinate() else [float('nan'), float('nan')]
                    for p in primary
                ]
            )
            logger.info(
                'fuzzy_matching_optimization_enabled',
                numpy=True,
                parallel=use_parallel,
                primary_count=len(primary),
                tourist_count=len(tourist),
            )
        else:
            primary_coords = None

        matched_count = 0
        high_confidence = 0
        medium_confidence = 0
        still_unmatched = []

        filtered_by_low_similarity = 0
        filtered_by_low_score = 0
        sample_debug_logs = []

        def match_one_tourist(t: CertRecord):
            if not t.has_coordinate():
                return None, 0.0, 0.0, 0.0, float('inf')

            best_match = None
            best_score = 0.0
            best_dist = float('inf')
            best_name_sim = 0.0
            best_addr_sim = 0.0

            if use_numpy and np is not None and primary_coords is not None:
                t_coord = np.array([t.lat, t.lng])
                diffs = primary_coords - t_coord

                lat_factor = 111000
                lng_factor = 111000 * float(np.cos(np.radians(t.lat)))
                distances = np.sqrt(
                    (diffs[:, 0] * lat_factor) ** 2 + (diffs[:, 1] * lng_factor) ** 2
                )

                valid_mask = distances < self.matching_radius_m
                if not np.any(valid_mask):
                    return None, 0.0, 0.0, 0.0, float('inf')

                candidate_indices = np.where(valid_mask)[0]
            else:
                candidate_indices = range(len(primary))
                distances = None

            for idx in candidate_indices:
                p = primary[idx]

                if distances is not None:
                    dist = float(distances[idx])
                elif p.has_coordinate():
                    dist = float('inf')
                    if t.lat is not None and p.lat is not None:
                        dist = haversine(t.lat, t.lng, p.lat, p.lng)
                else:
                    dist = float('inf')

                name_sim = self._name_similarity(t.raw_name, p.raw_name)
                addr_sim = self._address_similarity(t.raw_address, p.raw_address)

                if name_sim < 0.3 and addr_sim < 0.3:
                    continue

                coord_prox = self._coordinate_proximity(dist)
                score = name_sim * 0.5 + addr_sim * 0.3 + coord_prox * 0.2

                if score > best_score:
                    best_score = score
                    best_match = p
                    best_dist = dist
                    best_name_sim = name_sim
                    best_addr_sim = addr_sim

            return best_match, best_score, best_name_sim, best_addr_sim, best_dist

        if use_parallel:
            with ThreadPoolExecutor(max_workers=8) as executor:
                results = list(executor.map(match_one_tourist, tourist))
        else:
            results = [match_one_tourist(t) for t in tourist]

        for t, (best_match, best_score, best_name_sim, best_addr_sim, best_dist) in zip(
            tourist, results, strict=False
        ):
            if best_match and best_score >= 0.6:
                self._merge_tourist_info(best_match, t)
                matched_count += 1

                if best_score >= 0.8:
                    high_confidence += 1
                else:
                    medium_confidence += 1

                logger.info(
                    'fuzzy_match_found',
                    tourist=t.raw_name,
                    primary=best_match.raw_name,
                    score=round(best_score, 3),
                    name_sim=round(best_name_sim, 3),
                    addr_sim=round(best_addr_sim, 3),
                    distance_m=round(best_dist, 1),
                )
            else:
                still_unmatched.append(t)
                filtered_by_low_score += 1

                if len(sample_debug_logs) < 5:
                    sample_debug_logs.append(
                        {
                            'tourist': t.raw_name,
                            'tourist_addr': (t.raw_address or '')[:40],
                            'best_primary': best_match.raw_name if best_match else '(없음)',
                            'best_primary_addr': (best_match.raw_address or '')[:40]
                            if best_match
                            else '',
                            'best_score': round(best_score, 3),
                            'best_name_sim': round(best_name_sim, 3),
                            'best_addr_sim': round(best_addr_sim, 3),
                            'distance_m': round(best_dist, 1)
                            if best_dist != float('inf')
                            else None,
                        }
                    )

        logger.info(
            'fuzzy_matching_summary',
            tourist_count=len(tourist),
            primary_count=len(primary),
            matched=matched_count,
            high_confidence=high_confidence,
            medium_confidence=medium_confidence,
            unmatched=len(still_unmatched),
            filtered_by_low_similarity=filtered_by_low_similarity,
            filtered_by_low_score=filtered_by_low_score,
        )

        if sample_debug_logs:
            logger.info(
                'fuzzy_matching_failed_samples',
                samples=sample_debug_logs,
            )

        final = primary + general

        if still_unmatched:
            for t in still_unmatched:
                if 'tourist_info' not in t.certs:
                    t.certs.append('tourist_info')
                final.append(t)

            logger.info(
                'tourist_info_kept_as_independent',
                count=len(still_unmatched),
            )

        return final

    def _merge_by_general_status(
        self, records: list[CertRecord]
    ) -> tuple[list[CertRecord], list[dict]]:
        """일반음식점 상태 정보 매칭 (오탐지 방지 강화 + 거리 필터 + 사례 수집)

        🆕 개선 사항 (v3):
        1. 조건 A/C 거리 필터 적용 시 사례 수집 (품질 감사용)
        2. filtered_cases 최대 50건까지 수집
        3. (merged_records, filtered_cases) 튜플 반환
        """
        from ..domain.address import norm_name

        certified_sources = {
            'safe_restaurant',
            'low_sodium',
            'model_restaurant',
            'food_safety',
            'tourist_info',
        }

        primary = [r for r in records if r.source in certified_sources]
        general = [r for r in records if r.source == 'general_restaurant']

        # 🆕 오탐지 차단 사례 수집용
        filtered_cases: list[dict] = []

        if not general:
            logger.info('general_status_matching_skip_no_general')
            return records, filtered_cases

        general_index: dict[str, list[CertRecord]] = {}
        for g in general:
            key = f"{g.province or ''}|{g.municipality or ''}|{g.emd or ''}"
            if key not in general_index:
                general_index[key] = []
            general_index[key].append(g)

        logger.info(
            'general_status_matching_start',
            primary_count=len(primary),
            general_count=len(general),
            index_keys=len(general_index),
        )

        matched_count = 0
        active_updated = 0
        hygiene_updated = 0
        coord_matched = 0
        phone_matched = 0
        branch_mismatch_count = 0
        distance_filtered_count = 0

        for p in primary:
            key = f"{p.province or ''}|{p.municipality or ''}|{p.emd or ''}"
            candidates = general_index.get(key, [])

            p_norm = norm_name(p.raw_name)

            best_match = None
            best_score = 0.0
            best_name_sim = 0.0
            best_addr_sim = 0.0
            best_dist = float('inf')
            match_reason = ''

            for g in candidates:
                g_norm = norm_name(g.raw_name)

                # 포함 관계 검증
                if (
                    p_norm
                    and g_norm
                    and p_norm != g_norm
                    and (p_norm in g_norm or g_norm in p_norm)
                ):
                    continue

                # 체인지점 불일치 확인
                if self._is_branch_mismatch(p.raw_name, g.raw_name):
                    branch_mismatch_count += 1
                    continue

                # 거리 계산
                dist = float('inf')
                if (
                    p.has_coordinate()
                    and g.has_coordinate()
                    and (
                        p.lat is not None
                        and p.lng is not None
                        and g.lat is not None
                        and g.lng is not None
                    )
                ):
                    dist = haversine(p.lat, p.lng, g.lat, g.lng)

                # 조건 D: 전화번호 완전 일치
                if p.phone and g.phone:
                    p_phone = re.sub(r'\D', '', p.phone)
                    g_phone = re.sub(r'\D', '', g.phone)
                    if p_phone == g_phone and len(p_phone) >= 9:
                        best_match = g
                        best_score = 1.0
                        best_name_sim = 1.0
                        best_addr_sim = 1.0
                        best_dist = dist if dist != float('inf') else 0.0
                        match_reason = 'phone_exact'
                        phone_matched += 1
                        break

                name_sim = self._name_similarity(p.raw_name, g.raw_name)
                addr_sim = self._address_similarity(p.raw_address, g.raw_address)

                matched = False
                reason = ''
                score = 0.0

                # 🆕 조건 A 강화: 이름 0.75+ AND 주소 0.65+ AND 거리 500m 이내
                if name_sim >= 0.75 and addr_sim >= 0.65:
                    if dist <= self.NAME_ADDR_MAX_DISTANCE_M:
                        matched = True
                        reason = 'name_addr'
                        score = name_sim * 0.6 + addr_sim * 0.4
                    else:
                        distance_filtered_count += 1
                        # 🆕 오탐지 차단 사례 수집
                        if len(filtered_cases) < self.MAX_FILTERED_CASES:
                            filtered_cases.append(
                                {
                                    'primary_name': p.raw_name,
                                    'primary_addr': (p.raw_address or '')[:60],
                                    'general_name': g.raw_name,
                                    'general_addr': (g.raw_address or '')[:60],
                                    'distance_m': round(dist, 1),
                                    'name_sim': round(name_sim, 3),
                                    'addr_sim': round(addr_sim, 3),
                                    'filter_type': 'name_addr',
                                }
                            )
                        logger.debug(
                            'distance_filtered_name_addr',
                            primary=p.raw_name[:20],
                            general=g.raw_name[:20],
                            distance_m=round(dist, 1),
                            name_sim=round(name_sim, 3),
                            addr_sim=round(addr_sim, 3),
                        )

                # 조건 B: 이름 0.6+ AND 거리 150m 이내
                elif name_sim >= 0.6 and dist <= 150:
                    matched = True
                    reason = 'name_coord'
                    score = name_sim * 0.5 + (1.0 - dist / 150) * 0.5
                    if matched:
                        coord_matched += 1

                # 🆕 조건 C 강화: 이름 0.9+ AND 거리 500m 이내
                elif name_sim >= 0.9:
                    if dist <= self.NAME_ONLY_MAX_DISTANCE_M:
                        matched = True
                        reason = 'name_only'
                        score = name_sim
                    else:
                        distance_filtered_count += 1
                        # 🆕 오탐지 차단 사례 수집
                        if len(filtered_cases) < self.MAX_FILTERED_CASES:
                            filtered_cases.append(
                                {
                                    'primary_name': p.raw_name,
                                    'primary_addr': (p.raw_address or '')[:60],
                                    'general_name': g.raw_name,
                                    'general_addr': (g.raw_address or '')[:60],
                                    'distance_m': round(dist, 1),
                                    'name_sim': round(name_sim, 3),
                                    'addr_sim': None,
                                    'filter_type': 'name_only',
                                }
                            )
                        logger.debug(
                            'distance_filtered_name_only',
                            primary=p.raw_name[:20],
                            general=g.raw_name[:20],
                            distance_m=round(dist, 1),
                            name_sim=round(name_sim, 3),
                        )

                if matched and score > best_score:
                    best_score = score
                    best_match = g
                    best_name_sim = name_sim
                    best_addr_sim = addr_sim
                    best_dist = dist
                    match_reason = reason

            if best_match:
                matched_count += 1

                changes = self._detect_changes(p, best_match)
                if any(changes.values()):
                    p.store_name_quality = 'needs_verify'
                    p.name_changed = changes['name_changed']
                    p.address_changed = changes['address_changed']
                    p.phone_changed = changes['phone_changed']
                    p.last_verified_source = best_match.source
                    p.last_verified_at = datetime.now(UTC)

                    logger.warning(
                        'record_change_detected',
                        dedup_key=p.dedup_key,
                        changes=changes,
                        existing_name=p.raw_name[:20],
                        new_name=best_match.raw_name[:20],
                    )

                if hasattr(best_match, 'is_active') and not best_match.is_active and p.is_active:
                    p.is_active = False
                    p.closed_at = best_match.closed_at
                    active_updated += 1

                if (
                    hasattr(best_match, 'hygiene_grade')
                    and best_match.hygiene_grade
                    and not p.hygiene_grade
                ):
                    p.hygiene_grade = best_match.hygiene_grade
                    grade_cert = f'hygiene_grade_{best_match.hygiene_grade}'
                    if grade_cert not in p.certs:
                        p.certs.append(grade_cert)
                    hygiene_updated += 1

                if not p.phone and best_match.phone:
                    p.phone = best_match.phone

                if not p.biz_type and best_match.biz_type:
                    p.biz_type = best_match.biz_type

                logger.info(
                    'general_status_matched',
                    primary=p.raw_name[:20],
                    general=best_match.raw_name[:20],
                    reason=match_reason,
                    name_sim=round(best_name_sim, 3),
                    addr_sim=round(best_addr_sim, 3),
                    distance_m=round(best_dist, 1) if best_dist != float('inf') else None,
                    is_active=best_match.is_active,
                    hygiene_grade=best_match.hygiene_grade,
                )

        logger.info(
            'general_status_matching_complete',
            primary_count=len(primary),
            general_count=len(general),
            matched=matched_count,
            active_updated=active_updated,
            hygiene_updated=hygiene_updated,
            coord_matched=coord_matched,
            phone_matched=phone_matched,
            branch_mismatch=branch_mismatch_count,
            distance_filtered=distance_filtered_count,
            filtered_cases_collected=len(filtered_cases),  # 🆕
        )

        # 🆕 튜플 반환: (records, filtered_cases)
        return records, filtered_cases

    def _detect_changes(self, existing: CertRecord, new: CertRecord) -> dict[str, bool]:
        """두 레코드 간 변경 감지"""
        from ..domain.address import norm_addr, norm_name

        changes: dict[str, bool] = {
            'name_changed': False,
            'address_changed': False,
            'phone_changed': False,
        }

        if (
            existing.raw_name
            and new.raw_name
            and norm_name(existing.raw_name) != norm_name(new.raw_name)
        ):
            changes['name_changed'] = True

        if (
            existing.raw_address
            and new.raw_address
            and norm_addr(existing.raw_address) != norm_addr(new.raw_address)
        ):
            changes['address_changed'] = True

        if existing.phone and new.phone:
            p1 = re.sub(r'\D', '', existing.phone)
            p2 = re.sub(r'\D', '', new.phone)
            if p1 != p2:
                changes['phone_changed'] = True

        return changes

    def merge(self, records: list[CertRecord]) -> tuple[list[CertRecord], list[dict]]:
        """병합 수행 + 오탐지 차단 사례 반환

        Returns:
            (merged_records, filtered_cases)
        """
        logger.info(
            'merge_start',
            count=len(records),
            matching_radius_m=self.matching_radius_m,
        )

        merged = self._merge_by_dedup_key(records)
        merged = self._merge_by_fuzzy_matching(merged)
        merged, filtered_cases = self._merge_by_general_status(merged)

        return merged, filtered_cases

    def _merge_by_dedup_key(self, records: list[CertRecord]) -> list[CertRecord]:
        merged: dict[str, CertRecord] = {}

        for record in records:
            if not record.is_valid():
                continue

            if not record.dedup_key:
                record.dedup_key = generate_dedup_key(
                    raw_name=record.raw_name,
                    raw_address=record.raw_address,
                    phone=record.phone,
                    detail_address=record.lot_num or record.road_name,
                )

            if not record.dedup_key:
                continue

            key = record.dedup_key

            if key not in merged:
                if record.cert_type and record.cert_type not in record.certs:
                    record.certs.append(record.cert_type)

                self._preserve_own_coords(record)
                merged[key] = record
            else:
                existing = merged[key]
                self._merge_into(existing, record)

        result = list(merged.values())

        logger.info(
            'merge_by_dedup_key_complete',
            input_count=len(records),
            output_count=len(result),
            merged_count=len(records) - len(result),
        )

        return result

    def _merge_tourist_info(self, primary: CertRecord, tourist: CertRecord) -> None:
        if tourist.main_menu and not primary.main_menu:
            primary.main_menu = tourist.main_menu
            primary.main_menu_source = 'tourist_info'

        if tourist.menus:
            primary.menus = sorted(set(primary.menus + tourist.menus))
            primary.menus_source = 'tourist_info'

        if tourist.raw and isinstance(tourist.raw, dict):
            tourist_ext = tourist.raw.get('external_info', {})
            if tourist_ext.get('photos'):
                if primary.raw is None:
                    primary.raw = {}
                if not isinstance(primary.raw, dict):
                    primary.raw = {}
                primary.raw['tourist_photos'] = tourist_ext['photos']

            if tourist_ext.get('business_hours'):
                if primary.raw is None:
                    primary.raw = {}
                if not isinstance(primary.raw, dict):
                    primary.raw = {}
                primary.raw['tourist_business_hours'] = tourist_ext['business_hours']

    def _preserve_own_coords(self, record: CertRecord) -> None:
        if not record.has_coordinate():
            return

        if record.raw is None:
            record.raw = {}

        if not isinstance(record.raw, dict):
            return

        source = record.source

        if source == 'general_restaurant':
            record.raw['general_lat'] = record.lat
            record.raw['general_lng'] = record.lng
            record.raw['general_source'] = 'general_restaurant'

        elif source == 'tourist_info':
            record.raw['tourist_lat'] = record.lat
            record.raw['tourist_lng'] = record.lng
            record.raw['tourist_source'] = 'tourist_info'

        elif source == 'model_restaurant':
            record.raw['model_lat'] = record.lat
            record.raw['model_lng'] = record.lng
            record.raw['model_source'] = 'model_restaurant'

    def _merge_into(self, existing: CertRecord, new: CertRecord) -> None:
        changes = self._detect_changes(existing, new)
        if any(changes.values()):
            existing.store_name_quality = 'needs_verify'
            existing.name_changed = changes['name_changed']
            existing.address_changed = changes['address_changed']
            existing.phone_changed = changes['phone_changed']
            existing.last_verified_source = new.source
            existing.last_verified_at = datetime.now(UTC)

            logger.warning(
                'record_change_detected_in_merge',
                dedup_key=existing.dedup_key,
                changes=changes,
            )
        if new.cert_type and new.cert_type not in existing.certs:
            existing.certs.append(new.cert_type)

        if self._is_better_name(new.raw_name, existing.raw_name):
            existing.raw_name = new.raw_name

        if not existing.phone and new.phone:
            existing.phone = new.phone

        if not existing.biz_type and new.biz_type:
            existing.biz_type = new.biz_type

        self._merge_main_menu(existing, new)

        if new.menus:
            existing.menus = sorted(set(existing.menus + new.menus))
            if new.menus_source:
                existing.menus_source = new.menus_source

        if not existing.designated_at and new.designated_at:
            existing.designated_at = new.designated_at

        if not existing.has_coordinate() and new.has_coordinate():
            existing.lat = new.lat
            existing.lng = new.lng

        if not existing.province and new.province:
            existing.province = new.province
        if not existing.municipality and new.municipality:
            existing.municipality = new.municipality
        if not existing.emd and new.emd:
            existing.emd = new.emd

        if not existing.road_name and new.road_name:
            existing.road_name = new.road_name
        if not existing.lot_num and new.lot_num:
            existing.lot_num = new.lot_num

        if new.raw_address and len(new.raw_address) > len(existing.raw_address or ''):
            existing.raw_address = new.raw_address

        self._merge_cross_validation_coords(existing, new)
        self._merge_quality_score(existing, new)
        self._merge_tags(existing, new)
        self._merge_store_name_quality(existing, new)

    def _merge_cross_validation_coords(self, existing: CertRecord, new: CertRecord) -> None:
        if not new.has_coordinate():
            return

        if existing.raw is None:
            existing.raw = {}

        if not isinstance(existing.raw, dict):
            return

        source = new.source

        if source == 'general_restaurant':
            existing.raw['general_lat'] = new.lat
            existing.raw['general_lng'] = new.lng
            existing.raw['general_source'] = 'general_restaurant'

        elif source == 'tourist_info':
            existing.raw['tourist_lat'] = new.lat
            existing.raw['tourist_lng'] = new.lng
            existing.raw['tourist_source'] = 'tourist_info'

        elif source == 'model_restaurant':
            existing.raw['model_lat'] = new.lat
            existing.raw['model_lng'] = new.lng
            existing.raw['model_source'] = 'model_restaurant'

    def _merge_quality_score(self, existing: CertRecord, new: CertRecord) -> None:
        if new.quality_score is None:
            return

        if existing.quality_score is None:
            existing.quality_score = new.quality_score
            return

        if new.quality_score > existing.quality_score:
            existing.quality_score = new.quality_score

    def _merge_tags(self, existing: CertRecord, new: CertRecord) -> None:
        tag_fields = [
            'cuisine_tags',
            'nutrient_tags',
            'cooking_tags',
            'ingredient_tags',
            'regional_tags',
            'allergen_tags',
            'occasion_tags',
            'avoid_tags',
        ]

        for field in tag_fields:
            existing_tags = getattr(existing, field, None) or []
            new_tags = getattr(new, field, None) or []

            if new_tags:
                merged_tags = sorted(set(existing_tags + new_tags))
                setattr(existing, field, merged_tags)

    def _merge_store_name_quality(self, existing: CertRecord, new: CertRecord) -> None:
        if not new.store_name_quality:
            return

        if not existing.store_name_quality:
            existing.store_name_quality = new.store_name_quality
            return

        existing_priority = self.QUALITY_PRIORITY.get(existing.store_name_quality, 0)
        new_priority = self.QUALITY_PRIORITY.get(new.store_name_quality, 0)

        if new_priority > existing_priority:
            existing.store_name_quality = new.store_name_quality

    def _merge_main_menu(self, existing: CertRecord, new: CertRecord) -> None:
        if not new.main_menu:
            return

        if not existing.main_menu:
            existing.main_menu = new.main_menu
            existing.main_menu_source = new.main_menu_source
            return

        existing_priority = self.MENU_SOURCE_PRIORITY.get(existing.main_menu_source or '', 0)
        new_priority = self.MENU_SOURCE_PRIORITY.get(new.main_menu_source or '', 0)

        if new_priority > existing_priority:
            existing.main_menu = new.main_menu
            existing.main_menu_source = new.main_menu_source
        elif new_priority == existing_priority:
            if len(new.main_menu) > len(existing.main_menu):
                existing.main_menu = new.main_menu
                existing.main_menu_source = new.main_menu_source

    def _is_better_name(self, new_name: str, existing_name: str) -> bool:
        new_valid = self._normalizer.is_valid_name(new_name)
        existing_valid = self._normalizer.is_valid_name(existing_name)

        if new_valid and not existing_valid:
            return True
        if new_valid and existing_valid:
            return len(new_name) > len(existing_name)
        return False


def merge_records(records: list[CertRecord]) -> tuple[list[CertRecord], list[dict]]:
    """편의 함수 (하위 호환)"""
    merger = Merger()
    return merger.merge(records)
