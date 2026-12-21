"""Real Windows recycle/restore integration; unique generated files only."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import uuid
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from organizer_v2.engine import Engine
from organizer_v2.safety import Deleter

def main():
    import pythoncom
    import win32com.client
    root=Path(tempfile.mkdtemp(prefix='recycle-',dir=ROOT/'.test-recycle'))
    files=root/'generated';files.mkdir()
    token=uuid.uuid4().hex
    a=files/(token+'-a.txt');b=files/(token+'-b.txt')
    content='생성된 휴지통/복구 테스트 전용 파일'.encode('utf-8');a.write_bytes(content);b.write_bytes(content)
    e=Engine(root/'cache.db');e.scan([str(files)])
    target=Path(e.db.execute('SELECT path FROM files JOIN selected ON fid=id').fetchone()[0])
    assert target.parent==files and token in target.name
    result=Deleter(e,root/'history.jsonl').execute(False);e.close()
    assert result['moved']==1 and not target.exists()
    pythoncom.CoInitialize()
    try:
        shell=win32com.client.Dispatch('Shell.Application');recycle=shell.NameSpace(10)
        match=None
        for item in recycle.Items():
            if token in item.Name and os.path.normcase(str(item.ExtendedProperty('System.Recycle.DeletedFrom')))==os.path.normcase(str(files)):
                match=item;break
        assert match is not None,'Generated recycle item not found'
        match.InvokeVerb('undelete')
        deadline=time.monotonic()+15
        while not target.exists() and time.monotonic()<deadline:time.sleep(.1)
        assert target.read_bytes()==content
    finally:pythoncom.CoUninitialize()
    output={'recycle':True,'restore':True,'content_verified':True,'scope':'UUID-named files generated in project test directory'}
    (ROOT/'reports'/'recycle_result.json').write_text(json.dumps(output,indent=2));print(json.dumps(output))

if __name__=='__main__':
    (ROOT/'.test-recycle').mkdir(exist_ok=True);main()
