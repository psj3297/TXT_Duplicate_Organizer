"""Actual Tk rendering benchmark: legacy complete tree vs v2 300-row page."""
import json
from pathlib import Path
import sys
import time
import tkinter as tk
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'tools'))
from benchmark import legacy
from organizer_v2.gui import App

def main():
    results=[];old=legacy()
    for n in (1000,10000,100000):
        root=tk.Tk();root.withdraw();app=old.NovelOrganizerApp(root);app.scan_started=time.perf_counter()
        rows=[old.FileRecord(str(i),i//2,'내용 100% 동일',str(ROOT/'.bench-gui'/f'file-{i}.txt'),1000,1700000000.) for i in range(n)]
        done=[]
        with patch.object(old.messagebox,'showinfo',lambda *args:done.append(True)):
            start=time.perf_counter();app._render_results(rows,n,0)
            while not done:root.update();time.sleep(.001)
            results.append({'version':'v1','total_rows':n,'rendered_rows':n,'seconds':time.perf_counter()-start})
        app._close()
        root=tk.Tk();root.withdraw();app=App(root,ROOT/'.test-gui-bench'/str(n))
        # Rendering gets only the current page, independently of total result cardinality.
        page=[{'gid':i//2,'id':i+1,'kind':'exact','path':str(ROOT/'.bench-gui'/f'file-{i}.txt'),'size':1000,'mtime':1700000000000000000,'reason':'SHA-256 + bytes','checked':i%2} for i in range(300)]
        start=time.perf_counter();app.render(page,n,n//2,0);root.update_idletasks()
        results.append({'version':'v2','total_rows':n,'rendered_rows':300,'seconds':time.perf_counter()-start})
        app.close()
    (ROOT/'reports'/'gui_benchmark.json').write_text(json.dumps(results,indent=2));print(json.dumps(results))

if __name__=='__main__':main()
