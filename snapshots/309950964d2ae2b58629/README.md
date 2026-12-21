# TXT 파일 중복 정리기 Pro v2.0.2

v2.0.2는 직접 비교 그룹을 유지하며 관계 저장·검색·표 갱신을 최적화합니다. v2.0.1 캐시는 첫 실행 시 관계 테이블만 트랜잭션으로 변환하고 기존 해시와 선택을 재사용합니다. **개발 환경 폴더 제외**를 켜면 `.venv`, `venv`, `.git`, `site-packages`, `node_modules`, `build`, `dist` 하위 폴더를 건너뜁니다. Onefile 빌드에는 Rust MSVC 툴체인과 Windows C++ Build Tools가 필요합니다. 실행 PC에는 Rust가 필요하지 않습니다. [v2.0.2 성능 보고서](reports/V202_PERFORMANCE.md)

Windows 11 / Python 3.13 / Tkinter. 기존 `TXT파일중복정리기.py`는 그대로 보존하며 프로그램은 `TXT_Duplicate_Organizer_v2.py`에서 시작합니다. 배포물은 날짜별 `dist-v2` 폴더의 **TXT_Duplicate_Organizer_v2.0.2.exe** 하나입니다.

## 사용

1. EXE 실행 → 폴더 추가 → TXT 소설 / 모든 파일 / 지정 확장자 선택.
2. 자동 스레드(0)는 해당 폴더에서 1·2·4·8개 스레드의 읽기 성능을 3회 측정해 선택하고 설정에 저장합니다. HDD/SSD/NVMe 선택은 별도 실측 프로필 구분입니다. 장치 이름만으로 고정 스레드 수를 정하지 않습니다. 수동 설정은 1~32개입니다.
3. 검사 시작. 단계 진행률, 경과, 단계 예상 시간, 처리량, 캐시 적중률을 확인합니다. 탐색 중 전체 파일 수/ETA는 미정입니다. 일시정지·재개·취소를 지원합니다. 취소 후 재검사는 새로 탐색하되 완료된 해시 캐시를 재사용합니다.
4. **완전 동일만 자동 선택**됩니다. 정규화 내용 동일·표본 내용 유사·파일명 유사는 직접 미리보기로 확인하세요. 이름 유사도 점수는 같은 작품일 확률이 아닙니다.
5. Dry-run으로 삭제 계획의 상태/내용/보존 파일을 검증하고 휴지통 이동을 실행합니다. 필터에 숨겨진 선택도 확인 대화상자에 표시됩니다. 모든 관련 그룹에서 최소 한 파일을 남겨야 합니다. 그룹 전체를 선택하면 실행이 차단됩니다.
6. 삭제 이력/복구에서 Windows 휴지통을 열어 원래 위치와 이름을 확인하고 복원합니다. 앱이 자체 복구본을 만들어 덮어쓰지 않습니다. 휴지통을 비운 뒤의 복구는 지원하지 않습니다.

검색은 같은 그룹을 함께 표시합니다. 표는 한 페이지 300행이며 헤더로 정렬합니다. 파일이 여러 관계에 속하면 여러 행에 나타나지만 선택은 파일 경로별 한 번입니다. 페이지 선택 버튼은 현재 300행에 적용하며 완전 중복 자동 선택은 전체 결과에 적용합니다. CSV/JSON은 현재 페이지가 아닌 전체 결과를 내보냅니다. CSV 수식 시작 문자는 안전하게 이스케이프합니다.

## 검사와 데이터 안전성

- 크기 → 큰 파일의 앞/중간/뒤 부분 SHA-256 → 전체 SHA-256 → 전체 바이트 검증.
- 소형 파일은 부분 해시 단계를 생략합니다. 해시 충돌이 발생해도 바이트가 다르면 완전 동일 그룹을 만들지 않습니다.
- TXT 모드는 UTF-8/BOM, UTF-16 BOM 및 NUL 위치 힌트, CP949를 엄격히 디코딩합니다. 인코딩·줄바꿈만 정규화하고 공백이나 문장은 제거하지 않습니다. 후보가 없는 회차는 불필요한 디코딩을 생략합니다.
- 회차/권/부/화/편 단위와 외전·개정판·합본을 구별합니다. 유사 관계를 연쇄로 합치지 않습니다.
- 심볼릭 링크·junction/reparse 파일은 따라가지 않으며 동일 파일 ID의 하드 링크는 한 번만 검사합니다. 빈 파일은 동일 바이트로 처리합니다.
- 휴지통 이동은 Windows modern IFileOperation 경로만 사용합니다. 네트워크/이동식 드라이브 삭제는 차단하고 실패 시 영구 삭제로 전환하지 않습니다.
- Windows가 휴지통 플래그 없이 삭제를 요청하면 COM 콜백에서 실패 HRESULT를 발생시켜 작업을 취소합니다. 복구 가능한 휴지통 항목도 확인합니다.
- 삭제 전 전체 해시를 새로 읽고, 완전 동일은 보존 파일과 다시 전체 바이트를 비교합니다. 취소되거나 완료되지 않은 검사의 결과로 삭제할 수 없습니다.

## 로컬 데이터

기본 저장 위치는 `%LOCALAPPDATA%\TXT_Duplicate_Organizer_v2`입니다. `TXT_ORGANIZER_DATA` 환경 변수로 테스트용 위치를 지정할 수 있습니다. `cache.db`(SQLite WAL), `settings.json`, `deletion_history.jsonl`을 저장합니다. 파일 경로와 텍스트 앞뒤 표본을 포함할 수 있으므로 개인 데이터로 취급하세요. 앱은 네트워크 통신을 하지 않습니다.

캐시는 크기·나노초 수정/생성 시각·장치/파일 ID·경로가 일치할 때만 재사용하고, 완전 동일 바이트 검증은 캐시 적중 여부와 관계없이 수행합니다. 이동한 경로는 안전하게 재해시하며 완료 검사에서 삭제/미탐색 항목을 정리합니다. 다른 폴더로 검사 범위를 바꾸면 이전 범위의 캐시는 제거됩니다. 손상된 캐시는 `.corrupt-*`로 격리합니다. 초기화 버튼은 캐시만 지우고 결과·삭제 이력은 보존합니다. 동일 데이터 폴더에 두 앱이 동시에 실행되지 않도록 잠금을 사용합니다.

## 개발·빌드

```powershell
python -m venv .venv-v2
.\.venv-v2\Scripts\python.exe -m pip install -r requirements-build.txt -r requirements-test.txt
.\.venv-v2\Scripts\python.exe -m pytest tests -q
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\build.ps1
```

ExecutionPolicy 옵션은 해당 PowerShell 프로세스에만 적용됩니다. 사용자 시스템 정책은 변경하지 않습니다. 빌드는 날짜별 새 디렉터리에 생성되며 이전 EXE를 덮어쓰지 않습니다. 의존성 버전을 고정했으나 타임스탬프·툴체인 차이까지 포함한 바이트 단위 동일 빌드는 보장하지 않습니다. 설치·테스트 라이브러리 pytest/psutil은 EXE에 포함하지 않습니다. Tcl/Tk, SQLite, pywin32 및 Send2Trash를 포함합니다.

```powershell
.\.venv-v2\Scripts\python.exe tools\benchmark.py --count 10000 --version v1
.\.venv-v2\Scripts\python.exe tools\benchmark.py --count 10000 --version v2 --workers 8
.\.venv-v2\Scripts\python.exe tools\final_benchmark.py
.\.venv-v2\Scripts\python.exe tools\recycle_roundtrip.py
.\.venv-v2\Scripts\python.exe tools\release_check.py <빌드된_EXE_경로>
```

벤치마크·삭제 테스트는 프로젝트의 `.bench-*`/`.test-*` 생성 파일만 사용합니다. 원본 해시 manifest와 경로를 포함하는 원시 로그, 캐시·개인 설정·대규모 테스트 데이터·EXE는 Git에서 제외합니다. 분석/설계/검증/성능/제약 보고서는 `reports`에 있습니다.

빌드 옵션은 [PyInstaller 공식 사용 문서](https://pyinstaller.org/en/stable/usage.html), 휴지통 백엔드는 [Send2Trash 소스](https://github.com/arsenetar/send2trash)를 참고했습니다.
