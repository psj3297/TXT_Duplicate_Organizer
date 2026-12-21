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
        detected=None
        def detect_window():
            import psutil,win32gui,win32process
            nonlocal detected
            try: ids={proc.pid,*[p.pid for p in psutil.Process(proc.pid).children(recursive=True)]}
            except psutil.Error: return
            def visit(hwnd,_):
                nonlocal detected
                if win32gui.GetWindowText(hwnd).startswith('TXT 파일 중복 정리기 Pro v') and win32process.GetWindowThreadProcessId(hwnd)[1] in ids:
                    detected=time.perf_counter()-start
            win32gui.EnumWindows(visit,None)
        try:
            while proc.poll() is None:
                if detected is None:detect_window()
                if time.perf_counter()-start>45:raise subprocess.TimeoutExpired(str(exe),45)
                time.sleep(.02)
            code=proc.returncode
        except subprocess.TimeoutExpired:
            subprocess.run(['taskkill','/PID',str(proc.pid),'/T','/F'],capture_output=True)
            raise RuntimeError('EXE smoke test timed out')
        assert code==0 and report.exists(),f'EXE failed: {code}'
        result.append({'repeat':repeat,'window_detected_seconds':detected,'process_lifetime_seconds':time.perf_counter()-start,**json.loads(report.read_text())})
    import hashlib
    output={'exe_name':exe.name,'bytes':exe.stat().st_size,'sha256':hashlib.sha256(exe.read_bytes()).hexdigest(),'runs':result}
    name = ('legacy_release_check.json' if 'baseline' in exe.name else
            'v202_release_check.json' if 'v2.0.2' in exe.name else
            'v201_release_check.json' if 'v2.0.1' in exe.name else 'release_check.json')
    (ROOT/'reports'/name).write_text(json.dumps(output,indent=2));print(json.dumps(output))

if __name__=='__main__':main()
