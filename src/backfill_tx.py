#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""腾讯 K 线降级补抓。

东财 push2his 按路径封 IP，封禁时 K 线整段抓不到，但腾讯 web.ifzq.gtimg.cn
的 qfq 日线与东财 fqt=1 口径一致（价格、成交量经 18 项交叉校验全对上）。

用法：
  python3 src/backfill_tx.py              # 补待补队列里的全部票
  python3 src/backfill_tx.py --codes a,b  # 只补指定票
  python3 src/backfill_tx.py --dry        # 只报缺口，不写盘

只做三件事：抓 → 合并进 cache/klcache.json → 用 cache 重生成 k/klines.json。
不改盘面数据，不动 d/ 与 index.json。
"""
import json, os, sys, time, urllib.request, urllib.error

BASE = os.environ.get('PB_ROOT') or os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE = os.path.join(BASE, 'cache', 'klcache.json')
PENDING = os.path.join(BASE, 'cache', 'pending.json')
SRC = os.path.join(BASE, 'out', 'data_day.json')
SITE = os.path.join(BASE, 'site')
UA = {'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 '
                    '(KHTML, like Gecko) Chrome/131.0 Safari/537.36',
      'Referer': 'https://gu.qq.com/'}


def tx_kline(code, lmt=90):
    """腾讯前复权日线 → [date, o, c, h, l, v, pct, hs]，与东财缓存同构。

    域名用 proxy.finance.qq.com，不要用 web.ifzq.gtimg.cn：
    后者 2026-12-08 实测已被腾讯 WAF 拦截，返回跳转页 waf.tencent.com/501page.html，
    json 解析必然失败，兜底等于没兜。
    """
    p = ('sh' if code[0] == '6' else 'sz') + code
    u = ('https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get'
         f'?param={p},day,,,{lmt},qfq')
    req = urllib.request.Request(u, headers=UA)
    d = json.load(urllib.request.urlopen(req, timeout=15))['data']
    kk = list(d.keys())[0]
    node = d[kk]
    rows = node.get('qfqday') or node.get('day')
    if not rows:
        return None
    # 当日换手率只在 qt 里，历史行留 None（页面会显示 —）
    hs_today = None
    qt = (node.get('qt') or {}).get(p)
    if qt and len(qt) > 38:
        try:
            v = float(qt[38])
            if 0 <= v <= 100:
                hs_today = round(v, 2)
        except (TypeError, ValueError):
            pass
    out, prev = [], None
    for r in rows:
        try:
            dt, o, c, h, l, v = r[0], float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5])
        except (IndexError, TypeError, ValueError):
            continue
        pct = round((c / prev - 1) * 100, 2) if prev else 0.0
        hs = hs_today if dt == rows[-1][0] else None
        out.append([dt, o, c, h, l, v, pct, hs])
        prev = c
    return out or None


def main():
    argv = sys.argv[1:]
    dry = '--dry' in argv
    codes = None
    if '--codes' in argv:
        codes = argv[argv.index('--codes') + 1].split(',')

    cache = json.load(open(CACHE))
    k = cache.setdefault('k', {})

    if codes is None:
        codes = list(json.load(open(PENDING)).keys()) if os.path.exists(PENDING) else []
        # 队列里的票若已在库且末根已是最新，跳过
    date = None
    if os.path.exists(SRC):
        date = json.load(open(SRC)).get('day', {}).get('date')

    need = []
    for c in codes:
        arr = k.get(c)
        if date and arr and arr[-1][0] == date:
            continue
        need.append(c)
    print('待补 %d 只（目标日 %s）' % (len(need), date))
    if dry or not need:
        return

    got, fail = {}, []
    for i, c in enumerate(need, 1):
        try:
            arr = tx_kline(c, 90)
            if arr:
                got[c] = arr
            else:
                fail.append(c)
        except (urllib.error.URLError, urllib.error.HTTPError, json.JSONDecodeError, OSError) as e:
            fail.append(c)
            if len(fail) >= 8 and not got:
                print('!! 连续失败，腾讯接口也不可用:', e)
                break
        if i % 20 == 0:
            print('  进度 %d/%d' % (i, len(need)))
        time.sleep(0.35)   # 腾讯无严格限流，但仍留间隔

    print('抓到 %d 只，失败 %d 只' % (len(got), len(fail)))
    if not got:
        print('无数据可合并，中止')
        return

    # 合并进 cache（保留原有历史，新数据覆盖同日）
    for c, arr in got.items():
        m = {r[0]: r for r in (k.get(c) or [])}
        for r in arr:
            m[r[0]] = r
        k[c] = [m[d] for d in sorted(m)][-90:]
        cache.setdefault('seen', {})[c] = date or arr[-1][0]
    json.dump(cache, open(CACHE, 'w'), ensure_ascii=False, separators=(',', ':'))
    print('缓存已更新（%d 只）' % len(k))

    # 待补队列：成功出队，失败保留
    if os.path.exists(PENDING):
        pend = json.load(open(PENDING))
        for c in got:
            pend.pop(c, None)
        for c in fail:
            pend[c] = pend.get(c, 0) + 1
        pend = {c: n for c, n in pend.items() if n < 3}
        json.dump(pend, open(PENDING, 'w'), ensure_ascii=False, separators=(',', ':'))
        print('待补队列剩 %d 只' % len(pend))

    # 重生成 kl：以「末根等于目标日」的最长票为基准轴
    ser = cache['k']
    if date:
        cand = [v for v in ser.values() if v and v[-1][0] == date]
        base = max(cand, key=len) if cand else max([v for v in ser.values() if v], key=len)
    else:
        base = max([v for v in ser.values() if v], key=len)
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
    cover = sum(1 for c in codes if c in series and series[c] and series[c][-1])
    print('日期轴 %s → %s（%d 根），目标日覆盖 %d/%d' % (dates[0], dates[-1], len(dates), cover, len(codes)))

    raw = json.load(open(SRC))
    raw['kl'] = {'dates': dates, 'series': series}
    json.dump(raw, open(SRC, 'w'), ensure_ascii=False)
    print('已更新', SRC)


if __name__ == '__main__':
    main()
