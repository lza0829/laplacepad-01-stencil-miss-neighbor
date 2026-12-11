# -*- coding: utf-8 -*-
from __future__ import annotations

import os
import re
import subprocess
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


@dataclass
class Stats:
    solve_count: int = 0
    asan_count: int = 0
    drill_count: int = 0
    process_faults: int = 0
    last_solve_ms: float = 0.0
    last_asan_ms: float = 0.0


@dataclass
class CaseRun:
    """单个工况最近一轮的档案。

    轮号在每个工况内唯一；净安必须与求解同轮才计入整包。
    隔壁工况的求解/净安不会写进这里，避免绿档冲掉红档。
    """

    round: int = 0
    solve: dict[str, Any] | None = None
    asan: dict[str, Any] | None = None


@dataclass
class PadWorkspace:
    root: Path
    stats: Stats = field(default_factory=Stats)
    _cases: dict[str, CaseRun] = field(default_factory=dict)
    _records: list[dict[str, Any]] = field(default_factory=list)
    _round_seq: int = 0
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _bin_normal: Path | None = None
    _bin_asan: Path | None = None

    def __post_init__(self) -> None:
        self.root = Path(self.root)
        self.data = self.root / "data-run"
        self.data.mkdir(parents=True, exist_ok=True)
        self.cpp = self.root / "cpp"
        self.build_n = self.cpp / "build-normal"
        self.build_a = self.cpp / "build-asan"

    # —— 档案存取 ——
    def _case(self, case_id: str) -> CaseRun:
        return self._cases.setdefault(case_id, CaseRun())

    def _record(self, case_id: str, kind: str, ok: bool, note: str) -> None:
        self._records.append(
            {
                "工况编号": case_id,
                "轮号": self._case(case_id).round,
                "时间": _now_iso(),
                "类别": kind,
                "整包": ok,
                "判词": note,
            }
        )
        if len(self._records) > 60:
            self._records = self._records[-60:]

    # —— 构建 ——
    def _src_mtime(self) -> float:
        latest = 0.0
        roots = [
            self.cpp / "CMakeLists.txt",
            self.cpp / "apps",
            self.cpp / "include",
            self.cpp / "src",
        ]
        for root in roots:
            if root.is_file():
                try:
                    latest = max(latest, root.stat().st_mtime)
                except OSError:
                    pass
                continue
            if not root.is_dir():
                continue
            for p in root.rglob("*"):
                if not p.is_file():
                    continue
                if p.suffix.lower() not in {".cpp", ".hpp", ".h", ".txt", ".cmake"}:
                    continue
                try:
                    latest = max(latest, p.stat().st_mtime)
                except OSError:
                    pass
        return latest

    def _prebuilt(self, asan: bool) -> Path | None:
        key = "LAPLACEPAD_BIN_ASAN" if asan else "LAPLACEPAD_BIN_NORMAL"
        raw = os.environ.get(key)
        if raw:
            p = Path(raw)
            if p.exists():
                return p
        return None

    def ensure_builds(self, need_asan: bool | None = None) -> dict[str, bool]:
        """need_asan=None 两者都确保；False 只要普通；True 只要净化。"""
        ok_n = True
        ok_a = True
        if need_asan is not True:
            pre = self._prebuilt(False)
            if pre:
                self._bin_normal = pre
            else:
                ok_n = self._cmake_build(self.build_n, asan=False)
                self._bin_normal = self.build_n / "laplacepad_run"
        if need_asan is not False:
            pre = self._prebuilt(True)
            if pre:
                self._bin_asan = pre
            else:
                ok_a = self._cmake_build(self.build_a, asan=True)
                self._bin_asan = self.build_a / "laplacepad_run"
        return {"普通编译": ok_n, "净化编译": ok_a}

    def _cmake_build(self, build_dir: Path, asan: bool) -> bool:
        build_dir.mkdir(parents=True, exist_ok=True)
        bin_path = build_dir / "laplacepad_run"
        # 源未变且二进制在：跳过 cmake，避免每次点按钮卡十几秒
        if bin_path.exists():
            try:
                if bin_path.stat().st_mtime >= self._src_mtime():
                    return True
            except OSError:
                pass
        cmake = [
            "cmake",
            "-S",
            str(self.cpp),
            "-B",
            str(build_dir),
            f"-DLAPLACEPAD_ASAN={'ON' if asan else 'OFF'}",
        ]
        try:
            r1 = subprocess.run(cmake, capture_output=True, text=True)
        except OSError:
            return False
        if r1.returncode != 0:
            return False
        try:
            r2 = subprocess.run(
                ["cmake", "--build", str(build_dir), "-j"],
                capture_output=True,
                text=True,
            )
        except OSError:
            return False
        return r2.returncode == 0 and bin_path.exists()

    def tool_status(self) -> dict[str, bool]:
        try:
            gpp = subprocess.run(["g++", "--version"], capture_output=True, text=True)
            compiler = gpp.returncode == 0
        except OSError:
            compiler = False
        try:
            cmake = subprocess.run(["cmake", "--version"], capture_output=True, text=True)
            builder = cmake.returncode == 0
        except OSError:
            builder = False

        pre_n = self._prebuilt(False)
        pre_a = self._prebuilt(True)
        self._bin_normal = pre_n or (self.build_n / "laplacepad_run")
        self._bin_asan = pre_a or (self.build_a / "laplacepad_run")
        if not (self._bin_normal.exists() and self._bin_asan.exists()):
            self.ensure_builds()
        return {
            "编译器": compiler,
            "构建器": builder,
            "普通二进制": bool(self._bin_normal and self._bin_normal.exists()),
            "净化二进制": bool(self._bin_asan and self._bin_asan.exists()),
        }

    # —— 运行 ——
    def _parse_kv(self, text: str) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for line in text.splitlines():
            if "=" not in line:
                continue
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
        yes = lambda s: s == "是"
        samples: list[float] = []
        raw = out.get("场抽样", "")
        if raw:
            samples = [float(x) for x in raw.split(",") if x != ""]
        return {
            "工况编号": out.get("工况编号", ""),
            "工况标题": out.get("工况标题", ""),
            "总通过": yes(out.get("总通过", "否")),
            "松弛方式": out.get("松弛方式", ""),
            "横格": int(float(out.get("横格") or 0)),
            "纵格": int(float(out.get("纵格") or 0)),
            "横步": float(out.get("横步") or 0),
            "纵步": float(out.get("纵步") or 0),
            "迭代轮次": int(float(out.get("迭代轮次") or 0)),
            "余量": float(out.get("余量") or 0),
            "余量通过": yes(out.get("余量通过", "否")),
            "最大对照误差": float(out.get("最大对照误差") or 0),
            "最大对照通过": yes(out.get("最大对照通过", "否")),
            "二范对照误差": float(out.get("二范对照误差") or 0),
            "二范对照通过": yes(out.get("二范对照通过", "否")),
            "耗时毫秒": float(out.get("耗时毫秒") or 0),
            "耗时通过": yes(out.get("耗时通过", "否")),
            "净化编译": yes(out.get("净化编译", "否")),
            "越界写": yes(out.get("越界写", "否")),
            "格点数": int(float(out.get("格点数") or 0)),
            "摘要": out.get("摘要", ""),
            "场抽样": samples,
            "场抽样宽": int(float(out.get("场抽样宽") or 0)),
            "场抽样高": int(float(out.get("场抽样高") or 0)),
            "原始退出码": None,
        }

    def _run_bin(self, asan: bool, case_id: str, time_limit_ms: float) -> dict[str, Any]:
        bin_path = self._prebuilt(asan)
        if bin_path is None:
            self.ensure_builds(need_asan=asan)
            bin_path = self._bin_asan if asan else self._bin_normal
        t0 = time.perf_counter()
        if bin_path is None or not Path(bin_path).exists():
            return {
                "总通过": False,
                "摘要": "求解二进制缺失（未构建）",
                "耗时毫秒": (time.perf_counter() - t0) * 1000,
                "余量通过": False,
                "最大对照通过": False,
                "二范对照通过": False,
                "耗时通过": False,
                "安检净": False if asan else None,
                "进程异常": True,
                "场抽样": [],
                "场抽样宽": 0,
                "场抽样高": 0,
                "场点数": 0,
            }
        env = os.environ.copy()
        if asan:
            env["ASAN_OPTIONS"] = "halt_on_error=1:abort_on_error=1:detect_leaks=0"
        try:
            proc = subprocess.run(
                [
                    str(bin_path),
                    "--case",
                    case_id,
                    "--format",
                    "kv",
                    "--time-limit-ms",
                    str(time_limit_ms),
                ],
                capture_output=True,
                text=True,
                env=env,
                timeout=max(5.0, time_limit_ms / 1000.0 + 8.0),
            )
        except subprocess.TimeoutExpired:
            self.stats.process_faults += 1
            return {
                "总通过": False,
                "摘要": "求解超时",
                "耗时毫秒": (time.perf_counter() - t0) * 1000,
                "余量通过": False,
                "最大对照通过": False,
                "二范对照通过": False,
                "耗时通过": False,
                "安检净": False,
                "进程异常": True,
                "场抽样": [],
                "场抽样宽": 0,
                "场抽样高": 0,
            }
        except OSError:
            self.stats.process_faults += 1
            return {
                "总通过": False,
                "摘要": "进程未能启动",
                "耗时毫秒": (time.perf_counter() - t0) * 1000,
                "余量通过": False,
                "最大对照通过": False,
                "二范对照通过": False,
                "耗时通过": False,
                "安检净": False,
                "进程异常": True,
                "场抽样": [],
                "场抽样宽": 0,
                "场抽样高": 0,
            }

        ms = (time.perf_counter() - t0) * 1000
        text = (proc.stdout or "") + "\n" + (proc.stderr or "")
        asan_hit = bool(re.search(r"ERROR: AddressSanitizer|AddressSanitizer:", text))
        if asan and asan_hit:
            pass
        elif asan and proc.returncode not in (0, 1) and "越界写=是" in (proc.stdout or ""):
            asan_hit = True

        parsed = self._parse_kv(proc.stdout or "")
        parsed["耗时毫秒"] = round(ms, 3)
        parsed["原始退出码"] = proc.returncode
        # 预期内的净安击中不算进程异常
        unexpected = proc.returncode < 0 and not asan_hit
        parsed["进程异常"] = unexpected
        if unexpected:
            self.stats.process_faults += 1

        if asan:
            clean = (not asan_hit) and ("AddressSanitizer" not in text)
            if "越界写=是" in (proc.stdout or "") and (asan_hit or proc.returncode != 0):
                clean = False
            if not parsed.get("摘要"):
                parsed["摘要"] = "净安进程已返回"
            parsed["安检净"] = bool(clean)
            parsed["安检说明"] = "内存净检未报非法访问" if clean else "内存净检发现异常或进程非正常结束"
            if asan_hit or not clean:
                parsed["总通过"] = False
                if "净安红" not in (parsed.get("摘要") or ""):
                    parsed["摘要"] = (parsed.get("摘要") or "") + "；净安红"
        else:
            parsed["安检净"] = None
            parsed["安检说明"] = "本次为普通编译，未跑净化净安"

        return parsed

    # —— 对外操作 ——
    def solve(self, case_id: str, time_limit_ms: float) -> dict[str, Any]:
        with self._lock:
            cr = self._case(case_id)
            self._round_seq += 1
            cr.round = self._round_seq
            # 新一轮求解使该工况旧净安失效；不触碰其他工况。
            cr.asan = None
            r = self._run_bin(False, case_id, time_limit_ms)
            r["轮号"] = cr.round
            r["时间"] = _now_iso()
            cr.solve = r
            self.stats.solve_count += 1
            self.stats.last_solve_ms = float(r.get("耗时毫秒") or 0)
            self._record(case_id, "求解", self.package_ok(case_id), self.judgement(case_id))
            return r

    def asan_run(self, case_id: str, time_limit_ms: float) -> dict[str, Any]:
        with self._lock:
            cr = self._case(case_id)
            r = self._run_bin(True, case_id, time_limit_ms)
            r["轮号"] = cr.round if cr.solve is not None else None
            r["时间"] = _now_iso()
            cr.asan = r
            self.stats.asan_count += 1
            self.stats.last_asan_ms = float(r.get("耗时毫秒") or 0)
            self._record(case_id, "净安", self.package_ok(case_id), self.judgement(case_id))
            return r

    def case_snapshot(self, case_id: str) -> dict[str, Any]:
        with self._lock:
            cr = self._case(case_id)
            return {
                "工况编号": case_id,
                "轮号": cr.round,
                "最近求解": cr.solve,
                "最近净安": cr.asan,
                "门闩": self.gates(case_id),
                "整包通过": self.package_ok(case_id),
                "判词": self.judgement(case_id),
                "缺项": self.missing(case_id),
            }

    def all_snapshots(self) -> dict[str, Any]:
        with self._lock:
            return {
                case_id: {
                    "轮号": cr.round,
                    "整包通过": self.package_ok(case_id),
                    "判词": self.judgement(case_id),
                }
                for case_id, cr in self._cases.items()
            }

    # —— 门闩与判词 ——
    def _same_round_asan(self, cr: CaseRun) -> dict[str, Any] | None:
        if cr.asan is None or cr.solve is None:
            return None
        return cr.asan if cr.asan.get("轮号") == cr.round else None

    def gates(self, case_id: str) -> dict[str, Any]:
        cr = self._case(case_id)
        s = cr.solve or {}
        a_same = self._same_round_asan(cr)
        a_any = cr.asan or {}
        solve_ms = float(s.get("耗时毫秒") or 0)
        asan_ms = float(a_same.get("耗时毫秒") or 0) if a_same else 0.0
        fault = bool(s.get("进程异常")) or bool(a_any.get("进程异常"))
        return {
            "轮号": {
                "通过": bool(cr.solve),
                "实际": cr.round if cr.solve else None,
                "说明": "本工况最近一轮",
            },
            "进程异常": {
                "通过": (not fault) if s else False,
                "实际": fault,
                "上限": 0,
                "说明": "松弛/净安不得异常退出",
            },
            "余量": {
                "通过": bool(s.get("余量通过")) if s else False,
                "实际": s.get("余量"),
                "说明": "余量须落在门内（同一轮）",
            },
            "最大对照": {
                "通过": bool(s.get("最大对照通过")) if s else False,
                "实际": s.get("最大对照误差"),
                "说明": "与参考场最大误差须落在门内（同一轮）",
            },
            "二范对照": {
                "通过": bool(s.get("二范对照通过")) if s else False,
                "实际": s.get("二范对照误差"),
                "说明": "与参考场二范误差须落在门内（同一轮）",
            },
            "求解耗时": {
                "通过": (solve_ms <= self._solve_ms_limit) if s else False,
                "实际毫秒": round(solve_ms, 2),
                "上限毫秒": self._solve_ms_limit,
                "说明": "单次松弛耗时",
            },
            "内存净安": {
                "通过": bool(a_same.get("安检净")) if a_same else False,
                "实际": "净" if (a_same and a_same.get("安检净")) else ("未跑/不同轮" if not a_same else "红"),
                "说明": "净化编译下不得非法访问，且须与本轮求解同轮",
            },
            "净安耗时": {
                "通过": (asan_ms <= self._asan_ms_limit) if a_same else False,
                "实际毫秒": round(asan_ms, 2) if a_same else None,
                "上限毫秒": self._asan_ms_limit,
                "说明": "单次净安耗时",
            },
        }

    @property
    def _solve_ms_limit(self) -> float:
        return float(os.environ.get("求解耗时上限毫秒") or 20000)

    @property
    def _asan_ms_limit(self) -> float:
        return float(os.environ.get("净安耗时上限毫秒") or 45000)

    def missing(self, case_id: str) -> list[str]:
        cr = self._case(case_id)
        out: list[str] = []
        if cr.solve is None:
            out.append("求解")
        if self._same_round_asan(cr) is None:
            out.append("净安（须与本轮同轮）")
        return out

    def solve_ok(self, case_id: str) -> bool:
        """本轮求解自身的四门合取（余量 / 最大对照 / 二范对照 / 耗时）。"""
        cr = self._case(case_id)
        s = cr.solve
        if s is None:
            return False
        if s.get("进程异常") or s.get("越界写"):
            return False
        return bool(
            s.get("余量通过")
            and s.get("最大对照通过")
            and s.get("二范对照通过")
            and s.get("耗时通过")
        )

    def package_ok(self, case_id: str) -> bool:
        """整包：求解四门 + 同一轮的净安。少一项都不算做完。"""
        cr = self._case(case_id)
        a = self._same_round_asan(cr)
        if a is None:
            return False
        if a.get("进程异常"):
            return False
        return self.solve_ok(case_id) and bool(a.get("安检净"))

    def judgement(self, case_id: str) -> str:
        cr = self._case(case_id)
        s = cr.solve
        if s is None:
            return "尚未求解"
        res_ok = bool(s.get("余量通过"))
        cmp_ok = bool(s.get("最大对照通过")) and bool(s.get("二范对照通过"))
        a = self._same_round_asan(cr)
        time_ok = bool(s.get("耗时通过"))
        if res_ok and not cmp_ok:
            return "一侧偏斜，对照是红的，余量仍是绿的"
        if res_ok and cmp_ok and a is not None and a.get("安检净") and time_ok:
            return "偏斜消失，对照和余量在同一轮里齐"
        if res_ok and cmp_ok and a is None:
            return "对照与余量同轮绿，净安未在同一轮跑，整包未齐"
        return "口径未齐"

    def export_text(self, case_id: str | None = None) -> str:
        with self._lock:
            lines = [
                "稳网·网况摘录",
                f"写出时间={_now_iso()}",
                f"求解次数={self.stats.solve_count}",
                f"净安次数={self.stats.asan_count}",
                f"习阵次数={self.stats.drill_count}",
                f"进程异常={self.stats.process_faults}",
            ]
            ids = [case_id] if case_id else list(self._cases.keys())
            for cid in ids:
                cr = self._case(cid)
                s = cr.solve or {}
                a = cr.asan or {}
                if not s and not a:
                    continue
                lines.append(f"—— 工况 {cid} · 轮号 {cr.round} ——")
                if s:
                    lines.extend(
                        [
                            f"工况标题={s.get('工况标题') or s.get('工况编号')}",
                            f"求解时间={s.get('时间')}",
                            f"松弛方式={s.get('松弛方式')}",
                            f"迭代轮次={s.get('迭代轮次')}",
                            f"余量={s.get('余量')}",
                            f"余量通过={'是' if s.get('余量通过') else '否'}",
                            f"最大对照={s.get('最大对照误差')}",
                            f"最大对照通过={'是' if s.get('最大对照通过') else '否'}",
                            f"二范对照={s.get('二范对照误差')}",
                            f"二范对照通过={'是' if s.get('二范对照通过') else '否'}",
                            f"耗时通过={'是' if s.get('耗时通过') else '否'}",
                        ]
                    )
                if a:
                    same = cr.solve is not None and a.get("轮号") == cr.round
                    lines.append(f"净安时间={a.get('时间')}")
                    lines.append(f"净安轮号={a.get('轮号')}")
                    lines.append(f"净安同轮={'是' if same else '否'}")
                    lines.append(f"最近净安={'净' if a.get('安检净') else '红'}")
                    lines.append(f"净安说明={a.get('安检说明')}")
                lines.append(f"整包={'齐' if self.package_ok(cid) else '未齐'}")
                if self.missing(cid):
                    lines.append("缺项=" + "、".join(self.missing(cid)))
                lines.append(f"判词={self.judgement(cid)}")
            if self._records:
                lines.append("—— 近档 ——")
                for rec in self._records[-6:]:
                    lines.append(
                        f"{rec['时间']} 轮{rec['轮号']} {rec['工况编号']} "
                        f"{rec['类别']} {'齐' if rec['整包'] else '未齐'} · {rec['判词']}"
                    )
            return "\n".join(lines) + "\n"
