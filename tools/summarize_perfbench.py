"""Preserve PerfBench results without publishing local machine paths."""
import csv
import json
from pathlib import Path
import shutil
import statistics

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / 'reports'


def stats(values):
    if not values:
        return {'n': 0, 'median': None, 'stddev_sample': None}
    return {'n': len(values), 'median': statistics.median(values),
            'stddev_sample': statistics.stdev(values) if len(values) > 1 else None}


def comparison(name, unit, old, new):
    old, new = stats(old), stats(new)
    change = None
    if old['median'] not in (None, 0) and new['median'] is not None:
        change = (new['median'] / old['median'] - 1) * 100
    assessment = ('inconclusive' if change is None else 'improvement' if change <= -10
                  else 'regression' if change >= 10 else 'within_threshold')
    return dict(name=name, unit=unit, old=old, new=new, change_pct=change, assessment=assessment)


def fields(metric):
    def value(side):
        result = metric[side]
        if not result or result['median'] is None:
            return '미측정'
        sd = result.get('stddev_sample')
        return f"{result['median']:,.3f}" + (f' ± {sd:,.3f}' if sd is not None else '')
    change = metric['change_pct']
    return [metric['name'], metric['unit'], value('old'), value('new'),
            f'{change:+.1f}%' if change is not None else 'N/A']


def main():
    out = REPORTS / 'perfbench'
    out.mkdir(exist_ok=True)
    lab = ROOT / '.test-perfbench'
    all_rows = []
    ordered = ['idle', '1000_first', '1000_warm', '10000_first', '10000_warm']
    phase_metrics = {}
    verified = {}
    for count in (1000, 10000):
        proof = lab / f'workload-{count}' / 'verified.jsonl'
        verified[count] = [json.loads(line) for line in proof.read_text().splitlines()]
    for phase in ordered:
        raw = REPORTS / ('perfbench_raw_' + phase)
        info = json.loads((raw / 'report.json').read_text(encoding='utf-8'))
        assert info['comparison_complete'] and info['valid_old'] == info['valid_new'] == info['runs_per_variant']
        folder = out / phase
        folder.mkdir(exist_ok=True)
        for side in ('old', 'new'):
            info[side]['exe'] = Path(info[side]['exe']).name
            info[side]['cwd'] = '<executable directory>'
        for filename in ('runs.csv', 'samples.csv'):
            content = (raw / filename).read_text(encoding='utf-8')
            assert 'C:\\Users\\' not in content and 'C:/Users/' not in content
            shutil.copyfile(raw / filename, folder / filename)
        metrics = list(info['metrics'])
        with (raw / 'runs.csv').open(newline='', encoding='utf-8') as stream:
            runs = list(csv.DictReader(stream))
        for run in runs:
            assert run['status'] == ('duration_reached' if phase == 'idle' else 'exited')
        metrics.append(comparison('job_processes_total', 'processes', *(
            [int(r['processes_total']) for r in runs if r['variant'] == side and r['warmup'] == 'false']
            for side in ('old', 'new'))))
        if phase != 'idle':
            count, kind = phase.split('_')
            evidence = [r for r in verified[int(count)] if r['phase'] == kind]
            measured = []
            for version in ('v1', 'v2'):
                selected = [r for r in evidence if r['version'] == version]
                assert len(selected) == info['runs_per_variant'] + info['warmup_per_variant']
                measured.append([r['scan_seconds'] for r in selected[info['warmup_per_variant']:]])
            metrics.append(comparison('verified_scan_seconds', 's', *measured))
            (folder / 'verified_scans.json').write_text(json.dumps(evidence, indent=2))
        else:
            with (raw / 'samples.csv').open(newline='', encoding='utf-8') as stream:
                samples = [s for s in csv.DictReader(stream)
                           if s['warmup'] == 'false' and float(s['elapsed_ms']) >= 3500]
            for column, unit in [('working_set_mib', 'MiB'), ('private_commit_mib', 'MiB'), ('cpu_interval_pct', '%')]:
                groups = []
                for side in ('old', 'new'):
                    groups.append([statistics.mean(vals) for run in range(1, 11) if (vals := [
                        float(s[column]) for s in samples if s['variant'] == side and int(s['round']) == run and s[column]])])
                metrics.append(comparison('late_idle_' + column, unit, *groups))
        info['supplemental_metrics'] = metrics[len(info['metrics']):]
        (folder / 'report.json').write_text(json.dumps(info, indent=2), encoding='utf-8')
        phase_metrics[phase] = metrics
        all_rows.extend((phase, metric) for metric in metrics)

    with (out / 'summary.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(['phase', 'metric', 'unit', 'v1_median', 'v1_sample_sd', 'v2_median', 'v2_sample_sd', 'change_pct', 'assessment'])
        for phase, metric in all_rows:
            old, new = metric['old'] or {}, metric['new'] or {}
            writer.writerow([phase, metric['name'], metric['unit'], old.get('median'), old.get('stddev_sample'),
                             new.get('median'), new.get('stddev_sample'), metric['change_pct'], metric['assessment']])
    names = {'improvement': '개선', 'regression': '퇴보', 'within_threshold': '변화 10% 미만', 'inconclusive': '판정 불가'}
    lines = ['# PerfBench v0.2.0 독립 측정', '',
             'Windows 11 NTFS/NVMe. v1은 원본 소스의 비교용 EXE다. 유휴 상태는 비교용 v1 EXE와 최종 v2 배포 EXE로 측정했다. 최초 검사와 재검사는 기존 두 엔진을 직접 호출하는 별도 PyInstaller Onefile/Windowed 측정용 EXE를 같은 옵션으로 빌드했다. 실제 GUI 유휴 측정과 엔진 작업량 측정의 EXE 크기는 구분한다.', '',
             '유휴·1천 개는 버전별 10회, 1만 개는 버전별 2회다. 각 조건의 첫 워밍업 한 번은 통계에서 제외했다. PerfBench는 AB/BA 순서와 100ms 샘플을 사용했다. 유휴 측정은 시작 시점부터 5초이며 `late_idle_*`는 측정 3.5초 이후 샘플의 실행별 평균이다. 종료형 측정은 생성 파일 수와 완전 동일 파일 수를 검증하고 반환했다. v2 최초에는 빈 DB, 재검사에는 동일 코퍼스로 사전 생성한 DB를 사용했다. v1 재검사는 앱 캐시 없이 같은 작업을 반복한다. 두 버전의 이름 유사도는 88%, 크기 오차는 1%이며 v1 기본 스레드 정책과 v2 8개 스레드를 사용했다. OS 캐시는 강제로 비우지 않았다.', '',
             '모든 수치는 중앙값 ± 표본 표준편차다. 변화율은 (v2/v1 − 1)이고 비교 기준은 10%다. 2회 표본과 10% 기준은 통계적 유의성 판정에 사용하지 않는다. `job_processes_total`은 시작 프로세스도 포함한다.', '']
    for phase, metrics in phase_metrics.items():
        lines += [f'## {phase}', '', '| 지표 | 단위 | v1 | v2 | 변화 | 분류 |', '|---|---|---:|---:|---:|---|']
        for metric in metrics:
            lines.append('| ' + ' | '.join(fields(metric) + [names[metric['assessment']]]) + ' |')
        lines.append('')
    lines += ['## 캐시 효과와 내부 측정 비교', '',
              '| 파일 수 | v2 최초 엔진 중앙값 (초) | v2 캐시 재검사 중앙값 (초) | 재검사 시간 감소 |',
              '|---:|---:|---:|---:|']
    for count in (1000, 10000):
        first, warm = [next(m for m in phase_metrics[f'{count}_{kind}'] if m['name'] == 'verified_scan_seconds')
                       for kind in ('first', 'warm')]
        a, b = first['new']['median'], warm['new']['median']
        lines.append(f'| {count:,} | {a:.3f} | {b:.3f} | {(1-b/a)*100:.1f}% |')
    lines += ['', '워크로드 실행 파일은 동일 PyInstaller 옵션을 사용한다. 각 엔진의 import 그래프를 그대로 유지하므로 Tkinter가 포함되는 v1 측정용 번들과 엔진만 가져오는 v2 측정용 번들의 크기가 다르다. 따라서 종료 모드 전체 경과 시간과 어댑터 EXE 크기로 배포 EXE의 시작 속도나 검사 엔진의 성능을 판단하지 않는다. 1천 개와 1만 개의 짧은 작업에서는 Onefile 추출 비중이 특히 크다.', '']
    lines += ['## 측정 범위와 한계', '',
              '- PerfBench CPU와 I/O는 Windows Job Object 합계로 PyInstaller 부트로더와 자식을 포함한다. Working Set/Private Commit은 샘플에 있던 프로세스의 합이다. 공유 메모리 중복 집계와 샘플 사이의 순간 피크 누락이 가능하다. 자식별 CPU·RAM·I/O 분리는 CLI 출력에 없어 미측정이다. CSV의 프로세스 수와 Job 전체 자원은 확인할 수 있다.',
              '- Job I/O는 Windows의 프로세스 I/O 카운터이며 물리 디스크 읽기량이나 디스크 사용률은 미측정이다. 장치 비교는 NVMe 환경에 한정된다.',
              '- `process_launch_ms`는 프로세스 생성·Job 연결·실행 재개 시간이다. 최종 EXE의 창 생성 시간은 별도 Win32 관측인 release_check.json에 있다. 종료 모드 경과 시간은 Onefile 추출, Python 초기화 및 종료 폴링을 포함한다. `verified_scan_seconds`는 기존 엔진 호출부터 결과 검증 및 DB 종료까지이고 GUI 표시 시간은 포함하지 않는다.',
              '- 내부 검사는 Python 프로세스 단위 카운터를 사용하고, 이 시험은 Onefile Job 전체를 추적한다. 최초/재검사의 방향 비교는 엔진 시간을 우선하고 I/O 절대량은 집계 범위 차이를 고려한다. v2의 SQLite와 전체 바이트 검증은 해시 캐시가 적중해도 읽기와 CPU 작업을 남긴다.',
              '- PerfBench 원본 ZIP은 유지했다. Rust 자체 테스트 14개와 2회씩의 자식 프로세스 fixture 검증을 통과했다. fixture의 원시 데이터는 별도로 보존된다.']
    (REPORTS / 'PERFBENCH.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
