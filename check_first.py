import sqlite3
db = sqlite3.connect('e:/claude_xunjia/data.db')

for floor in ['11', '12']:
    rows = db.execute('''
        SELECT s.shelf_label, MIN(b.call_number), MAX(b.call_number),
               s.book_count, s.sample_title
        FROM shelves s
        JOIN books b ON b.shelf_order = s.shelf_order
        WHERE s.shelf_label LIKE ? AND b.call_number <> ''
        GROUP BY s.shelf_order
        HAVING MIN(b.call_number) <> ''
        ORDER BY MIN(b.call_number)
    ''', (floor + '%',)).fetchall()

    print(f'=== {floor}楼 ({len(rows)} 格有索书号) ===')
    print(f'第一个: {rows[0][0]}  minCN={rows[0][1]}  书名: {rows[0][4][:30]}  ({rows[0][3]}本)')
    print(f'最后一个: {rows[-1][0]}  minCN={rows[-1][1]}  书名: {rows[-1][4][:30]}  ({rows[-1][3]}本)')
    print()
    print('前5个:')
    for r in rows[:5]:
        print(f'  {r[0]}  minCN={r[1]}  {r[4][:30]}  ({r[3]}本)')

    # 看空索书号的格子
    empty = db.execute('''
        SELECT s.shelf_label, s.book_count, s.sample_title
        FROM shelves s
        WHERE s.shelf_label LIKE ?
        AND s.shelf_order NOT IN (
            SELECT DISTINCT b.shelf_order FROM books b WHERE b.call_number <> ''
        )
    ''', (floor + '%',)).fetchall()

    # 实际上有些格可能部分有部分没有，上面查询可能不准确
    # 重新来：按min call number排序但不过滤空的书
    all_rows = db.execute('''
        SELECT s.shelf_label, MIN(b.call_number), s.book_count, s.sample_title,
               SUM(CASE WHEN b.call_number = '' OR b.call_number IS NULL THEN 1 ELSE 0 END) as empty_cnt
        FROM shelves s
        JOIN books b ON b.shelf_order = s.shelf_order
        WHERE s.shelf_label LIKE ?
        GROUP BY s.shelf_order
        ORDER BY CASE WHEN MIN(b.call_number) = '' THEN 1 ELSE 0 END,
                 MIN(b.call_number)
    ''', (floor + '%',)).fetchall()

    empty_only = [r for r in all_rows if not r[1]]
    print(f'\n完全空索书号的格子: {len(empty_only)} 格')
    if empty_only:
        print(f'  例: {empty_only[0][0]}  {empty_only[0][3][:30]}  ({empty_only[0][2]}本, 空{empty_only[0][4]}本)')

    # 部分空的情况
    partial_empty = db.execute('''
        SELECT s.shelf_label, s.book_count, s.sample_title,
               SUM(CASE WHEN b.call_number = '' OR b.call_number IS NULL THEN 1 ELSE 0 END) as empty_cnt
        FROM shelves s
        JOIN books b ON b.shelf_order = s.shelf_order
        WHERE s.shelf_label LIKE ?
        GROUP BY s.shelf_order
        HAVING empty_cnt > 0 AND empty_cnt < s.book_count
        LIMIT 5
    ''', (floor + '%',)).fetchall()
    print(f'\n部分空索书号的格子: (只显示前5)')
    for r in partial_empty:
        print(f'  {r[0]}  总{r[1]}本 空{r[3]}本  {r[2][:30]}')
    print()

db.close()
