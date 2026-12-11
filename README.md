# 稳网（laplacepad）

二维稳态椭圆求解观测台：边载 → 五邻松弛 → 余量/对照 → 净安 → 耗时。

```bash
docker compose up -d --build
# 观测 http://127.0.0.1:8060  · API :13060
```

## 口径

- **同一轮**：`余量 / 最大对照 / 二范对照 / 耗时 / 净安` 必须来自同一工况的同一轮。
  抛一次新松弛会作废该工况旧净安；净安须在与求解相同的轮号上才算数。
- **整包**：求解四门（余量、最大对照、二范对照、耗时）与同轮净安全部为绿才算齐。
  余量单独变绿抬不起整包；任一对照红，整包即未齐。
- **按工况隔离**：每个工况各自存档；隔壁工况的求解/净安不会抬绿本工况的红。

## 两档判词

- 红档（如「交乘偏斜」「正弦偏斜」）：`一侧偏斜，对照是红的，余量仍是绿的`。
- 绿档（如「交乘静网」同轮跑净安）：`偏斜消失，对照和余量在同一轮里齐`。

## 验收

```bash
# 用真实二进制 + 接口层跑一套可归档的验收（见 scripts/acceptance.py）
python3 scripts/acceptance.py \
  --bin-normal cpp/build-normal/laplacepad_run \
  --bin-asan   cpp/build-asan/laplacepad_run \
  --out        data-run/acceptance
```

产物：`binary_archive.md`（四套穿插场次的网况摘录）、`api_archive.md`
（红/绿两档时间与最终摘录）、`report-*.json`（逐项核对）。退出码 0 表示全过。
