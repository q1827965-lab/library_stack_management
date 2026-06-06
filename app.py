"""巡架应用 Flask 后端 v2（工作记录系统）"""
import sqlite3
import os
from datetime import datetime
from flask import Flask, jsonify, request, g

APP_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(APP_DIR, 'data.db')

app = Flask(__name__)


def get_db():
    if 'db' not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(exception):
    db = g.pop('db', None)
    if db is not None:
        db.close()


# ==================== 工作记录 ====================

@app.route('/api/sessions/<floor>')
def api_sessions(floor):
    """该楼层所有工作记录"""
    db = get_db()
    rows = db.execute(
        'SELECT * FROM sessions WHERE floor=? ORDER BY created_at DESC', (floor,)
    ).fetchall()
    return jsonify([dict(r) for r in rows])


@app.route('/api/sessions', methods=['POST'])
def api_create_session():
    """新建工作记录"""
    data = request.get_json()
    name = data.get('name', datetime.now().strftime('%Y-%m-%d'))
    floor = data.get('floor', '11')
    db = get_db()
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    c = db.execute(
        'INSERT INTO sessions (name, floor, status, created_at) VALUES (?,?,?,?)',
        (name, floor, 'active', now)
    )
    db.commit()
    return jsonify({'id': c.lastrowid, 'name': name, 'floor': floor, 'status': 'active', 'created_at': now})


@app.route('/api/sessions/<int:sid>/archive', methods=['PUT'])
def api_archive_session(sid):
    """归档工作记录"""
    db = get_db()
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    db.execute('UPDATE sessions SET status=?, archived_at=? WHERE id=?', ('archived', now, sid))
    db.commit()
    return jsonify({'success': True})


@app.route('/api/sessions/<int:sid>/progress')
def api_session_progress(sid):
    """工作记录巡架进度"""
    db = get_db()
    session = db.execute('SELECT * FROM sessions WHERE id=?', (sid,)).fetchone()
    if not session:
        return jsonify({'error': '不存在'}), 404

    total = db.execute(
        'SELECT COUNT(*) FROM shelves WHERE floor=?', (session['floor'],)
    ).fetchone()[0]
    completed = db.execute(
        'SELECT COUNT(*) FROM session_progress WHERE session_id=? AND completed=1', (sid,)
    ).fetchone()[0]

    # 序列是否已锁定
    seq_count = db.execute(
        'SELECT COUNT(*) FROM floor_sequence WHERE floor=?', (session['floor'],)
    ).fetchone()[0]

    return jsonify({
        'session': dict(session),
        'total_shelves': total,
        'completed_shelves': completed,
        'sequence_locked': seq_count > 0,
        'sequence_count': seq_count,
    })


# ==================== 楼层序列 ====================

@app.route('/api/sequence/<floor>')
def api_sequence(floor):
    """获取楼层固定序列"""
    db = get_db()
    rows = db.execute(
        'SELECT * FROM floor_sequence WHERE floor=? ORDER BY visit_order', (floor,)
    ).fetchall()
    return jsonify([dict(r) for r in rows])


@app.route('/api/sequence/<floor>/<label>', methods=['POST'])
def api_sequence_add(floor, label):
    """追加到楼层序列（首次巡架时用）"""
    db = get_db()
    # 检查是否已存在
    exist = db.execute(
        'SELECT * FROM floor_sequence WHERE floor=? AND shelf_label=?', (floor, label)
    ).fetchone()
    if exist:
        return jsonify({'visit_order': exist['visit_order'], 'exists': True})

    max_order = db.execute(
        'SELECT MAX(visit_order) FROM floor_sequence WHERE floor=?', (floor,)
    ).fetchone()[0]
    new_order = (max_order or 0) + 1
    db.execute(
        'INSERT OR IGNORE INTO floor_sequence (floor, shelf_label, visit_order) VALUES (?,?,?)',
        (floor, label, new_order)
    )
    db.commit()
    return jsonify({'visit_order': new_order, 'exists': False})


# ==================== 巡架操作 ====================

def _build_shelf_data(db, label, session_id=None):
    """构建格子数据"""
    shelf = db.execute('SELECT * FROM shelves WHERE shelf_label=?', (label,)).fetchone()
    if not shelf:
        return None

    books = db.execute(
        'SELECT * FROM books WHERE shelf_label=? ORDER BY call_number', (label,)
    ).fetchall()

    books_out = []
    for b in books:
        status = 'normal'
        m = db.execute('SELECT id FROM missing WHERE barcode=?', (b['barcode'],)).fetchone()
        if m:
            status = 'missing'
        else:
            mp = db.execute('SELECT id FROM misplaced WHERE barcode=? AND resolved=0', (b['barcode'],)).fetchone()
            if mp:
                status = 'misplaced'
        books_out.append({
            'barcode': b['barcode'], 'title': b['title'],
            'call_number': b['call_number'], 'isbn': b['isbn'],
            'author': b['author'], 'publisher': b['publisher'],
            'status': status,
        })

    floor = shelf['floor']

    # 序列信息
    seq = db.execute(
        'SELECT visit_order FROM floor_sequence WHERE floor=? AND shelf_label=?', (floor, label)
    ).fetchone()
    visit_order = seq['visit_order'] if seq else None

    # 完成状态
    completed = False
    if session_id:
        prog = db.execute(
            'SELECT completed FROM session_progress WHERE session_id=? AND shelf_label=?',
            (session_id, label)
        ).fetchone()
        completed = bool(prog and prog['completed'])

    # 下一个预排序
    next_shelf = db.execute(
        'SELECT shelf_label FROM shelves WHERE floor=? AND shelf_order > ? ORDER BY shelf_order LIMIT 1',
        (floor, shelf['shelf_order'])
    ).fetchone()

    # 下一个序列中的未完成格
    next_in_seq = None
    if session_id and visit_order:
        next_in_seq = db.execute('''
            SELECT fs.shelf_label FROM floor_sequence fs
            WHERE fs.floor=? AND fs.visit_order > ?
            AND NOT EXISTS (
                SELECT 1 FROM session_progress sp
                WHERE sp.session_id=? AND sp.shelf_label=fs.shelf_label AND sp.completed=1
            )
            ORDER BY fs.visit_order LIMIT 1
        ''', (floor, visit_order, session_id)).fetchone()

    # 补录图书
    supps = db.execute(
        'SELECT * FROM supplement WHERE shelf_label=? ORDER BY mark_time', (label,)
    ).fetchall()

    return {
        'shelf_label': label, 'floor': floor,
        'shelf_order': shelf['shelf_order'],
        'visit_order': visit_order,
        'book_count': shelf['book_count'],
        'completed': completed,
        'next_shelf_label': next_shelf['shelf_label'] if next_shelf else None,
        'next_in_seq_label': next_in_seq['shelf_label'] if next_in_seq else None,
        'books': books_out,
        'supplements': [{'id': s['id'], 'barcode': s['barcode'], 'mark_time': s['mark_time']} for s in supps],
    }


@app.route('/api/shelf/<label>')
def api_shelf(label):
    """查阅格子（不带 session 上下文）"""
    db = get_db()
    data = _build_shelf_data(db, label)
    if not data:
        return jsonify({'error': '格子不存在'}), 404
    return jsonify(data)


@app.route('/api/visit/<label>', methods=['POST'])
def api_visit(label):
    """进入格子（带 session 上下文）"""
    data = request.get_json() or {}
    session_id = data.get('session_id')
    db = get_db()
    result = _build_shelf_data(db, label, session_id)
    if not result:
        return jsonify({'error': '格子不存在'}), 404

    # 首次进入时写入序列
    if not result['visit_order']:
        floor = result['floor']
        max_o = db.execute(
            'SELECT MAX(visit_order) FROM floor_sequence WHERE floor=?', (floor,)
        ).fetchone()[0]
        new_o = (max_o or 0) + 1
        db.execute(
            'INSERT OR IGNORE INTO floor_sequence (floor, shelf_label, visit_order) VALUES (?,?,?)',
            (floor, label, new_o)
        )
        db.commit()
        result['visit_order'] = new_o

    # 确保 progress 行存在
    if session_id:
        db.execute(
            'INSERT OR IGNORE INTO session_progress (session_id, shelf_label, completed) VALUES (?,?,0)',
            (session_id, label)
        )
        db.commit()

    # 获取前一个序列格
    prev = db.execute(
        'SELECT shelf_label FROM floor_sequence WHERE floor=? AND visit_order=?',
        (result['floor'], (result['visit_order'] or 1) - 1)
    ).fetchone()
    result['prev_seq_label'] = prev['shelf_label'] if prev else None

    return jsonify(result)


@app.route('/api/complete/<label>', methods=['POST'])
def api_complete(label):
    """确认完成当前格"""
    data = request.get_json()
    session_id = data.get('session_id')
    if not session_id:
        return jsonify({'error': '缺少 session_id'}), 400

    db = get_db()
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    db.execute(
        'INSERT OR REPLACE INTO session_progress (session_id, shelf_label, completed, completed_at) VALUES (?,?,1,?)',
        (session_id, label, now)
    )
    db.commit()
    return jsonify({'success': True})


@app.route('/api/next-shelf/<floor>')
def api_next_shelf(floor):
    """获取序列中下一个未完成格"""
    session_id = request.args.get('session_id', type=int)
    current_order = request.args.get('visit_order', type=int)
    db = get_db()

    if not session_id:
        return jsonify({'error': '缺少 session_id'}), 400

    # 有序列：找下一个
    if current_order:
        row = db.execute('''
            SELECT fs.shelf_label, fs.visit_order FROM floor_sequence fs
            WHERE fs.floor=? AND fs.visit_order > ?
            ORDER BY fs.visit_order LIMIT 1
        ''', (floor, current_order)).fetchone()
    else:
        # 没有 visit_order：取序列第一个
        row = db.execute('''
            SELECT fs.shelf_label, fs.visit_order FROM floor_sequence fs
            WHERE fs.floor=?
            ORDER BY fs.visit_order LIMIT 1
        ''', (floor,)).fetchone()

    if row:
        return jsonify({'shelf_label': row['shelf_label'], 'visit_order': row['visit_order']})
    return jsonify({'shelf_label': None, 'done': True})


# ==================== 下拉选项 ====================

@app.route('/api/options-all')
def api_options_all():
    db = get_db()
    result = {}
    for floor in ['11', '12']:
        rows = db.execute(
            'SELECT DISTINCT shelf_num, side, col, layer FROM shelves WHERE floor=? ORDER BY shelf_num, side, col, layer',
            (floor,)
        ).fetchall()
        shelves_set = set()
        cols_map = {}
        layers_map = {}
        for r in rows:
            sn, sd, cl, ly = r['shelf_num'], r['side'], r['col'], r['layer']
            shelves_set.add(sn)
            ck = f'{sn}/{sd}'
            cols_map.setdefault(ck, set()).add(cl)
            lk = f'{sn}/{sd}/{cl}'
            layers_map.setdefault(lk, set()).add(ly)
        result[floor] = {
            'shelves': sorted(shelves_set),
            'cols': {k: sorted(v) for k, v in cols_map.items()},
            'layers': {k: sorted(v) for k, v in layers_map.items()},
        }
    return jsonify(result)


# ==================== 补录 ====================

@app.route('/api/supplement', methods=['POST'])
def api_supplement():
    """补录漏扫图书"""
    data = request.get_json()
    barcodes = data.get('barcodes', [])
    shelf_label = data.get('shelf_label', '')
    if not barcodes or not shelf_label:
        return jsonify({'error': '缺少参数'}), 400
    db = get_db()
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    for bc in barcodes:
        db.execute(
            'INSERT INTO supplement (barcode, shelf_label, mark_time) VALUES (?,?,?)',
            (bc.strip(), shelf_label, now)
        )
    db.commit()
    return jsonify({'success': True, 'count': len(barcodes)})


@app.route('/api/supplement/<int:sid>', methods=['DELETE'])
def api_supplement_delete(sid):
    db = get_db()
    db.execute('DELETE FROM supplement WHERE id=?', (sid,))
    db.commit()
    return jsonify({'success': True})


# ==================== 查书 ====================

@app.route('/api/book/<barcode>')
def api_book_by_barcode(barcode):
    db = get_db()
    book = db.execute('SELECT * FROM books WHERE barcode=?', (barcode,)).fetchone()
    if not book:
        return jsonify({'error': '未找到'}), 404
    shelf = db.execute('SELECT * FROM shelves WHERE shelf_label=?', (book['shelf_label'],)).fetchone()
    status = 'normal'
    m = db.execute('SELECT id FROM missing WHERE barcode=?', (barcode,)).fetchone()
    if m:
        status = 'missing'
    else:
        mp = db.execute('SELECT id FROM misplaced WHERE barcode=?', (barcode,)).fetchone()
        if mp:
            status = 'misplaced'
    return jsonify({
        'barcode': book['barcode'], 'title': book['title'],
        'call_number': book['call_number'], 'isbn': book['isbn'],
        'author': book['author'], 'publisher': book['publisher'],
        'shelf_label': book['shelf_label'],
        'shelf_order': shelf['shelf_order'] if shelf else None,
        'status': status,
    })


@app.route('/api/book/search')
def api_book_search():
    q = request.args.get('q', '').strip()
    if not q:
        return jsonify([])
    db = get_db()
    books = db.execute(
        'SELECT * FROM books WHERE title LIKE ? LIMIT 50', (f'%{q}%',)
    ).fetchall()
    results = []
    for b in books:
        shelf = db.execute('SELECT * FROM shelves WHERE shelf_label=?', (b['shelf_label'],)).fetchone()
        status = 'normal'
        m = db.execute('SELECT id FROM missing WHERE barcode=?', (b['barcode'],)).fetchone()
        if m:
            status = 'missing'
        else:
            mp = db.execute('SELECT id FROM misplaced WHERE barcode=? AND resolved=0', (b['barcode'],)).fetchone()
            if mp:
                status = 'misplaced'
        results.append({
            'barcode': b['barcode'], 'title': b['title'],
            'call_number': b['call_number'], 'author': b['author'],
            'shelf_label': b['shelf_label'],
            'shelf_order': shelf['shelf_order'] if shelf else None,
            'status': status,
        })
    return jsonify(results)


# ==================== 标记 ====================

@app.route('/api/mark-missing', methods=['POST'])
def mark_missing():
    data = request.get_json()
    barcodes = data.get('barcodes', [])
    shelf_label = data.get('shelf_label', '')
    if not barcodes or not shelf_label:
        return jsonify({'error': '缺少参数'}), 400
    db = get_db()
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    added = 0
    for barcode in barcodes:
        book = db.execute(
            'SELECT * FROM books WHERE barcode=? AND shelf_label=?', (barcode, shelf_label)
        ).fetchone()
        if not book:
            continue
        exist = db.execute('SELECT id FROM missing WHERE barcode=?', (barcode,)).fetchone()
        if exist:
            continue
        db.execute(
            'INSERT INTO missing (barcode, shelf_label, title, mark_time) VALUES (?,?,?,?)',
            (barcode, shelf_label, book['title'], now)
        )
        db.execute('DELETE FROM misplaced WHERE barcode=?', (barcode,))
        added += 1
    db.commit()
    return jsonify({'success': True, 'count': added})


@app.route('/api/mark-misplaced', methods=['POST'])
def mark_misplaced():
    data = request.get_json()
    barcode = data.get('barcode')
    if not barcode:
        return jsonify({'error': '缺少条码号'}), 400
    db = get_db()
    book = db.execute('SELECT * FROM books WHERE barcode=?', (barcode,)).fetchone()
    if not book:
        return jsonify({'error': '未找到'}), 404
    exist = db.execute('SELECT id FROM misplaced WHERE barcode=?', (barcode,)).fetchone()
    if exist:
        return jsonify({'success': True, 'message': '已标记'})
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    db.execute(
        'INSERT INTO misplaced (barcode, title, expected_shelf, mark_time) VALUES (?,?,?,?)',
        (barcode, book['title'], book['shelf_label'], now)
    )
    # 同时清除缺书记录（书已找到，不再是缺书）
    db.execute('DELETE FROM missing WHERE barcode=?', (barcode,))
    db.commit()
    return jsonify({'success': True})


@app.route('/api/mark-missing/<int:mid>', methods=['DELETE'])
def unmark_missing(mid):
    db = get_db()
    db.execute('DELETE FROM missing WHERE id=?', (mid,))
    db.commit()
    return jsonify({'success': True})


@app.route('/api/mark-misplaced/<int:mid>', methods=['DELETE'])
def unmark_misplaced(mid):
    db = get_db()
    db.execute('DELETE FROM misplaced WHERE id=?', (mid,))
    db.commit()
    return jsonify({'success': True})


@app.route('/api/mark-misplaced/<int:mid>/resolve', methods=['PUT'])
def resolve_misplaced(mid):
    """标记错架已放回原位"""
    db = get_db()
    db.execute('UPDATE misplaced SET resolved=1 WHERE id=?', (mid,))
    db.commit()
    return jsonify({'success': True})


# ==================== 汇总 ====================

@app.route('/api/missing')
def api_missing():
    db = get_db()
    records = db.execute('SELECT * FROM missing ORDER BY shelf_label').fetchall()
    return jsonify([dict(r) for r in records])


@app.route('/api/misplaced')
def api_misplaced():
    db = get_db()
    records = db.execute('SELECT * FROM misplaced ORDER BY expected_shelf').fetchall()
    return jsonify([dict(r) for r in records])


@app.route('/api/stats')
def api_stats():
    db = get_db()
    session_id = request.args.get('session_id', type=int)
    total_books = db.execute('SELECT COUNT(*) FROM books').fetchone()[0]
    total_shelves = db.execute('SELECT COUNT(*) FROM shelves').fetchone()[0]
    missing = db.execute('SELECT COUNT(*) FROM missing').fetchone()[0]
    misplaced = db.execute('SELECT COUNT(*) FROM misplaced').fetchone()[0]
    completed = 0
    if session_id:
        completed = db.execute(
            'SELECT COUNT(*) FROM session_progress WHERE session_id=? AND completed=1', (session_id,)
        ).fetchone()[0]
    return jsonify({
        'total_books': total_books, 'total_shelves': total_shelves,
        'missing_count': missing, 'misplaced_count': misplaced,
        'completed_shelves': completed,
    })


@app.route('/')
def index():
    from flask import render_template
    return render_template('index.html')


if __name__ == '__main__':
    if not os.path.exists(DB_PATH):
        print("数据库不存在，请先运行 preprocess.py")
        exit(1)
    print("启动服务...")
    app.run(host='0.0.0.0', port=5000, debug=True)
