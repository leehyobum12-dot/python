# Application layer

이 프로젝트의 실제 애플리케이션 코드와 런타임 라이브러리는 현재 Python 패키지 호환성을 위해 `src/bareun_pipeline` 아래에 유지합니다.

논리적 구조는 아래와 같이 정리합니다:

- `app/`: 앱/런타임 코드의 책임 경계 설명
- `flows/`: 자동 실행/오케스트레이션
- `tests/`: 검증 코드
- `data/`: Bronze/Silver/Gold 런타임 산출물
- `infra/`: DB, 스키마, 배포 관련 자산
- `docs/`: 프로젝트 문서

이 방식으로 실행 경로는 유지하면서도 프로젝트의 의도를 명확하게 드러냅니다.
