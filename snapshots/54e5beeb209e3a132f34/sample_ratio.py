"""The optional native sample scorer preserves Python's no-junk default."""
import ctypes
import difflib
from pathlib import Path
import sys


def load_native():
    module = Path(__file__).resolve()
    library = (module.with_name('organizer_sample_ratio.dll') if getattr(sys,'frozen',False)
               else module.parents[1]/'build-v2'/'native'/'organizer_sample_ratio.dll')
    if sys.platform != 'win32' or not library.is_file():
        return None
    try:
        score = ctypes.CDLL(str(library)).sample_ratio
    except (OSError, AttributeError):
        return None
    score.argtypes = [ctypes.c_char_p,ctypes.c_size_t,ctypes.c_char_p,ctypes.c_size_t,ctypes.c_double]
    score.restype = ctypes.c_double
    return score


NATIVE = load_native()


def score_samples(left, right, minimum=.9):
    if left == right:
        return 1.0
    if NATIVE is not None:
        a,b = left.encode('utf-32-le'),right.encode('utf-32-le')
        return NATIVE(a,len(a),b,len(b),minimum)
    matcher = difflib.SequenceMatcher(None,left,right)
    if matcher.real_quick_ratio() < minimum or matcher.quick_ratio() < minimum:
        return -1.0
    return matcher.ratio()
