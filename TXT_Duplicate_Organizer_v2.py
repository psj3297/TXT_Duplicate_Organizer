"""v2 entry point. Original v1 source remains untouched."""
import argparse
import json
import os
from pathlib import Path
import sys
import time

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--smoke-test',metavar='REPORT')
    args = parser.parse_args()
    import tkinter as tk
    from organizer_v2.gui import App
    started = time.perf_counter()
    root = tk.Tk()
    if args.smoke_test: root.withdraw()
    app = App(root)
    if args.smoke_test:
        def finish():
            root.update_idletasks()
            Path(args.smoke_test).write_text(json.dumps({'version':'2.0.0','tk':root.tk.call('info','patchlevel'),'ready_seconds':time.perf_counter()-started,'frozen':bool(getattr(sys,'frozen',False))}),encoding='utf-8')
            app.close()
        root.after(700,finish)
    root.mainloop()

if __name__ == '__main__':
    try: main()
    except Exception:
        import traceback
        from organizer_v2.storage import data_dir
        (data_dir()/'startup_error.log').write_text(traceback.format_exc(),encoding='utf-8')
        raise
