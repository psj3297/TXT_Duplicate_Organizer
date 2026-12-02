"""Read an exported CSV and replay only its anonymized relation graph."""
import argparse
from collections import Counter, defaultdict
import csv
import hashlib
import json
from pathlib import Path, PureWindowsPath
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from types import ModuleType

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from organizer_v2.engine import DEVELOPMENT_DIRS, Engine
from organizer_v2.results import read_page


def before_page(db, kind, pattern):
    condition = "(?='' OR g.kind=?) AND EXISTS(SELECT 1 FROM members mm JOIN files ff ON ff.id=mm.fid WHERE mm.gid=g.gid AND ff.path LIKE ? ESCAPE '\\')"
    base = ' FROM members m JOIN groups g USING(gid) JOIN files f ON f.id=m.fid WHERE '+condition+' AND f.valid=1'
    params = kind,kind,pattern
    count = db.execute('SELECT COUNT(*)'+base,params).fetchone()[0]
    rows = [dict(r) for r in db.execute('SELECT g.*,f.*,EXISTS(SELECT 1 FROM selected s WHERE s.fid=f.id) checked'+base+' ORDER BY g.gid,g.gid,f.id LIMIT 300',params)]
    selected = db.execute('SELECT COUNT(*) FROM selected').fetchone()[0]
    hidden = db.execute('SELECT COUNT(*) FROM selected s WHERE NOT EXISTS(SELECT 1'+base+' AND f.id=s.fid)',params).fetchone()[0]
    return rows,count,selected,hidden


def seed(engine, files, groups, old):
    db = engine.db
    if old:
        db.executescript('''DROP TABLE members;
            CREATE TABLE members(gid INTEGER,fid INTEGER,PRIMARY KEY(gid,fid));
            CREATE INDEX m_file ON members(fid);''')
    db.executemany('INSERT INTO files(id,path,size,mtime,name,valid) VALUES(?,?,?,?,?,?)',files)
    db.execute('INSERT INTO selected SELECT id FROM files WHERE id%3=0 AND valid=1')
    db.commit()
    query_count = 0
    def count(_):
        nonlocal query_count
        query_count += 1
    db.set_trace_callback(count)
    start = time.perf_counter()
    batch = []
    for meta, ids in groups.values():
        kind,reason,confidence = meta
        if not old and kind in ('name','similar') and len(ids)==2:
            batch.append((kind,*ids,reason,confidence))
            if len(batch)==128:
                engine.add_pair_batch(batch); batch.clear()
        else:
            engine.add_pair_batch(batch); batch.clear()
            engine.add_group(kind,ids,reason,confidence)
    engine.add_pair_batch(batch)
    db.commit()
    elapsed = time.perf_counter()-start
    db.set_trace_callback(None)
    layout = sqlite3.connect(':memory:')
    try:
        layout.execute('CREATE TABLE members(gid INTEGER,fid INTEGER,PRIMARY KEY(gid,fid))'+('' if old else ' WITHOUT ROWID'))
        layout.execute('CREATE INDEX m_file ON members(fid)')
        layout.executemany('INSERT INTO members VALUES(?,?)',db.execute('SELECT gid,fid FROM members ORDER BY gid,fid'))
        pages = layout.execute('PRAGMA page_count').fetchone()[0]
        size = layout.execute('PRAGMA page_size').fetchone()[0]
    finally:
        layout.close()
    return {'sql_statements':query_count,'seconds_including_trace':elapsed,'member_db_bytes':pages*size}


def measure_page(old, new, cases):
    results = {}
    for label,kind,query in cases:
        elapsed = [[],[]]
        for i in range(24):
            for index in ((0,1) if i%2==0 else (1,0)):
                start = time.perf_counter()
                if index==0:
                    before = before_page(old,kind,query)
                else:
                    after = read_page(new,kind,query,'gid',False,300,0)
                elapsed[index].append(time.perf_counter()-start)
            assert before[1:] == after[1:4]
            assert [{k:r[k] for k in s} for r,s in zip(before[0],after[0])] == after[0]
        results[label] = {'before_ms':1000*statistics.median(elapsed[0]),
                          'after_ms':1000*statistics.median(elapsed[1]),
                          'matched_rows':after[1], 'distinct_files':after[4]}
    return results


def measure_render(db, folder):
    import tkinter as tk
    from organizer_v2.gui import App
    baseline = ModuleType('organizer_v2._baseline_gui')
    baseline.__package__ = 'organizer_v2'
    source = subprocess.check_output(['git','show','v2.0.1:organizer_v2/gui.py'],cwd=ROOT)
    exec(compile(source,'baseline_gui.py','exec'),baseline.__dict__)
    rows,count,selected,hidden,_ = read_page(db,'','%%','gid',False,300,0)
    target = rows[0]['id']
    switched = [{**r,'checked':not r['checked']} if r['id']==target else r for r in rows]
    root = tk.Tk(); root.withdraw()
    try:
        app = App(root,folder/'gui')
        app.view_future.result(timeout=5)
        times = {}
        for label,render in [('before',baseline.App.render),('after',App.render)]:
            app.tree.delete(*app.tree.get_children()); app.rows.clear()
            render(app,rows,count,selected,hidden)
            durations = []
            for i in range(24):
                start = time.perf_counter()
                render(app,switched if i%2==0 else rows,count,selected,hidden)
                root.update_idletasks()
                durations.append(time.perf_counter()-start)
            times[label+'_ms'] = 1000*statistics.median(durations)
        app.close()
        return times
    finally:
        try: root.destroy()
        except tk.TclError: pass


def run(source, with_tk):
    digest = hashlib.sha256(source.read_bytes()).digest()
    groups = {}
    seen = {}
    per_kind = defaultdict(set)
    occurrences = Counter()
    counts = Counter()
    development = set()
    development_rows = 0
    with source.open(encoding='utf-8-sig',newline='') as stream:
        for row in csv.DictReader(stream):
            path,kind = row['path'],row['kind']
            fid = seen.setdefault(path,len(seen)+1)
            if any(p.casefold() in DEVELOPMENT_DIRS for p in PureWindowsPath(path).parts[:-1]):
                development.add(fid); development_rows += 1
            meta,ids = groups.setdefault(row['gid'],((kind,row['reason'],float(row['confidence'])),[]))
            assert meta[0] == kind
            ids.append(fid)
            per_kind[kind].add(fid)
            occurrences[fid] += 1; counts[kind] += 1
    group_counts = Counter(meta[0] for meta,_ in groups.values())
    direct_pairs = [(meta[0],*sorted(ids)) for meta,ids in groups.values() if meta[0] in ('similar','name')]
    assert all(len(pair)==3 and pair[1]!=pair[2] for pair in direct_pairs)
    neighbors = defaultdict(set)
    for _,left,right in direct_pairs:
        neighbors[left].add(right); neighbors[right].add(left)
    remaining = set(neighbors)
    largest = 0
    while remaining:
        stack = [remaining.pop()]
        component = 0
        while stack:
            current = stack.pop(); component += 1
            reachable = neighbors[current] & remaining
            stack.extend(reachable); remaining.difference_update(reachable)
        largest = max(largest,component)
    files = [(i,f'generated/team-{i%20:02}/file-{i:04}.txt',i,0,f'file-{i:04}',1) for i in seen.values()]
    # The graph and degree distribution are retained. Neither a path from the
    # export nor the original novel is ever used as a scan/deletion target.
    with tempfile.TemporaryDirectory(prefix='.test-relation-replay-',dir=ROOT) as tmp:
        before = Engine(Path(tmp)/'before.db'); after = Engine(Path(tmp)/'after.db')
        try:
            storage_before = seed(before,files,groups,True)
            storage_after = seed(after,files,groups,False)
            records = 'SELECT m.gid,m.fid,g.kind,g.reason,g.confidence FROM members m JOIN groups g USING(gid) ORDER BY m.gid,m.fid'
            assert before.db.execute(records).fetchall() == after.db.execute(records).fetchall()
            dense = occurrences.most_common(1)[0][0]
            timings = measure_page(before.db,after.db,[('all','','%%'),('type','similar','%%'),
                                                       ('single_file','',f'%file-{dense:04}.txt%'),('multi_file','','%team-01%')])
            result = {'rows':sum(counts.values()),'files':len(seen),'rows_by_kind':dict(counts),
                      'files_by_kind':{k:len(v) for k,v in per_kind.items()},'groups_by_kind':dict(group_counts),
                      'most_repeated_file':max(occurrences.values()),'development_rows':development_rows,
                      'development_files':len(development),'duplicate_direct_pairs':len(direct_pairs)-len(set(direct_pairs)),
                      'largest_indirect_component':largest,'all_memberships_and_reasons_match':True,
                      'before_store':storage_before,'after_store':storage_after,'page_queries':timings}
            assert read_page(after.db,'','%%','gid',False,300,0)[1::3] == (result['rows'],result['files'])
            if with_tk:
                result['tk_refresh'] = measure_render(after.db,Path(tmp))
        finally:
            before.close(); after.close()
    assert hashlib.sha256(source.read_bytes()).digest() == digest
    result['source_unchanged'] = True
    return result


if __name__ == '__main__':
    cli = argparse.ArgumentParser()
    cli.add_argument('csv',type=Path)
    cli.add_argument('--tk',action='store_true')
    cli.add_argument('--output',type=Path)
    args = cli.parse_args()
    result = json.dumps(run(args.csv,args.tk),indent=2,ensure_ascii=False)
    if args.output:
        args.output.write_text(result+'\n',encoding='utf-8')
    print(result)
