from __future__ import annotations
import csv
from concurrent.futures import ThreadPoolExecutor
import difflib
import json
import os
from pathlib import Path
import queue
import sqlite3
import subprocess
import threading
import time
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from .engine import Engine, Options, Control, Cancelled, encodings
from . import __version__
from .safety import Deleter
from .storage import data_dir, load_settings, save_settings
from .calibrate import calibrate

KINDS = {'전체':'','완전 동일':'exact','정규화 내용 동일':'normalized','내용 유사(표본)':'similar','파일명 유사':'name'}
LABELS = {v:k for k,v in KINDS.items()}
MODES = {'TXT 소설':'novel','모든 파일':'all','지정 확장자':'custom'}
RULES = {'경로 순':'path','용량 큰 파일':'large','최신 파일':'new','오래된 파일':'old','파일명 짧은 파일':'short','파일명 긴 파일':'long'}
PAGE = 300

def connect(path):
    db = sqlite3.connect(path, timeout=30); db.row_factory = sqlite3.Row
    return db

def preview(path):
    encoding = encodings(path)[0]
    with open(path,'rb') as f:
        size = os.fstat(f.fileno()).st_size
        first = f.read(65536); offset = max(0,size-65536)
        if encoding.startswith('utf-16'): offset -= offset % 2
        f.seek(offset); last = f.read(65536)
    if encoding == 'utf-8':
        import codecs
        try: codecs.getincrementaldecoder('utf-8')().decode(first,final=False)
        except UnicodeError: encoding = 'cp949'
    text = '\n'.join(first.decode(encoding,errors='replace').lstrip('\ufeff').splitlines()[:32])
    tail = '\n'.join(last.decode(encoding,errors='replace').splitlines()[-32:])
    return f'인코딩: {encoding} · {size:,} bytes (미리보기 추정)\n━━ 앞 32줄 ━━\n{text}\n━━ 끝 32줄 ━━\n{tail}'

class App:
    def __init__(self, root, state_dir=None):
        self.root = root; self.home = Path(state_dir or data_dir()); self.home.mkdir(parents=True,exist_ok=True)
        self.database = self.home / 'cache.db'; self.settings_path = self.home / 'settings.json'
        self.settings = load_settings(self.settings_path)
        Engine(self.database).close()
        self.events = queue.Queue(); self.control = Control(); self.busy = False; self.closing = False
        self.page = 0; self.rows = {}; self.order = 'gid'; self.descending = False
        self.view_token = 0; self.filter_job = None; self.scan_progress = None
        self.view_pool = ThreadPoolExecutor(max_workers=1,thread_name_prefix='result-view')
        self.view_future = None
        root.title(f'TXT 파일 중복 정리기 Pro v{__version__}'); root.geometry('1500x870'); root.minsize(1100,700)
        self.mode = tk.StringVar(value=self.settings.get('mode','TXT 소설'))
        self.extensions = tk.StringVar(value=self.settings.get('extensions','.txt'))
        self.threshold = tk.StringVar(value=str(self.settings.get('threshold',88)))
        self.tolerance = tk.StringVar(value=str(self.settings.get('tolerance',1)))
        self.workers = tk.StringVar(value=str(self.settings.get('workers',0)))
        self.exclude_development = tk.BooleanVar(value=self.settings.get('exclude_development',True))
        self.storage = tk.StringVar(value=self.settings.get('storage','자동'))
        self.rule = tk.StringVar(value=self.settings.get('rule','경로 순'))
        self.kind = tk.StringVar(value='전체'); self.search = tk.StringVar()
        self.status = tk.StringVar(value='대기 중 · 완전 중복만 자동 선택됩니다.')
        self.summary = tk.StringVar(); self.progress = tk.DoubleVar()
        self.controls = []
        self.build()
        for folder in self.settings.get('folders',[]): self.folders.insert('end',folder)
        root.protocol('WM_DELETE_WINDOW',self.close); root.after(50,self.poll)
        self.load_page()

    def button(self,parent,text,command,tracked=True):
        b = ttk.Button(parent,text=text,command=command); b.pack(side='left',padx=3,pady=3)
        if tracked: self.controls.append(b)
        return b

    def build(self):
        frame = ttk.Frame(self.root,padding=10); frame.pack(fill='x')
        top = ttk.Frame(frame); top.pack(fill='x')
        self.folders = tk.Listbox(top,height=3,width=70); self.folders.pack(side='left',fill='x',expand=True)
        self.button(top,'폴더 추가',self.add_folder)
        self.button(top,'목록 비우기',lambda:self.folders.delete(0,'end'))
        self.button(top,'검사 시작',self.scan)
        self.button(top,'일시정지 / 재개',self.pause,False)
        self.button(top,'취소',lambda:self.control.cancel(),False)
        options = ttk.Frame(frame); options.pack(fill='x',pady=5)
        for label,var,values,width in [('검사 모드',self.mode,list(MODES),14),('저장장치',self.storage,['자동','HDD','SSD','NVMe'],8),('남길 파일',self.rule,list(RULES),16)]:
            ttk.Label(options,text=label).pack(side='left')
            combo = ttk.Combobox(options,textvariable=var,values=values,width=width,state='readonly'); combo.pack(side='left',padx=4)
            self.controls.append(combo)
        for label,var,width in [('확장자',self.extensions,12),('유사도 %',self.threshold,5),('크기 오차 %',self.tolerance,5),('스레드(0=측정값)',self.workers,4)]:
            ttk.Label(options,text=label).pack(side='left')
            entry = ttk.Entry(options,textvariable=var,width=width); entry.pack(side='left',padx=3); self.controls.append(entry)
        self.button(frame,'선택 폴더 읽기 성능 측정',self.calibration)
        self.button(frame,'캐시 초기화',self.clear_cache)
        self.button(frame,'검사 오류 보기',self.issues)
        check = ttk.Checkbutton(frame,text='개발 환경 폴더 제외',variable=self.exclude_development)
        check.pack(side='left',padx=8); self.controls.append(check)
        progress = ttk.Frame(self.root,padding=(10,0)); progress.pack(fill='x')
        ttk.Progressbar(progress,variable=self.progress,maximum=100).pack(fill='x')
        ttk.Label(progress,textvariable=self.status).pack(anchor='w')
        filters = ttk.Frame(self.root,padding=10); filters.pack(fill='x')
        combo = ttk.Combobox(filters,textvariable=self.kind,values=list(KINDS),state='readonly',width=20); combo.pack(side='left'); self.controls.append(combo)
        combo.bind('<<ComboboxSelected>>',lambda e:self.filter_changed())
        ttk.Label(filters,text='검색(같은 그룹 함께 표시):').pack(side='left',padx=6)
        entry = ttk.Entry(filters,textvariable=self.search,width=35); entry.pack(side='left'); self.controls.append(entry)
        self.search.trace_add('write',lambda *args:self.filter_changed())
        self.button(filters,'이전 페이지',lambda:self.turn_page(-1))
        self.button(filters,'다음 페이지',lambda:self.turn_page(1))
        ttk.Label(filters,textvariable=self.summary).pack(side='right')
        body = ttk.Frame(self.root); body.pack(fill='both',expand=True,padx=10)
        columns = ('check','gid','kind','name','size','mtime','reason','path')
        self.tree = ttk.Treeview(body,columns=columns,show='headings',selectmode='extended')
        for col,label,width in zip(columns,('선택','그룹','분류','파일명','bytes','수정일','판정 근거 / 점수','경로'),(45,60,130,240,85,150,350,400)):
            self.tree.heading(col,text=label,command=lambda c=col:self.sort(c)); self.tree.column(col,width=width,minwidth=40)
        vertical = ttk.Scrollbar(body,orient='vertical',command=self.tree.yview)
        horizontal = ttk.Scrollbar(body,orient='horizontal',command=self.tree.xview)
        self.tree.configure(yscrollcommand=vertical.set,xscrollcommand=horizontal.set)
        self.tree.grid(row=0,column=0,sticky='nsew'); vertical.grid(row=0,column=1,sticky='ns'); horizontal.grid(row=1,column=0,sticky='ew')
        body.rowconfigure(0,weight=1); body.columnconfigure(0,weight=1)
        self.tree.bind('<Button-1>',self.click); self.tree.bind('<space>',lambda e:self.toggle())
        self.tree.bind('<Double-1>',lambda e:self.open_file()); self.tree.bind('<Button-3>',self.context)
        self.tree.tag_configure('selected',background='#ffe4e4')
        ttk.Label(self.root,text='체크/Space: 선택 · 더블클릭: 파일 열기 · 우클릭: 파일 작업 · 유사 후보는 직접 검토 · 점수는 동일 확률이 아닙니다.').pack(anchor='w',padx=12)
        actions = ttk.Frame(self.root,padding=8); actions.pack(fill='x')
        for text,callback in [('페이지 전체 선택',lambda:self.select_page(True)),('페이지 선택 해제',lambda:self.select_page(False)),('선택 반전',lambda:self.select_page(None)),('완전 중복 자동 선택',self.auto_select),('내용 비교',self.show_preview),('CSV / JSON 내보내기',self.export),('Dry-run',lambda:self.delete(True)),('휴지통 이동',lambda:self.delete(False)),('삭제 이력 / 복구',self.history)]:
            self.button(actions,text,callback)

    def set_busy(self,value):
        self.busy = value
        for widget in self.controls:
            widget.configure(state='disabled' if value else ('readonly' if isinstance(widget,ttk.Combobox) else 'normal'))

    def task(self, function, callback=None):
        if self.busy: return
        self.set_busy(True)
        def worker():
            try: self.events.put(('done',(callback,function())))
            except Exception as exc: self.events.put(('error',str(exc)))
        threading.Thread(target=worker,daemon=False).start()

    def poll(self):
        if self.scan_progress:
            p = self.scan_progress; self.scan_progress = None
            self.progress.set(100*p['done']/p['stage_total'] if p['stage_total'] else 0)
            hits = p['cache_hits']; misses = p['cache_misses']
            eta = '?' if p['eta'] is None else f"{p['eta']:.0f}초"
            self.status.set(f"{p['stage']} {p['done']:,}/{p['stage_total'] or '?'} · {p['rate']:.0f} 파일/초 · {p['logical_read_bytes']/max(p['elapsed'],.001)/1048576:.1f} MiB/초 · 경과 {p['elapsed']:.1f}초 · 단계 예상 {eta} · 캐시 {hits/max(1,hits+misses):.0%} · 오류 {p['errors']}")
        try:
            for _ in range(20):
                event,payload = self.events.get_nowait()
                if event == 'done':
                    self.set_busy(False); callback,result = payload
                    if callback and not self.closing: callback(result)
                elif event == 'error':
                    self.set_busy(False); self.status.set(payload)
                    if not self.closing: messagebox.showerror('작업 결과',payload,parent=self.root)
                elif event == 'page':
                    if payload[0] == self.view_token: self.render(*payload[1:])
        except queue.Empty: pass
        if self.closing and not self.busy: self.root.destroy(); return
        self.root.after(50,self.poll)

    def add_folder(self):
        folder = filedialog.askdirectory()
        if folder and folder not in self.folders.get(0,'end'): self.folders.insert('end',folder)

    def save(self):
        self.settings.update(folders=list(self.folders.get(0,'end')),mode=self.mode.get(),extensions=self.extensions.get(),threshold=self.threshold.get(),tolerance=self.tolerance.get(),workers=self.workers.get(),storage=self.storage.get(),rule=self.rule.get())
        self.settings['exclude_development'] = self.exclude_development.get()
        save_settings(self.settings_path,self.settings)

    def scan(self):
        roots = list(self.folders.get(0,'end'))
        try:
            if not roots or not all(os.path.isdir(p) for p in roots): raise ValueError('유효한 폴더를 추가하세요.')
            threads = int(self.workers.get())
            automatic = threads == 0
            if not threads:
                profiles = self.settings.get('profiles',{})
                threads = min(profiles.get(p+'|'+self.storage.get(),{}).get('workers',1) for p in roots)
            options = Options(MODES[self.mode.get()],self.extensions.get(),float(self.threshold.get())/100,float(self.tolerance.get())/100,threads)
            options.exclude_development = self.exclude_development.get()
            options.validate(); self.save()
        except (ValueError,KeyError) as exc:
            messagebox.showerror('설정',str(exc)); return
        self.view_token += 1
        self.control = Control(); self.page = 0; self.status.set(f'준비 중 · {threads}개 스레드')
        def work():
            measured = {}
            if automatic:
                profiles = self.settings.get('profiles',{})
                for folder in roots:
                    key = folder+'|'+self.settings.get('storage','자동')
                    if key not in profiles:
                        try: measured[key] = calibrate(folder,self.control,options.exclude_development)
                        except ValueError as exc:
                            measured[key] = {'workers':1,'measurements':[],'note':str(exc)+'; 보수적 1개 사용'}
                available = {**profiles,**measured}
                options.workers = min(available[p+'|'+self.settings.get('storage','자동')]['workers'] for p in roots)
            engine = Engine(self.database,options,self.control,lambda p:setattr(self,'scan_progress',p))
            try:
                result = engine.scan(roots); result['measured_profiles'] = measured
                return result
            finally: engine.close()
        def done(result):
            self.settings.setdefault('profiles',{}).update(result.pop('measured_profiles',{})); self.save()
            self.status.set(f"완료 · {result['total']:,}개 · {result['groups']:,}그룹 · {result['seconds']:.2f}초 · 오류 {result['errors']}개 · 완전 중복만 자동 선택")
            self.load_page()
        self.task(work,done)

    def pause(self):
        if not self.busy: return
        if self.control.running.is_set(): self.control.running.clear(); self.status.set('일시정지')
        else: self.control.running.set(); self.status.set('재개 중')

    def criteria(self):
        return KINDS[self.kind.get()], '%' + self.search.get().replace('\\','\\\\').replace('%','\\%').replace('_','\\_') + '%'

    @staticmethod
    def condition():
        return "(?='' OR g.kind=?) AND EXISTS(SELECT 1 FROM members mm JOIN files ff ON ff.id=mm.fid WHERE mm.gid=g.gid AND ff.path LIKE ? ESCAPE '\\')"

    def load_page(self):
        if self.busy: return
        self.view_token += 1; token = self.view_token
        kind,query = self.criteria(); page = self.page; order = self.order; desc = self.descending
        def work():
            try:
                with connect(self.database) as db:
                    db.set_progress_handler(lambda: int(token != self.view_token),1000)
                    where = self.condition() + ' AND f.valid=1'
                    base = ' FROM members m JOIN groups g USING(gid) JOIN files f ON f.id=m.fid WHERE ' + where
                    params = (kind,kind,query)
                    count = db.execute('SELECT COUNT(*)' + base,params).fetchone()[0]
                    sort = {'gid':'g.gid','kind':'g.kind','name':'f.name','size':'f.size','mtime':'f.mtime','reason':'g.confidence','path':'f.path'}.get(order,'g.gid')
                    rows = [dict(r) for r in db.execute('SELECT g.*,f.*,EXISTS(SELECT 1 FROM selected s WHERE s.fid=f.id) checked' + base + ' ORDER BY ' + sort + (' DESC' if desc else '') + ',g.gid,f.id LIMIT ? OFFSET ?',(*params,PAGE,page*PAGE))]
                    selected = db.execute('SELECT COUNT(*) FROM selected').fetchone()[0]
                    hidden = db.execute('SELECT COUNT(*) FROM selected s WHERE NOT EXISTS(SELECT 1'+base+' AND f.id=s.fid)',params).fetchone()[0]
                self.events.put(('page',(token,rows,count,selected,hidden)))
            except Exception as exc:
                if token == self.view_token: self.events.put(('error',str(exc)))
        if self.view_future: self.view_future.cancel()
        self.view_future = self.view_pool.submit(work)

    def render(self,rows,count,selected,hidden):
        start = time.perf_counter()
        self.tree.delete(*self.tree.get_children()); self.rows.clear()
        for row in rows:
            iid = f"{row['gid']}:{row['id']}"; self.rows[iid] = row
            self.tree.insert('','end',iid=iid,values=('☑' if row['checked'] else '☐',row['gid'],LABELS[row['kind']],Path(row['path']).name,f"{row['size']:,}",time.strftime('%Y-%m-%d %H:%M:%S',time.localtime(row['mtime']/1e9)),row['reason'],row['path']),tags=('selected',) if row['checked'] else ())
        self.summary.set(f'{self.page+1} 페이지 / {count:,}행 · 선택 {selected:,} · 필터 숨김 {hidden:,}')
        self.last_render_seconds = time.perf_counter()-start

    def filter_changed(self):
        if self.filter_job: self.root.after_cancel(self.filter_job)
        def apply(): self.page=0; self.load_page()
        self.filter_job = self.root.after(250,apply)

    def turn_page(self,delta):
        if delta>0 and len(self.rows)<PAGE: return
        self.page = max(0,self.page+delta); self.load_page()

    def sort(self,col):
        if self.busy or col=='check': return
        self.descending = not self.descending if self.order==col else False; self.order=col; self.load_page()

    def click(self,event):
        if self.tree.identify_column(event.x)=='#1':
            iid = self.tree.identify_row(event.y)
            if iid: self.toggle([iid])

    def toggle(self,iids=None):
        self.change_checks(iids or self.tree.selection(),None)

    def select_page(self,value): self.change_checks(list(self.rows),value)

    def change_checks(self,iids,value):
        ids = {self.rows[i]['id']: self.rows[i]['checked'] for i in iids if i in self.rows}
        def work():
            with connect(self.database) as db:
                for fid,checked in ids.items():
                    target = not checked if value is None else value
                    db.execute('INSERT OR IGNORE INTO selected VALUES(?)' if target else 'DELETE FROM selected WHERE fid=?',(fid,))
        self.task(work,lambda _:self.load_page())

    def auto_select(self):
        rule = RULES[self.rule.get()]
        def work():
            e = Engine(self.database)
            try: e.auto_select(rule)
            finally: e.close()
        self.task(work,lambda _:self.load_page())

    def focused(self):
        return self.rows.get(self.tree.focus())

    def open_file(self):
        row = self.focused()
        if not self.busy and row:
            try: os.startfile(row['path'])
            except OSError as exc: messagebox.showerror('열기',str(exc))

    def context(self,event):
        iid = self.tree.identify_row(event.y)
        if iid not in self.rows: return
        self.tree.focus(iid); self.tree.selection_set(iid)
        menu = tk.Menu(self.root,tearoff=False)
        menu.add_command(label='파일 열기',command=self.open_file)
        menu.add_command(label='위치 열기',command=lambda:subprocess.Popen(['explorer.exe','/select,',self.rows[iid]['path']]))
        menu.add_command(label='경로 복사',command=lambda:(self.root.clipboard_clear(),self.root.clipboard_append(self.rows[iid]['path'])))
        menu.add_command(label='내용 비교',command=self.show_preview)
        menu.add_separator()
        for label,value in [('그룹 선택',True),('그룹 선택 해제',False),('그룹 선택 반전',None)]:
            menu.add_command(label=label,command=lambda v=value:self.group_selection(self.rows[iid]['gid'],v))
        try: menu.tk_popup(event.x_root,event.y_root)
        finally: menu.grab_release()

    def group_selection(self,gid,value):
        def work():
            with connect(self.database) as db:
                for row in db.execute('SELECT fid,EXISTS(SELECT 1 FROM selected s WHERE s.fid=m.fid) checked FROM members m WHERE gid=?',(gid,)):
                    target = not row['checked'] if value is None else value
                    db.execute('INSERT OR IGNORE INTO selected VALUES(?)' if target else 'DELETE FROM selected WHERE fid=?',(row['fid'],))
        self.task(work,lambda _:self.load_page())

    def show_preview(self):
        selected = [self.rows[i] for i in self.tree.selection() if i in self.rows]
        if not selected: return
        row = selected[0]
        def work():
            candidates = selected[:2]
            if len(candidates)==1:
                with connect(self.database) as db:
                    other = db.execute('SELECT f.* FROM members m JOIN files f ON f.id=m.fid WHERE m.gid=? AND f.id<>? AND f.valid=1 LIMIT 1',(row['gid'],row['id'])).fetchone()
                    if other: candidates.append(dict(other))
            return [(r['path'],preview(r['path'])) for r in candidates]
        def done(results):
            win = tk.Toplevel(self.root); win.title('앞·뒤 내용 비교 (제한된 미리보기)'); win.geometry('1200x720')
            pane = ttk.Panedwindow(win,orient='horizontal'); pane.pack(fill='both',expand=True)
            left_lines = set(results[0][1].splitlines()) if results else set()
            right_lines = set(results[-1][1].splitlines()) if results else set()
            for i,(path,body) in enumerate(results):
                frame = ttk.Frame(pane); pane.add(frame,weight=1)
                ttk.Label(frame,text=path,wraplength=550).pack()
                text = tk.Text(frame,wrap='word'); text.pack(fill='both',expand=True)
                text.tag_configure('diff',background='#fff2b0')
                for line in body.splitlines(): text.insert('end',line+'\n',('diff',) if line not in (right_lines if i==0 else left_lines) else ())
                text.configure(state='disabled')
        self.task(work,done)

    def delete(self,dry):
        kind,query = self.criteria()
        self.control = Control()
        def plan():
            with connect(self.database) as db:
                db.set_progress_handler(lambda:int(self.control.cancelled.is_set()),1000)
                selected = db.execute('SELECT COUNT(*) FROM selected').fetchone()[0]
                hidden = db.execute('SELECT COUNT(*) FROM selected s WHERE NOT EXISTS(SELECT 1 FROM members m JOIN groups g USING(gid) JOIN files f ON f.id=m.fid WHERE '+self.condition()+' AND f.id=s.fid)',(kind,kind,query)).fetchone()[0]
                similar = db.execute("SELECT COUNT(*) FROM selected s WHERE NOT EXISTS(SELECT 1 FROM members m JOIN groups g USING(gid) WHERE m.fid=s.fid AND g.kind='exact')").fetchone()[0]
                return selected,hidden,similar
        self.task(plan,lambda counts:self.confirm_delete(dry,*counts))

    def confirm_delete(self,dry,selected,hidden,similar):
        if not selected: return
        reviewed = False
        if similar:
            reviewed = messagebox.askyesno('유사 후보 직접 검토',f'완전 동일이 아닌 선택 파일 {similar}개가 있습니다.\n내용·회차·판본을 직접 비교하여 제거해도 되는 파일임을 확인했습니까?')
            if not reviewed: return
        if not dry and not messagebox.askyesno('휴지통 이동',f'선택 {selected}개 · 필터에 숨겨진 선택 {hidden}개 포함\n그룹별 보존 및 내용 재검증 후 휴지통으로 이동합니다. 계속할까요?'): return
        self.control = Control()
        def work():
            e = Engine(self.database,control=self.control)
            try: return Deleter(e,self.home/'deletion_history.jsonl').execute(dry,reviewed)
            finally: e.close()
        def done(result):
            messagebox.showinfo('Dry-run' if dry else '휴지통 이동',json.dumps(result,ensure_ascii=False,indent=2)); self.load_page()
        self.task(work,done)

    def export(self):
        target = filedialog.asksaveasfilename(defaultextension='.csv',filetypes=[('CSV','*.csv'),('JSON','*.json')])
        if not target: return
        def work():
            with connect(self.database) as db, open(target,'w',encoding='utf-8-sig' if target.lower().endswith('.csv') else 'utf-8',newline='') as f:
                rows = db.execute('SELECT g.gid,g.kind,g.confidence,g.reason,f.path,f.size,f.mtime,f.valid FROM groups g JOIN members m USING(gid) JOIN files f ON f.id=m.fid ORDER BY g.gid,f.id')
                keys = [c[0] for c in rows.description]
                if target.lower().endswith('.csv'):
                    writer = csv.writer(f); writer.writerow(keys)
                    for row in rows:
                        writer.writerow(["'"+v if isinstance(v,str) and v.startswith(('=','+','-','@')) else v for v in row])
                else:
                    f.write('[\n'); first=True
                    for row in rows:
                        if not first: f.write(',\n')
                        json.dump(dict(row),f,ensure_ascii=False); first=False
                    f.write('\n]')
            return target
        self.task(work,lambda _:self.status.set('전체 결과 내보내기 완료'))

    def text_window(self,title,body):
        win = tk.Toplevel(self.root); win.title(title); win.geometry('1000x600')
        text = tk.Text(win,wrap='word'); text.pack(fill='both',expand=True); text.insert('end',body); text.configure(state='disabled')
        return win

    def history(self):
        path = self.home/'deletion_history.jsonl'
        body = 'intent만 있는 항목은 비정상 종료로 결과를 확정하지 못한 작업입니다.\n휴지통에서 원래 위치와 이름을 확인 후 복원하세요. 비워진 휴지통은 앱에서 복구할 수 없습니다.\n\n'
        if path.exists():
            with path.open('rb') as f: f.seek(max(0,path.stat().st_size-128*1024)); body += f.read().decode('utf-8',errors='replace')
        win = self.text_window('삭제 이력 / Windows 휴지통 복구',body)
        ttk.Button(win,text='Windows 휴지통 열기 · 선택 파일 복원',command=lambda:subprocess.Popen(['explorer.exe','shell:RecycleBinFolder'])).pack()

    def issues(self):
        with connect(self.database) as db: body = '\n'.join(f"{r[0]}: {r[1]}" for r in db.execute('SELECT * FROM issues LIMIT 1000'))
        self.text_window('검사 오류 (최대 1,000개)',body or '오류 없음')

    def clear_cache(self):
        def work():
            with connect(self.database) as db:
                for table in ('cache','decode_errors','content_scores'):
                    db.execute('DELETE FROM '+table)
        self.task(work,lambda _:self.status.set('해시 캐시 초기화 완료 · 결과/이력 보존'))

    def calibration(self):
        folders = self.folders.get(0,'end')
        if not folders: return
        folder = folders[self.folders.curselection()[0]] if self.folders.curselection() else folders[0]
        self.control = Control()
        def done(result):
            self.settings.setdefault('profiles',{})[folder+'|'+self.storage.get()] = result; self.save()
            self.status.set(f"이 폴더 실측 선택: {result['workers']}개 스레드 · OS 캐시 영향 포함")
        exclude = self.exclude_development.get()
        self.task(lambda:calibrate(folder,self.control,exclude),done)

    def close(self):
        self.save()
        self.view_token += 1
        self.view_pool.shutdown(wait=False,cancel_futures=True)
        if self.busy:
            self.closing = True; self.control.cancel(); self.status.set('작업을 안전하게 종료하는 중...')
        else: self.root.destroy()
