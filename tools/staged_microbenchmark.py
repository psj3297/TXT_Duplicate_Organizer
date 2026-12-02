"""Warm-cache, alternating-order full vs staged algorithm measurements."""
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import time
from microbenchmark import digest,ROOT

def main():
    folder=ROOT/'.bench-staged';folder.mkdir(exist_ok=True);results=[]
    for size in (4096,65536,262144,1048576,4194304):
        for duplicate in (False,True):
            paths=[]
            for i in range(40):
                p=folder/f'{size}-{duplicate}-{i}.bin';seed=hashlib.sha256(str(i//2 if duplicate else i).encode()).digest()
                p.write_bytes((seed*((size+31)//32))[:size]);paths.append(p)
            # Explicitly warm both methods, then alternate measurement order.
            for p in paths:digest(p,False)
            for repeat in range(5):
                for staged in ((False,True) if repeat%2==0 else (True,False)):
                    start=time.perf_counter()
                    with ThreadPoolExecutor(max_workers=8) as pool:
                        hashes=list(pool.map(lambda p:digest(p,staged),paths))
                        if staged:
                            groups=defaultdict(list)
                            for p,h in zip(paths,hashes):groups[h].append(p)
                            candidates=[p for group in groups.values() if len(group)>1 for p in group]
                            list(pool.map(lambda p:digest(p,False),candidates))
                    results.append({'size':size,'files':len(paths),'all_paired_duplicates':duplicate,'staged':staged,'repeat':repeat,'seconds':time.perf_counter()-start})
    (ROOT/'reports'/'staged_microbenchmark.json').write_text(json.dumps(results,indent=2));print('Staged microbenchmarks:',len(results))

if __name__=='__main__':main()
