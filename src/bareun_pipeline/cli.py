"""
CLI 엔트리포인트 (Click 기반)
===============================
- bronze-collect: Bronze Layer 수집
- silver-process: Silver Layer 정제 (SSOT 오케스트레이터 위임)
- gold-export: Gold Layer 내보내기 (SSOT 오케스트레이터 위임)
- quota-status: 쿼터 사용 현황
- reset-checkpoint: 체크포인트 초기화

수정 사항 (v2.0):
- silver/gold 로직을 pipeline.py의 SSOT 함수로 위임 (중복 제거)
- merge_records 튜플 반환 시그니처 대응
- gold.supabase_loader -> gold.repository 경로 수정
"""

from __future__ import annotations

import gzip
import json
import logging
import sys
from pathlib import Path

import click

from .domain.record import CertRecord
from .gold.export import export_records
from .gold.repository import load_to_supabase  # ✅ 경로 수정
from .gold.transform import transform_records
from .observability.logging import get_logger, setup_logging
from .settings import get_settings
from .silver.pipeline import process_silver  # ✅ SSOT 오케스트레이터


def _get_settings_for_command(ctx: click.Context) -> object:
    settings = ctx.obj.get('settings')
    if settings is None:
        settings = get_settings()
        ctx.obj['settings'] = settings
    return settings


# ─── 소스별 원본 필드 매핑 (Bronze 원본 → CertRecord) ───
_SOURCE_FIELDS: dict[str, dict[str, list[str]]] = {
    'safe_restaurant': {'name': ['RELAX_RSTRNT_NM'], 'address': ['RELAX_ADD1']},
    'low_sodium': {'name': ['BSSH_NM'], 'address': ['SITE_ADDR']},
    'food_safety': {
        'name': ['BSSH_NM', 'UPSO_NM'],
        'address': ['ADDR', 'SITE_ADDR', 'RDNMADR', 'ROAD_NM_ADDR'],
    },
    'general_restaurant': {'name': ['BPLC_NM'], 'address': ['ROAD_NM_ADDR', 'LOTNO_ADDR']},
    'tourist_info': {'name': ['title'], 'address': ['addr']},
}


def _extract_field(row: dict, source: str, field: str) -> str:
    for key in _SOURCE_FIELDS.get(source, {}).get(field, []):
        val = row.get(key)
        if val and str(val).strip():
            return str(val).strip()
    return ''


def _load_latest_raw_records(province: str | None = None) -> list[CertRecord]:
    settings = get_settings()
    raw_root = Path(settings.raw_dir)
    if not raw_root.exists():
        return []

    records: list[CertRecord] = []
    for raw_dir in sorted(raw_root.iterdir()):
        if not raw_dir.is_dir():
            continue
        source_name = raw_dir.name
        for file_path in sorted(raw_dir.glob('*.jsonl*')):
            if province and province not in file_path.name:
                continue
            try:
                opener = gzip.open if file_path.suffix == '.gz' else open
                with opener(file_path, 'rt', encoding='utf-8') as fh:
                    for line in fh:
                        if not line.strip():
                            continue
                        try:
                            row = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        if not isinstance(row, dict):
                            continue

                        # ✅ 소스별 원시 필드명 먼저 확인 → 범용 필드명 폴백
                        name = (
                            _extract_field(row, source_name, 'name')
                            or row.get('raw_name')
                            or row.get('name')
                            or ''
                        )
                        address = (
                            _extract_field(row, source_name, 'address')
                            or row.get('raw_address')
                            or row.get('address')
                            or ''
                        )
                        if not name or not address:
                            continue

                        records.append(
                            CertRecord(
                                source=row.get('source') or source_name,
                                cert_type=row.get('cert_type') or source_name,
                                raw_name=name,
                                raw_address=address,
                                province=row.get('province'),
                                municipality=row.get('municipality'),
                                emd=row.get('emd'),
                                road_name=row.get('road_name') or row.get('address_road'),
                                lot_num=row.get('lot_num') or row.get('address_lotnum'),
                                phone=row.get('phone'),
                                biz_type=row.get('biz_type'),
                                main_menu=row.get('main_menu'),
                                main_menu_source=row.get('main_menu_source') or 'public_api',
                                menus=row.get('menus') or [],
                                menus_source=row.get('menus_source'),
                                certs=row.get('certs') or [],
                                designated_at=row.get('designated_at'),
                                data_source=row.get('data_source') or source_name,
                                raw=row,
                                lat=row.get('lat'),
                                lng=row.get('lng'),
                                is_active=row.get('is_active', True),
                            )
                        )
            except OSError:
                continue
    return records


@click.group()
@click.option('--log-level', default='INFO', help='로그 레벨 (DEBUG/INFO/WARNING/ERROR)')
@click.option('--log-json/--log-console', default=True, help='JSON 포맷 로그 출력')
@click.pass_context
def cli(ctx: click.Context, log_level: str, log_json: bool) -> None:
    """바른인증식당 데이터 파이프라인 CLI"""
    ctx.ensure_object(dict)
    level = getattr(logging, log_level.upper(), logging.INFO)
    setup_logging(level=level, json_output=log_json)
    ctx.obj['settings'] = None


@cli.command()
@click.option('--province', '-p', default=None, help='시도명 (없으면 전국)')
@click.option('--force', '-f', is_flag=True, help='체크포인트 무시하고 강제 수집')
@click.pass_context
def bronze_collect(ctx: click.Context, province: str | None, force: bool) -> None:
    """Bronze Layer: 공공데이터 수집"""
    from .bronze.collect import BronzeCollector

    logger = get_logger(__name__)
    settings = _get_settings_for_command(ctx)
    settings.ensure_directories()

    collector = BronzeCollector()

    if province:
        result = collector.collect_province(province, force=force)
        logger.info('bronze_collect_complete', result=result)
        click.echo(f'Bronze 수집 완료: {province} ({result["total_records"]} records)')
    else:
        result = collector.collect_nationwide(force=force)
        logger.info('bronze_collect_complete', result=result)
        click.echo(f'Bronze 전국 수집 완료: {result["total_records"]} records')


@cli.command()
@click.option('--province', '-p', default=None, help='시도명 (없으면 전국)')
@click.option('--skip-enrich', is_flag=True, help='외부 API 보강 생략 (지오코딩/메뉴/가게정보)')
@click.pass_context
def silver_process(ctx: click.Context, province: str | None, skip_enrich: bool) -> None:
    """Silver Layer: 데이터 정제 (SSOT 오케스트레이터 위임)"""
    settings = _get_settings_for_command(ctx)
    settings.ensure_secure_dedup_salt()

    records = _load_latest_raw_records(province)
    if not records:
        click.echo('Silver 처리 대상이 없습니다. 먼저 Bronze 수집을 실행하세요.')
        return

    processed, filtered_cases = process_silver(records, skip_enrich=skip_enrich)

    click.echo(f'Silver 처리 완료: {len(processed)} records (오탐지 차단: {len(filtered_cases)}건)')


@cli.command()
@click.option('--province', '-p', default=None, help='시도명 (없으면 전국)')
@click.pass_context
def gold_export(ctx: click.Context, province: str | None) -> None:
    """Gold Layer: 데이터 변환 및 내보내기 (SSOT 오케스트레이터 위임)"""
    settings = _get_settings_for_command(ctx)
    settings.ensure_secure_dedup_salt()

    records = _load_latest_raw_records(province)
    if not records:
        click.echo('Gold 내보내기 대상이 없습니다. 먼저 Bronze 수집을 실행하세요.')
        return

    # ✅ Silver 오케스트레이터 위임
    processed, _ = process_silver(records)

    # Gold 변환 및 내보내기
    gold_records = transform_records(processed)
    export_result = export_records(gold_records)

    # ✅ 수정된 import 경로로 Supabase 적재
    if settings.supabase_url and settings.supabase_service_role_key:
        loaded_count = load_to_supabase(gold_records)
        click.echo(
            f'Gold export 완료: {len(gold_records)} records, '
            f'export={export_result["count"]}, loaded={loaded_count}'
        )
        return

    click.echo(f'Gold export 완료: {len(gold_records)} records, export={export_result["count"]}')


@cli.command()
def quota_status() -> None:
    """쿼터 사용 현황 출력"""
    from .observability.quota import QuotaManager

    qm = QuotaManager.get_instance()
    click.echo(f'쿼터 사용 현황: {qm.summary()}')


@cli.command()
@click.option('--province', '-p', required=True, help='시도명')
def reset_checkpoint(province: str) -> None:
    """체크포인트 초기화 (재수집용)"""
    from .io.checkpoint import CheckpointManager

    settings = get_settings()
    cp = CheckpointManager(settings.checkpoint_dir)
    cp.reset(province)
    click.echo(f'{province} 체크포인트 초기화 완료')


@cli.command()
def reset_all_checkpoints() -> None:
    """모든 체크포인트 초기화"""
    from .io.checkpoint import CheckpointManager

    settings = get_settings()
    cp = CheckpointManager(settings.checkpoint_dir)
    cp.reset_all()
    click.echo('모든 체크포인트 초기화 완료')


def main() -> None:
    """CLI 진입점"""
    try:
        if hasattr(sys.stdout, 'reconfigure'):
            sys.stdout.reconfigure(encoding='utf-8')
        if hasattr(sys.stderr, 'reconfigure'):
            sys.stderr.reconfigure(encoding='utf-8')
    except Exception:  # noqa: S110 — 콘솔 인코딩 재설정 실패는 무시 (구형 터미널)
        pass
    cli(obj={})


if __name__ == '__main__':
    main()
