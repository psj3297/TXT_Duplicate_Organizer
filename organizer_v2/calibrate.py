"""Read-only local calibration; no assumptions about HDD/SSD/NVMe labels."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import statistics
import time
from .engine import DEVELOPMENT_DIRS

def calibrate(folder, control, exclude_development=True):
    files = []
    for root, dirs, names in os.walk(folder, followlinks=False):
        dirs[:] = [d for d in dirs if not (exclude_development and d.casefold() in DEVELOPMENT_DIRS)
                   and not os.path.islink(os.path.join(root,d))
                   and not (os.name=='nt' and os.path.isjunction(os.path.join(root,d)))]
        for name in names:
            path = Path(root) / name
            if path.is_symlink(): continue
            files.append(path)
            if len(files) >= 256: break
        if len(files) >= 256: break
    if not files: raise ValueError('측정할 파일이 없습니다.')
    def read(path):
        control.check()
        try:
            with path.open('rb') as f: return len(f.read(1024*1024))
        except OSError: return 0
    results = []
    for repeat in range(3):
        for workers in ((1,2,4,8) if repeat % 2 == 0 else (8,4,2,1)):
            start = time.perf_counter()
            with ThreadPoolExecutor(max_workers=workers) as pool:
                size = sum(pool.map(read,files))
            results.append({'workers':workers,'seconds':time.perf_counter()-start,'bytes':size})
    if not any(r['bytes'] for r in results): raise ValueError('읽을 수 있는 비어 있지 않은 파일이 없습니다.')
    medians = {w:statistics.median(r['seconds'] for r in results if r['workers']==w) for w in (1,2,4,8)}
    return {'workers':min(medians,key=medians.get), 'measurements':results,
            'note':'최대 256개 파일 앞 1 MiB 읽기. OS 캐시 영향 있음. 이 폴더에서만 유효.'}
