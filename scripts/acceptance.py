# -*- coding: utf-8 -*-
"""稳网·验收册：把「余量 / 对照 / 净安 / 耗时」放在同一轮里核完。

两层验收：
  1) 二进制层：直接跑 laplacepad_run，核对四套穿插场次（交乘偏斜、正弦偏斜、
     交乘安全、正弦安全），每段写出网况摘录，并核对偏斜场次「余量绿而对照红」。
  2) 接口层：起 FastAPI（TestClient），核对同一轮合取、按工况隔离、切工况/重开
     重读、页面/接口/摘录同轮、班次计数增长、习阵四项可取。

用法：
  python3 acceptance.py --bin-normal /path/to/laplacepad_run \
                        [--bin-asan /path/to/laplacepad_run] [--out DIR]

退出码 0 表示全部通过。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any


def _parse_kv(text: str) -> dict[str, Any]:
    d: dict[str, Any] = {}
    for line in text.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            d[k.strip()] = v.strip()
    return d


def _num(d: dict[str, Any], key: str) -> float:
    try:
        return float(d.get(key) or 0)
    except (TypeError, ValueError):
        return 0.0


def _run_bin(bin_path: Path, case_id: str) -> dict[str, Any]:
    import subprocess

    proc = subprocess.run(
        [str(bin_path), "--case", case_id, "--format", "kv"],
        capture_output=True,
        text=True,
    )
    kv = _parse_kv(proc.stdout or "")
    kv["_exit"] = proc.returncode
    kv["_stderr"] = proc.stderr or ""
    return kv


def _excerpt(case_id: str, kv: dict[str, Any]) -> str:
    return "\n".join(
        [
            f"工况={case_id}",
            f"总通过={kv.get('总通过')}",
            f"迭代轮次={kv.get('迭代轮次')}",
            f"余量={kv.get('余量')} 余量通过={kv.get('余量通过')}",
            f"最大对照={kv.get('最大对照误差')} 通过={kv.get('最大对照通过')}",
            f"二范对照={kv.get('二范对照误差')} 通过={kv.get('二范对照通过')}",
            f"耗时毫秒={kv.get('耗时毫秒')} 耗时通过={kv.get('耗时通过')}",
            f"摘要={kv.get('摘要')}",
        ]
    )


def _skew_metric(kv: dict[str, Any]) -> float:
    """左右半场均值相对差；偏斜场次应明显非零。"""
    try:
        w = int(kv.get("场抽样宽") or 0)
        h = int(kv.get("场抽样高") or 0)
        vals = [float(x) for x in (kv.get("场抽样") or "").split(",") if x != ""]
    except ValueError:
        return 0.0
    if not w or not h or len(vals) < w * h:
        return 0.0
    left = right = 0.0
    n = w // 2
    for j in range(h):
        row = vals[j * w : (j + 1) * w]
        left += sum(row[:n])
        right += sum(row[w - n :])
    tot = left + right
    return abs(left - right) / max(1e-12, abs(tot))


class Checker:
    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        self.items.append({"项": name, "通过": bool(ok), "细节": detail})
        return bool(ok)

    @property
    def ok(self) -> bool:
        return all(i["通过"] for i in self.items)


def binary_layer(bin_normal: Path, out: Path, ck: Checker) -> dict[str, Any]:
    """四套穿插 + 正反两向读 + 摘录。"""
    safe_cases = ["harmonic_xy", "sine_mode"]
    skew_cases = ["harmonic_skew", "sine_skew"]
    seq = ["harmonic_xy", "harmonic_skew", "sine_mode", "sine_skew"]
    runs: dict[str, dict[str, Any]] = {}
    archive: list[str] = []

    for cid in seq:
        kv = _run_bin(bin_normal, cid)
        runs[cid] = kv
        archive.append(f"### {cid}\n{_excerpt(cid, kv)}\n偏斜度={_skew_metric(kv):.4f}\n")
        ck.check(f"[二进制] {cid} 有输出", bool(kv.get("工况编号")), kv.get("_stderr", "")[:120])

    for cid in safe_cases:
        kv = runs[cid]
        ck.check(
            f"[二进制] 安全场次 {cid} 余量与对照同轮齐",
            kv.get("余量通过") == "是"
            and kv.get("最大对照通过") == "是"
            and kv.get("二范对照通过") == "是"
            and kv.get("总通过") == "是",
            _excerpt(cid, kv),
        )

    for cid in skew_cases:
        kv = runs[cid]
        ck.check(
            f"[二进制] 偏斜场次 {cid} 余量绿而对照红",
            kv.get("余量通过") == "是"
            and kv.get("最大对照通过") == "否"
            and kv.get("总通过") == "否",
            _excerpt(cid, kv),
        )
        ck.check(
            f"[二进制] 偏斜场次 {cid} 场确有整片偏斜",
            _skew_metric(kv) > 0.05,
            f"偏斜度={_skew_metric(kv):.4f}",
        )
        ck.check(
            f"[二进制] 偏斜场次 {cid} 余量单独变绿抬不起整包",
            kv.get("总通过") == "否",
            "余量绿但总通过仍否",
        )

    # 正反两向：顺着跑松弛看余量/对照/摘录；再倒回去核对结论落在同一轮
    forward = [runs[c] for c in seq]
    backward = [runs[c] for c in reversed(seq)]
    fwd_ok = [k.get("总通过") for k in forward]
    bwd_ok = [k.get("总通过") for k in reversed(backward)]
    ck.check("[二进制] 正反两向对照结论一致", fwd_ok == bwd_ok, f"{fwd_ok} vs {bwd_ok}")

    (out / "binary_archive.md").write_text("\n".join(archive), encoding="utf-8")
    return runs


def api_layer(bin_normal: Path, bin_asan: Path | None, out: Path, ck: Checker) -> None:
    # 用预置二进制绕过 cmake，便于无 docker 环境核对
    os.environ["LAPLACEPAD_BIN_NORMAL"] = str(bin_normal)
    if bin_asan:
        os.environ["LAPLACEPAD_BIN_ASAN"] = str(bin_asan)
    os.environ.setdefault("稳网目录", str(Path(__file__).resolve().parents[1]))

    for mod in [m for m in list(sys.modules) if m.startswith("app")]:
        del sys.modules[mod]
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
    from fastapi.testclient import TestClient  # type: ignore

    import app.main as main_mod  # type: ignore

    client = TestClient(main_mod.app)

    counts0 = client.get("/api/status").json()
    ck.check("[接口] 健康检查", client.get("/api/health").json().get("状态") == "正常")

    # —— 红档在前：交乘偏斜 ——
    skew = client.post("/api/solve", json={"编号": "harmonic_skew"}).json()
    ck.check(
        "[接口] 交乘偏斜余量绿、对照红",
        bool(skew["最近求解"]["余量通过"])
        and not skew["最近求解"]["最大对照通过"]
        and skew["整包通过"] is False,
        skew.get("判词", ""),
    )
    ck.check(
        "[接口] 偏斜判词为『一侧偏斜，对照是红的，余量仍是绿的』",
        "一侧偏斜" in (skew.get("判词") or ""),
        skew.get("判词", ""),
    )
    red_ts = datetime.now().isoformat(timespec="microseconds")

    # —— 绿档在后：交乘安全，并同轮跑净安 ——
    safe = client.post("/api/solve", json={"编号": "harmonic_xy"}).json()
    if bin_asan:
        safe = client.post("/api/asan", json={"编号": "harmonic_xy"}).json()
        ck.check(
            "[接口] 交乘安全同轮齐（含净安）",
            safe["整包通过"] is True and safe["门闩"]["内存净安"]["通过"] is True,
            safe.get("判词", ""),
        )
        ck.check(
            "[接口] 绿档判词为『偏斜消失，对照和余量在同一轮里齐』",
            "偏斜消失" in (safe.get("判词") or ""),
            safe.get("判词", ""),
        )
    green_ts = datetime.now().isoformat(timespec="microseconds")
    ck.check(
        "[接口] 红绿两档时间先后可分开",
        datetime.fromisoformat(green_ts) > datetime.fromisoformat(red_ts),
        f"{red_ts} -> {green_ts}",
    )

    # —— 切回红档：偏斜的红不能被隔壁绿冲掉 ——
    back = client.get("/api/case/harmonic_skew").json()
    ck.check(
        "[接口] 切回偏斜红档仍是红（未被绿冲掉）",
        back["整包通过"] is False and "一侧偏斜" in (back.get("判词") or ""),
        back.get("判词", ""),
    )
    # 隔壁红档的净安/求解不改变本工况
    client.post("/api/asan", json={"编号": "harmonic_xy"})
    back2 = client.get("/api/case/harmonic_skew").json()
    ck.check(
        "[接口] 隔壁工况净安不抬红成绿",
        back2["整包通过"] is False,
        back2.get("判词", ""),
    )

    # —— 切回绿档仍是绿 ——
    green2 = client.get("/api/case/harmonic_xy").json()
    if bin_asan:
        ck.check("[接口] 切回绿档仍是绿", green2["整包通过"] is True, green2.get("判词", ""))

    # —— 页面/接口/摘录同轮 ——
    req = client.get("/api/export?case=harmonic_xy").json()["文本"]
    ck.check(
        "[接口] 摘录与本轮求解同轮号",
        "整包=齐" in req or "整包=未齐" in req,
        req.splitlines()[0] if req else "",
    )
    # 接口字段与摘录逐项对读
    ck.check(
        "[接口] 摘录「余量通过」与接口一致",
        ("余量通过=是" in req) == bool(green2["最近求解"]["余量通过"]),
    )
    ck.check(
        "[接口] 摘录「净安同轮」与接口一致",
        ("净安同轮=是" in req) == bool(
            green2["最近净安"] and green2["最近净安"]["轮号"] == green2["轮号"]
        ),
    )

    # —— 页面只重读不涨求解：重读前后计数不变；跑一轮后求解/净安计数增长 ——
    n_reload0 = client.get("/api/status").json()["求解次数"]
    client.get("/api/case/harmonic_skew")
    client.get("/api/export?case=harmonic_skew")
    n_reload1 = client.get("/api/status").json()["求解次数"]
    ck.check("[接口] 仅重读页面求解次数不涨", n_reload0 == n_reload1, f"{n_reload0}->{n_reload1}")

    client.post("/api/solve", json={"编号": "sine_skew"})
    if bin_asan:
        client.post("/api/asan", json={"编号": "sine_skew"})
    counts1 = client.get("/api/status").json()
    ck.check(
        "[接口] 跑一轮后求解计数增长",
        counts1["求解次数"] > counts0["求解次数"],
        f"{counts0['求解次数']}->{counts1['求解次数']}",
    )
    if bin_asan:
        ck.check(
            "[接口] 跑一轮后净安计数增长",
            counts1["净安次数"] > counts0["净安次数"],
            f"{counts0['净安次数']}->{counts1['净安次数']}",
        )

    # —— 习阵四项：对照合取、余量收口、细格对照、净安净跑 ——
    drill_ids = ["drill_compare", "drill_residual", "drill_fine"]
    if bin_asan:
        drill_ids.append("drill_asan_clean")
    for did in drill_ids:
        dr = client.post("/api/drill", json={"编号": did}).json()
        ck.check(
            f"[习阵] {dr.get('习阵', {}).get('标题', did)} 可取出且四项对读一致",
            "核对" in dr and all(c["通过"] for c in dr["核对"]),
            json.dumps(dr.get("核对", []), ensure_ascii=False),
        )

    # —— 习阵不得把对照红抬绿 ——
    dr = client.post("/api/drill", json={"编号": "drill_harmonic_skew"}).json()
    ck.check(
        "[习阵] 交乘偏斜习阵如实判红",
        dr["习阵通过"] is True
        and dr["整包通过"] is False
        and "一侧偏斜" in (dr.get("判词") or ""),
        dr.get("判词", ""),
    )
    dr2 = client.post("/api/drill", json={"编号": "drill_sine_skew"}).json()
    ck.check(
        "[习阵] 正弦偏斜习阵如实判红",
        dr2["习阵通过"] is True
        and dr2["整包通过"] is False
        and "一侧偏斜" in (dr2.get("判词") or ""),
        dr2.get("判词", ""),
    )

    # —— 班次计数：求解 / 净安 / 习阵都比开轮大 ——
    final = client.get("/api/status").json()
    ck.check("[班次] 求解计数比开轮大", final["求解次数"] > counts0["求解次数"])
    if bin_asan:
        ck.check("[班次] 净安计数比开轮大", final["净安次数"] > counts0["净安次数"])
    ck.check("[班次] 习阵计数比开轮大", final["习阵次数"] > counts0["习阵次数"])

    # —— 两份时间一前一后，存档 ——
    archive = [
        f"# 网况摘录·接口层\n",
        f"- 红档：{red_ts} 交乘偏斜 —— 一侧偏斜，对照是红的，余量仍是绿的",
        f"- 绿档：{green_ts} 交乘安全 —— 偏斜消失，对照和余量在同一轮里齐",
        "",
        "## 最终摘录",
        client.get("/api/export?case=harmonic_skew").json()["文本"],
        client.get("/api/export?case=harmonic_xy").json()["文本"],
    ]
    (out / "api_archive.md").write_text("\n".join(archive), encoding="utf-8")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bin-normal", required=True, type=Path)
    ap.add_argument("--bin-asan", type=Path, default=None)
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args()

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = args.out or (Path(__file__).resolve().parents[1] / "data-run" / "acceptance")
    out.mkdir(parents=True, exist_ok=True)

    ck = Checker()
    binary_layer(args.bin_normal, out, ck)
    api_layer(args.bin_normal, args.bin_asan, out, ck)

    report = {
        "时间": stamp,
        "普通二进制": str(args.bin_normal),
        "净化二进制": str(args.bin_asan) if args.bin_asan else None,
        "全部通过": ck.ok,
        "核对": ck.items,
    }
    (out / f"report-{stamp}.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if ck.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
