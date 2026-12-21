"""Adapter for PerfBench: time existing engines and verify the generated corpus.

Build separate onefile launchers calling run() with either the legacy module
or None (v2). All paths, including the SQLite data, live in the test workspace.
"""
import argparse
import json
from pathlib import Path
import time


def run(legacy=None, engine_factory=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('phase', choices=('first', 'warm'))
    parser.add_argument('corpus', type=Path)
    parser.add_argument('state', type=Path)
    args = parser.parse_args()
    metadata = json.loads((args.corpus / 'ready.json').read_text())
    expected = metadata['expected_exact_files']
    dirs = [str(args.corpus)]
    args.state.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    hits = misses = None
    if legacy is not None:
        rows, total, _ = legacy.scan_duplicates(dirs, .88, .01)
        exact = sum(r.kind == '내용 100% 동일' for r in rows)
        assert len(rows) == exact
    else:
        cache = args.state / ('warm.db' if args.phase == 'warm' else f'first-{time.time_ns()}.db')
        engine = engine_factory(cache)
        try:
            result = engine.scan(dirs)
            total = result['total']
            exact = engine.db.execute("SELECT COUNT(*) FROM members JOIN groups USING(gid) WHERE kind='exact'").fetchone()[0]
            hits, misses = result['cache_hits'], result['cache_misses']
            assert not result['errors'] and result['groups'] == metadata['expected_exact_groups']
            assert hits == 0 if args.phase == 'first' else misses == 0 and hits > 0
        finally:
            engine.close()
    elapsed = time.perf_counter()-started
    assert total == metadata['files'] and exact == expected
    evidence = {'phase': args.phase, 'version': 'v1' if legacy else 'v2',
                'files': total, 'exact': exact, 'cache_hits': hits, 'cache_misses': misses,
                'scan_seconds': elapsed}
    with (args.state / 'verified.jsonl').open('a', encoding='utf-8') as stream:
        stream.write(json.dumps(evidence) + '\n')
