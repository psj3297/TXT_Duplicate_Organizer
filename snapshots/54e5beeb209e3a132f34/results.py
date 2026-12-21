"""Queries for direct relation rows and their distinct file selections."""

SORT = {'gid':'m.gid', 'kind':'g.kind', 'name':'f.name', 'size':'f.size',
        'mtime':'f.mtime', 'reason':'g.confidence', 'path':'f.path'}


def scope(kind, pattern):
    prefix = ''
    base = ' FROM members m JOIN groups g USING(gid) JOIN files f ON f.id=m.fid'
    params = []
    if pattern != '%%':
        # Match each file path once, then include every visible member of its
        # matched groups. Never infer groups from connected paths.
        prefix = '''WITH matched(gid) AS MATERIALIZED (
            SELECT DISTINCT m.gid FROM files f CROSS JOIN members m ON m.fid=f.id
            WHERE f.valid=1 AND f.path LIKE ? ESCAPE '\\') '''
        base += ' JOIN matched USING(gid)'
        params.append(pattern)
    base += ' WHERE f.valid=1'
    if kind:
        base += ' AND g.kind=?'
        params.append(kind)
    return prefix, base, params


def read_page(db, kind, pattern, sort, descending, limit, offset):
    prefix, base, params = scope(kind, pattern)
    order = SORT.get(sort, 'm.gid') + (' DESC' if descending else '') + ',m.gid,f.id'
    # Materialize the matching group's path search once for these totals.
    count, files, visible_selected = db.execute(prefix + '''
        SELECT COUNT(*),COUNT(DISTINCT m.fid),
               COUNT(DISTINCT CASE WHEN EXISTS(SELECT 1 FROM selected s WHERE s.fid=m.fid) THEN m.fid END)
        ''' + base, params).fetchone()
    selected = db.execute('SELECT COUNT(*) FROM selected').fetchone()[0]
    rows = [dict(row) for row in db.execute(prefix + '''
        SELECT g.gid,g.kind,g.reason,f.id,f.path,f.size,f.mtime,
               EXISTS(SELECT 1 FROM selected s WHERE s.fid=m.fid) checked
        ''' + base + ' ORDER BY ' + order + ' LIMIT ? OFFSET ?', (*params,limit,offset))]
    return rows,count,selected,selected-visible_selected,files


def deletion_counts(db, kind, pattern):
    prefix, base, params = scope(kind, pattern)
    visible = db.execute(prefix + '''
        SELECT COUNT(*) FROM selected s WHERE EXISTS(SELECT 1
        ''' + base + ' AND m.fid=s.fid)', params).fetchone()[0]
    total,review = db.execute('''SELECT COUNT(*),COUNT(CASE WHEN NOT EXISTS(
        SELECT 1 FROM members m JOIN groups g USING(gid) WHERE m.fid=s.fid AND g.kind='exact'
        ) THEN 1 END) FROM selected s''').fetchone()
    return total,total-visible,review


def set_checked(db, ids, value):
    ids = sorted(set(ids))
    if not ids:
        return
    params = ','.join('?' for _ in ids)
    rows = db.execute(f'''SELECT f.id,s.fid IS NOT NULL FROM files f
        LEFT JOIN selected s ON s.fid=f.id WHERE f.valid=1 AND f.id IN ({params})''', ids).fetchall()
    enabled = []
    disabled = []
    for fid,checked in rows:
        target = not checked if value is None else value
        if target != checked:
            (enabled if target else disabled).append((fid,))
    db.executemany('INSERT OR IGNORE INTO selected VALUES(?)',enabled)
    db.executemany('DELETE FROM selected WHERE fid=?',disabled)
