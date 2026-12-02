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
