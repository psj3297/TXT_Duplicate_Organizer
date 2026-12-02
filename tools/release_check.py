import json
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parents[1]

def main():
    exe=Path(sys.argv[1]).resolve();result=[]
    for repeat in range(3):
        folder=ROOT/'.test-exe'/f'run-{time.time_ns()}';folder.mkdir(parents=True)
        report=folder/'result.json';env=dict(os.environ,TXT_ORGANIZER_DATA=str(folder/'state'))
        start=time.perf_counter()
        proc=subprocess.Popen([str(exe),'--smoke-test',str(report)],env=env,creationflags=subprocess.CREATE_NO_WINDOW)
        try:code=proc.wait(timeout=45)
        except subprocess.TimeoutExpired:
            subprocess.run(['taskkill','/PID',str(proc.pid),'/T','/F'],capture_output=True)
            raise RuntimeError('EXE smoke test timed out')
        assert code==0 and report.exists(),f'EXE failed: {code}'
        result.append({'repeat':repeat,'process_lifetime_seconds':time.perf_counter()-start,**json.loads(report.read_text())})
    import hashlib
    output={'exe_name':exe.name,'bytes':exe.stat().st_size,'sha256':hashlib.sha256(exe.read_bytes()).hexdigest(),'runs':result}
    name='legacy_release_check.json' if 'baseline' in exe.name else 'release_check.json'
    (ROOT/'reports'/name).write_text(json.dumps(output,indent=2));print(json.dumps(output))

if __name__=='__main__':main()
