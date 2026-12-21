"""Serial comparisons, no overlapping file generation, same corpus for both versions."""
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
from benchmark import ROOT,generate

def mutate(folder,n,changed):
    for i in range(8,n,100):
        path=folder/f'{i//1000:05}'/f'소설 {i:010}권.txt'
        identity=n+i;seed=f'작품 {identity:010}의 이야기입니다.\n'.encode()
        content=(seed*30)[:128+identity%1024]
        path.write_bytes(content[:-1]+bytes([content[-1]^1]) if changed else content)

def main():
    failures=[]
    for n,repeats in ((1000,3),(10000,3),(100000,1)):
        folder,_=generate(n)
        for repeat in range(repeats):
            for version in ('v1','v2'):
                mutate(folder,n,False)
                cache=ROOT/'.bench-data'/f'cache-{n}-novel-release-{repeat}.db'
                if cache.exists():
                    with sqlite3.connect(cache) as db:db.execute('DELETE FROM cache')
                for phase in ('first','warm','modified'):
                    if phase=='modified':mutate(folder,n,True)
                    cmd=[sys.executable,str(ROOT/'tools'/'benchmark.py'),'--count',str(n),'--version',version,'--workers','8',f'--cache-tag=-release-{repeat}','--run',f'release-{repeat}-{phase}']
                    try:
                        p=subprocess.run(cmd,capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=420)
                        print(p.stdout,flush=True)
                        if p.returncode:failures.append({'count':n,'version':version,'phase':phase,'error':p.stderr})
                    except subprocess.TimeoutExpired:
                        failures.append({'count':n,'version':version,'phase':phase,'timeout_seconds':420})
                        break
                mutate(folder,n,False)
    (ROOT/'reports'/'benchmark_failures_local.json').write_text(json.dumps(failures,indent=2))

if __name__=='__main__':main()
