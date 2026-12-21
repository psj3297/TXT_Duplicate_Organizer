"""Read-only scan profiling. The workspace owns all generated DBs and reports."""
import argparse
from collections import Counter
import cProfile
import importlib.util
import json
import os
from pathlib import Path
import pstats
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]


def main():
    p = argparse.ArgumentParser()
    p.add_argument('version', choices=['v1','v200','v201'])
    p.add_argument('corpus', type=Path)
    p.add_argument('label')
    p.add_argument('--workers', type=int, default=8)
    p.add_argument('--profile', action='store_true')
    p.add_argument('--trace-sql', action='store_true')
    p.add_argument('--exclude-dev', action='store_true')
    p.add_argument('--phases', nargs='+', default=['first','warm'])
    args = p.parse_args()
    import psutil
    sys.path.insert(0, str(ROOT/'.test-v201/baseline' if args.version == 'v200' else ROOT))
    lab = ROOT/'.test-v201'
    lab.mkdir(exist_ok=True)
    if args.version == 'v1':
        spec = importlib.util.spec_from_file_location('legacy',ROOT/'TXT파일중복정리기.py')
        legacy = importlib.util.module_from_spec(spec)
        sys.modules['legacy'] = legacy
        spec.loader.exec_module(legacy)
    else:
        from organizer_v2.engine import Engine, Options
    for phase in args.phases:
        profile = cProfile.Profile()
        stages = Counter(); sql = Counter(); sql_stage = Counter(); stage = ['init']
        progress = Counter(); categories = Counter()
        report = {'version':args.version,'label':args.label,'phase':phase,'profile':args.profile,'trace_sql':args.trace_sql,
                  'exclude_dev':args.exclude_dev}
        proc = psutil.Process(); io = proc.io_counters(); cpu = proc.cpu_times(); start = perf_counter()
        if args.profile: profile.enable()
        if args.version == 'v1':
            marks = {}
            def legacy_progress(message):
                key = message.split(' ',1)[0]
                marks.setdefault(key,perf_counter())
                progress[key] += 1
            rows,total,_ = legacy.scan_duplicates([str(args.corpus)],status=legacy_progress)
            bounds = [*marks.values(),perf_counter()]
            stages.update({k:bounds[i+1]-bounds[i] for i,k in enumerate(marks)})
            report.update(total=total,rows=len(rows),exact_rows=sum(r.kind=='내용 100% 동일' for r in rows))
        else:
            def on_progress(p):
                progress[p['stage']] += 1
            opts = Options(workers=args.workers)
            if args.version == 'v201': opts.exclude_development = args.exclude_dev
            engine = Engine(lab/f'{args.version}-{args.label}.db',opts,progress=on_progress)
            if args.trace_sql:
                def trace(statement):
                    sql[statement.split(None,1)[0].upper()] += 1
                    sql_stage[stage[0]] += 1
                engine.db.set_trace_callback(trace)
            def wrap(method, key):
                def timed(*a,**kw):
                    label = key(*a,**kw) if callable(key) else key
                    previous = stage[0]; stage[0] = label; tick = perf_counter()
                    try: return method(*a,**kw)
                    finally: stages[label] += perf_counter()-tick; stage[0] = previous
                return timed
            for key in ('discover','similar','auto_select'):
                setattr(engine,key,wrap(getattr(engine,key),key))
            engine.hashes = wrap(engine.hashes,lambda q,k:'hash_'+k)
            engine.verify_groups = wrap(engine.verify_groups,lambda normalized=False:'verify_norm' if normalized else 'verify_exact')
            try:
                report.update(engine.scan([str(args.corpus)]))
                report['exact_rows'] = engine.db.execute("SELECT COUNT(*) FROM members JOIN groups USING(gid) WHERE kind='exact'").fetchone()[0]
                report['group_kinds'] = dict(engine.db.execute('SELECT kind,COUNT(*) FROM groups GROUP BY kind'))
                for (reason,) in engine.db.execute('SELECT reason FROM issues'):
                    if '엄격한 디코딩 실패' in reason:
                        category = 'binary_nul' if 'NUL' in reason else 'invalid_encoding'
                    elif '변경' in reason: category = 'changed_during_scan'
                    elif 'Errno 13' in reason or 'WinError 5' in reason: category = 'access_denied'
                    else: category = 'other_io'
                    categories[category] += 1
            finally: engine.close()
        if args.profile: profile.disable()
        usage = proc.memory_info(); end_cpu = proc.cpu_times(); end_io = proc.io_counters()
        report.update(wall_seconds=perf_counter()-start,cpu_seconds=end_cpu.user+end_cpu.system-cpu.user-cpu.system,
                      peak_working_set=getattr(usage,'peak_wset',usage.rss),read_bytes=end_io.read_bytes-io.read_bytes,
                      write_bytes=end_io.write_bytes-io.write_bytes,stages=dict(stages),sql=dict(sql),
                      sql_stages=dict(sql_stage),progress_events=dict(progress),error_categories=dict(categories))
        if args.profile:
            stats = pstats.Stats(profile)
            report['profile_top'] = [{'file':Path(k[0]).name,'function':k[2],'calls':v[1],'self':v[2],'cumulative':v[3]}
                                     for k,v in sorted(stats.stats.items(),key=lambda kv:-kv[1][3])[:45]]
        with (ROOT/'reports'/'v201_bench_local.jsonl').open('a',encoding='utf-8') as f:
            f.write(json.dumps(report,ensure_ascii=False)+'\n')
        print(json.dumps(report,ensure_ascii=True),flush=True)


if __name__ == '__main__': main()
