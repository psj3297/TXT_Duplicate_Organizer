"""Render measured results only; no extrapolated performance numbers."""
from collections import defaultdict
import json
from pathlib import Path
import statistics
import xml.etree.ElementTree as ET

ROOT=Path(__file__).resolve().parents[1];REPORT=ROOT/'reports'

def main():
    raw=[json.loads(line) for line in (REPORT/'benchmark_raw.jsonl').read_text(encoding='utf-8').splitlines()]
    rows=[r for r in raw if r['run'].startswith('release-') or r['run'].startswith('million-')]
    (REPORT/'benchmark_results.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2),encoding='utf-8')
    buckets=defaultdict(list)
    for r in rows:buckets[(r['files'],r['version'],r['run'].split('-')[-1])].append(r)
    def mean(n,v,phase,key='seconds'):
        return statistics.mean(x[key] for x in buckets[n,v,phase])
    def timing(n,v,phase):
        values=[x['seconds'] for x in buckets[n,v,phase]]
        if not values:return '미완료'
        return f'{statistics.mean(values):.3f} ± {statistics.stdev(values):.3f}' if len(values)>1 else f'{values[0]:.3f} (1회)'
    lines=['# 실제 성능 비교','',
    'Windows 11 Home 10.0.26300 / Python 3.13.3 / 논리 CPU 12개 / RAM 33,946,566,656 bytes / NTFS NVMe. v1은 제공 원본과 기본 ThreadPoolExecutor(이 환경 16개), v2는 읽기 미세 측정에서 선택한 8개 스레드이다. 두 버전 모두 TXT 모드로 같은 파일을 검사했다. v2의 바이트 검증·영구 DB 등 추가 안전 작업은 v1에 없다.','',
    '주 비교는 생성과 분리한 순차 프로세스로 실행했다. 1천·1만은 조건별 3회 평균 ± 표본 표준편차, 10만은 조건별 1회다. Windows 파일 캐시를 강제로 비우지 않았다. first는 앱 캐시가 비어 있다는 뜻이며 물리 디스크 cold 상태를 의미하지 않는다. 개발 중 도구 실행·시스템 백그라운드 부하까지 완전히 격리한 실험실 측정은 아니다. 초기 개발 측정은 원시 로그에만 보존하고 아래 평균에서는 제외했다.','',
    '데이터는 128~약 1 KiB 작은 파일이며 80%가 동일 바이트 쌍, 20%가 고유 내용이다. 서로 다른 권수를 부여했다. 바이트 길이에 맞춰 자른 한국어 UTF-8 중 일부는 끝 문자가 불완전하다. 이 데이터는 완전 바이트 중복 벤치마크이며 텍스트 정규화 정확도는 별도 정상 인코딩 회귀 테스트에서 검증했다. 모든 판정 유형을 대표하는 실사용 소설 성능으로 일반화하면 안 된다.','',
    '## 검사 시간 (초)','',
    '| 파일 수 | v1 최초 | v2 최초 | 최초 시간 개선율 | v1 재검사 | v2 캐시 재검사 | v1 1% 변경 | v2 1% 변경 |',
    '|---:|---:|---:|---:|---:|---:|---:|---:|']
    for n in sorted({r['files'] for r in rows}):
        delta=f'{(1-mean(n,"v2","first")/mean(n,"v1","first"))*100:.1f}%' if buckets[n,'v1','first'] and buckets[n,'v2','first'] else '미완료'
        lines.append('| '+ ' | '.join([f'{n:,}',timing(n,'v1','first'),timing(n,'v2','first'),delta,timing(n,'v1','warm'),timing(n,'v2','warm'),timing(n,'v1','modified'),timing(n,'v2','modified')])+' |')
    lines+=['','음수 개선율은 v2가 느렸음을 뜻한다. 이 데이터에서는 v2의 안전 검증과 SQLite 처리가 비용을 추가한다. v2 캐시 재검사는 v2 최초보다 빠르지만 v1보다 항상 빠른 것은 아니다. 1% 변경은 중복 정답이 달라지지 않도록 고유 파일의 마지막 바이트만 바꾼다. 크기가 유일해 어떤 후보에도 속하지 않는 변경 파일은 해시할 필요가 없다.','',
    '## CPU·메모리·프로세스 읽기','',
    '| 파일 수 | 버전/상태 | CPU 초 (평균) | peak working set MiB (평균) | 프로세스 읽기 MiB (평균) |',
    '|---:|---|---:|---:|---:|']
    for (n,v,phase),items in sorted(buckets.items()):
        if items:lines.append(f'| {n:,} | {v}/{phase} | {statistics.mean(r["cpu_seconds"] for r in items):.3f} | {statistics.mean(r["peak_rss_bytes"] for r in items)/1048576:.2f} | {statistics.mean(r["process_read_bytes"] for r in items)/1048576:.2f} |')
    lines+=['','프로세스 읽기 카운터는 데이터·SQLite·모듈 로드 등을 포함하며 실제 물리 디스크 I/O가 아니다. v2의 파일 내용 논리 읽기량은 benchmark_results.json에 따로 기록한다. SQLite로 메모리를 제한한 대가로 DB 읽기량이 증가했다. 물리 디스크 읽기량·장치별 이용률·ETW 추적은 미측정이다.','',
    '## 정답·캐시','']
    for n in sorted({r['files'] for r in rows}):
        subset=[r for r in rows if r['files']==n]
        correct=all(r['result'].get('exact_files')==r['expected_exact_files'] for r in subset)
        lines.append(f'- {n:,}개: 완료된 {len(subset)}회 모두 생성 정답의 완전 중복 파일 수와 일치: {correct}. 이는 이 생성 데이터의 일치이며 임의 사용자 데이터에 대한 정확도 100% 주장이 아니다.')
    if buckets[100000,'v2','warm']:
        first=mean(100000,'v2','first');warm=mean(100000,'v2','warm')
        ram1=mean(100000,'v1','first','peak_rss_bytes');ram2=mean(100000,'v2','first','peak_rss_bytes')
        lines.append(f'- 10만 개 v2 캐시 재검사 시간 감소: {(1-warm/first)*100:.1f}%; 최초 peak RAM 감소(v1 대비): {(1-ram2/ram1)*100:.1f}%.')
        for phase in ('warm','modified'):
            x=buckets[100000,'v2',phase][0]['result'];lines.append(f'- 10만 개 {phase}: 캐시 적중 {x["cache_hits"]:,}, 재계산 {x["cache_misses"]:,}, 내용 논리 읽기 {x["logical_read_bytes"]/1048576:.2f} MiB.')
    lines+=['','## 데이터 생성 시간','']
    for n in sorted({r['files'] for r in rows}):
        r=next(r for r in rows if r['files']==n);lines.append(f'- {n:,}개: {r["generation_seconds"]:.3f}초. 검사 시간에 포함하지 않았다.'+(' 중단 후 재개한 생성이므로 이 값은 첫 생성부터 완료까지의 벽시계 시간이며 중간 중단/대기 시간을 포함한다.' if r.get('generation_resumed') else ''))
    if (REPORT/'million_status.json').exists():
        status=json.loads((REPORT/'million_status.json').read_text());lines+=['','백만 파일 추가 시험:','', '```json',json.dumps(status,ensure_ascii=False,indent=2),'```']
        memory = REPORT/'million_memory.json'
        if memory.exists():
            peak = json.loads(memory.read_text())['observed_peak_working_set_bytes']/1048576
            lines += ['', f'v2 제한 시간 내 부분 실행 관측 피크는 {peak:.2f} MiB다. 마지막 로그에서 전체 해시 270,915개를 처리했다. 완료 결과와 캐시 재검사 측정은 없다.']
    else:lines+=['','백만 파일 시험은 아직 완료 결과가 없다. 완료/시간 제한 여부는 million_status.json을 확인한다.']
    lines+=['','## GUI 표시','', '| 전체 결과 행 | v1 전체 삽입 초 | v2 첫 300행 초 |','|---:|---:|---:|']
    gui=json.loads((REPORT/'gui_benchmark.json').read_text())
    for n in (1000,10000,100000):
        a=next(r for r in gui if r['version']=='v1' and r['total_rows']==n);b=next(r for r in gui if r['version']=='v2' and r['total_rows']==n)
        lines.append(f'| {n:,} | {a["seconds"]:.4f} | {b["seconds"]:.4f} |')
    lines+=['','실제 Tk 위젯으로 1회씩 측정했다. v2는 페이지 방식으로 작업량이 다르며 이 수치를 전체 결과 로딩 속도 배수로 해석하지 않는다. 이 표는 DB 질의·검색 시간을 제외한 삽입/레이아웃 측정이다.','', '## 부분 해시 기준','']
    micro=REPORT/'staged_microbenchmark.json'
    if micro.exists():
        data=json.loads(micro.read_text());lines+=['8개 스레드, 40개 파일, OS 캐시를 예열한 뒤 순서를 교차해 5회 측정했다. 부분 해시 후 중복 후보의 전체 해시까지 포함한 시간이다. 바이트 검증은 두 방식 공통이므로 이 미세 측정에서 제외했다.','', '| 파일 크기 | 쌍 중복 | 전체만 중앙값 초 | 부분→전체 중앙값 초 |','|---:|---|---:|---:|']
        for size in sorted({r['size'] for r in data}):
            for dup in (False,True):
                values=[statistics.median(r['seconds'] for r in data if r['size']==size and r['all_paired_duplicates']==dup and r['staged']==staged) for staged in (False,True)]
                lines.append(f'| {size:,} | {dup} | {values[0]:.5f} | {values[1]:.5f} |')
        lines+=['','기본은 1 MiB 미만에서 부분 해시를 생략한다. 부분 해시는 중복 후보가 대부분일 때 추가 읽기가 되며 모든 데이터에서 이득을 보장하지 않는다. HDD/SATA SSD는 미측정이다. microbenchmark.json의 스레드별 초기 측정은 배경 부하·순서 효과가 있어 보조자료로만 사용한다.']
    lines+=['','## EXE','']
    for name,label in [('legacy_release_check.json','원본 소스로 재구성한 v1 baseline'),('release_check.json','v2 최종')]:
        p=REPORT/name
        if p.exists():
            result=json.loads(p.read_text());runs=result['runs'];vals=[r['process_lifetime_seconds'] for r in runs]
            lines.append(f'- {label}: {result["bytes"]:,} bytes ({result["bytes"]/1048576:.2f} MiB), 3회 프로세스 실행→정상 종료 {statistics.mean(vals):.3f} ± {statistics.stdev(vals):.3f}초.')
            ready=[r['ready_seconds'] for r in runs];lines.append(f'  - Python 진입 후 Tk ready 계측: {statistics.mean(ready):.3f}초. 고정 0.7초 대기를 포함한다. 프로세스 수명에는 onefile 추출·준비·종료가 포함되고 v2에는 생성 데이터 검사/Dry-run도 포함되므로 순수 시작 시간과 구분한다.')
            windows=[r['window_detected_seconds'] for r in runs if r.get('window_detected_seconds') is not None]
            if windows:lines.append(f'  - 외부 프로세스에서 Win32 창 제목/자식 PID로 감지한 실행→창 생성: {statistics.mean(windows):.3f}초 (20ms polling, {len(windows)}회). 숨겨진 창 생성 기준이며 화면의 첫 프레임 지연과 같지는 않다.')
    if (REPORT/'PERFBENCH.md').exists():
        lines += ['', '## 독립 측정', '', 'PerfBench 중앙값, 편차, 개선·퇴보·변화 미미·판정 불가 분류는 [PERFBENCH.md](PERFBENCH.md)에 있다. 기존 내부 측정의 원본 수치는 유지했다.']
    (REPORT/'PERFORMANCE.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    tree=ET.parse(REPORT/'tests_raw.xml');suites=list(tree.getroot().iter('testsuite'))
    summary={k:sum(int(s.get(k,0)) for s in suites) for k in ('tests','failures','errors','skipped')};summary['seconds']=sum(float(s.get('time',0)) for s in suites)
    (REPORT/'test_summary.json').write_text(json.dumps(summary,indent=2))
    print(json.dumps(summary))

if __name__=='__main__':main()
