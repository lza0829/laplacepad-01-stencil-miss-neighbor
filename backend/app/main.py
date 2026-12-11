# -*- coding: utf-8 -*-
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from .catalog import CASES, DRILLS
from .workspace import PadWorkspace

ROOT = Path(
    os.environ.get("稳网目录")
    or os.environ.get("LAPLACEPAD_ROOT")
    or str(Path(__file__).resolve().parents[2])
)
SOLVE_MS_LIMIT = float(os.environ.get("求解耗时上限毫秒") or 20000)
ASAN_MS_LIMIT = float(os.environ.get("净安耗时上限毫秒") or 45000)

app = FastAPI(title="稳网")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

ws = PadWorkspace(ROOT)
CASE_IDS = {c["编号"] for c in CASES}
DRILL_BY_ID = {d["编号"]: d for d in DRILLS}


class CaseBody(BaseModel):
    编号: str = Field(min_length=1)


class DrillBody(BaseModel):
    编号: str = Field(min_length=1)


def _valid_case(case_id: str) -> None:
    if case_id not in CASE_IDS:
        raise HTTPException(400, "未知工况")


def _counts() -> dict[str, int]:
    return {
        "求解次数": ws.stats.solve_count,
        "净安次数": ws.stats.asan_count,
        "习阵次数": ws.stats.drill_count,
    }


def _snapshot(case_id: str) -> dict[str, Any]:
    return {
        **ws.case_snapshot(case_id),
        "班次": _counts(),
    }


@app.on_event("startup")
def _startup() -> None:
    ws.ensure_builds()


@app.get("/api/health")
def health():
    return {"状态": "正常", "服务": "稳网"}


@app.get("/api/status")
def status():
    tools = ws.tool_status()
    return {
        **_counts(),
        "进程异常": ws.stats.process_faults,
        "工况数": len(CASES),
        "编译器就绪": tools["编译器"],
        "构建器就绪": tools["构建器"],
        "普通二进制就绪": tools["普通二进制"],
        "净化二进制就绪": tools["净化二进制"],
        "说明": "稳网实验台运行中。顶栏切面，跑道上选工况，右格床看场，底条看同一轮的裁决与摘录。",
    }


@app.get("/api/catalog")
def catalog():
    return {"工况": CASES, "习阵": DRILLS}


@app.post("/api/solve")
def solve(body: CaseBody):
    _valid_case(body.编号)
    ws.solve(body.编号, SOLVE_MS_LIMIT)
    return _snapshot(body.编号)


@app.post("/api/asan")
def asan(body: CaseBody):
    _valid_case(body.编号)
    ws.asan_run(body.编号, ASAN_MS_LIMIT)
    return _snapshot(body.编号)


@app.get("/api/case/{case_id}")
def case_detail(case_id: str):
    _valid_case(case_id)
    return _snapshot(case_id)


@app.get("/api/cases")
def cases_overview():
    return {
        "工况": ws.all_snapshots(),
        "班次": _counts(),
        "进程异常": ws.stats.process_faults,
    }


def _drill_checks(
    drill: dict[str, Any], snap: dict[str, Any], case_id: str
) -> list[dict[str, Any]]:
    solve = snap.get("最近求解") or {}
    asan = snap.get("最近净安") or {}
    same_round = bool(
        snap.get("最近求解")
        and snap.get("最近净安")
        and asan.get("轮号") == snap.get("轮号")
    )
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, actual: Any = None) -> None:
        item: dict[str, Any] = {"项": name, "通过": bool(ok)}
        if actual is not None:
            item["实际"] = actual
        checks.append(item)

    if drill.get("期望总通过") is False:
        add("整包应未齐", not snap.get("整包通过"), snap.get("判词"))
    if drill.get("期望余量红") is True:
        add("余量应红", not bool(solve.get("余量通过")))
    if drill.get("期望余量绿") is True:
        add("余量应绿", bool(solve.get("余量通过")))
    if drill.get("期望对照红") is True:
        add(
            "对照应红",
            not bool(solve.get("最大对照通过")) or not bool(solve.get("二范对照通过")),
        )
    if drill.get("期望净安净") is True:
        add("净安应净（同轮）", bool(same_round and asan.get("安检净")))
    if drill.get("期望净安净") is False:
        add("净安应红", bool(asan) and not bool(asan.get("安检净")))

    if drill.get("要净安"):
        # 净安习阵：求解与净安必须同一轮；期望齐的还要整包合取。
        if drill.get("期望净安净") is not False:
            add("求解与净安同轮", same_round, snap.get("轮号"))
            add(
                "整包应齐（同轮）",
                bool(snap.get("整包通过")) == bool(drill.get("期望总通过")),
                snap.get("判词"),
            )
    else:
        # 非净安习阵只核本轮求解四门；净安在「净安净跑」里单独核。
        if drill.get("期望总通过") is True:
            add("余量", bool(solve.get("余量通过")))
            add("最大对照", bool(solve.get("最大对照通过")))
            add("二范对照", bool(solve.get("二范对照通过")))
            add("求解四门合取", ws.solve_ok(case_id), snap.get("判词"))
    return checks


@app.post("/api/drill")
def drill(body: DrillBody):
    d = DRILL_BY_ID.get(body.编号)
    if not d:
        raise HTTPException(400, "未知习阵")
    case_id = d["工况"]
    _valid_case(case_id)
    ws.solve(case_id, SOLVE_MS_LIMIT)
    if d.get("要净安"):
        ws.asan_run(case_id, ASAN_MS_LIMIT)
    ws.stats.drill_count += 1
    snap = _snapshot(case_id)
    checks = _drill_checks(d, snap, case_id)
    return {
        "习阵": d,
        "习阵通过": all(c["通过"] for c in checks),
        "核对": checks,
        "结果": snap.get("最近求解"),
        "净安": snap.get("最近净安"),
        "轮号": snap.get("轮号"),
        "整包通过": snap.get("整包通过"),
        "门闩": snap.get("门闩"),
        "判词": snap.get("判词"),
        "班次": _counts(),
    }


@app.get("/api/last")
def last(case: str | None = None):
    if case:
        _valid_case(case)
        return _snapshot(case)
    return {
        "工况": ws.all_snapshots(),
        "班次": _counts(),
        "进程异常": ws.stats.process_faults,
    }


@app.get("/api/export")
def export(case: str | None = None):
    if case:
        _valid_case(case)
    return {"文本": ws.export_text(case), "工况": case}
