import json
from pathlib import Path
import sqlite3
import time
import tkinter as tk
from unittest.mock import patch
from organizer_v2.gui import App

def pump(root, app):
    deadline=time.monotonic()+15
    while time.monotonic()<deadline:
        root.update(); time.sleep(.01)
        if not app.busy and (app.view_future is None or app.view_future.done()) and app.events.empty():
            return
    raise AssertionError('Tk worker did not complete')

def test_gui_scan_filter_select_preview_export(tmp_path):
    folder=tmp_path/'generated';folder.mkdir()
    (folder/'a.txt').write_text('테스트 내용',encoding='utf-8');(folder/'b.txt').write_text('테스트 내용',encoding='utf-8')
    root=tk.Tk();root.withdraw();app=App(root,tmp_path/'state')
    try:
        pump(root,app);app.folders.insert('end',str(folder));app.scan();pump(root,app)
        assert len(app.rows)==2
        assert sum(r['checked'] for r in app.rows.values())==1
        app.select_page(False);pump(root,app);assert not any(r['checked'] for r in app.rows.values())
        app.auto_select();pump(root,app);assert sum(r['checked'] for r in app.rows.values())==1
        app.search.set('missing');app.load_page();pump(root,app);assert not app.rows;assert '필터 숨김 1' in app.summary.get()
        app.search.set('');app.load_page();pump(root,app)
        iid=next(iter(app.rows));app.tree.selection_set(iid);app.show_preview();pump(root,app)
        assert len([c for c in root.winfo_children() if isinstance(c,tk.Toplevel)])==1
        for suffix in ('json','csv'):
            target=tmp_path/('result.'+suffix)
            with patch('organizer_v2.gui.filedialog.asksaveasfilename',return_value=str(target)):
                app.export();pump(root,app)
            assert target.stat().st_size>0
            if suffix=='json':assert len(json.loads(target.read_text(encoding='utf-8')))==2
        with patch('organizer_v2.gui.messagebox.showinfo') as shown:
            app.delete(True);pump(root,app);assert shown.called
        assert len(list(folder.glob('*.txt')))==2
    finally:
        for job in root.tk.call('after','info'):root.after_cancel(job)
        app.close()
