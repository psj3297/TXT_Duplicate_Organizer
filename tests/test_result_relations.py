import sqlite3
from unittest.mock import Mock

import pytest

from organizer_v2.engine import Engine, Options, fingerprint
from organizer_v2.results import deletion_counts, read_page, set_checked
from organizer_v2.safety import Deleter


@pytest.fixture
def graph(tmp_path):
    folder = tmp_path/'generated'
    folder.mkdir()
    for name in ('alpha','bridge','charlie'):
        (folder/f'{name}.txt').write_text(name,encoding='utf-8')
    engine = Engine(tmp_path/'cache.db',Options(mode='all'))
    engine.discover([folder])
    rows = {row['name']:row for row in engine.db.execute('SELECT * FROM files')}
    for row in rows.values():
        digest = fingerprint(row,'full',engine.control)[0]
        engine.db.execute('UPDATE files SET full=? WHERE id=?',(digest,row['id']))
    ids = {name:row['id'] for name,row in rows.items()}
    engine.add_pair_batch([('name',ids['alpha'],ids['bridge'],'first edge',.9),
                           ('similar',ids['bridge'],ids['charlie'],'second edge',.95)])
    engine.db.execute("INSERT INTO state VALUES('complete','1')")
    engine.db.commit()
    yield engine,ids
    engine.close()


def test_relation_rows_and_selection_count_distinct_files(graph):
    e,ids = graph
    bridge = ids['bridge']
    set_checked(e.db,[bridge,bridge],None)
    set_checked(e.db,[ids['charlie']],True)
    rows,count,selected,hidden,files = read_page(e.db,'','%%','gid',False,300,0)
    assert (count,selected,hidden,files) == (4,2,0,3)
    assert sum(row['checked'] for row in rows if row['id']==bridge) == 2
    filtered = read_page(e.db,'','%alpha.txt%','gid',False,300,0)
    assert filtered[1:] == (2,2,1,2)
    assert deletion_counts(e.db,'','%alpha.txt%') == (2,1,2)
    assert {row['id'] for row in filtered[0]} == {ids['alpha'],bridge}
    set_checked(e.db,[bridge,bridge],None)
    assert deletion_counts(e.db,'','%%') == (1,0,1)


def test_overlapping_group_does_not_borrow_another_groups_keeper(graph,tmp_path):
    e,ids = graph
    set_checked(e.db,[ids['alpha'],ids['bridge']],True)
    trash = Mock()
    deleter = Deleter(e,tmp_path/'history',trash=trash)
    with pytest.raises(ValueError,match='그룹 1:'):
        deleter.execute(dry_run=False,reviewed=True)
    trash.assert_not_called()
    set_checked(e.db,[ids['alpha']],False)
    assert deleter.execute(dry_run=True,reviewed=True)['validated'] == 1
    trash.assert_not_called()
    # Structural availability alone is insufficient. The keeper must still match
    # its scan signature and hash even when a different group has a valid keeper.
    (tmp_path/'generated'/'alpha.txt').write_text('changed',encoding='utf-8')
    with pytest.raises(ValueError,match='그룹 1:'):
        deleter.execute(dry_run=True,reviewed=True)


def test_overlapping_selection_recycles_generated_file_only_once(graph,tmp_path):
    e,ids = graph
    bridge = tmp_path/'generated'/'bridge.txt'
    set_checked(e.db,[ids['bridge'],ids['bridge']],True)
    trash = Mock(side_effect=lambda path: bridge.unlink() if path == str(bridge) else pytest.fail(path))
    deleter = Deleter(e,tmp_path/'history',trash=trash)
    result = deleter.execute(dry_run=False,reviewed=True)
    assert result['validated'] == result['moved'] == 1
    trash.assert_called_once_with(str(bridge))
    assert not bridge.exists()
    assert (tmp_path/'generated'/'alpha.txt').exists()
    assert (tmp_path/'generated'/'charlie.txt').exists()
    assert deletion_counts(e.db,'','%%') == (0,0,0)


def test_layout_migration_preserves_rows_and_selection(tmp_path):
    path = tmp_path/'old.db'
    with sqlite3.connect(path) as db:
        db.executescript('''PRAGMA user_version=2;
            CREATE TABLE members(gid INTEGER,fid INTEGER,PRIMARY KEY(gid,fid));
            CREATE INDEX m_file ON members(fid);
            CREATE TABLE selected(fid INTEGER PRIMARY KEY);
            INSERT INTO members VALUES(1,9),(1,10),(2,9),(2,11);
            INSERT INTO selected VALUES(9);''')
    engine = Engine(path)
    try:
        schema = engine.db.execute("SELECT sql FROM sqlite_master WHERE name='members'").fetchone()[0]
        assert 'WITHOUT ROWID' in schema.upper()
        assert [tuple(row) for row in engine.db.execute('SELECT * FROM members ORDER BY gid,fid')] == [(1,9),(1,10),(2,9),(2,11)]
        assert engine.db.execute('SELECT COUNT(*) FROM selected').fetchone()[0] == 1
        assert 'COVERING INDEX m_file' in engine.db.execute(
            'EXPLAIN QUERY PLAN SELECT gid FROM members WHERE fid=9').fetchone()[3]
    finally:
        engine.close()
