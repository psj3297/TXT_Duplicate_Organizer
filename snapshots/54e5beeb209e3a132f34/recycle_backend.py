"""Windows recycle-only operation with a real failing HRESULT in the veto callback."""
import os
import pythoncom
from win32com.shell import shell, shellcon
from win32com.server.exception import COMException
from send2trash.win.IFileOperationProgressSink import FileOperationProgressSink
from .engine import signature

class StrictRecycleSink(FileOperationProgressSink):
    def __init__(self,path):
        super().__init__(); self.path=path; self.expected=signature(path)

    def PreDeleteItem(self,flags,item):
        if not flags & shellcon.TSF_DELETE_RECYCLE_IF_POSSIBLE:
            # An integer return from a pywin32 COM method does not reliably set
            # its HRESULT. A COMException makes the veto reach Windows.
            raise COMException('영구 삭제 요청을 차단했습니다.',scode=-2147467260)
        try:
            if signature(self.path)!=self.expected:raise OSError('이동 직전 파일 변경')
        except OSError as exc:
            raise COMException(str(exc),scode=-2147467260) from exc

def recycle_only(path):
    pythoncom.CoInitialize()
    try:
        policy=StrictRecycleSink(path)
        sink=pythoncom.WrapObject(policy,shell.IID_IFileOperationProgressSink)
        operation=pythoncom.CoCreateInstance(shell.CLSID_FileOperation,None,pythoncom.CLSCTX_ALL,shell.IID_IFileOperation)
        operation.SetOperationFlags(shellcon.FOF_SILENT | shellcon.FOF_NOCONFIRMATION |
            shellcon.FOF_NOERRORUI | shellcon.FOFX_EARLYFAILURE | 0x20000000 | 0x00080000)
        item=shell.SHCreateItemFromParsingName(os.path.abspath(path),None,shell.IID_IShellItem)
        operation.DeleteItem(item,sink)
        result=operation.PerformOperations()
        if result or operation.GetAnyOperationsAborted() or not policy.newItem:
            raise OSError('휴지통 이동이 중단되었거나 복구 가능한 항목을 확인하지 못했습니다.')
    finally:
        pythoncom.CoUninitialize()
