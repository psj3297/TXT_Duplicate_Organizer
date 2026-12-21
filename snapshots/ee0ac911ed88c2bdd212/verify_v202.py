"""Isolated cache-upgrade and warm-scan adapter for the release PerfBench run."""
import argparse
from contextlib import closing
from itertools import zip_longest
import json
from pathlib import Path
import shutil
import sqlite3
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
LAB = ROOT/'.test-v202'
REPORTS = ROOT/'reports'


def require_complete(db):
    assert tuple(db.execute("SELECT value FROM state WHERE key='complete'").fetchone()) == ('1',)


def prepare():
    from organizer_v2.engine import Engine
    before = LAB/'before.db'
    after = LAB/'after.db'
    assert before.exists() and not after.exists()
    with closing(sqlite3.connect(before)) as db:
        require_complete(db)
        assert db.execute('SELECT COUNT(*) FROM files').fetchone()[0] == 20005
    assert not Path(str(before)+'-wal').exists()
    shutil.copyfile(before,after)
    start = perf_counter()
    Engine(after).close()
    elapsed = perf_counter()-start
    checks = {
        'members':'SELECT gid,fid FROM members ORDER BY gid,fid',
        'groups':'SELECT gid,kind,confidence,reason FROM groups ORDER BY gid',
        'selections':'SELECT fid FROM selected ORDER BY fid',
        'errors':'SELECT path,sig,reason FROM decode_errors ORDER BY path',
        'content_scores':'SELECT left_digest,right_digest,score FROM content_scores ORDER BY left_digest,right_digest',
        'hashes':'SELECT path,sig,kind,digest,encoding FROM cache ORDER BY path,kind',
    }
    counts = {}
    with closing(sqlite3.connect(before)) as old, closing(sqlite3.connect(after)) as new:
        require_complete(new)
        assert 'WITHOUT ROWID' not in old.execute("SELECT sql FROM sqlite_master WHERE name='members'").fetchone()[0]
        assert 'WITHOUT ROWID' in new.execute("SELECT sql FROM sqlite_master WHERE name='members'").fetchone()[0]
        for name,sql in checks.items():
            count = 0
            for left,right in zip_longest(old.execute(sql),new.execute(sql)):
                assert left == right, f'Migration changed {name}'
                count += 1
            counts[name] = count
    (LAB/'migration.json').write_text(json.dumps({'preserved_rows':counts,'seconds_including_open_and_check':elapsed}))


def run(version, folder):
    sys.path.insert(0,str(LAB/'baseline' if version == '2.0.1' else ROOT))
    from organizer_v2 import __version__
    from organizer_v2.engine import Engine, Options
    assert __version__ == version
    db = LAB/('before.db' if version=='2.0.1' else 'after.db')
    assert db.is_file()
    start = perf_counter()
    engine = Engine(db,Options(workers=8,exclude_development=False))
    stage_time = [0.]
    original = engine.similar
    def timed():
        tick = perf_counter()
        original()
        stage_time[0] = perf_counter()-tick
    engine.similar = timed
    try:
        require_complete(engine.db)
        result = engine.scan([str(folder)])
        assert result['total'] == 20005 and result['cache_misses'] == 0
        exact = engine.db.execute("SELECT COUNT(*) FROM members JOIN groups USING(gid) WHERE kind='exact'").fetchone()[0]
    finally:
        engine.close()
    data = {'version':version,'wall_seconds':perf_counter()-start,'candidate_seconds':stage_time[0],
            'exact_rows':exact,**result}
    with (LAB/'runs.jsonl').open('a',encoding='utf-8') as f:
        f.write(json.dumps(data)+'\n')


def report():
    from report_v201 import group_signatures
    before,after = (group_signatures(LAB/f'{name}.db') for name in ('before','after'))
    assert before == after, 'Scan group membership or reasons changed'
    data = json.loads((REPORTS/'v202_perfbench_raw'/'report.json').read_text(encoding='utf-8'))
    assert data['comparison_complete'] and data['valid_old'] == data['valid_new'] == 3
    for side in ('old','new'):
        data[side]['exe'] = Path(data[side]['exe']).name
        data[side]['cwd'] = '<project>'
    scans = [json.loads(line) for line in (LAB/'runs.jsonl').read_text(encoding='utf-8').splitlines()]
    assert len(scans) == 6
    out = REPORTS/'v202_metrics'
    out.mkdir(exist_ok=True)
    (out/'report.json').write_text(json.dumps({'migration':json.loads((LAB/'migration.json').read_text()),
        'group_parity':True,'scans':scans,'perfbench':data},indent=2),encoding='utf-8')
    shutil.copyfile(REPORTS/'v202_perfbench_raw'/'runs.csv',out/'runs.csv')
    shutil.copyfile(REPORTS/'v202_perfbench_raw'/'samples.csv',out/'samples.csv')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest='command',required=True)
    sub.add_parser('prepare')
    sub.add_parser('report')
    target = sub.add_parser('run')
    target.add_argument('version',choices=('2.0.1','2.0.2'))
    target.add_argument('folder',type=Path)
    args = parser.parse_args()
    if args.command=='prepare': prepare()
    elif args.command=='report': report()
    else: run(args.version,args.folder)
