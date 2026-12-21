"""Observe an in-progress generated million-file run; never print process arguments."""
import json
from pathlib import Path
import time
import psutil

ROOT=Path(__file__).resolve().parents[1]
def main():
    started=time.monotonic();peak=0;seen=False;samples=0
    while time.monotonic()-started<620:
        matches=[]
        for p in psutil.process_iter(['cmdline']):
            try:
                cmd=p.info['cmdline'] or []
                if '1000000' in cmd and 'v2' in cmd and any(str(ROOT) in part and part.endswith('benchmark.py') for part in cmd):
                    m=p.memory_info();matches.append(getattr(m,'peak_wset',m.rss))
            except psutil.Error:pass
        if matches:
            seen=True;samples+=1;peak=max(peak,max(matches))
        elif seen:break
        time.sleep(1)
    result={'version':'v2','observed_peak_working_set_bytes':peak,'samples':samples,
            'monitor_seconds':time.monotonic()-started,'scope':'Partial-run observation, sampled every 1s; not a completed million-file benchmark'}
    (ROOT/'reports'/'million_memory.json').write_text(json.dumps(result,indent=2));print(json.dumps(result))

if __name__=='__main__':main()
