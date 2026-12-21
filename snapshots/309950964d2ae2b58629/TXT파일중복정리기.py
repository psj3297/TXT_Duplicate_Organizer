import os
import hashlib
import difflib
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
import re
try:
    import send2trash  # pip install send2trash
except ImportError:
    send2trash = None
import time
from datetime import datetime
import concurrent.futures # 병렬 처리를 위해 추가

# ── 정규화 시 제거할 장르/상태 키워드 ──────────────────────────────────────
REMOVE_KEYWORDS = [
    "[무협]", "[판타지]", "[로판]", "[현판]", "[현대]", "[SF]", "[BL]",
    "(완)", "(완결)", "[완]", "[완결]", "완결", "완", "完",
    "[텍본]", "텍본", "[txt]", "+",
    "[개정판]", "(개정판)", "개정판",
    "[합본]", "(합본)", "합본",
    "[외전]", "(외전)", "외전",
    "번외", "단행본"
]

# 날짜 패턴 (예: 24.03.28, 2024-05-12)
DATE_PATTERN = re.compile(r'\d{2,4}[\.\-]\d{1,2}[\.\-]\d{1,2}')
# 명시적 권/부/화 패턴 (예: 2부 4권, 1-3화)
VOLUME_PATTERN = re.compile(r'(\d+)(?:\s*[~\-\.,]\s*(\d+))?\s*(?:권|부|화|편)')


def extract_volume(filename: str):
    name = os.path.splitext(os.path.basename(filename))[0]
    
    matches = list(VOLUME_PATTERN.finditer(name))
    if matches:
        nums = []
        for m in matches:
            nums.append(str(int(m.group(1))))
            if m.group(2):
                nums.append(str(int(m.group(2))))
        return "-".join(nums)
    
    clean_name = name
    for kw in REMOVE_KEYWORDS:
        clean_name = clean_name.replace(kw, "")
    clean_name = DATE_PATTERN.sub("", clean_name)
    
    clean_name = re.sub(r'[\s\[\]\(\)\-\_\.,]+$', '', clean_name)
    match = re.search(r'(\d+)$', clean_name)
    if match:
        return str(int(match.group(1)))
        
    return None


def normalize_filename(filename: str) -> str:
    name = os.path.splitext(os.path.basename(filename))[0]
    
    for kw in REMOVE_KEYWORDS:
        name = name.replace(kw, "")
    name = DATE_PATTERN.sub("", name)
    name = VOLUME_PATTERN.sub("", name)
    name = re.sub(r'\d+[\s\[\]\(\)\-\_\.,]*$', '', name.strip())
    name = re.sub(r'[^가-힣a-zA-Z0-9]', '', name)
    return name.lower()


def calculate_file_hash(filepath: str):
    file_hash = hashlib.blake2b(digest_size=16)
    try:
        with open(filepath, 'rb') as f:
            while chunk := f.read(256 * 1024):
                file_hash.update(chunk)
        return file_hash.hexdigest()
    except OSError:
        return None


def sizes_are_similar(size_a: int, size_b: int, tolerance: float = 0.01) -> bool:
    if size_a == 0 and size_b == 0: return True
    if size_a == 0 or size_b == 0: return False
    return abs(size_a - size_b) / max(size_a, size_b) <= tolerance


def get_date_str(filepath: str) -> str:
    try:
        mtime = os.path.getmtime(filepath)
        return datetime.fromtimestamp(mtime).strftime('%Y-%m-%d %H:%M:%S')
    except OSError:
        return "알 수 없음"


def format_size(size_in_bytes: int) -> str:
    if size_in_bytes < 1024:
        return f"{size_in_bytes} B"
    elif size_in_bytes < 1024 ** 2:
        return f"{size_in_bytes / 1024:.1f} KB"
    elif size_in_bytes < 1024 ** 3:
        return f"{size_in_bytes / (1024 ** 2):.2f} MB"
    else:
        return f"{size_in_bytes / (1024 ** 3):.2f} GB"



import queue
import subprocess
import sys
from collections import OrderedDict
from dataclasses import dataclass

VERSION = "1.3.0"

@dataclass(frozen=True)
class FileRecord:
    iid: str
    group: int
    kind: str
    path: str
    size: int
    mtime: float

    @property
    def name(self):
        return os.path.basename(self.path)


KEEP_RULES = ('용량 큰 파일', '최신 파일', '오래된 파일', '파일명 짧은 파일', '파일명 긴 파일')


def choose_keeper(records, rule):
    # Stable path tie-break keeps the same file on repeated auto-selection.
    records = sorted(records, key=lambda r: (r.path.casefold(), r.path))
    if rule == KEEP_RULES[1]:
        key = lambda r: (r.mtime, r.size)
    elif rule == KEEP_RULES[2]:
        key = lambda r: (-r.mtime, r.size)
    elif rule == KEEP_RULES[3]:
        key = lambda r: (-len(r.name), r.size, r.mtime)
    elif rule == KEEP_RULES[4]:
        key = lambda r: (len(r.name), r.size, r.mtime)
    else:
        key = lambda r: (r.size, r.mtime)
    return max(records, key=key)


def visible_record_ids(records, kind='전체', query=''):
    query = query.strip().casefold()
    matched_groups = {r.group for r in records.values()
                      if (kind == '전체' or r.kind == kind)
                      and (not query or query in r.path.casefold())}
    return {r.iid for r in records.values()
            if r.group in matched_groups and (kind == '전체' or r.kind == kind)}


def read_preview(path, limit=64 * 1024, lines=32):
    """Bounded head/tail read; never read an entire large novel for preview."""
    with open(path, 'rb') as stream:
        size = os.fstat(stream.fileno()).st_size
        head = stream.read(limit)
        tail_start = max(0, size - limit)
        stream.seek(tail_start)
        tail = stream.read(limit) if tail_start else head
    if head.startswith(b'\xff\xfe'):
        encoding = 'utf-16-le'
    elif head.startswith(b'\xfe\xff'):
        encoding = 'utf-16-be'
    elif head.startswith(b'\xef\xbb\xbf'):
        encoding = 'utf-8-sig'
    elif head and head.count(b'\x00') > len(head) // 5:
        encoding = 'utf-16-be' if head[::2].count(b'\x00') > head[1::2].count(b'\x00') else 'utf-16-le'
    else:
        try:
            # Ignore an incomplete UTF-8 character at the bounded sample end.
            import codecs
            codecs.getincrementaldecoder('utf-8')().decode(head, final=False)
            encoding = 'utf-8'
        except UnicodeDecodeError:
            encoding = 'cp949'
    if tail_start:
        if encoding.startswith('utf-16'):
            if tail_start % 2:
                tail = tail[1:]
            newline = '\n'.encode(encoding)
            cut = next((i for i in range(0, len(tail) - 1, 2)
                        if tail[i:i + 2] == newline), -1)
            if cut >= 0:
                tail = tail[cut + 2:]
        else:
            # Drop the first partial line and any split multibyte character.
            cut = tail.find(b'\n')
            if cut >= 0:
                tail = tail[cut + 1:]
    first = head.decode(encoding, errors='replace').lstrip('\ufeff').splitlines()
    last = tail.decode(encoding, errors='replace').lstrip('\ufeff').splitlines()
    return ('\n'.join(first[:lines]), '\n'.join(last[-lines:]), encoding, size)


def scan_duplicates(target_dirs_list, threshold_ratio=0.88, tol_ratio=0.01, status=lambda msg: None, progress=lambda value: None):
    total_start_time = time.time()
    file_list = []
    metadata = {}
    seen_files = set() 
    pending_ui_items = [] # UI 렉 방지를 위해 결과를 모아둘 리스트

    status("파일 탐색 중...")

    for target_dir in target_dirs_list:
        for root_dir, _, files in os.walk(target_dir):
            for filename in files:
                if filename.lower().endswith(".txt"):
                    filepath = os.path.join(root_dir, filename)
                    abs_filepath = os.path.abspath(filepath) 

                    if os.path.normcase(abs_filepath) not in seen_files:
                        seen_files.add(os.path.normcase(abs_filepath))
                        try:
                            stat = os.stat(abs_filepath)
                            metadata[abs_filepath] = (stat.st_size, stat.st_mtime)
                            file_list.append((abs_filepath, stat.st_size))
                        except OSError:
                            pass

    total = len(file_list)
    if total == 0:
        status("텍스트 파일이 없습니다.")
        return [], 0, time.time() - total_start_time

    hash_start_time = time.time()
    group_id = 1
    hash_duplicated_paths: set[str] = set()
    size_groups: dict[int, list[str]] = {}

    for filepath, filesize in file_list:
        size_groups.setdefault(filesize, []).append(filepath)

    files_to_hash = []
    for filesize, paths in size_groups.items():
        if len(paths) > 1:
            for p in paths:
                files_to_hash.append((p, filesize))

    hash_total = len(files_to_hash)
    hash_dict: dict[str, list] = {}

    if hash_total > 0:
        # 병렬 처리로 해시 계산 속도 극대화
        with concurrent.futures.ThreadPoolExecutor() as executor:
            future_to_file = {executor.submit(calculate_file_hash, fp): (fp, sz) for fp, sz in files_to_hash}

            completed_count = 0
            update_interval = max(1, hash_total // 20)

            for future in concurrent.futures.as_completed(future_to_file):
                fp, sz = future_to_file[future]
                try:
                    h = future.result()
                    if h:
                        hash_dict.setdefault(h, []).append((fp, sz))
                except Exception:
                    pass

                completed_count += 1
                if completed_count % update_interval == 0 or completed_count == hash_total:
                    percent = (completed_count / hash_total) * 100
                    progress(percent)
                    status(f"해시 계산 중 (병렬)... {percent:.1f}%")

        for identical_files in hash_dict.values():
            if len(identical_files) > 1:
                for filepath, filesize in identical_files:
                    # 화면에 바로 추가하지 않고 리스트에 모아둠
                    pending_ui_items.append((
                        ("☐", group_id, "내용 100% 동일", os.path.basename(filepath), round(filesize / 1024, 1), "", filepath),
                        filepath
                    ))
                    hash_duplicated_paths.add(filepath)
                group_id += 1
    else:
        status("해시 계산 생략 (크기가 동일한 파일 없음)")

    hash_elapsed = time.time() - hash_start_time
    progress(0.0) 


    candidates = [
        (normalize_filename(fp), extract_volume(os.path.basename(fp)), fp, sz)
        for fp, sz in file_list
        if fp not in hash_duplicated_paths
    ]

    candidates.sort(key=lambda x: x[3])
    n = len(candidates)
    name_update_interval = max(1, n // 20)

    parent = list(range(n))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(i, j):
        root_i = find(i)
        root_j = find(j)
        if root_i != root_j:
            parent[root_i] = root_j

    for i in range(n):
        norm_a, vol_a, path_a, size_a = candidates[i]
        len_a = len(norm_a)
        max_size_b = size_a / (1.0 - tol_ratio) if tol_ratio < 1.0 else float('inf')

        for j in range(i + 1, n):
            norm_b, vol_b, path_b, size_b = candidates[j]

            if size_b > max_size_b: break
            if vol_a != vol_b: continue
            if not sizes_are_similar(size_a, size_b, tol_ratio): continue

            len_b = len(norm_b)
            if len_a + len_b > 0:
                max_possible_ratio = (2.0 * min(len_a, len_b)) / (len_a + len_b)
                if max_possible_ratio < threshold_ratio: continue 
            elif threshold_ratio > 0:
                continue

            # 핵심 최적화: 이름이 완전히 같으면 무거운 difflib 연산 패스
            if norm_a == norm_b:
                similarity = 1.0
            else:
                similarity = difflib.SequenceMatcher(None, norm_a, norm_b).ratio()

            if similarity >= threshold_ratio:
                union(i, j)

        if i % name_update_interval == 0 or i == n - 1:
            percent = ((i + 1) / n) * 100 if n > 0 else 100
            progress(percent)
            status(f"이름 비교 중... {percent:.1f}% (해시 {hash_elapsed:.1f}초)")

    clusters = {}
    for i in range(n):
        clusters.setdefault(find(i), []).append(candidates[i])

    for root_idx, items in clusters.items():
        if len(items) > 1:
            for item in items:
                _, _, path_n, size_n = item
                pending_ui_items.append((
                    ("☐", group_id, "이름 유사", os.path.basename(path_n), round(size_n / 1024, 1), "", path_n),
                    path_n
                ))
            group_id += 1

    total_elapsed = time.time() - total_start_time


    records = [FileRecord(str(index), int(values[1]), values[2], filepath, metadata[filepath][0], metadata[filepath][1]) for index, (values, filepath) in enumerate(pending_ui_items)]
    return records, total, total_elapsed

class NovelOrganizerApp:
    COLUMNS = {
        'check': ('✔', 38), 'group': ('그룹', 55), 'type': ('분류', 112),
        'name': ('파일명', 300), 'size': ('크기', 90),
        'diff': ('크기 차이¹', 105), 'date': ('수정일', 150), 'path': ('경로', 450),
    }

    def __init__(self, root):
        self.root = root
        root.title(f'TXT 파일 중복 정리기 Pro v{VERSION}')
        root.geometry('1420x820')
        root.minsize(1050, 650)
        self.target_dirs = []
        self.similarity_threshold = tk.IntVar(value=88)
        self.size_tolerance = tk.DoubleVar(value=1.0)
        self.keep_rule = tk.StringVar(value=KEEP_RULES[0])
        self.kind_filter = tk.StringVar(value='전체')
        self.search_var = tk.StringVar()
        self.records = {}
        self.groups = {}
        self.group_max = {}
        self._iid_to_path = {}
        self._checked = set()
        self._checked_bytes = 0
        self._visible = set()
        self._attached = set()
        self._order = []
        self._sort_column = None
        self._sort_reverse = False
        self._filter_job = None
        self._busy = False
        self._closed = False
        self.events = queue.Queue()
        self.preview_cache = OrderedDict()
        self.preview_lock = threading.Lock()
        self.preview_window = None
        self.context_menu = None
        self.preview_token = 0
        self._mutating_widgets = []
        self.setup_ui()
        root.protocol('WM_DELETE_WINDOW', self._close)
        root.after(40, self._poll_events)

    def _button(self, parent, text, command, side='left'):
        button = ttk.Button(parent, text=text, command=command)
        button.pack(side=side, padx=3, pady=2)
        self._mutating_widgets.append(button)
        return button

    def setup_ui(self):
        controls = ttk.Frame(self.root)
        controls.pack(fill='x', padx=10, pady=(10, 4))
        row = ttk.Frame(controls)
        row.pack(fill='x')
        self.folder_listbox = tk.Listbox(row, height=3, width=65)
        self.folder_listbox.pack(side='left', fill='x', expand=True)
        buttons = ttk.Frame(row)
        buttons.pack(side='left', padx=6)
        self._button(buttons, '폴더 추가', self.add_folder)
        self._button(buttons, '목록 비우기', self.clear_folders)
        self._button(buttons, '검사 시작', self.start_scan)
        self.progress_var = tk.DoubleVar()
        ttk.Progressbar(row, variable=self.progress_var, maximum=100, length=160).pack(side='right', padx=4)
        self.status_label = ttk.Label(controls, text='대기 중', font=('', 10, 'bold'))
        self.status_label.pack(anchor='w', pady=4)
        options = ttk.Frame(controls)
        options.pack(fill='x')
        for label, var, start, stop, fmt in (
            ('이름 유사도(%):', self.similarity_threshold, 70, 100, '{:.0f}%'),
            ('크기 오차(%):', self.size_tolerance, 0, 10, '{:.1f}%')):
            ttk.Label(options, text=label).pack(side='left')
            display = ttk.Label(options, text=fmt.format(var.get()), width=6)
            scale = ttk.Scale(options, from_=start, to=stop, variable=var, length=145,
                              command=lambda v, d=display, f=fmt: d.config(text=f.format(float(v))))
            scale.pack(side='left', padx=3)
            self._mutating_widgets.append(scale)
            display.pack(side='left', padx=(0, 15))
        ttk.Label(options, text='자동 선택 시 남길 파일:').pack(side='left')
        self.rule_combo = ttk.Combobox(options, textvariable=self.keep_rule,
                                      values=KEEP_RULES, state='readonly', width=20)
        self.rule_combo.pack(side='left', padx=4)
        filters = ttk.Frame(controls)
        filters.pack(fill='x', pady=(7, 3))
        ttk.Label(filters, text='중복 종류:').pack(side='left')
        self.filter_combo = ttk.Combobox(filters, textvariable=self.kind_filter,
                                        values=('전체', '내용 100% 동일', '이름 유사'),
                                        state='readonly', width=16)
        self.filter_combo.pack(side='left', padx=(4, 15))
        self.filter_combo.bind('<<ComboboxSelected>>', lambda e: self._schedule_filter())
        ttk.Label(filters, text='검색(파일명·경로):').pack(side='left')
        self.search_entry = ttk.Entry(filters, textvariable=self.search_var, width=30)
        self.search_entry.pack(side='left', padx=4)
        self.search_var.trace_add('write', lambda *args: self._schedule_filter())
        ttk.Button(filters, text='검색 지우기', command=lambda: self.search_var.set('')).pack(side='left')
        ttk.Label(filters, text='검색 결과는 같은 그룹도 함께 표시').pack(side='left', padx=10)
        self.result_label = ttk.Label(filters, text='결과: 0개')
        self.result_label.pack(side='right')
        frame = ttk.Frame(self.root)
        frame.pack(fill='both', expand=True, padx=10)
        self.tree = ttk.Treeview(frame, columns=list(self.COLUMNS), show='headings', selectmode='extended')
        for col, (label, width) in self.COLUMNS.items():
            self.tree.heading(col, text=label, command=lambda c=col: self._on_header_click(c))
            self.tree.column(col, width=width, minwidth=35,
                             anchor='w' if col in ('name', 'path') else 'center', stretch=col == 'path')
        vertical = ttk.Scrollbar(frame, orient='vertical', command=self.tree.yview)
        horizontal = ttk.Scrollbar(frame, orient='horizontal', command=self.tree.xview)
        self.tree.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        self.tree.grid(row=0, column=0, sticky='nsew')
        vertical.grid(row=0, column=1, sticky='ns')
        horizontal.grid(row=1, column=0, sticky='ew')
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)
        self.tree.tag_configure('checked', background='#ffe0e0')
        self.tree.bind('<Button-1>', self._on_row_click)
        self.tree.bind('<Double-1>', self._on_double_click)
        self.tree.bind('<Button-3>', self._context_menu)
        self.tree.bind('<space>', self._space_toggle)
        self.tree.bind('<Return>', lambda e: self._open_focused())
        self.tree.bind('<Control-c>', lambda e: self._copy_paths())
        self.root.bind('<Control-f>', lambda e: self.search_entry.focus_set())
        ttk.Label(self.root, text='체크 칸/Space: 삭제 선택  ·  더블클릭: 파일 열기  ·  우클릭: 그룹 선택·파일 작업  ·  ¹그룹 최대 크기 대비 차이').pack(anchor='w', padx=12, pady=3)
        row = ttk.Frame(self.root)
        row.pack(fill='x', padx=10)
        self._button(row, '전체 선택', self._select_all)
        self._button(row, '전체 해제', self._deselect_all)
        self._button(row, '선택 반전', self._invert_selection)
        self._button(row, '자동 선택', self._auto_select_best)
        self._button(row, '내용 비교 미리보기', self._show_preview)
        ttk.Label(row, text='선택 버튼은 현재 표시된 결과에 적용').pack(side='left', padx=8)
        footer = ttk.Frame(self.root)
        footer.pack(fill='x', padx=10, pady=(3, 10))
        self.checked_label = ttk.Label(footer, text='선택: 0개 / 삭제 예정: 0 B')
        self.checked_label.pack(side='left')
        self.del_btn = self._button(footer, '선택 파일 휴지통으로 이동', self._delete_checked, 'right')

    def _close(self):
        self._closed = True
        self.preview_token += 1
        self.root.destroy()

    def _set_busy(self, busy):
        self._busy = busy
        for widget in self._mutating_widgets:
            widget.configure(state='disabled' if busy else 'normal')
        self.rule_combo.configure(state='disabled' if busy else 'readonly')
        self.filter_combo.configure(state='disabled' if busy else 'readonly')
        self.search_entry.configure(state='disabled' if busy else 'normal')

    def add_folder(self):
        if self._busy:
            return
        path = filedialog.askdirectory()
        if path:
            path = os.path.abspath(path)
            if os.path.normcase(path) not in {os.path.normcase(p) for p in self.target_dirs}:
                self.target_dirs.append(path)
                self.folder_listbox.insert(tk.END, path)

    def clear_folders(self):
        if not self._busy:
            self.target_dirs.clear()
            self.folder_listbox.delete(0, tk.END)

    def _poll_events(self):
        if self._closed:
            return
        try:
            while True:
                event, payload = self.events.get_nowait()
                if event == 'status':
                    self.status_label.configure(text=payload)
                elif event == 'progress':
                    self.progress_var.set(payload)
                elif event == 'scan_done':
                    self._render_results(*payload)
                elif event == 'scan_error':
                    self._set_busy(False)
                    self.status_label.configure(text='검사 실패')
                    messagebox.showerror('검사 오류', payload)
                elif event == 'preview':
                    self._apply_preview(*payload)
                elif event == 'trash_done':
                    self._finish_delete(*payload)
        except queue.Empty:
            pass
        self.root.after(40, self._poll_events)

    def start_scan(self):
        if self._busy:
            return
        if not self.target_dirs:
            messagebox.showerror('오류', '검사할 폴더를 하나 이상 추가해주세요.')
            return
        for path in self.target_dirs:
            if not os.path.isdir(path):
                messagebox.showerror('오류', f'올바르지 않은 경로:\n{path}')
                return
        if self._filter_job:
            self.root.after_cancel(self._filter_job)
            self._filter_job = None
        self._set_busy(True)
        self.preview_token += 1
        with self.preview_lock:
            self.preview_cache.clear()
        # Detached rows must also be removed before another scan.
        for iid in self.records:
            self.tree.delete(iid)
        self.records.clear()
        self.groups.clear()
        self.group_max.clear()
        self._iid_to_path.clear()
        self._checked.clear()
        self._checked_bytes = 0
        self._visible.clear()
        self._attached.clear()
        self._order.clear()
        self._update_summary()
        self.status_label.configure(text='스캔 준비 중...')
        self.progress_var.set(0)
        paths = self.target_dirs.copy()
        threshold = self.similarity_threshold.get() / 100.0
        tolerance = self.size_tolerance.get() / 100.0
        self.scan_started = time.perf_counter()

        def worker():
            try:
                result = scan_duplicates(paths, threshold, tolerance,
                                         lambda m: self.events.put(('status', m)),
                                         lambda v: self.events.put(('progress', v)))
                self.events.put(('scan_done', result))
            except Exception as exc:
                self.events.put(('scan_error', str(exc)))
        threading.Thread(target=worker, daemon=True).start()

    def _values(self, r):
        delta = r.size - self.group_max[r.group]
        return ('☑' if r.iid in self._checked else '☐', r.group, r.kind, r.name,
                format_size(r.size), '0 B' if delta == 0 else '-' + format_size(abs(delta)),
                datetime.fromtimestamp(r.mtime).strftime('%Y-%m-%d %H:%M:%S'), r.path)

    def _render_results(self, rows, total, scan_seconds):
        self.records = {r.iid: r for r in rows}
        for r in rows:
            self.groups.setdefault(r.group, []).append(r.iid)
            self.group_max[r.group] = max(self.group_max.get(r.group, 0), r.size)
            self._iid_to_path[r.iid] = r.path
        self._order = [r.iid for r in rows]
        # Preselect in memory, then insert each row just once with its final state.
        for iids in self.groups.values():
            keeper = choose_keeper([self.records[i] for i in iids], self.keep_rule.get())
            self._checked.update(i for i in iids if i != keeper.iid)
        self._checked_bytes = sum(self.records[i].size for i in self._checked)
        self.status_label.configure(text='표 표시 중...')

        def batch(offset=0):
            if self._closed:
                return
            for r in rows[offset:offset + 300]:
                self.tree.insert('', 'end', iid=r.iid, values=self._values(r),
                                 tags=('checked',) if r.iid in self._checked else ())
                self._attached.add(r.iid)
            if offset + 300 < len(rows):
                self.root.after(1, lambda: batch(offset + 300))
                return
            self._visible = set(self.records)
            self._set_busy(False)
            if self._sort_column:
                self._sort_rows()
            self._apply_filter()
            self.progress_var.set(100)
            elapsed = time.perf_counter() - self.scan_started
            self.status_label.configure(text=f'완료! 총 {total:,}개 검사 / {len(self.groups):,}개 그룹 / 검사 {scan_seconds:.2f}초 · 전체 {elapsed:.2f}초')
            if total == 0:
                messagebox.showinfo('검사 완료', '텍스트 파일이 없습니다.')
            else:
                messagebox.showinfo('검사 완료', f'총 {total:,}개 파일 검사 / 중복 {len(rows):,}개\n'
                                    f'그룹마다 {self.keep_rule.get()} 1개를 남기고 나머지를 자동 선택했습니다.\n'
                                    f'검사: {scan_seconds:.2f}초 / 표 표시 포함: {elapsed:.2f}초\n\n'
                                    '휴지통 이동 전 선택을 확인해주세요.')
        batch()

    def _update_summary(self):
        hidden = len(self._checked - self._visible)
        self.checked_label.configure(text=f'선택: {len(self._checked):,}개 / 삭제 예정: {format_size(self._checked_bytes)}'
                                     + (f' / 숨겨진 선택: {hidden:,}개' if hidden else ''))
        self.result_label.configure(text=f'표시: {len(self._visible):,} / 전체: {len(self.records):,}개')

    def _set_checks(self, iids, mode):
        if self._busy:
            return
        for iid in iids:
            if iid not in self.records:
                continue
            before = iid in self._checked
            after = not before if mode == 'invert' else mode == 'select'
            if before == after:
                continue
            if after:
                self._checked.add(iid)
                self._checked_bytes += self.records[iid].size
            else:
                self._checked.discard(iid)
                self._checked_bytes -= self.records[iid].size
            self.tree.set(iid, 'check', '☑' if after else '☐')
            self.tree.item(iid, tags=('checked',) if after else ())
        self._update_summary()

    def _toggle_check(self, iid):
        self._set_checks([iid], 'invert')

    def _on_row_click(self, event):
        if self._busy:
            return 'break'
        if self.tree.identify_region(event.x, event.y) == 'cell' and self.tree.identify_column(event.x) == '#1':
            iid = self.tree.identify_row(event.y)
            if iid:
                self._toggle_check(iid)

    def _space_toggle(self, event):
        self._set_checks(self.tree.selection(), 'invert')
        return 'break'

    def _select_all(self):
        self._set_checks(self._visible, 'select')

    def _deselect_all(self):
        self._set_checks(self._visible, 'clear')

    def _invert_selection(self):
        self._set_checks(self._visible, 'invert')

    def _auto_select_best(self):
        if self._busy:
            return
        new_checked = set(self._checked - self._visible)
        for iids in self.groups.values():
            visible = [self.records[i] for i in iids if i in self._visible]
            if len(visible) > 1:
                keeper = choose_keeper(visible, self.keep_rule.get())
                new_checked.update(r.iid for r in visible if r.iid != keeper.iid)
        self._set_checks(self._checked - new_checked, 'clear')
        self._set_checks(new_checked - self._checked, 'select')

    def _schedule_filter(self):
        if self._busy:
            return
        if self._filter_job:
            self.root.after_cancel(self._filter_job)
        self._filter_job = self.root.after(180, self._apply_filter)

    def _apply_filter(self):
        self._filter_job = None
        if self._busy:
            return
        self._visible = visible_record_ids(self.records, self.kind_filter.get(), self.search_var.get())
        hide = self._attached - self._visible
        if hide:
            self.tree.detach(*hide)
        show = self._visible - self._attached
        if show:
            for iid in self._order:
                if iid in self._visible:
                    self.tree.move(iid, '', 'end')
        self._attached = set(self._visible)
        self._update_summary()

    def _on_header_click(self, col):
        if self._busy:
            return
        if col == 'check':
            if self._visible <= self._checked:
                self._deselect_all()
            else:
                self._select_all()
            return
        self._sort_reverse = not self._sort_reverse if col == self._sort_column else False
        self._sort_column = col
        self._sort_rows()

    def _sort_rows(self):
        col = self._sort_column
        def key(iid):
            r = self.records[iid]
            return {'group': r.group, 'type': r.kind, 'name': r.name.casefold(),
                    'size': r.size, 'diff': r.size - self.group_max[r.group],
                    'date': r.mtime, 'path': r.path.casefold()}[col]
        self._order.sort(key=key, reverse=self._sort_reverse)
        for iid in self._order:
            if iid in self._attached:
                self.tree.move(iid, '', 'end')
        for cid, (label, _) in self.COLUMNS.items():
            self.tree.heading(cid, text=label + ((' ▼' if self._sort_reverse else ' ▲') if cid == col else ''))

    def _focused_iid(self):
        focused = self.tree.focus()
        return focused if focused in self._visible else next(iter(self.tree.selection()), None)

    def _on_double_click(self, event):
        if self._busy or self.tree.identify_region(event.x, event.y) != 'cell':
            return 'break'
        if self.tree.identify_column(event.x) != '#1':
            self._open_file(self.tree.identify_row(event.y))
        return 'break'

    def _open_file(self, iid):
        if iid not in self.records:
            return
        path = self.records[iid].path
        try:
            if not os.path.isfile(path):
                raise FileNotFoundError(path)
            if sys.platform == 'win32':
                os.startfile(path)
            else:
                subprocess.Popen(['open' if sys.platform == 'darwin' else 'xdg-open', path])
        except Exception as exc:
            messagebox.showerror('파일 열기 실패', str(exc))

    def _open_focused(self):
        if not self._busy:
            self._open_file(self._focused_iid())

    def _open_location(self, iid):
        if iid not in self.records:
            return
        path = self.records[iid].path
        try:
            if sys.platform == 'win32':
                subprocess.Popen(['explorer.exe', '/select,', os.path.normpath(path)])
            else:
                subprocess.Popen(['open' if sys.platform == 'darwin' else 'xdg-open', os.path.dirname(path)])
        except Exception as exc:
            messagebox.showerror('폴더 열기 실패', str(exc))

    def _copy_paths(self, iids=None):
        iids = list(self.tree.selection()) if iids is None else iids
        paths = [self.records[i].path for i in iids if i in self.records]
        if paths:
            self.root.clipboard_clear()
            self.root.clipboard_append('\n'.join(paths))

    def _context_menu(self, event):
        if self._busy:
            return
        iid = self.tree.identify_row(event.y)
        if iid not in self.records:
            return
        if iid not in self.tree.selection():
            self.tree.selection_set(iid)
        self.tree.focus(iid)
        if self.context_menu is not None:
            self.context_menu.destroy()
        menu = tk.Menu(self.root, tearoff=False)
        self.context_menu = menu
        menu.add_command(label='파일 열기', command=lambda: self._open_file(iid))
        menu.add_command(label='파일 위치 열기', command=lambda: self._open_location(iid))
        menu.add_command(label='경로 복사', command=lambda: self._copy_paths())
        menu.add_separator()
        group = self.records[iid].group
        menu.add_command(label=f'그룹 {group} 전체 선택', command=lambda: self._set_checks(self.groups[group], 'select'))
        menu.add_command(label=f'그룹 {group} 전체 해제', command=lambda: self._set_checks(self.groups[group], 'clear'))
        menu.add_command(label=f'그룹 {group} 선택 반전', command=lambda: self._set_checks(self.groups[group], 'invert'))
        menu.add_separator()
        menu.add_command(label='내용 비교 미리보기', command=self._show_preview)
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    def _show_preview(self):
        if self._busy:
            return
        selected = [i for i in self.tree.selection() if i in self._visible]
        iid = self._focused_iid()
        if not selected and iid:
            selected = [iid]
        if not selected:
            messagebox.showinfo('미리보기', '비교할 파일을 클릭하세요. Ctrl+클릭으로 두 파일을 직접 고를 수도 있습니다.')
            return
        first = selected[0]
        if len(selected) > 1:
            second = selected[1]
        else:
            group = self.groups[self.records[first].group]
            others = [self.records[i] for i in group if i != first]
            second = choose_keeper(others, self.keep_rule.get()).iid if others else None
        candidates = [self.records[i] for i in (first, second) if i is not None]
        if self.preview_window and self.preview_window.winfo_exists():
            self.preview_window.destroy()
        window = tk.Toplevel(self.root)
        self.preview_window = window
        window.title('소설 내용 비교 — 앞부분 / 끝부분')
        window.geometry('1180x720')
        ttk.Label(window, text='각 파일의 앞 32줄·끝 32줄을 비교합니다. 파일당 앞뒤 최대 64 KB만 읽습니다.').pack(anchor='w', padx=10, pady=6)
        pane = ttk.Panedwindow(window, orient='horizontal')
        pane.pack(fill='both', expand=True, padx=10, pady=(0, 10))
        self.preview_texts = []
        for r in candidates:
            frame = ttk.Frame(pane)
            pane.add(frame, weight=1)
            ttk.Label(frame, text=f'{r.name}\n{format_size(r.size)} · {r.path}', wraplength=530).pack(anchor='w', pady=5)
            body = ttk.Frame(frame)
            body.pack(fill='both', expand=True)
            text = tk.Text(body, wrap='word', font=('맑은 고딕', 10), state='normal')
            sb = ttk.Scrollbar(body, command=text.yview)
            text.configure(yscrollcommand=sb.set)
            sb.pack(side='right', fill='y')
            text.pack(fill='both', expand=True)
            text.insert('end', '읽는 중...')
            text.configure(state='disabled')
            ttk.Button(frame, text='기본 프로그램으로 열기', command=lambda i=r.iid: self._open_file(i)).pack(anchor='w', pady=4)
            self.preview_texts.append(text)
        self.preview_token += 1
        token = self.preview_token

        def worker():
            results = []
            for r in candidates:
                try:
                    stat = os.stat(r.path)
                    key = (r.path, stat.st_size, stat.st_mtime_ns)
                    # Cache only accessed from worker threads under this lock.
                    with self.preview_lock:
                        result = self.preview_cache.get(key)
                        if result is not None:
                            self.preview_cache.move_to_end(key)
                    if result is None:
                        result = read_preview(r.path)
                        with self.preview_lock:
                            self.preview_cache[key] = result
                            while len(self.preview_cache) > 16:
                                self.preview_cache.popitem(last=False)
                    results.append(result)
                except Exception as exc:
                    results.append(str(exc))
            self.events.put(('preview', (token, results)))
        threading.Thread(target=worker, daemon=True).start()

    def _apply_preview(self, token, results):
        if token != self.preview_token or not self.preview_window or not self.preview_window.winfo_exists():
            return
        for widget, result in zip(self.preview_texts, results):
            widget.configure(state='normal')
            widget.delete('1.0', 'end')
            if isinstance(result, str):
                widget.insert('end', '읽기 실패: ' + result)
            else:
                first, last, encoding, size = result
                widget.insert('end', f'인코딩: {encoding} / 실제 크기: {format_size(size)}\n\n'
                                    f'━━ 앞부분 ━━\n{first}\n\n━━ 끝부분 ━━\n{last}')
            widget.configure(state='disabled')

    def _delete_checked(self):
        if self._busy:
            return
        if not self._checked:
            messagebox.showinfo('알림', '선택된 파일이 없습니다.')
            return
        if send2trash is None:
            messagebox.showerror('필수 패키지 없음', '휴지통 이동에는 send2trash가 필요합니다.\n\n설치 명령: pip install send2trash')
            return
        rows = [self.records[i] for i in self._order if i in self._checked]
        hidden = len(self._checked - self._visible)
        all_selected = sum(1 for iids in self.groups.values() if iids and set(iids) <= self._checked)
        warning = (f'\n필터로 숨겨진 선택 {hidden}개도 포함됩니다.' if hidden else '')
        warning += (f'\n{all_selected}개 그룹은 남길 파일 없이 모두 선택되어 있습니다.' if all_selected else '')
        prompt = f'선택한 {len(rows):,}개 파일 (총 {format_size(self._checked_bytes)})을 휴지통으로 이동할까요?{warning}\n\n'
        prompt += '\n'.join(r.name for r in rows[:10]) + ('\n...' if len(rows) > 10 else '')
        if not messagebox.askyesno('휴지통 이동 확인', prompt):
            return
        self._set_busy(True)
        self.status_label.configure(text='휴지통으로 이동 중...')
        self.preview_token += 1

        def worker():
            deleted, failed, total_bytes = [], [], 0
            for r in rows:
                try:
                    stat = os.stat(r.path)
                    if stat.st_size != r.size or stat.st_mtime != r.mtime:
                        raise RuntimeError('검사 후 파일이 변경되었습니다. 다시 검사해주세요.')
                    send2trash.send2trash(os.path.abspath(os.path.normpath(r.path)))
                    deleted.append(r.iid)
                    total_bytes += r.size
                except Exception as exc:
                    failed.append(f'{r.path}: {exc}')
            self.events.put(('trash_done', (deleted, failed, total_bytes)))
        threading.Thread(target=worker, daemon=True).start()

    def _finish_delete(self, deleted, failed, total_bytes):
        affected = set()
        for iid in deleted:
            r = self.records.pop(iid)
            affected.add(r.group)
            self.groups[r.group].remove(iid)
            self._iid_to_path.pop(iid, None)
            self._checked.discard(iid)
            self._checked_bytes -= r.size
            self._visible.discard(iid)
            self._attached.discard(iid)
            self.tree.delete(iid)
        self._order = [i for i in self._order if i in self.records]
        for group in affected:
            iids = self.groups[group]
            if not iids:
                self.groups.pop(group)
                self.group_max.pop(group)
            else:
                self.group_max[group] = max(self.records[i].size for i in iids)
                for iid in iids:
                    self.tree.set(iid, 'diff', self._values(self.records[iid])[5])
        self._set_busy(False)
        if self._sort_column:
            self._sort_rows()
        self._apply_filter()
        self.status_label.configure(text=f'휴지통 이동: {len(deleted):,}개 / 실패: {len(failed):,}개')
        if failed:
            messagebox.showwarning('일부 실패', f'{len(deleted)}개 이동 / {len(failed)}개 실패\n\n' + '\n'.join(failed[:20]))
        else:
            messagebox.showinfo('완료', f'{len(deleted):,}개 파일(총 {format_size(total_bytes)})을 휴지통으로 이동했습니다.')


if __name__ == '__main__':
    root = tk.Tk()
    NovelOrganizerApp(root)
    root.mainloop()
