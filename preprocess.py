"""预处理脚本：XLS → SQLite v2（工作记录系统）"""
import sqlite3
import os
import xlrd

XLS_PATH = os.path.join(os.path.dirname(__file__), 'item.xls')
DB_PATH = os.path.join(os.path.dirname(__file__), 'data.db')


def parse_label(label):
    import re
    m = re.match(r'^(\d{2})(\d{3})([AB])(\d{2})(\d{2})$', label)
    if m:
        return m.group(1), m.group(2), m.group(3), m.group(4), m.group(5)
    return None


def cn_sort_key(cn):
    if not cn or cn.strip() == '':
        return (1, '')
    return (0, cn.strip())


def main():
    print(f"读取 {XLS_PATH} ...")
    wb = xlrd.open_workbook(XLS_PATH)
    sheet = wb.sheet_by_index(0)

    books = []
    for r in range(1, sheet.nrows):
        books.append({
            'barcode': str(sheet.cell_value(r, 0)).strip(),
            'rfid': str(sheet.cell_value(r, 1)).strip(),
            'title': str(sheet.cell_value(r, 2)).strip(),
            'call_number': str(sheet.cell_value(r, 3)).strip(),
            'isbn': str(sheet.cell_value(r, 4)).strip(),
            'author': str(sheet.cell_value(r, 5)).strip(),
            'publisher': str(sheet.cell_value(r, 6)).strip(),
            'shelf_label': str(sheet.cell_value(r, 9)).strip(),
            'position_date': str(sheet.cell_value(r, 10)).strip(),
        })

    print(f"读取 {len(books)} 条图书记录")

    # 按层架标分组，格内按索书号排序
    shelf_books = {}
    for b in books:
        shelf_books.setdefault(b['shelf_label'], []).append(b)
    for label in shelf_books:
        shelf_books[label].sort(key=lambda b: cn_sort_key(b['call_number']))

    # 按楼层分组，格内按最小索书号排序
    floor_shelves = {'11': [], '12': [], 'other': []}
    for label in shelf_books:
        p = parse_label(label)
        floor = p[0] if p and p[0] in ('11', '12') else 'other'
        floor_shelves[floor].append(label)

    for floor in ['11', '12']:
        floor_shelves[floor].sort(key=lambda lbl: cn_sort_key(
            shelf_books[lbl][0]['call_number']
        ))

    shelf_order_map = {}
    for floor in ['11', '12']:
        for i, label in enumerate(floor_shelves[floor], 1):
            shelf_order_map[label] = i
    other_start = max(shelf_order_map.values()) + 1 if shelf_order_map else 1
    for i, label in enumerate(floor_shelves['other']):
        shelf_order_map[label] = other_start + i

    # ----- 生成数据库 -----
    if os.path.exists(DB_PATH):
        os.remove(DB_PATH)

    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()

    # shelves（去掉 visit_order）
    c.execute('''CREATE TABLE shelves (
        shelf_label TEXT PRIMARY KEY,
        floor TEXT,
        shelf_num TEXT,
        side TEXT,
        col TEXT,
        layer TEXT,
        book_count INTEGER DEFAULT 0,
        shelf_order INTEGER,
        sample_title TEXT
    )''')

    # books
    c.execute('''CREATE TABLE books (
        barcode TEXT PRIMARY KEY,
        rfid TEXT,
        title TEXT,
        call_number TEXT,
        isbn TEXT,
        author TEXT,
        publisher TEXT,
        shelf_label TEXT,
        shelf_order INTEGER,
        position_date TEXT
    )''')

    # missing / misplaced
    c.execute('''CREATE TABLE missing (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        barcode TEXT NOT NULL,
        shelf_label TEXT,
        title TEXT,
        mark_time TEXT
    )''')
    c.execute('''CREATE TABLE misplaced (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        barcode TEXT NOT NULL,
        title TEXT,
        expected_shelf TEXT,
        mark_time TEXT,
        resolved INTEGER DEFAULT 0
    )''')

    # === 新表 ===
    # 工作记录（每层独立）
    c.execute('''CREATE TABLE sessions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        floor TEXT NOT NULL,
        status TEXT DEFAULT 'active',
        created_at TEXT,
        archived_at TEXT
    )''')

    # 楼层固定序列（首次巡架确定）
    c.execute('''CREATE TABLE floor_sequence (
        floor TEXT,
        shelf_label TEXT,
        visit_order INTEGER,
        PRIMARY KEY (floor, shelf_label)
    )''')

    # 工作记录进度
    c.execute('''CREATE TABLE session_progress (
        session_id INTEGER,
        shelf_label TEXT,
        completed INTEGER DEFAULT 0,
        completed_at TEXT,
        PRIMARY KEY (session_id, shelf_label)
    )''')

    # 插入 shelves
    for label, order_num in shelf_order_map.items():
        p = parse_label(label)
        floor = p[0] if p else ''
        snum = p[1] if p else ''
        side = p[2] if p else ''
        col = p[3] if p else ''
        layer = p[4] if p else ''
        cnt = len(shelf_books[label])
        sample = shelf_books[label][0]['title'][:60]
        c.execute('''INSERT INTO shelves (shelf_label, floor, shelf_num, side, col, layer,
                     book_count, shelf_order, sample_title)
                     VALUES (?,?,?,?,?,?,?,?,?)''',
                  (label, floor, snum, side, col, layer, cnt, order_num, sample))

    # 插入 books
    for label, blist in shelf_books.items():
        order = shelf_order_map[label]
        for b in blist:
            c.execute('''INSERT INTO books (barcode, rfid, title, call_number,
                         isbn, author, publisher, shelf_label, shelf_order, position_date)
                         VALUES (?,?,?,?,?,?,?,?,?,?)''',
                      (b['barcode'], b['rfid'], b['title'], b['call_number'],
                       b['isbn'], b['author'], b['publisher'], label, order,
                       b['position_date']))

    # 索引
    for idx in [
        'CREATE INDEX idx_books_shelf_label ON books(shelf_label)',
        'CREATE INDEX idx_books_title ON books(title)',
        'CREATE INDEX idx_books_call_number ON books(call_number)',
        'CREATE INDEX idx_books_shelf_order ON books(shelf_order)',
        'CREATE INDEX idx_shelves_floor ON shelves(floor)',
        'CREATE INDEX idx_sessions_floor ON sessions(floor, status)',
    ]:
        c.execute(idx)

    conn.commit()
    conn.close()

    print(f"\n完成！{DB_PATH}")
    for floor in ['11', '12']:
        labels = floor_shelves[floor]
        print(f"  {'1F' if floor=='11' else '2F'}: {len(labels)} 格 "
              f"({labels[0]} → {labels[-1]})")


if __name__ == '__main__':
    main()
