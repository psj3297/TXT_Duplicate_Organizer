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
    from organizer_v2 import __version__
    from organizer_v2.storage import data_dir, InstanceLock
    lock = InstanceLock(data_dir())
    started = time.perf_counter()
    root = tk.Tk()
    if args.smoke_test: root.withdraw()
    app = App(root)
    if args.smoke_test:
        def finish():
            root.update_idletasks()
            ready = time.perf_counter()-started
            from organizer_v2.sample_ratio import NATIVE
            assert not getattr(sys,'frozen',False) or NATIVE is not None, 'native scorer missing from release'
            from organizer_v2.engine import Engine
            from organizer_v2.safety import Deleter
            from organizer_v2.recycle_backend import StrictRecycleSink
            from win32com.server.exception import COMException
            import tempfile
            import win32file
            folder = Path(tempfile.mkdtemp(prefix='smoke-',dir=data_dir()))
            source = folder/'generated';source.mkdir()
            content = '생성한 소설 테스트입니다.\n둘째 줄입니다.\n'
            for name,encoding in [('a.txt','utf-8'),('b.txt','utf-8'),('c.txt','cp949')]:
                (source/name).write_bytes(content.encode(encoding))
            try: StrictRecycleSink(str(source/'a.txt')).PreDeleteItem(0,None)
            except COMException: veto = True
            else: raise RuntimeError('Recycle-only veto failed')
            engine = Engine(folder/'cache.db')
            try:
                result = engine.scan([str(source)])
                assert result['total']==3 and result['groups']==2
                deletion = Deleter(engine,folder/'history.jsonl').execute()
                assert deletion['validated']==1
                assert win32file.GetVolumePathName(str(source))
            finally: engine.close()
            Path(args.smoke_test).write_text(json.dumps({'version':__version__,'tk':root.tk.call('info','patchlevel'),'ready_seconds':ready,'frozen':bool(getattr(sys,'frozen',False)),'native_scorer':NATIVE is not None,'scan':result,'dry_run':deletion,'recycle_backend_import':True,'recycle_veto':veto}),encoding='utf-8')
            app.close()
        root.after(700,finish)
    try: root.mainloop()
    finally: lock.close()

if __name__ == '__main__':
    try: main()
    except Exception:
        import traceback
        from organizer_v2.storage import data_dir
        (data_dir()/'startup_error.log').write_text(traceback.format_exc(),encoding='utf-8')
        raise
