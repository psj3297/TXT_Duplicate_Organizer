"""Measure partial hashing overhead on generated small/large files."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import statistics
import time

ROOT=Path(__file__).resolve().parents[1]

def digest(path,partial):
    h=hashlib.sha256()
    with path.open('rb') as f:
        if partial:
            size=path.stat().st_size
            for offset in (0,max(0,size//2-32768),max(0,size-65536)):
                f.seek(offset);h.update(f.read(65536))
        else:
            while block:=f.read(1024*1024):h.update(block)
    return h.digest()

def main():
    folder=ROOT/'.bench-micro';folder.mkdir(exist_ok=True);results=[]
    for size,count in ((4096,300),(65536,200),(262144,100),(1048576,60),(4194304,30)):
        paths=[]
        for i in range(count):
            p=folder/f'{size}-{i}.bin';seed=hashlib.sha256(str(i).encode()).digest()
            p.write_bytes((seed*((size+31)//32))[:size]);paths.append(p)
        for repeat in range(3):
            for workers in ((1,2,4,8) if repeat%2==0 else (8,4,2,1)):
                for partial in (False,True):
                    start=time.perf_counter()
                    with ThreadPoolExecutor(max_workers=workers) as pool:list(pool.map(lambda p:digest(p,partial),paths))
                    results.append({'size':size,'count':count,'workers':workers,'partial':partial,'repeat':repeat,'seconds':time.perf_counter()-start})
    (ROOT/'reports'/'microbenchmark.json').write_text(json.dumps(results,indent=2));print('Microbenchmarks complete:',len(results))

if __name__=='__main__':main()
