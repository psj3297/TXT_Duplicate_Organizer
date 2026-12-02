import difflib
import random
from unittest.mock import patch

import pytest

from organizer_v2 import sample_ratio
from organizer_v2.engine import Engine, Options


def test_native_scores_match_original_autojunk():
    if sample_ratio.NATIVE is None:
        pytest.skip('Build native sample scorer before checking parity')
    rng = random.Random(201)
    for size in (0, 13, 199, 200, 201, 600, 1600):
        for alphabet in ('abc ', '가나다한글🌱\n abc', ''.join(chr(x) for x in range(0xAC00,0xAD00))):
            a = ''.join(rng.choices(alphabet,k=size))
            b = ''.join(rng.choices(alphabet,k=size+2))
            for left,right in ((a,b),(b,a),(a,a[:size//2]+'x'+a[size//2:])):
                expected = difflib.SequenceMatcher(None,left,right).ratio()
                assert sample_ratio.score_samples(left,right,minimum=0) == expected
                score = sample_ratio.score_samples(left,right)
                assert score == expected or score == -1 and expected < .9


def test_sample_scores_are_reused_but_members_unchanged(tmp_path):
    folder = tmp_path/'data'
    a = folder/'one'; b = folder/'two'; a.mkdir(parents=True); b.mkdir()
    common = ''.join(chr(0xAC00+i%277) for i in range(400))
    (a/'책.txt').write_text(common+'가',encoding='utf-8')
    (b/'책.txt').write_text(common+'나',encoding='utf-8')
    db = tmp_path/'cache.db'
    first = Engine(db)
    result = first.scan([folder])
    assert result['content_ratio_calls'] == 1
    def groups(engine):
        return engine.db.execute('SELECT kind,confidence,reason FROM groups ORDER BY gid').fetchall()
    expected = groups(first)
    assert expected[0]['kind'] == 'similar'
    assert first.db.execute('SELECT COUNT(sample) FROM files').fetchone()[0] == 0
    first.close()
    with patch('organizer_v2.engine.score_samples', side_effect=AssertionError('warm comparison was recomputed')):
        warm = Engine(db)
        result = warm.scan([folder])
        assert result['content_cache_hits'] == 1 and result['content_ratio_calls'] == 0
        assert groups(warm) == expected
        warm.close()


def test_invalid_text_reused_until_signature_changes(tmp_path):
    corpus = tmp_path/'data'; corpus.mkdir()
    bad = corpus/'invalid.txt'
    bad.write_bytes(b'\x00\x01\x00')
    (corpus/'other.txt').write_text('valid',encoding='utf-8')
    for cached_errors in (0,1):
        e = Engine(tmp_path/'cache.db')
        result = e.scan([corpus]); e.close()
        assert result['errors'] == 1 and result['cached_decode_errors'] == cached_errors
    bad.write_text('valid again',encoding='utf-8')
    e = Engine(tmp_path/'cache.db')
    assert e.scan([corpus])['errors'] == 0
    e.close()


def test_development_exclusion_can_be_disabled(tmp_path):
    corpus = tmp_path/'data'; corpus.mkdir()
    for name in ('.VENV','venv','.git','site-packages','node_modules','build','dist','novels'):
        folder = corpus/name; folder.mkdir()
        (folder/'책.txt').write_text('같은 책',encoding='utf-8')
    for option, expected in ((True,1),(False,8)):
        e = Engine(tmp_path/'cache.db',Options(exclude_development=option))
        assert e.scan([corpus])['total'] == expected
        e.close()
