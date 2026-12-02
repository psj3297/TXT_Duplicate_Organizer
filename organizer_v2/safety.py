"""Fail-closed deletion. All UI selections are revalidated independently here."""
import json
import os
from pathlib import Path
import time
import uuid
from .engine import Control, equal_files, fingerprint, row_sig, signature

def recycle(path):
    if os.name != 'nt':
        raise OSError('이 배포본의 안전한 휴지통 기능은 Windows 11 전용입니다.')
    import win32file
    from .recycle_backend import recycle_only
    drive = win32file.GetVolumePathName(os.path.abspath(path))
    if win32file.GetDriveType(drive) != 3:
        raise OSError('휴지통 보장을 위해 고정 로컬 드라이브만 지원합니다.')
    # Never fall back to SHFileOperation or permanent deletion.
    recycle_only(path)
    if os.path.exists(path):
        raise OSError('휴지통 이동 결과를 확인할 수 없습니다.')

class Deleter:
    def __init__(self, engine, history, trash=recycle):
        self.engine = engine; self.db = engine.db
        self.history = Path(history); self.trash = trash

    def log(self, **record):
        self.history.parent.mkdir(parents=True, exist_ok=True)
        with self.history.open('a', encoding='utf-8') as f:
            f.write(json.dumps({'time':time.time(), **record}, ensure_ascii=False) + '\n')
            f.flush(); os.fsync(f.fileno())

    def validate(self, fid, reviewed):
        row = self.db.execute('SELECT * FROM files WHERE id=? AND valid=1',(fid,)).fetchone()
        if row is None: raise ValueError('이미 이동되었거나 무효한 파일')
        groups = list(self.db.execute('SELECT g.* FROM members m JOIN groups g USING(gid) WHERE m.fid=?',(fid,)))
        if not groups: raise ValueError('중복 그룹에 속하지 않은 파일')
        exact = any(g['kind'] == 'exact' for g in groups)
        if not exact and not reviewed: raise ValueError('유사 후보는 직접 검토 확인이 필요합니다.')
        if signature(row['path']) != row_sig(row): raise ValueError('검사 이후 변경된 파일')
        fresh = fingerprint(row,'full',self.engine.control)[0]
        if not row['full'] or fresh != row['full']: raise ValueError('검사 이후 내용 변경 또는 검증 해시 없음')
        for group in groups:
            keeper = None
            for other in self.db.execute('''SELECT f.* FROM files f JOIN members m ON f.id=m.fid
              WHERE m.gid=? AND f.valid=1 AND f.id NOT IN (SELECT fid FROM selected)''',(group['gid'],)):
                try:
                    if signature(other['path']) != row_sig(other): continue
                    if group['kind'] == 'exact':
                        equal, _ = equal_files(row,other,self.engine.control)
                        if not equal: continue
                    elif group['kind'] == 'normalized':
                        equal, _ = equal_files(row,other,self.engine.control,True)
                        if not equal: continue
                    else:
                        if fingerprint(other,'full',self.engine.control)[0] != other['full']: continue
                    keeper = other; break
                except (OSError,UnicodeError): continue
            if keeper is None: raise ValueError(f"그룹 {group['gid']}: 변경되지 않은 보존 파일을 최소 1개 남겨야 합니다.")
        return dict(row)

    def execute(self, dry_run=True, reviewed=False):
        state = self.db.execute("SELECT value FROM state WHERE key='complete'").fetchone()
        if not state or state[0] != '1': raise ValueError('완료된 검사가 필요합니다.')
        # Check every directly affected group, independently of filters and
        # before expensive content reads. A keeper in another group is irrelevant.
        stranded = self.db.execute('''SELECT touched.gid FROM
            (SELECT DISTINCT m.gid FROM selected s JOIN members m ON m.fid=s.fid) touched
            WHERE NOT EXISTS(SELECT 1 FROM members m JOIN files f ON f.id=m.fid
                WHERE m.gid=touched.gid AND f.valid=1
                  AND NOT EXISTS(SELECT 1 FROM selected s WHERE s.fid=m.fid)) LIMIT 1''').fetchone()
        if stranded is not None:
            raise ValueError(f'그룹 {stranded[0]}: 변경되지 않은 보존 파일을 최소 1개 남겨야 합니다.')
        result = {'dry_run':dry_run,'moved':0,'validated':0,'failed':0}
        # Stream from SQLite; preflight every selection before any mutation.
        for item in self.db.execute('SELECT fid FROM selected ORDER BY fid'):
            self.validate(item[0],reviewed)
            result['validated'] += 1
        if dry_run:
            return result
        result['validated'] = 0
        for item in self.db.execute('SELECT fid FROM selected ORDER BY fid'):
            row = self.validate(item[0],reviewed)
            result['validated'] += 1
            token = uuid.uuid4().hex
            self.log(event='intent', token=token, path=row['path'], sha256=row['full'], signature=row_sig(row))
            try:
                if signature(row['path']) != row_sig(row): raise ValueError('휴지통 이동 직전 파일 변경')
                self.trash(row['path'])
            except Exception as exc:
                self.log(event='failed',token=token,path=row['path'],reason=str(exc))
                result['failed'] += 1
                break
            # Invalidate before the durable completion record, so a log failure cannot enable re-delete.
            self.db.execute('UPDATE files SET valid=0 WHERE id=?',(row['id'],))
            self.db.commit()
            self.log(event='recycled',token=token,path=row['path'])
            result['moved'] += 1
        self.db.execute('DELETE FROM selected WHERE fid IN (SELECT id FROM files WHERE valid=0)'); self.db.commit()
        return result
