"""分析脚本：对比物理顺序 vs 索书号顺序"""
import sqlite3
import re

db = sqlite3.connect('data.db')


def parse_label(label):
    m = re.match(r'^(\d{2})(\d{3})([AB])(\d{2})(\d{2})$', label)
    if m:
        return (int(m.group(1)), int(m.group(2)), m.group(3),
                int(m.group(4)), int(m.group(5)))
    return None


# 获取每格的索书号范围
rows = db.execute('''
    SELECT s.shelf_label, MIN(b.call_number), MAX(b.call_number)
    FROM shelves s
    JOIN books b ON b.shelf_order = s.shelf_order
    GROUP BY s.shelf_order, s.shelf_label
''').fetchall()

parsed = []
for label, min_cn, max_cn in rows:
    p = parse_label(label)
    if p:
        parsed.append((label, p, min_cn or '', max_cn or ''))

phys_sorted = sorted(parsed, key=lambda x: x[1])
cn_sorted = sorted(parsed, key=lambda x: x[2])

print(f"总格数: {len(phys_sorted)}")

# 每个书架在两种排序中的位置差异
diffs = []
for i, (label, p, min_cn, _) in enumerate(phys_sorted):
    cn_pos = next(j for j, x in enumerate(cn_sorted) if x[0] == label)
    diffs.append(abs(i - cn_pos))

print(f"平均位置偏移: {sum(diffs)/len(diffs):.1f} 格")
print(f"最大位置偏移: {max(diffs)} 格")
print(f"偏移>100格: {sum(1 for d in diffs if d > 100)}")
print(f"偏移>500格: {sum(1 for d in diffs if d > 500)}")

# 偏移最大的
print("\n=== 偏移最大的20个 ===")
idx = sorted(range(len(diffs)), key=lambda i: -diffs[i])
for rank, i in enumerate(idx[:20]):
    label, p, min_cn, _ = phys_sorted[i]
    cn_pos = next(j for j, x in enumerate(cn_sorted) if x[0] == label)
    print(f"{rank+1}. {label}  minCN={min_cn}  "
          f"物理排位:{i+1}  索书号排位:{cn_pos+1}  偏移:{diffs[i]}")

# 完全匹配率
exact = sum(1 for d in diffs if d == 0)
print(f"\n位置完全一致: {exact} ({exact/len(diffs)*100:.1f}%)")

# 按楼层统计
for floor in [11, 12]:
    f_diffs = [d for i, d in enumerate(diffs) if phys_sorted[i][1][0] == floor]
    if f_diffs:
        print(f"\n{floor}楼: 平均偏移 {sum(f_diffs)/len(f_diffs):.1f} 格, "
              f"最大偏移 {max(f_diffs)} 格")

db.close()
