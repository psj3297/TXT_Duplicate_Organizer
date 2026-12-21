# 검증 결과

Windows 11 Home 10.0.26300, Python 3.13.3, Tcl/Tk 8.6.15, 로컬 NTFS/NVMe에서 실행했다. 테스트는 `.test-*` 및 `.bench-*`의 자동 생성 파일만 사용했다. 기존 사용자 소설이나 개인 파일을 삭제·복구하지 않았다.

## 자동 회귀 테스트

최종 pytest **40개 통과, 실패 0, 오류 0, 건너뜀 0**. 실행 시간은 `test_summary.json`에 기록했다. 테스트 원시 XML은 개인 로컬 경로를 포함하여 Git에서 제외한다.

| 검증 영역 | 실제 수행 내용 |
|---|---|
| 완전 중복 | 동일 바이트, 동일 크기 다른 내용, 빈 파일, 강제 해시 충돌 |
| 이름/판본 | 동일 이름 다른 내용, 권·화 차이, 외전·개정판·합본, A~B~C 연쇄 방지 |
| 텍스트 | UTF-8 BOM, UTF-16 BOM/LE/BE, CP949, CRLF/LF, 손상 인코딩 |
| 관계 | 완전 중복 구성원과 다른 파일의 유사 관계 유지, 전체가 동일한 클래스의 불필요 비교 생략 |
| 파일시스템 | 실제 Windows 공유 잠금으로 읽기 거부, hardlink, symlink, 한글 및 260자 초과 경로 |
| 대용량 | 16 MiB 파일 두 개의 실제 부분/전체 해시·바이트 비교, 2 TiB+1 byte 희소 파일의 탐색·SQLite 크기 저장 |
| 변경 | 검사 중 파일 변경, 삭제 대상 변경 및 mtime 복원, 보존 파일 변경 |
| 캐시 | 재실행 적중, 변경 무효화, 이동·삭제 정리, 손상 DB 격리 |
| 비정상 종료 | SQLite 트랜잭션 중 os._exit 후 롤백·캐시 재사용 |
| 제어 | 일시정지·재개, 취소, 취소 상태의 미완료 표시, 재검사 |
| 삭제 | Dry-run 무변경, 그룹 전체 선택 차단, 유사 후보 검토 요구, 휴지통 실패 시 파일 보존 |
| GUI | 실제 Tk 폴더 검사, 선택/자동 선택, 필터 숨김 수, 미리보기, CSV/JSON 내보내기, GUI Dry-run |
| 설정 | 손상 설정 복구, 원자적 저장, 파일명 길이 보존 규칙 |

희소 파일 테스트는 실제 2 TiB를 기록하거나 읽지 않는다. 이는 64-bit 파일 크기와 스트리밍 후보 처리의 일부 검증이지 2 TB 전체 볼륨 처리 성능 보장이 아니다.

## 실제 휴지통/복구

`tools/recycle_roundtrip.py`로 UUID가 붙은 생성 파일 두 개를 검사하고 하나를 Windows modern 휴지통 API로 이동했다. 휴지통 항목의 원래 디렉터리와 UUID를 확인해 해당 항목에만 복원 명령을 실행했고, 원래 경로의 전체 바이트가 일치함을 확인했다. `recycle_result.json`에 성공 결과가 있다. 초기 API 호출 오류는 파일을 보존한 채 실패했고 수정 후 왕복 검증을 통과했다.

## EXE

Windows COM 삭제 콜백에서 휴지통 플래그를 제거한 상황도 실제 IFileOperation 호출로 재현했다. COM 예외로 작업이 취소되고 생성 파일이 원래 위치에 남아 있음을 확인했다. 단순 정수 반환에 의존하지 않는 별도 콜백을 사용한다. [Windows PreDeleteItem 계약](https://learn.microsoft.com/en-us/windows/win32/api/shobjidl_core/nf-shobjidl_core-ifileoperationprogresssink-predeleteitem), [RecycleOnDelete 플래그](https://learn.microsoft.com/en-us/windows/win32/api/shobjidl_core/nf-shobjidl_core-ifileoperation-setoperationflags).

PyInstaller onefile/windowed, 관리자 권한 요구 없음, longPathAware manifest, UPX 미사용. `release_check.json`은 실제 EXE 3회 실행/정상 종료와 크기·SHA-256·시작 시간 기록이다. 최종 smoke test는 숨겨진 Tk 창뿐 아니라 묶인 엔진으로 생성된 UTF-8/CP949 파일을 검사하고 Dry-run 및 modern 휴지통 백엔드 import도 확인한다. 실행 이후 남은 프로세스 유무도 확인한다.

기존 v1 EXE는 제공되지 않았으므로 원본 소스를 수정 없이 import하는 `tools/legacy_entry.py`로 비교용 baseline EXE를 별도 빌드한다. 이는 사용자에게서 받은 기존 EXE의 측정값이 아니다.

## 측정 한계

실제 권한 ACL 변경 대신 Windows 공유 모드로 접근 불가를 재현했다. 비정상 종료는 DB 트랜잭션 중 프로세스 종료이며 전원 차단/장치 오류는 재현하지 않았다. USB/네트워크 휴지통, 다른 Windows PC/백신 정책, 악의적 동시 경로 교체, 모든 인코딩 모호성은 검증하지 않았다. 백만 파일 시험 결과는 성능 보고서와 million_status.json에 실제 완료/시간 제한 여부를 기록한다.

최종 배포 검증에서 원본 PY·EXE 418개 및 비교용 v1·최종 v2 EXE의 해시를 다시 확인했다. PerfBench 자체 테스트 14개와 자식 프로세스를 포함한 fixture가 통과했다. 100만 개 시험은 양쪽 모두 시간 제한으로 중단됐으며, 당시 프로세스가 남아 있지 않음을 재확인했다.
