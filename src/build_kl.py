#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 cache/klcache.json 重建 K 线库投影，输出 out/kl_only.json。

用途：CI 上只有仓库里的 cache，没有 out/data_day.json（那是抓取中间产物、不入库）。
当 K 线被单独补抓后，需要在不重抓盘面的前提下把 k/klines.json 发出去。

build_pb.js 检测到 out/kl_only.json 就只更新 site/k/klines.json，
不动 site/d/ 与 index.json。
"""
import json, os, sys

BASE = os.environ.get('PB_ROOT') or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(BASE, 'cache', 'klcache.json')
OUT = os.path.join(BASE, 'out', 'kl_only.json')

def main():
    if not os.path.exists(CACHE):
        print('!! 缺少', CACHE); sys.exit(1)
    cache = json.load(open(CACHE))
    ser = cache.get('k') or {}
    if not ser:
        print('!! K 线缓存为空'); sys.exit(1)

    # 基准轴：取「根数最多且末根最新」的票，避免用一只停牌票当轴
    last = max((v[-1][0] for v in ser.values() if v), default=None)
    cand = [v for v in ser.values() if v and v[-1][0] == last]
    base = max(cand or [v for v in ser.values() if v], key=len)
    dates = [r[0] for r in base]
    idx = {d: i for i, d in enumerate(dates)}

    series = {}
    for c, v in ser.items():
        if not v:
            series[c] = None
            continue
        arr = [None] * len(dates)
        for row in v:
            i = idx.get(row[0])
            if i is not None:
                arr[i] = row[1:]
        series[c] = arr

    cover = sum(1 for a in series.values() if a and a[-1])
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    json.dump({'dates': dates, 'series': series}, open(OUT, 'w'), ensure_ascii=False)
    print('kl_only: %s → %s（%d 根），%d 只票，末根有数据 %d 只'
          % (dates[0], dates[-1], len(dates), len(series), cover))

if __name__ == '__main__':
    main()
