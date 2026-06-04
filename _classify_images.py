"""一次性：對 Ch4 抽到的圖逐張算 (size, aspect ratio, 不同色數)，
   找出區分『裝飾色塊』vs『真圖』的閾值。跑完可刪。"""
from pathlib import Path

from PIL import Image

BASE = Path("media/生管教材/Stevenson_14e_Chap004_PPT")

print(f"{'file':30s} {'w':>5s} {'h':>5s} {'AR':>6s} {'uniq':>7s} ext")
print("-" * 70)
rows = []
for p in sorted(BASE.glob("*")):
    try:
        img = Image.open(p)
    except Exception as e:
        print(f"  cannot open {p.name}: {e}")
        continue
    w, h = img.size
    ar = max(w, h) / max(1, min(w, h))
    # 把長/寬都壓到 64 內，數不同 RGB 色
    small = img.convert("RGB")
    small.thumbnail((64, 64))
    uniq = len(set(small.getdata()))
    rows.append((p.name, w, h, ar, uniq, p.suffix))
    print(f"{p.name:30s} {w:5d} {h:5d} {ar:6.2f} {uniq:7d} {p.suffix}")

print()
print(f"total: {len(rows)} images")
print(f"  uniq <  20 : {sum(1 for r in rows if r[4] <  20)}")
print(f"  uniq <  50 : {sum(1 for r in rows if r[4] <  50)}")
print(f"  uniq < 100 : {sum(1 for r in rows if r[4] < 100)}")
print(f"  AR > 6      : {sum(1 for r in rows if r[3] >  6)}")
print(f"  AR > 10     : {sum(1 for r in rows if r[3] > 10)}")
print(f"  .jpeg/.jpg  : {sum(1 for r in rows if r[5].lower() in ('.jpeg', '.jpg'))}")
