import json
import os
from pathlib import Path

def data_dir():
    path = Path(os.environ.get('TXT_ORGANIZER_DATA', Path(os.environ.get('LOCALAPPDATA', Path.home())) / 'TXT_Duplicate_Organizer_v2'))
    path.mkdir(parents=True, exist_ok=True)
    return path

def load_settings(path):
    try:
        value = json.loads(Path(path).read_text(encoding='utf-8'))
        return value if isinstance(value,dict) else {}
    except (OSError,ValueError): return {}

def save_settings(path, data):
    path = Path(path); temporary = path.with_suffix('.tmp')
    with temporary.open('w',encoding='utf-8') as f:
        json.dump(data,f,ensure_ascii=False,indent=2); f.flush(); os.fsync(f.fileno())
    os.replace(temporary,path)

class InstanceLock:
    """One app per state directory; released by OS even on abnormal exit."""
    def __init__(self, directory):
        import msvcrt
        self.file = (Path(directory)/'instance.lock').open('a+b')
        self.file.seek(0)
        if self.file.read(1) == b'': self.file.write(b'0'); self.file.flush()
        self.file.seek(0)
        try: msvcrt.locking(self.file.fileno(),msvcrt.LK_NBLCK,1)
        except OSError:
            self.file.close()
            raise RuntimeError('같은 사용자 데이터 폴더에서 프로그램이 이미 실행 중입니다.')

    def close(self):
        self.file.close()
