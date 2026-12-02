"""Isolated generated-corpus benchmark; never operates on user documents."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from collections import deque

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

def legacy():
    spec = importlib.util.spec_from_file_location('legacy', ROOT / 'TXT파일중복정리기.py')
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module

def generate(n):
    root = ROOT / '.bench-data' / str(n)
    if (root / 'ready.json').exists():
        return root, json.loads((root / 'ready.json').read_text())
    start = time.perf_counter()
    root.mkdir(parents=True, exist_ok=True)
    start_index = 0
    shards = sorted(p for p in root.iterdir() if p.is_dir())
    if shards:
        last = sorted(shards[-1].glob('*.txt'))
        if last: start_index = int(last[-1].stem.split()[1][:-1]) + 1
    def shard(begin):
        folder = root / f'{begin // 1000:05}';folder.mkdir(exist_ok=True)
        for i in range(max(begin,start_index),min(begin+1000,n)):
            identity = i // 2 if i % 10 < 8 else n + i
            seed = f'작품 {identity:010}의 이야기입니다.\n'.encode()
            content = (seed * 30)[:128 + identity % 1024]
            (folder / f'소설 {i:010}권.txt').write_bytes(content)
    with ThreadPoolExecutor(max_workers=8) as pool:
        pending=deque()
        for begin in range(start_index//1000*1000,n,1000):
            pending.append(pool.submit(shard,begin))
            if len(pending)>=16:pending.popleft().result()
        while pending:pending.popleft().result()
    meta = {'files': n, 'generation_seconds': time.time()-root.stat().st_ctime if start_index else time.perf_counter() - start,
            'generation_resumed':bool(start_index),
            'expected_exact_files': n // 10 * 8, 'expected_exact_groups': n // 10 * 4}
    (root / 'ready.json').write_text(json.dumps(meta))
    return root, meta

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--count', type=int, default=1000)
    ap.add_argument('--version', choices=['v1','v2','generate'], default='v1')
    ap.add_argument('--run', default='cold')
    ap.add_argument('--workers', type=int, default=2)
    ap.add_argument('--mode', default='novel')
    ap.add_argument('--cache-tag',default='')
    args = ap.parse_args()
    root, meta = generate(args.count)
    if args.version == 'generate':
        print(json.dumps(meta)); return
    import psutil
    proc = psutil.Process()
    io0 = proc.io_counters(); cpu0 = proc.cpu_times()
    start = time.perf_counter()
    last_progress = [start, None]
    def progress(info):
        now=time.perf_counter()
        if args.count>=1000000 and (now-last_progress[0]>5 or info['stage']!=last_progress[1]):
            print(json.dumps({'stage':info['stage'],'done':info['done'],'total':info['stage_total'],'elapsed':info['elapsed']},ensure_ascii=True),file=sys.stderr,flush=True)
            last_progress[:]=[now,info['stage']]
    if args.version == 'v1':
        rows, total, _ = legacy().scan_duplicates([str(root)])
        result = {'total': total, 'rows': len(rows), 'exact_files': sum(r.kind == '내용 100% 동일' for r in rows)}
    else:
        from organizer_v2.engine import Engine, Options
        engine = Engine(ROOT / '.bench-data' / f'cache-{args.count}-{args.mode}{args.cache_tag}.db',
                        Options(mode=args.mode, workers=args.workers),progress=progress)
        result = engine.scan([str(root)])
        result['exact_files'] = engine.db.execute("SELECT COUNT(*) FROM members JOIN groups USING(gid) WHERE kind='exact'").fetchone()[0]
        engine.close()
    seconds = time.perf_counter() - start
    cpu = proc.cpu_times(); io = proc.io_counters(); mem = proc.memory_info()
    output = {**meta, 'version': args.version, 'run': args.run, 'mode': args.mode,
              'workers': args.workers, 'seconds': seconds,
              'cpu_seconds': cpu.user + cpu.system - cpu0.user - cpu0.system,
              'peak_rss_bytes': getattr(mem, 'peak_wset', mem.rss),
              'process_read_bytes': io.read_bytes - io0.read_bytes, 'result': result}
    with (ROOT / 'reports' / 'benchmark_raw.jsonl').open('a', encoding='utf-8') as f:
        f.write(json.dumps(output, ensure_ascii=False) + '\n')
    print(json.dumps(output, ensure_ascii=False))

if __name__ == '__main__':
    main()
