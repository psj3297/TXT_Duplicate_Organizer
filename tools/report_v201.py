"""Export anonymized results and compare v2 relation memberships in place."""
from collections import Counter
import csv
import json
from pathlib import Path
import sqlite3

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT/'reports'


def group_signatures(path):
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT value FROM state WHERE key='complete'").fetchone() == ('1',)
        groups = {}
        for gid,kind,reason,confidence,path in db.execute('''
            SELECT g.gid,g.kind,g.reason,g.confidence,f.path
            FROM groups g JOIN members m USING(gid) JOIN files f ON f.id=m.fid
            ORDER BY g.gid,f.path'''):
            groups.setdefault(gid,(kind,reason,confidence,[]))[3].append(path)
        return Counter((kind,reason,confidence,tuple(paths)) for kind,reason,confidence,paths in groups.values())


def main():
    out = REPORTS/'v201_metrics'
    out.mkdir(exist_ok=True)
    rows = [json.loads(line) for line in (REPORTS/'v201_bench_local.jsonl').read_text(encoding='utf-8').splitlines()]
    matched = 'v201-upgrade' if any(row['label']=='upgrade' for row in rows) else 'v201-final'
    old,new = [group_signatures(ROOT/'.test-v201'/f'{name}.db') for name in ('v200-downloads',matched)]
    parity = {'exact_memberships_and_candidate_reasons_equal':old == new,
              'baseline_groups':sum(old.values()),'updated_groups':sum(new.values())}
    (out/'downloads.json').write_text(json.dumps({'parity':parity,'runs':rows},ensure_ascii=False,indent=2),encoding='utf-8')
    keys = ('version','label','phase','profile','exclude_dev','total','wall_seconds','cpu_seconds','peak_working_set',
            'read_bytes','write_bytes','logical_read_bytes','cache_hits','cache_misses','errors','exact_rows','groups')
    with (out/'downloads.csv').open('w',newline='',encoding='utf-8-sig') as stream:
        writer = csv.DictWriter(stream,keys,extrasaction='ignore')
        writer.writeheader(); writer.writerows(rows)
    for source in sorted(REPORTS.glob('v201_perfbench_raw_*')):
        data = json.loads((source/'report.json').read_text(encoding='utf-8'))
        assert data['comparison_complete']
        sub = out/source.name.removeprefix('v201_perfbench_raw_')
        sub.mkdir(exist_ok=True)
        for side in ('old','new'):
            data[side]['exe'] = Path(data[side]['exe']).name
            data[side]['cwd'] = '<project>'
        (sub/'report.json').write_text(json.dumps(data,indent=2),encoding='utf-8')
        csv_data = (source/'runs.csv').read_text(encoding='utf-8')
        with (source/'runs.csv').open(newline='',encoding='utf-8') as stream:
            assert all(not row['error'] for row in csv.DictReader(stream))
        (sub/'runs.csv').write_text(csv_data,encoding='utf-8')
    print(json.dumps(parity))
    assert parity['exact_memberships_and_candidate_reasons_equal']


if __name__ == '__main__': main()
