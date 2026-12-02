import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import time
from unittest.mock import patch
import pytest
from organizer_v2.engine import Engine, Options, Control, Cancelled, fingerprint, name_info, row_sig
from organizer_v2.safety import Deleter

@pytest.fixture
def lab(tmp_path):
    folder = tmp_path/'generated'; folder.mkdir()
    return folder,tmp_path/'cache.db'

def scan(lab, options=None, control=None):
    e = Engine(lab[1],options,control)
    e.scan([str(lab[0])]); return e

def groups(e,kind):
    return [set(r[0] for r in e.db.execute('SELECT path FROM files JOIN members ON id=fid WHERE gid=?',(g[0],))) for g in e.db.execute('SELECT gid FROM groups WHERE kind=?',(kind,))]

def put(lab,name,data):
    path=lab[0]/name; path.parent.mkdir(exist_ok=True,parents=True)
    path.write_bytes(data if isinstance(data,bytes) else data.encode('utf-8')); return path

def test_exact_size_collision_and_empty(lab):
    for name,data in [('a.txt',b'abc'),('b.txt',b'abc'),('c.txt',b'xyz'),('empty.txt',b''),('blank.txt',b'')]: put(lab,name,data)
    e=scan(lab); assert sorted(map(len,groups(e,'exact')))==[2,2]
    assert not any(str(lab[0]/'c.txt') in g for g in groups(e,'exact')); e.close()

def test_same_name_different_content(lab):
    put(lab,'one/작품 1권.txt','가나다'); put(lab,'two/작품 1권.txt','라마바')
    e=scan(lab); assert not groups(e,'exact'); assert groups(e,'name')
    assert e.db.execute('SELECT COUNT(*) FROM selected').fetchone()[0]==0; e.close()

@pytest.mark.parametrize('encoding',['utf-8-sig','utf-16','utf-16-le','utf-16-be','cp949'])
def test_encodings_and_newlines(lab,encoding):
    text='한글 소설의 첫 문장입니다.\n다음 문장입니다.\n'
    put(lab,'a/이야기 1권.txt',text)
    put(lab,'b/이야기 1권.txt',text.replace('\n','\r\n').encode(encoding))
    e=scan(lab); assert len(groups(e,'normalized'))==1
    assert not groups(e,'exact'); assert e.db.execute('SELECT COUNT(*) FROM selected').fetchone()[0]==0; e.close()

@pytest.mark.parametrize('name',['작품 2권.txt','작품 1화.txt','작품 1권 외전.txt','작품 1권 개정판.txt','작품 1권 합본.txt'])
def test_semantic_guards(lab,name):
    put(lab,'작품 1권.txt','이야기\n'); put(lab,name,'이야기\r\n')
    e=scan(lab); assert not groups(e,'normalized'); assert not groups(e,'name'); assert not groups(e,'similar'); e.close()

def test_chain_never_transitive(lab):
    for i,name in enumerate(['abcdefghij','abcdefghxy','abcdefzzxy']): put(lab,name+'.txt',str(i)*30)
    e=scan(lab,Options(mode='all',threshold=.79,tolerance=0))
    related=groups(e,'name'); assert len(related)==2; assert all(len(g)==2 for g in related); e.close()

def test_exact_members_still_have_relations(lab):
    put(lab,'a/작품.txt','동일한 이야기'); put(lab,'b/작품.txt','동일한 이야기'); put(lab,'c/작품.txt','다른글 이야기')
    e=scan(lab); assert len(groups(e,'exact'))==1; assert len(groups(e,'name'))==2; e.close()

def test_all_and_custom(lab):
    put(lab,'a.bin',b'a');put(lab,'b.bin',b'a');put(lab,'c.txt',b'a')
    e=scan(lab,Options(mode='custom',extensions='bin')); assert e.metrics['total']==2; e.close()
    e=scan(lab,Options(mode='all')); assert e.metrics['total']==3; e.close()

def test_cache_hit_change_move_delete(lab):
    a=put(lab,'a.txt','aaaa'); b=put(lab,'b.txt','aaaa')
    e=scan(lab); e.close(); e=scan(lab); assert e.metrics['cache_hits']>0; e.close()
    b.write_text('bbbb'); e=scan(lab); assert not groups(e,'exact'); assert e.metrics['cache_misses']>0; e.close()
    b.rename(lab[0]/'moved.txt'); a.unlink(); e=scan(lab)
    assert not e.db.execute('SELECT 1 FROM cache WHERE path=?',(str(a),)).fetchone(); e.close()

def test_corrupt_cache(lab):
    lab[1].write_bytes(b'not sqlite'); put(lab,'a.txt','a')
    e=scan(lab); assert e.recovered; assert list(lab[1].parent.glob('*.corrupt-*')); e.close()

def test_bad_encoding(lab):
    put(lab,'bad.txt',b'\xff\xfe\x01'); put(lab,'other.txt',b'valid'); e=scan(lab)
    assert e.metrics['errors']==1; assert not groups(e,'normalized'); e.close()

def test_hardlink(lab):
    a=put(lab,'a.txt','same'); os.link(a,lab[0]/'b.txt'); put(lab,'c.txt','same')
    e=scan(lab); assert e.metrics['total']==2; assert e.metrics['skipped_links']==1; e.close()

def test_symlink(lab):
    a=put(lab,'a.txt','same')
    try: os.symlink(a,lab[0]/'b.txt')
    except OSError: pytest.skip('Windows symlink privilege unavailable')
    e=scan(lab); assert e.metrics['skipped_links']==1; e.close()

def test_access_denied_real_windows_handle(lab):
    if os.name!='nt': pytest.skip('Windows only')
    import win32file,win32con
    a=put(lab,'a.txt','abcd'); put(lab,'b.txt','abcd')
    handle=win32file.CreateFile(str(a),win32con.GENERIC_READ,0,None,win32con.OPEN_EXISTING,0,None)
    try:
        e=scan(lab); assert e.metrics['errors']>0; assert not groups(e,'exact'); e.close()
    finally: handle.Close()

def test_large_streaming_and_partial(lab):
    block=b'novel\n'*(1024*1024//6)
    for name in ('a.bin','b.bin'):
        with (lab[0]/name).open('wb') as f:
            for _ in range(16):f.write(block)
    e=scan(lab,Options(mode='all',workers=2)); assert len(groups(e,'exact'))==1
    assert e.db.execute("SELECT COUNT(*) FROM cache WHERE kind='partial'").fetchone()[0]==2; e.close()

def test_scan_mutation(lab):
    a=put(lab,'a.txt',b'a'*10000); put(lab,'b.txt',b'a'*10000)
    original=fingerprint; once=[]
    def changed(row,kind,control):
        if row['path']==str(a) and not once: a.write_bytes(b'b'*10000); once.append(True)
        return original(row,kind,control)
    with patch('organizer_v2.engine.fingerprint',changed):
        e=scan(lab); assert e.metrics['errors']>0; assert not groups(e,'exact'); e.close()

def test_pause_cancel_restart(lab):
    put(lab,'a.txt','same');put(lab,'b.txt','same')
    control=Control();control.running.clear(); outcome=[]
    def worker():
        try: control.check(); outcome.append('resumed')
        except Cancelled:outcome.append('cancelled')
    thread=threading.Thread(target=worker);thread.start();time.sleep(.15);assert not outcome
    control.running.set();thread.join(2);assert outcome==['resumed']
    control.cancel()
    e=Engine(lab[1],control=control)
    with pytest.raises(Cancelled):e.scan([str(lab[0])])
    assert e.db.execute("SELECT value FROM state WHERE key='complete'").fetchone()[0]=='0';e.close()
    e=scan(lab);assert len(groups(e,'exact'))==1;e.close()

def test_abnormal_sqlite_exit(lab):
    put(lab,'a.txt','same');put(lab,'b.txt','same');e=scan(lab);e.close()
    script="import sqlite3,os,sys; c=sqlite3.connect(sys.argv[1]); c.execute('BEGIN'); c.execute('DELETE FROM cache'); os._exit(7)"
    p=subprocess.run([sys.executable,'-c',script,str(lab[1])]);assert p.returncode==7
    e=scan(lab);assert e.metrics['cache_hits']>0;assert len(groups(e,'exact'))==1;e.close()

def test_long_korean_path(lab):
    name='/'.join(['한글경로'*8]*5)+'/긴소설파일.txt'
    put(lab,name,'test');put(lab,'동일.txt','test');e=scan(lab)
    assert len(groups(e,'exact'))==1;e.close()

def test_dry_run_and_minimum_keeper(lab):
    a=put(lab,'a.txt','same');b=put(lab,'b.txt','same');e=scan(lab)
    called=[];d=Deleter(e,lab[1].parent/'history.jsonl',lambda p:called.append(p))
    assert d.execute()['validated']==1;assert not called;assert a.exists() and b.exists()
    e.db.execute('INSERT OR IGNORE INTO selected SELECT id FROM files');e.db.commit()
    with pytest.raises(ValueError,match='보존'):d.execute(False)
    assert not called;e.close()

def test_modified_keeper_or_target(lab):
    a=put(lab,'a.txt','same');b=put(lab,'b.txt','same');e=scan(lab)
    target=e.db.execute('SELECT path FROM files JOIN selected ON id=fid').fetchone()[0]
    old=os.stat(target);Path(target).write_text('evil');os.utime(target,ns=(old.st_atime_ns,old.st_mtime_ns))
    with pytest.raises(ValueError):Deleter(e,lab[1].parent/'history').execute(False)
    e.close()

def test_modified_keeper(lab):
    put(lab,'a.txt','same');put(lab,'b.txt','same');e=scan(lab)
    path=e.db.execute('SELECT path FROM files WHERE id NOT IN (SELECT fid FROM selected)').fetchone()[0]
    Path(path).write_text('gone')
    with pytest.raises(ValueError,match='보존'):Deleter(e,lab[1].parent/'history').execute(False)
    e.close()

def test_recycle_failure_never_unlinks(lab):
    put(lab,'a.txt','same');put(lab,'b.txt','same');e=scan(lab)
    def fail(path):raise OSError('simulated recycle failure')
    d=Deleter(e,lab[1].parent/'history',fail);assert d.execute(False)['failed']==1
    assert len(list(lab[0].glob('*.txt')))==2
    assert 'failed' in (lab[1].parent/'history').read_text();e.close()

def test_manual_review_required(lab):
    put(lab,'a/작품.txt','다른 글');put(lab,'b/작품.txt','어떤 글');e=scan(lab)
    e.db.execute('INSERT INTO selected VALUES(1)');e.db.commit()
    with pytest.raises(ValueError,match='직접 검토'):Deleter(e,lab[1].parent/'history').execute()
    assert Deleter(e,lab[1].parent/'history').execute(reviewed=True)['validated']==1;e.close()

def test_hash_collision_still_requires_bytes(lab):
    put(lab,'a.txt','aaaa');put(lab,'b.txt','bbbb')
    real=fingerprint
    def collide(row,kind,control):
        result=real(row,kind,control)
        return ('forced-collision',*result[1:]) if kind=='full' else result
    with patch('organizer_v2.engine.fingerprint',collide):
        e=scan(lab);assert not groups(e,'exact');e.close()

def test_overlap_roots_no_double_count(lab):
    put(lab,'sub/a.txt','same');put(lab,'b.txt','same');e=Engine(lab[1])
    e.scan([str(lab[0]),str(lab[0]/'sub')]);assert e.metrics['total']==2;e.close()

def test_settings_corruption_and_atomic_save(tmp_path):
    from organizer_v2.storage import load_settings,save_settings
    p=tmp_path/'settings.json';p.write_text('{bad');assert load_settings(p)=={}
    save_settings(p,{'한글':1});assert load_settings(p)=={'한글':1}

def test_two_tb_sparse_metadata(lab):
    if os.name!='nt':pytest.skip('Windows sparse-file test')
    import ctypes,msvcrt
    from ctypes import wintypes
    path=lab[0]/'large-sparse.bin'
    with path.open('wb') as f:
        returned=wintypes.DWORD()
        ioctl=ctypes.WinDLL('kernel32',use_last_error=True).DeviceIoControl
        ioctl.argtypes=[wintypes.HANDLE,wintypes.DWORD,ctypes.c_void_p,wintypes.DWORD,ctypes.c_void_p,wintypes.DWORD,ctypes.POINTER(wintypes.DWORD),ctypes.c_void_p]
        if not ioctl(msvcrt.get_osfhandle(f.fileno()),0x900C4,None,0,None,0,ctypes.byref(returned),None):
            pytest.skip('Sparse files unsupported')
        f.seek(2*1024**4);f.write(b'\0')
    e=scan(lab,Options(mode='all'));assert e.metrics['total']==1
    assert e.db.execute('SELECT size FROM files').fetchone()[0]==2*1024**4+1
    assert e.metrics['logical_read_bytes']==0;e.close()

def test_safe_similarity_bounds_match_exhaustive():
    import difflib,random
    random.seed(42)
    for _ in range(1000):
        a=''.join(random.choices('abcdef가나다',k=random.randrange(1,30)))
        b=''.join(random.choices('abcdef가나다',k=random.randrange(1,30)))
        matcher=difflib.SequenceMatcher(None,a,b)
        assert matcher.ratio()<=matcher.quick_ratio()+1e-12
        assert matcher.ratio()<=2*min(len(a),len(b))/(len(a)+len(b))+1e-12

def test_single_exact_class_skips_redundant_name_pairs(lab):
    for i in range(100):put(lab,f'{i}/story.txt','same text')
    e=scan(lab,Options(workers=4))
    assert len(groups(e,'exact'))==1
    assert not e.db.execute("SELECT 1 FROM cache WHERE kind='norm'").fetchone()
    assert not groups(e,'name');e.close()

def test_keeper_name_length_ignores_parent_folder(lab):
    a=put(lab,'long-parent-folder/x.txt','same');put(lab,'a/long-file-name.txt','same')
    e=scan(lab);e.auto_select('short')
    assert e.db.execute('SELECT path FROM files WHERE id NOT IN (SELECT fid FROM selected)').fetchone()[0]==str(a);e.close()

def test_com_callback_veto_blocks_real_operation(lab):
    if os.name!='nt':pytest.skip('Windows COM integration')
    from organizer_v2.recycle_backend import StrictRecycleSink
    from organizer_v2.safety import recycle
    from win32com.server.exception import COMException
    path=put(lab,'generated-veto.txt','keep me')
    sink=StrictRecycleSink(str(path))
    with pytest.raises(COMException):sink.PreDeleteItem(0,None)
    original=StrictRecycleSink.PreDeleteItem
    with patch.object(StrictRecycleSink,'PreDeleteItem',lambda self,flags,item:original(self,0,item)):
        with pytest.raises(Exception):recycle(str(path))
    assert path.read_text(encoding='utf-8')=='keep me'
