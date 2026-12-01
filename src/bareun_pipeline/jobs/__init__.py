"""
Bareun Pipeline: Jobs Module
==============================
크론잡 및 백그라운드 작업 모음

- daily_sync: 일일 Delta Sync (CHNG_DT 기반)
- full_sync: 전체 재수집 (월 1회) - 추후 구현

사용법:
    from bareun_pipeline.jobs import run_daily_sync
    result = run_daily_sync(province='서울특별시', days_back=1)
"""

from .daily_sync import run_daily_sync

__all__ = ['run_daily_sync', 'run_menu_enrich']
