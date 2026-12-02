"""Disk-backed, bounded, conservative duplicate detector."""
from __future__ import annotations
import codecs
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import difflib
from functools import lru_cache
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import stat
import threading
import time
import uuid
from .sample_ratio import score_samples

CHUNK = 1024 * 1024
PARTIAL_MIN = 1024 * 1024
SAMPLE = 16384
SCHEMA = 2
DEVELOPMENT_DIRS = frozenset({'.venv', 'venv', '.git', 'site-packages', 'node_modules', 'build', 'dist'})
BATCH = 1024
SCORE_CACHE_LIMIT = 250_000

class Cancelled(Exception):
    pass

class Control:
    def __init__(self):
        self.cancelled = threading.Event()
        self.running = threading.Event()
        self.running.set()

    def check(self):
        while not self.running.wait(.1):
            if self.cancelled.is_set():
                raise Cancelled('검사가 취소되었습니다. 재검사 시 캐시를 재사용합니다.')
        if self.cancelled.is_set():
            raise Cancelled('검사가 취소되었습니다.')

    def cancel(self):
        self.cancelled.set()
        self.running.set()

def signature(path):
    s = os.stat(path, follow_symlinks=False)
    if not stat.S_ISREG(s.st_mode) or getattr(s, 'st_file_attributes', 0) & 0x400:
        raise OSError('심볼릭 링크 또는 reparse point는 처리하지 않습니다.')
    return (s.st_size, s.st_mtime_ns, s.st_ctime_ns, str(s.st_dev), str(s.st_ino))

def row_sig(row):
    return tuple(row[k] for k in ('size','mtime','ctime','dev','ino'))

VOLUME = re.compile(r'(\d+)(?:\s*[~\-.,]\s*(\d+))?\s*(권|부|화|편|회)')
DATE = re.compile(r'\d{2,4}[.\-]\d{1,2}[.\-]\d{1,2}')

def name_info(path):
    name = Path(path).stem.lower()
    edition = tuple(word for word in ('외전','번외','개정판','합본','단행본') if word in name)
    volumes = [(m[2], int(m[0]), int(m[1] or m[0])) for m in VOLUME.findall(name)]
    name = DATE.sub('', name)
    for word in ('[무협]','[판타지]','[로판]','[현판]','[현대]','[sf]','[bl]',
                 '(완결)','[완결]','완결','(완)','[완]','[텍본]','텍본','[txt]','完'):
        name = name.replace(word, '')
    name = VOLUME.sub('', name)
    if not volumes:
        match = re.search(r'(\d+)[\s\]\)_.-]*$', name)
        if match:
            volumes = [('번호', int(match[1]), int(match[1]))]
            name = name[:match.start()]
    normalized = re.sub(r'[^가-힣a-z0-9]', '', name)
    return normalized, json.dumps((volumes, edition), ensure_ascii=False)

def encodings(path):
    with open(path, 'rb') as stream:
        return detect_encodings(stream.read(8192))

def detect_encodings(head):
    if head.startswith(codecs.BOM_UTF8):
        return ['utf-8-sig']
    if head.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return ['utf-16']
    zeros_even, zeros_odd = head[::2].count(0), head[1::2].count(0)
    if head and (head.count(b'\0') > len(head) // 5 or
                 max(zeros_even, zeros_odd) >= 2 and max(zeros_even, zeros_odd) > 3 * min(zeros_even, zeros_odd)):
        return ['utf-16-be' if head[::2].count(0) > head[1::2].count(0) else 'utf-16-le']
    return ['utf-8', 'cp949']

def decoded_chunks(stream, control):
    while True:
        control.check()
        chunk = stream.read(CHUNK // 4)
        if not chunk:
            break
        if '\x00' in chunk:
            raise UnicodeError('NUL을 포함하는 바이너리/미지원 텍스트')
        yield chunk

def text_chunks(path, encoding, control):
    with open(path, 'r', encoding=encoding, errors='strict', newline=None) as stream:
        yield from decoded_chunks(stream, control)

class InvalidText(UnicodeError):
    """Stable, strictly undecodable input. The file signature was checked."""

def fingerprint(row, kind, control):
    path = row['path']; before = row_sig(row)
    if signature(path) != before:
        raise OSError('검사 중 파일 변경')
    read = 0
    encoding = ''; sample = ''; tail = ''
    if kind == 'norm':
        error = None
        with open(path, 'rb') as raw:
            for encoding in detect_encodings(raw.read(8192)):
                raw.seek(0)
                stream = io.TextIOWrapper(raw, encoding=encoding, errors='strict', newline=None)
                h = hashlib.sha256(); sample = ''; tail = ''
                try:
                    for chunk in decoded_chunks(stream, control):
                        h.update(chunk.encode('utf-8'))
                        if len(sample) < SAMPLE:
                            sample += chunk[:SAMPLE-len(sample)]
                        tail = (tail + chunk[-SAMPLE:])[-SAMPLE:]
                    break
                except UnicodeError as exc:
                    error = exc
                finally:
                    stream.detach()
            else:
                if signature(path) != before:
                    raise OSError('읽는 동안 파일 변경')
                raise InvalidText(f'엄격한 디코딩 실패: {error}')
        read = before[0]
        sample += '\n…\n' + tail
    else:
        h = hashlib.sha256()
        with open(path, 'rb') as f:
            offsets = (0, max(0, before[0] // 2 - 32768), max(0, before[0] - 65536))
            if kind == 'partial':
                for offset in offsets:
                    control.check(); f.seek(offset)
                    block = f.read(65536); read += len(block); h.update(block)
            else:
                while True:
                    control.check(); block = f.read(CHUNK)
                    if not block:
                        break
                    read += len(block); h.update(block)
    if signature(path) != before:
        raise OSError('읽는 동안 파일 변경')
    return h.hexdigest(), encoding, sample, read

def equal_files(a, b, control, normalized=False):
    if signature(a['path']) != row_sig(a) or signature(b['path']) != row_sig(b):
        raise OSError('비교 전 파일 변경')
    count = 0
    if normalized:
        from itertools import zip_longest
        equal = True
        for x, y in zip_longest(text_chunks(a['path'], a['encoding'], control),
                               text_chunks(b['path'], b['encoding'], control)):
            if x != y:
                equal = False; break
        count = a['size'] + b['size']
    else:
        equal = True
        with open(a['path'], 'rb') as fa, open(b['path'], 'rb') as fb:
            while True:
                control.check(); x = fa.read(CHUNK); y = fb.read(CHUNK)
                count += len(x) + len(y)
                if x != y:
                    equal = False; break
                if not x:
                    break
    if signature(a['path']) != row_sig(a) or signature(b['path']) != row_sig(b):
        raise OSError('비교 중 파일 변경')
    return equal, count

@dataclass
class Options:
    mode: str = 'novel'
    extensions: str = '.txt'
    threshold: float = .88
    tolerance: float = .01
    workers: int = 1
    partial_min: int = PARTIAL_MIN
    exclude_development: bool = True

    def validate(self):
        if self.mode not in ('novel', 'all', 'custom'):
            raise ValueError('잘못된 검사 모드')
        if not .5 <= self.threshold <= 1 or not 0 <= self.tolerance <= .5:
            raise ValueError('유사도는 50~100%, 크기 오차는 0~50%입니다.')
        if not 1 <= self.workers <= 32:
            raise ValueError('스레드는 1~32개입니다.')

class Engine:
    def __init__(self, database, options=None, control=None, progress=None):
        self.path = Path(database)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.options = options or Options(); self.options.validate()
        self.control = control or Control(); self.progress = progress or (lambda x: None)
        self.metrics = dict.fromkeys(('total','cache_hits','cache_misses','logical_read_bytes','errors',
                                     'skipped_links','excluded_dirs','cached_decode_errors','candidate_pairs',
                                     'name_matches','name_ratio_calls','content_ratio_calls','content_cache_hits','content_upper_bound_rejects'),0)
        self.started = time.perf_counter(); self.last_emit = 0
        self.stage = None; self.stage_started = self.started
        self.recovered = False
        self.db = None
        try:
            self.db = sqlite3.connect(self.path)
            if self.db.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                raise sqlite3.DatabaseError('cache integrity')
        except sqlite3.DatabaseError:
            if self.db is None: raise
            self.db.close()
            suffix = '.corrupt-' + uuid.uuid4().hex
            for extra in ('', '-wal', '-shm'):
                file = Path(str(self.path) + extra)
                if file.exists():
                    file.rename(str(file) + suffix)
            self.db = sqlite3.connect(self.path); self.recovered = True
        self.db.row_factory = sqlite3.Row
        self.db.create_function('basename_length',1,lambda path:len(os.path.basename(path)))
        self.db.execute('PRAGMA journal_mode=WAL'); self.db.execute('PRAGMA synchronous=FULL')
        self.db.execute('PRAGMA cache_size=-16384'); self.db.execute('PRAGMA temp_store=FILE')
        version = self.db.execute('PRAGMA user_version').fetchone()[0]
        if version not in (0, SCHEMA):
            self.db.close()
            raise RuntimeError('지원하지 않는 캐시 버전: 별도 DB를 선택하세요.')
        self.db.executescript('''
        CREATE TABLE IF NOT EXISTS cache(path TEXT, sig TEXT, kind TEXT, digest TEXT, encoding TEXT, sample TEXT,
          PRIMARY KEY(path,kind));
        CREATE TABLE IF NOT EXISTS content_scores(left_digest TEXT,right_digest TEXT,score REAL,
          UNIQUE(left_digest,right_digest));
        CREATE TABLE IF NOT EXISTS decode_errors(path TEXT PRIMARY KEY,sig TEXT,reason TEXT);
        CREATE TABLE IF NOT EXISTS files(id INTEGER PRIMARY KEY, path TEXT UNIQUE, size INTEGER, mtime INTEGER,
          ctime INTEGER, dev TEXT, ino TEXT, name TEXT, semantic TEXT, partial TEXT, full TEXT, norm TEXT,
          encoding TEXT, sample TEXT, exact_root INTEGER, norm_root INTEGER, valid INTEGER DEFAULT 1);
        CREATE INDEX IF NOT EXISTS f_identity ON files(dev,ino);
        CREATE UNIQUE INDEX IF NOT EXISTS f_identity_unique ON files(dev,ino) WHERE ino<>'0';
        CREATE INDEX IF NOT EXISTS f_size ON files(size);
        CREATE INDEX IF NOT EXISTS f_full ON files(size,full);
        CREATE INDEX IF NOT EXISTS f_norm ON files(semantic,norm);
        CREATE INDEX IF NOT EXISTS f_name ON files(semantic,size);
        CREATE TABLE IF NOT EXISTS groups(gid INTEGER PRIMARY KEY,kind TEXT,confidence REAL,reason TEXT);
        CREATE TABLE IF NOT EXISTS members(gid INTEGER,fid INTEGER,PRIMARY KEY(gid,fid)) WITHOUT ROWID;
        CREATE INDEX IF NOT EXISTS m_file ON members(fid);
        CREATE TABLE IF NOT EXISTS selected(fid INTEGER PRIMARY KEY);
        CREATE TABLE IF NOT EXISTS issues(path TEXT,reason TEXT);
        CREATE TABLE IF NOT EXISTS state(key TEXT PRIMARY KEY,value TEXT);
        ''')
        member_schema = self.db.execute("SELECT sql FROM sqlite_master WHERE name='members'").fetchone()[0]
        if 'WITHOUT ROWID' not in member_schema.upper():
            # Layout-only migration. Old versions can still read/write this table.
            self.db.executescript('''BEGIN IMMEDIATE;
                CREATE TABLE members_compact(gid INTEGER,fid INTEGER,PRIMARY KEY(gid,fid)) WITHOUT ROWID;
                INSERT INTO members_compact SELECT gid,fid FROM members;
                DROP TABLE members;
                ALTER TABLE members_compact RENAME TO members;
                CREATE INDEX m_file ON members(fid);
                COMMIT;''')
        self.db.execute(f'PRAGMA user_version={SCHEMA}'); self.db.commit()

    def close(self):
        self.db.commit(); self.db.close()

    def issue(self, path, exc):
        self.metrics['errors'] += 1
        self.db.execute('INSERT INTO issues VALUES(?,?)', (str(path), str(exc)))

    def emit(self, stage, done=0, total=0, force=False):
        now = time.perf_counter()
        if stage != self.stage:
            self.stage = stage; self.stage_started = now
        if force or now - self.last_emit > .5:
            self.last_emit = now
            elapsed = now - self.started
            self.progress({**self.metrics, 'stage':stage, 'done':done, 'stage_total':total,
                           'elapsed':elapsed, 'rate':done/max(now-self.stage_started,.001),
                           'eta':None if not done or not total else (now-self.stage_started) * (total-done)/done})

    def discover(self, roots):
        database_path = os.path.normcase(os.path.abspath(self.path))
        ext = {'.' + e.strip().lower().lstrip('.') for e in self.options.extensions.replace(';', ',').split(',') if e.strip()}
        stack = []
        roots = sorted(set(os.path.abspath(r) for r in roots), key=len)
        unique = []
        for root in roots:
            if not any(os.path.commonpath([root, prev]) == prev for prev in unique if os.path.splitdrive(root)[0] == os.path.splitdrive(prev)[0]):
                unique.append(root)
        stack.extend(unique)
        batch = []
        def flush():
            if batch:
                cursor = self.db.executemany('INSERT OR IGNORE INTO files(path,size,mtime,ctime,dev,ino,name,semantic) VALUES(?,?,?,?,?,?,?,?)',batch)
                self.metrics['skipped_links'] += len(batch)-cursor.rowcount
                self.metrics['total'] += cursor.rowcount
                batch.clear()
                self.db.commit()
        while stack:
            self.control.check(); folder = stack.pop()
            try:
                if os.path.islink(folder) or (os.name == 'nt' and os.path.isjunction(folder)):
                    self.metrics['skipped_links'] += 1; continue
                with os.scandir(folder) as entries:
                    for entry in entries:
                        self.control.check()
                        try:
                            if entry.is_symlink() or (os.name == 'nt' and entry.is_junction()):
                                self.metrics['skipped_links'] += 1; continue
                            if entry.is_dir(follow_symlinks=False):
                                if self.options.exclude_development and entry.name.casefold() in DEVELOPMENT_DIRS:
                                    self.metrics['excluded_dirs'] += 1; continue
                                stack.append(entry.path); continue
                            suffix = os.path.splitext(entry.name)[1].lower()
                            if self.options.mode == 'novel' and suffix != '.txt': continue
                            if self.options.mode == 'custom' and suffix not in ext: continue
                            if os.path.normcase(os.path.abspath(entry.path)) in (database_path, database_path+'-wal', database_path+'-shm'): continue
                            sig = signature(entry.path)
                            name, semantic = name_info(entry.name)
                            batch.append((os.path.abspath(entry.path), *sig, name, semantic))
                            if len(batch) >= BATCH: flush()
                            self.emit('파일 탐색', self.metrics['total'])
                        except OSError as exc: self.issue(entry.path, exc)
            except OSError as exc: self.issue(folder, exc)
        flush()
        self.db.commit()

    def hashes(self, query, kind):
        total = self.db.execute('SELECT COUNT(*) FROM (' + query + ')').fetchone()[0]
        done = 0; pending = deque(); updates = []; cache_rows = []; invalid_text = []
        stage = {'partial':'부분 해시','full':'전체 해시','norm':'텍스트 정규화'}[kind]
        update_sql = ('UPDATE files SET norm=?,encoding=? WHERE id=?' if kind == 'norm'
                      else f'UPDATE files SET {kind}=? WHERE id=?')
        def flush():
            self.db.executemany(update_sql,updates)
            self.db.executemany('INSERT OR REPLACE INTO cache VALUES(?,?,?,?,?,?)',cache_rows)
            self.db.executemany('INSERT OR REPLACE INTO decode_errors VALUES(?,?,?)',invalid_text)
            updates.clear(); cache_rows.clear(); invalid_text.clear()
            self.db.commit()
        def save(row, result=None, error=None, cached=False):
            nonlocal done
            done += 1
            if error:
                self.issue(row['path'], error)
                if kind != 'norm': self.db.execute('UPDATE files SET valid=0 WHERE id=?', (row['id'],))
                if isinstance(error,InvalidText):
                    invalid_text.append((row['path'],row['current_sig'],str(error)))
            else:
                digest, encoding, sample, read = result
                self.metrics['logical_read_bytes'] += read
                if not cached:
                    cache_rows.append((row['path'],row['current_sig'],kind,digest,encoding,sample))
                updates.append((digest,encoding,row['id']) if kind == 'norm' else (digest,row['id']))
            if done % (128 if kind=='norm' else BATCH) == 0: flush()
            self.emit(stage, done,total)
        def finish():
            row, future = pending.popleft()
            try: result = future.result()
            except Cancelled: raise
            except (OSError, UnicodeError) as exc: save(row,error=exc)
            else: save(row,result)
        # Keep the exact v2.0.0 signature serialization for existing cache rows.
        sig = '''printf('[%lld, %lld, %lld, "%s", "%s"]',f.size,f.mtime,f.ctime,f.dev,f.ino)'''
        error_sql = 'e.reason' if kind == 'norm' else 'NULL'
        error_join = f'LEFT JOIN decode_errors e ON e.path=f.path AND e.sig={sig}' if kind == 'norm' else ''
        sql = f'''SELECT f.id,f.path,f.size,f.mtime,f.ctime,f.dev,f.ino,{sig} current_sig,
                       c.digest cache_digest,c.encoding cache_encoding,{error_sql} decode_error
                  FROM ({query}) f LEFT JOIN cache c ON c.path=f.path AND c.kind=? AND c.sig={sig} {error_join}'''
        try:
            with ThreadPoolExecutor(max_workers=self.options.workers) as pool:
                for row in self.db.execute(sql,(kind,)):
                    self.control.check()
                    if row['cache_digest'] is not None:
                        self.metrics['cache_hits'] += 1
                        save(row,(row['cache_digest'],row['cache_encoding'],'',0),cached=True)
                    elif row['decode_error'] is not None:
                        self.metrics['cache_hits'] += 1
                        self.metrics['cached_decode_errors'] += 1
                        save(row,error=row['decode_error'])
                    else:
                        self.metrics['cache_misses'] += 1
                        pending.append((row,pool.submit(fingerprint,row,kind,self.control)))
                        if len(pending) >= self.options.workers * 2: finish()
                while pending: finish()
        finally:
            flush()
        self.emit(stage,done,total,True)

    def add_group(self, kind, ids, reason, confidence=1.):
        gid = self.db.execute('INSERT INTO groups(kind,confidence,reason) VALUES(?,?,?)',(kind,confidence,reason)).lastrowid
        self.db.executemany('INSERT INTO members VALUES(?,?)', ((gid,i) for i in ids))
        return gid

    def add_pair_batch(self, pairs):
        if not pairs:
            return
        # A write transaction reserves the gid range against another writer.
        if not self.db.in_transaction:
            self.db.execute('BEGIN IMMEDIATE')
        start = self.db.execute('SELECT COALESCE(MAX(gid),0)+1 FROM groups').fetchone()[0]
        groups, members = [], []
        for gid,(kind,left,right,reason,confidence) in enumerate(pairs,start):
            groups.extend((gid,kind,confidence,reason))
            members.extend((gid,left,gid,right))
        self.db.execute('INSERT INTO groups VALUES '+','.join(['(?,?,?,?)']*len(pairs)),groups)
        self.db.execute('INSERT INTO members VALUES '+','.join(['(?,?)']*(2*len(pairs))),members)

    def verify_groups(self, normalized=False):
        col = 'norm' if normalized else 'full'
        keycol = 'semantic' if normalized else 'size'
        previous = None; reps = []; pending = deque(); processed = 0
        query = f'SELECT * FROM files WHERE valid=1 AND {col} IS NOT NULL ORDER BY {keycol},{col},id'
        def finish():
            nonlocal previous,reps,processed
            row,future = pending.popleft(); key = (row[keycol],row[col])
            if key != previous: previous = key; reps = []
            matched = False
            for index,rep in enumerate(reps):
                try:
                    equal, count = future.result() if index==0 and future else equal_files(rep['row'],row,self.control,normalized)
                    self.metrics['logical_read_bytes'] += count
                    if not equal: continue
                    if rep['gid'] is None:
                        rep['gid'] = self.add_group('normalized' if normalized else 'exact', [rep['row']['id']],
                             '엄격한 디코딩·줄바꿈 정규화 후 전체 비교' if normalized else 'SHA-256 + 전체 바이트 검증')
                    self.db.execute('INSERT INTO members VALUES(?,?)',(rep['gid'],row['id']))
                    rootcol = 'norm_root' if normalized else 'exact_root'
                    self.db.execute(f'UPDATE files SET {rootcol}=? WHERE id IN (?,?)',(rep['row']['id'],rep['row']['id'],row['id']))
                    matched = True; break
                except (OSError, UnicodeError) as exc:
                    self.issue(row['path'],exc)
                    self.db.execute('UPDATE files SET valid=0 WHERE id=?',(row['id'],)); matched = True; break
            if not matched: reps.append({'row':row,'gid':None})
            processed += 1
            self.emit('정규화 검증' if normalized else '바이트 검증',processed,self.metrics['total'])
        source_key = None; anchor = None
        with ThreadPoolExecutor(max_workers=self.options.workers) as pool:
            for item in self.db.execute(query):
                self.control.check(); row = dict(item); key = (row[keycol],row[col])
                if key != source_key:
                    source_key = key; anchor = row; future = None
                else:
                    future = pool.submit(equal_files,anchor,row,self.control,normalized)
                pending.append((row,future))
                if len(pending)>=self.options.workers*2: finish()
            while pending: finish()
        self.db.commit()

    def similar(self):
        threshold = self.options.threshold; tolerance = self.options.tolerance
        metrics = self.metrics
        eligible = 'SELECT semantic FROM files WHERE valid=1 GROUP BY semantic HAVING COUNT(*)>1 AND (COUNT(exact_root)<COUNT(*) OR COUNT(DISTINCT exact_root)>1)'
        sample_query = '''SELECT c.sample FROM files f JOIN cache c ON c.path=f.path
                          AND c.kind='norm' AND c.digest=f.norm WHERE f.id=?'''
        recent = {}
        pairs = []
        @lru_cache(maxsize=128)
        def sample(fid):
            return self.db.execute(sample_query,(fid,)).fetchone()[0]

        @lru_cache(maxsize=32_768)
        def name_score(left, right):
            if left == right:
                return 1.0
            total = len(left)+len(right)
            if 2*min(len(left),len(right))/total < threshold:
                return 0.0
            matcher = difflib.SequenceMatcher(None,left,right)
            if matcher.quick_ratio() < threshold:
                return 0.0
            metrics['name_ratio_calls'] += 1
            return matcher.ratio()

        @lru_cache(maxsize=8192)
        def saved_score(key):
            row = self.db.execute('SELECT score FROM content_scores WHERE left_digest=? AND right_digest=?',key).fetchone()
            return row[0] if row is not None else None

        def content_score(a,b):
            key = (a['norm'],b['norm'])
            score = recent.get(key)
            if score is None:
                score = saved_score(key)
            if score is not None:
                metrics['content_cache_hits'] += 1
                return score
            left,right = sample(a['id']),sample(b['id'])
            score = score_samples(left,right)
            if score < 0:
                metrics['content_upper_bound_rejects'] += 1
                score = 0.0  # Only scores >= .9 are observable.
            elif left != right:
                metrics['content_ratio_calls'] += 1
            recent[key] = score
            if len(recent) >= BATCH: flush_scores()
            return score

        def flush_scores():
            if recent:
                self.db.executemany('INSERT OR IGNORE INTO content_scores VALUES(?,?,?)',
                                    ((a,b,score) for (a,b),score in recent.items()))
                recent.clear()
                saved_score.cache_clear()

        outer = f'SELECT id,size,name,semantic,norm,exact_root,norm_root FROM files WHERE valid=1 AND semantic IN ({eligible}) ORDER BY id'
        inner = '''SELECT id,name,norm FROM files INDEXED BY f_name
                   WHERE semantic=? AND size BETWEEN ? AND ? AND id>? AND valid=1
                     AND (? IS NULL OR exact_root IS NOT ?)
                     AND (? IS NULL OR norm_root IS NOT ?)'''
        for a in self.db.execute(outer):
            self.control.check()
            if not a['name']: continue
            low = math.ceil(a['size'] * (1-tolerance)); high = math.floor(a['size'] / (1-tolerance))
            exact,norm = a['exact_root'],a['norm_root']
            for b in self.db.execute(inner,(a['semantic'],low,high,a['id'],exact,exact,norm,norm)):
                self.control.check()
                metrics['candidate_pairs'] += 1
                score = name_score(a['name'],b['name'])
                if score < threshold: continue
                metrics['name_matches'] += 1
                kind = 'name'; reason = f'파일명 유사도 {score:.1%}; 회차·판본 일치. 내용 동일 보장 없음'
                if self.options.mode == 'novel' and a['norm'] and b['norm']:
                    content = content_score(a,b)
                    if content >= .9:
                        kind = 'similar'; reason += f'; 앞뒤 표본 내용 {content:.1%} (전체 아님)'
                pairs.append((kind,a['id'],b['id'],reason,score))
                if len(pairs) == 128:
                    self.add_pair_batch(pairs)
                    pairs.clear()
            self.emit('파일명·내용 후보',a['id'],self.metrics['total'])
        self.add_pair_batch(pairs)
        flush_scores()
        self.db.execute('DELETE FROM content_scores WHERE rowid <= (SELECT MAX(rowid)-? FROM content_scores)',(SCORE_CACHE_LIMIT,))
        self.db.commit()

    def scan(self, roots):
        self.started = time.perf_counter()
        for table in ('selected','members','groups','files','issues','state'):
            self.db.execute('DELETE FROM ' + table)
        self.db.execute("INSERT INTO state VALUES('complete','0')"); self.db.commit()
        self.discover(roots)
        duplicate = 'size IN (SELECT size FROM files GROUP BY size HAVING COUNT(*)>1)'
        self.hashes(f'SELECT * FROM files WHERE {duplicate} AND size>={self.options.partial_min}', 'partial')
        self.hashes(f'''SELECT * FROM files WHERE valid=1 AND {duplicate} AND
          (size<{self.options.partial_min} OR (size,partial) IN
           (SELECT size,partial FROM files WHERE partial IS NOT NULL GROUP BY size,partial HAVING COUNT(*)>1))''','full')
        self.verify_groups()
        if self.options.mode == 'novel':
            # Semantic mismatch forbids normalized matches. A singleton cannot contribute
            # any relation, so decoding it cannot change the result (including legacy names).
            self.hashes('SELECT * FROM files WHERE valid=1 AND semantic IN (SELECT semantic FROM files WHERE valid=1 GROUP BY semantic HAVING COUNT(*)>1 AND (COUNT(exact_root)<COUNT(*) OR COUNT(DISTINCT exact_root)>1))','norm')
            self.verify_groups(True)
            # Suppress redundant normalized groups whose members all belong to one exact group.
            self.db.execute("DELETE FROM groups WHERE kind='normalized' AND gid IN (SELECT m.gid FROM members m JOIN files f ON f.id=m.fid GROUP BY m.gid HAVING COUNT(DISTINCT f.exact_root)=1 AND COUNT(f.exact_root)=COUNT(*))")
            self.db.execute('DELETE FROM members WHERE gid NOT IN (SELECT gid FROM groups)')
        self.similar()
        self.hashes('SELECT * FROM files WHERE valid=1 AND full IS NULL AND id IN (SELECT fid FROM members)', 'full')
        # Unseen cache entries are discarded only after a complete scan; safe for moves/deletions.
        self.db.execute('DELETE FROM cache WHERE path NOT IN (SELECT path FROM files)')
        self.db.execute('DELETE FROM decode_errors WHERE path NOT IN (SELECT path FROM files)')
        self.db.execute("UPDATE state SET value='1' WHERE key='complete'")
        self.db.commit()
        self.auto_select()
        self.metrics['seconds'] = time.perf_counter()-self.started
        self.metrics['groups'] = self.db.execute('SELECT COUNT(*) FROM groups').fetchone()[0]
        self.metrics['cache_recovered'] = self.recovered
        self.emit('완료',self.metrics['total'],self.metrics['total'],True)
        return dict(self.metrics)

    def auto_select(self, rule='path'):
        self.db.execute('DELETE FROM selected')
        ordering = {'path':'f.path','large':'f.size DESC,f.path','new':'f.mtime DESC,f.path',
                    'old':'f.mtime,f.path','short':'basename_length(f.path),f.path','long':'basename_length(f.path) DESC,f.path'}[rule]
        self.db.execute(f'''INSERT OR IGNORE INTO selected SELECT fid FROM
          (SELECT m.fid, ROW_NUMBER() OVER(PARTITION BY m.gid ORDER BY {ordering}) AS n
           FROM members m JOIN groups g USING(gid) JOIN files f ON f.id=m.fid
           WHERE g.kind='exact' AND f.valid=1) WHERE n>1''')
        self.db.commit()
