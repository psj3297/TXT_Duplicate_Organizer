"""Reconstructed baseline EXE; imports the unmodified supplied v1 source."""
import argparse
import json
from pathlib import Path
import sys
import time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import TXT파일중복정리기 as legacy

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--smoke-test');args=parser.parse_args()
    start=time.perf_counter();root=legacy.tk.Tk()
    if args.smoke_test:root.withdraw()
    app=legacy.NovelOrganizerApp(root)
    if args.smoke_test:
        def finish():
            root.update_idletasks()
            Path(args.smoke_test).write_text(json.dumps({'version':'1.3.0','reconstructed_baseline':True,'ready_seconds':time.perf_counter()-start,'frozen':bool(getattr(sys,'frozen',False))}))
            app._close()
        root.after(700,finish)
    root.mainloop()

if __name__=='__main__':main()
