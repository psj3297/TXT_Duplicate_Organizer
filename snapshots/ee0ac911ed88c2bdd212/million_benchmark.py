"""Optional million-file stress run with explicit time limits and process-tree cleanup."""
import json
from pathlib import Path
import subprocess
import sys
import time
from benchmark import ROOT,generate

def main():
    _,meta=generate(1000000);print(json.dumps(meta),flush=True)
    status=[]
    for version in ('v1','v2'):
        command=[sys.executable,str(ROOT/'tools'/'benchmark.py'),'--count','1000000','--version',version,'--workers','8','--cache-tag=-million','--run','million-first']
        start=time.perf_counter()
        log=ROOT/'reports'/f'million_{version}_raw.log'
        with log.open('w',encoding='utf-8') as output:
            p=subprocess.Popen(command,stdout=output,stderr=output)
            try:
                code=p.wait(timeout=600);entry={'version':version,'returncode':code,'wall_seconds':time.perf_counter()-start}
            except subprocess.TimeoutExpired:
                subprocess.run(['taskkill','/PID',str(p.pid),'/T','/F'],capture_output=True)
                entry={'version':version,'timeout_seconds':600,'completed':False,'wall_seconds':time.perf_counter()-start}
        status.append(entry);print(json.dumps(entry),flush=True)
        (ROOT/'reports'/'million_status.json').write_text(json.dumps({'generation':meta,'runs':status},indent=2))

if __name__=='__main__':main()
