# 牌边国致富记 · 涨停复盘雷达

A 股每日涨停板复盘站点。收盘后自动抓取盘面数据，加密后发布为静态页面。

## 结构

```
src/
  fetch_day.py     抓涨停/炸板/跌停池 + K线（增量）
  build_pb.js      生成加密数据 + index.html
  app.tpl.html     页面模板（单文件，含登录与解密逻辑）
cache/             K线缓存、待补队列、内容密钥、用户表（后两者不入库）
site/              发布目录（index.html、d/、k/）
out/               抓取中间产物 data_day.json
snapshots/         原始快照存档
.github/workflows/
  daily.yml        每交易日 15:40 抓取并发布，16:40 安全网
  probe.yml        一次性探测：验证出口 IP 能否访问东财
```

## 本地跑

```bash
python3 src/fetch_day.py 2026-12-08   # 抓指定交易日
node src/build_pb.js                  # 构建到 site/
cd site && python3 -m http.server 8899
```

## 云端跑

GitHub Actions，每个交易日自动执行两次：

| 时间（北京） | UTC cron | 作用 |
|---|---|---|
| 15:40 | `40 7 * * 1-5` | 主跑：抓取 → 构建 → 部署 Pages → 回写缓存与历史 |
| 16:40 | `40 8 * * 1-5` | 安全网：主跑失败（封 IP、GitHub 抽风）时补上 |

安全网靠「当日已入库则跳过」的守卫避免重复抓取与重复提交——判定条件是
`site/d/full/<日期>.json` 存在且该日期已在 `site/d/index.json` 中。
手工补历史时，在 Actions 页面手动触发并勾选 `force` 可绕过守卫。

需要在仓库设置里配一项：

| Secret | 内容 | 说明 |
|---|---|---|
| `PB_KEY_B64` | `cache/pb_k.txt` 的内容 | AES-256 内容密钥，base64。**换掉则所有历史数据作废** |

`PB_USERS`（用户表）已不再需要——`cache/keyring.json` 入库后，构建直接复用，不再从 Secret 派生。

Pages 的 Source 要选 **GitHub Actions**（不是 branch）。

## 账号与密码

登录流程：密码经 PBKDF2-SHA256（60 万次迭代，每账号独立 salt）派生出 KEK，
KEK 用 AES-GCM 包住内容密钥，结果存为 `cache/keyring.json`。

**keyring 公开是安全的**——它只是「被密码锁住的钥匙箱」，没有密码解不开。
但反过来说：**密码强度就是全部安全性**。keyring 在公开页面上，可以离线爆破，
所以密码必须高熵（现为 16 字符、约 93 bit）。

轮换密码：

```bash
# 1. 改 cache/users.json（明文，不入库）
# 2. 删掉旧 keyring 强制重建
rm cache/keyring.json
# 3. 构建（会重新生成 keyring 与 index.html）
node src/build_pb.js
# 4. 提交 keyring
git add cache/keyring.json && git commit -m "轮换账号密码"
```

改完必须通知使用者新密码；旧密码立即失效（GCM 认证失败）。


## 两个必须知道的坑

**1. 东财按域名封 IP，小时级。** 触发条件是「集中重请求」——断更几天后榜单大换血，一批票首次入库各要 90 根 K 线，一次打出去必然被封。缓解：K 线增量（`lmt=2` 补当日）、并发 2、间隔随机化、前置探测、失败降级不中止。

**2. 首次入库必须摊平。** 抓取失败的票进 `cache/pending.json`，每天只补 `PB_BACKFILL`（默认 20）只，连续失败 3 次移出。不摊平就会天天残缺。

**3. 跌停池必须 `sort=fund:asc`。** 用 `fbt:asc` 返回空数组（跌停股无首封时间字段），页面跌停家数会长期显示 0。

## 数据口径

- 涨幅榜另有 ST 股涨幅可达 10.26%（限制恢复为 10%），东财涨停池不含 ST 风险警示板，故「涨停家数」为涨停池口径。
- **成交额为竞价口径，不含盘后固定价格交易。** 2026-07-06 起盘后固定价格交易由科创板、创业板扩至全部 A 股与沪深 ETF，时间为 15:05–15:30，以收盘价成交。实测（2026-12-08 15:57 与 17:26 两次抓取逐只比对）东财涨停池的 `amount` 在收盘后即冻结、不含盘后量，因此该字段应理解为「竞价成交额」。
- 跌停池不支持历史日期，12-02 之前无法回补。
- 判强弱的阈值：弱＝炸板≥3 次或封单占流通<0.2%；强＝首封≤09:35 且零炸板且封单≥1%。

