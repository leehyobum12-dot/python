# Project structure

현재 프로젝트는 운영 안정성을 위해 기존 `src` 패키지 경로를 유지하면서, 논리적 구조를 아래처럼 명확하게 분리합니다.

```text
project/
├── app/                  # 애플리케이션 책임 경계 설명
├── flows/                # 자동 실행/오케스트레이션
├── tests/                # 검증 코드
├── data/                 # Bronze/Silver/Gold 산출물
│   ├── raw/
│   ├── silver/
│   ├── gold/
│   ├── cache/
│   ├── checkpoints/
│   ├── rejects/
│   └── models/
├── infra/                # DB/배포/운영 자산
│   └── supabase/
├── docs/                 # 프로젝트 문서
├── src/
│   └── bareun_pipeline/  # 실제 런타임 패키지 (호환 유지)
├── README.md
├── pyproject.toml
├── .github/
└── supabase/
```

핵심 원칙:

- 실제 Python 패키지 import는 `src/bareun_pipeline`을 유지
- 상위 폴더는 의도를 표현하는 구조적 레이어로 사용
- 운영 시점에 실제 경로는 `settings.py`에서 연결
- 새 구조는 추후 코드 이동이 필요할 때 자연스럽게 확장 가능