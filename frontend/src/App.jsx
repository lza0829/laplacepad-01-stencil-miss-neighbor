import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";

/** 底区四页：不用顶栏多签，也不做左轨目录 */
const DETAIL = [
  { id: "边载", title: "边载台" },
  { id: "松弛", title: "松弛席" },
  { id: "习阵", title: "习阵册" },
  { id: "班次", title: "班次栏" },
];

async function api(path, opts) {
  const r = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  if (!r.ok) {
    const t = await r.text();
    throw new Error(t || r.statusText);
  }
  return r.json();
}

function Stamp({ ok, children }) {
  const cls = ok == null ? "stamp" : ok ? "stamp ok" : "stamp bad";
  const mark = ok == null ? "未" : ok ? "过" : "红";
  return (
    <span className={cls}>
      <b>{mark}</b>
      {children}
    </span>
  );
}

function HeatField({ samples, w, h, title }) {
  if (!samples?.length || !w || !h) {
    return (
      <div className="field void">
        <p>格场廊空着</p>
        <span>先在上方点一条工况，再按「跑松弛」。</span>
      </div>
    );
  }
  let min = samples[0];
  let max = samples[0];
  for (const v of samples) {
    if (v < min) min = v;
    if (v > max) max = v;
  }
  const span = Math.max(1e-12, max - min);
  const cells = [];
  for (let j = 0; j < h; j++) {
    for (let i = 0; i < w; i++) {
      const v = samples[j * w + i] ?? 0;
      const t = (v - min) / span;
      cells.push(
        <i
          key={`${i}-${j}`}
          style={{
            background: `color-mix(in srgb, #1c1916 ${Math.round(t * 78)}%, #f3ebe1)`,
          }}
          title={Number(v).toFixed(5)}
        />,
      );
    }
  }
  return (
    <div className="field">
      <div className="field-frame" style={{ gridTemplateColumns: `repeat(${w}, 1fr)` }}>
        {cells}
      </div>
      <div className="field-tag">
        <em>格场廊</em>
        <strong>{title}</strong>
        <span>
          {w}×{h} 抽样
        </span>
      </div>
    </div>
  );
}

export default function App() {
  const [detail, setDetail] = useState("边载");
  const [status, setStatus] = useState(null);
  const [catalog, setCatalog] = useState({ 工况: [], 习阵: [] });
  const [caseId, setCaseId] = useState("harmonic_xy");
  const [drillId, setDrillId] = useState("drill_residual");
  // 当前工况档案：轮号、最近求解、最近净安、门闩、整包、判词、缺项
  const [snap, setSnap] = useState(null);
  const [overview, setOverview] = useState({});
  const [exportText, setExportText] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [drillResult, setDrillResult] = useState(null);
  // 每次切工况递增，用于丢弃落在后面的旧响应，防止隔壁工况的档冲进来。
  const reqSeq = useRef(0);

  const solve = snap?.最近求解 || null;
  const asan = snap?.最近净安 || null;
  const gates = snap?.门闩 || null;
  const samples = solve?.场抽样 || [];
  const sw = solve?.场抽样宽 || 0;
  const sh = solve?.场抽样高 || 0;
  const sameRound = Boolean(
    solve && asan && snap?.轮号 != null && asan.轮号 === snap.轮号,
  );

  const currentCase = useMemo(
    () => (catalog.工况 || []).find((c) => c.编号 === caseId),
    [catalog, caseId],
  );

  const loadCase = useCallback(async (cid) => {
    const token = ++reqSeq.current;
    const r = await api(`/api/case/${encodeURIComponent(cid)}`);
    // 只接受仍在当前工况上的响应
    if (token !== reqSeq.current) return null;
    setSnap(r);
    return r;
  }, []);

  const loadSide = useCallback(async () => {
    const [st, cat, ov, ex] = await Promise.all([
      api("/api/status"),
      api("/api/catalog"),
      api("/api/cases"),
      api(`/api/export?case=${encodeURIComponent(caseId)}`),
    ]);
    setStatus(st);
    setCatalog(cat);
    setOverview(ov.工况 || {});
    setExportText(ex.文本 || "");
  }, [caseId]);

  // 首次载入目录与状态
  useEffect(() => {
    loadSide().catch((e) => setErr(String(e.message || e)));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // 切工况 / 重开页面：始终按编号重读该工况自己的档，不承接别的工况
  useEffect(() => {
    setErr("");
    setDrillResult(null);
    loadCase(caseId).catch((e) => setErr(String(e.message || e)));
    loadSide().catch((e) => setErr(String(e.message || e)));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [caseId]);

  const afterRun = async (r) => {
    if (r) setSnap(r);
    await loadSide();
  };

  const runSolve = async () => {
    setBusy(true);
    setErr("");
    try {
      const r = await api("/api/solve", {
        method: "POST",
        body: JSON.stringify({ 编号: caseId }),
      });
      await afterRun(r);
    } catch (e) {
      setErr(String(e.message || e));
    } finally {
      setBusy(false);
    }
  };

  const runAsan = async () => {
    setBusy(true);
    setErr("");
    try {
      const r = await api("/api/asan", {
        method: "POST",
        body: JSON.stringify({ 编号: caseId }),
      });
      await afterRun(r);
    } catch (e) {
      setErr(String(e.message || e));
    } finally {
      setBusy(false);
    }
  };

  const runDrill = async () => {
    setBusy(true);
    setErr("");
    try {
      const r = await api("/api/drill", {
        method: "POST",
        body: JSON.stringify({ 编号: drillId }),
      });
      setDrillResult(r);
      // 习阵可能跑的是另一个工况；切到该工况再读同轮档
      const target = r?.习阵?.工况 || caseId;
      if (target !== caseId) setCaseId(target);
      else await afterRun(await loadCase(target));
      setDetail("习阵");
    } catch (e) {
      setErr(String(e.message || e));
    } finally {
      setBusy(false);
    }
  };

  const rerunAll = async () => {
    // 一轮之内：求解 → 净安 → 摘录，全部按当前工况
    setBusy(true);
    setErr("");
    try {
      await api("/api/solve", { method: "POST", body: JSON.stringify({ 编号: caseId }) });
      await api("/api/asan", { method: "POST", body: JSON.stringify({ 编号: caseId }) });
      const r = await loadCase(caseId);
      await loadSide();
      if (r) setSnap(r);
    } catch (e) {
      setErr(String(e.message || e));
    } finally {
      setBusy(false);
    }
  };

  const g = gates || {};
  const pkgOk = snap?.整包通过;
  const judgement = snap?.判词 || "尚未求解";
  const missing = snap?.缺项 || [];

  const detailBody = () => {
    if (detail === "边载") {
      return (
        <div className="sheet-grid">
          <div>
            <h4>边载台</h4>
            <p>{currentCase?.说明 || "尚未选定工况。"}</p>
            <ul className="plain">
              <li>边载形态：{currentCase?.边载 || "—"}</li>
              <li>默认松弛：{currentCase?.松弛 || "—"}</li>
              <li>
                最近横×纵：
                {solve ? `${solve.横格} × ${solve.纵格}` : "未装载"}
              </li>
              <li>
                步长：
                {solve
                  ? `${Number(solve.横步).toFixed(5)} / ${Number(solve.纵步).toFixed(5)}`
                  : "—"}
              </li>
            </ul>
          </div>
          <div>
            <h4>余量屏 · 范数对读</h4>
            <ul className="plain">
              <li>
                余量：
                {solve?.余量 != null ? Number(solve.余量).toExponential(3) : "—"}
                （{solve ? (solve.余量通过 ? "门内" : "超门") : "未跑"}）
              </li>
              <li>
                最大对照：
                {solve?.最大对照误差 != null
                  ? Number(solve.最大对照误差).toExponential(3)
                  : "—"}
              </li>
              <li>
                二范对照：
                {solve?.二范对照误差 != null
                  ? Number(solve.二范对照误差).toExponential(3)
                  : "—"}
              </li>
            </ul>
            <p className="hint">
              本档轮号 {snap?.轮号 ?? "—"}；余量与对照须在同一轮里读。
            </p>
          </div>
        </div>
      );
    }
    if (detail === "松弛") {
      return (
        <div className="sheet-grid">
          <div>
            <h4>松弛席</h4>
            <ul className="plain">
              <li>方式：{solve?.松弛方式 || currentCase?.松弛 || "—"}</li>
              <li>轮次：{solve?.迭代轮次 ?? "—"}</li>
              <li>整包：{pkgOk == null ? "未跑" : pkgOk ? "齐" : "未齐"}</li>
              <li>缺项：{missing.length ? missing.join("、") : "无"}</li>
            </ul>
            <p className="hint">{solve?.摘要 || "跑松弛后这里落纪要。"}</p>
          </div>
          <div>
            <h4>净安闸</h4>
            <ul className="plain">
              <li>净安：{asan ? (asan.安检净 ? "净" : "红") : "未跑"}</li>
              <li>同轮：{asan ? (sameRound ? "是" : "否") : "—"}</li>
              <li>
                净安耗时：
                {asan?.耗时毫秒 != null ? `${Number(asan.耗时毫秒).toFixed(1)} ms` : "—"}
              </li>
              <li>
                松弛耗时：
                {solve?.耗时毫秒 != null ? `${Number(solve.耗时毫秒).toFixed(1)} ms` : "—"}
              </li>
            </ul>
            <p className="hint">{asan?.安检说明 || "按「跑净安」后更新。"}</p>
          </div>
        </div>
      );
    }
    if (detail === "习阵") {
      return (
        <div className="sheet-grid">
          <div>
            <h4>习阵册</h4>
            <div className="inline-row">
              <select value={drillId} onChange={(e) => setDrillId(e.target.value)}>
                {(catalog.习阵 || []).map((d) => (
                  <option key={d.编号} value={d.编号}>
                    {d.标题}
                  </option>
                ))}
              </select>
              <button type="button" className="act" disabled={busy} onClick={runDrill}>
                跑习阵
              </button>
            </div>
            <p className="hint">
              {(catalog.习阵 || []).find((d) => d.编号 === drillId)?.说明 || ""}
            </p>
          </div>
          <div>
            <h4>核对</h4>
            {drillResult ? (
              <>
                <p>
                  「{drillResult.习阵?.标题}」
                  {drillResult.习阵通过 ? "通过" : "未过"} · 轮号 {drillResult.轮号 ?? "—"}
                </p>
                <ul className="checks">
                  {(drillResult.核对 || []).map((k) => (
                    <li key={k.项} className={k.通过 ? "ok" : "bad"}>
                      {k.项} · {k.通过 ? "过" : "红"}
                    </li>
                  ))}
                </ul>
                <p className="hint">{drillResult.判词}</p>
              </>
            ) : (
              <p className="hint">尚未跑习阵。</p>
            )}
          </div>
        </div>
      );
    }
    return (
      <div className="sheet-grid">
        <div>
          <h4>班次栏</h4>
          <ul className="plain">
            <li>求解 {status?.求解次数 ?? 0}</li>
            <li>净安 {status?.净安次数 ?? 0}</li>
            <li>习阵 {status?.习阵次数 ?? 0}</li>
            <li>普通二进制 {status?.普通二进制就绪 ? "就绪" : "缺"}</li>
            <li>净化二进制 {status?.净化二进制就绪 ? "就绪" : "缺"}</li>
          </ul>
          <h4 style={{ marginTop: "0.7rem" }}>各工况一览</h4>
          <ul className="checks">
            {Object.entries(overview).map(([cid, v]) => (
              <li key={cid} className={v.整包通过 ? "ok" : "bad"}>
                {cid} · 轮{v.轮号 ?? "—"} · {v.整包通过 ? "齐" : "未齐"}
              </li>
            ))}
          </ul>
        </div>
        <div>
          <h4>网况摘录</h4>
          <pre>{exportText || "摘要空。写出后显示纯文本行。"}</pre>
        </div>
      </div>
    );
  };

  return (
    <div className="pad">
      <header className="top">
        <div className="name">
          <strong>稳网</strong>
          <span>静网边载 · 邻格松弛 · 余量对照合取 · 不展示原始结构包</span>
        </div>
        <div className="ops">
          <button type="button" className="act solid" disabled={busy} onClick={runSolve}>
            跑松弛
          </button>
          <button type="button" className="act" disabled={busy} onClick={runAsan}>
            跑净安
          </button>
          <button type="button" className="act" disabled={busy} onClick={rerunAll}>
            同轮跑齐
          </button>
          <button
            type="button"
            className="act"
            disabled={busy}
            onClick={async () => {
              setBusy(true);
              try {
                await loadCase(caseId);
                await loadSide();
              } catch (e) {
                setErr(String(e.message || e));
              } finally {
                setBusy(false);
              }
            }}
          >
            重读网况
          </button>
          <button
            type="button"
            className="act"
            disabled={busy}
            onClick={async () => {
              const ex = await api(`/api/export?case=${encodeURIComponent(caseId)}`);
              setExportText(ex.文本 || "");
              setDetail("班次");
            }}
          >
            写出网况摘录
          </button>
        </div>
      </header>

      <section className="runway" aria-label="格场廊工况">
        <div className="runway-label">格场廊</div>
        <div className="chips">
          {(catalog.工况 || []).map((c) => {
            const ov = overview[c.编号];
            const state = ov ? (ov.整包通过 ? "v-ok" : "v-bad") : "";
            return (
              <button
                key={c.编号}
                type="button"
                className={[
                  "chip",
                  caseId === c.编号 ? "on" : "",
                  state,
                ]
                  .filter(Boolean)
                  .join(" ")}
                onClick={() => setCaseId(c.编号)}
              >
                <span>{c.标题}</span>
                <small>
                  {c.边载} · {c.松弛}
                </small>
              </button>
            );
          })}
        </div>
      </section>

      {err ? <div className="err">{err}</div> : null}

      <section className="hero">
        <HeatField samples={samples} w={sw} h={sh} title={currentCase?.标题 || "未选"} />
        <aside className="verdict" aria-label="裁决带">
          <div className="v-head">
            裁决 · 轮 {snap?.轮号 ?? "—"}
          </div>
          <div className="v-item">
            <span>余量屏</span>
            <Stamp ok={solve ? !!solve.余量通过 : null}>
              {solve?.余量 != null ? Number(solve.余量).toExponential(2) : "—"}
            </Stamp>
          </div>
          <div className="v-item">
            <span>范数对读 · 最大</span>
            <Stamp ok={solve ? !!solve.最大对照通过 : null}>
              {solve?.最大对照误差 != null
                ? Number(solve.最大对照误差).toExponential(2)
                : "—"}
            </Stamp>
          </div>
          <div className="v-item">
            <span>范数对读 · 二范</span>
            <Stamp ok={solve ? !!solve.二范对照通过 : null}>
              {solve?.二范对照误差 != null
                ? Number(solve.二范对照误差).toExponential(2)
                : "—"}
            </Stamp>
          </div>
          <div className="v-item">
            <span>净安闸 · 同轮</span>
            <Stamp ok={asan ? !!(sameRound && asan.安检净) : null}>
              {asan ? (sameRound ? (asan.安检净 ? "净" : "红") : "不同轮") : "—"}
            </Stamp>
          </div>
          <div className="v-item">
            <span>耗时</span>
            <Stamp ok={g.求解耗时 ? !!g.求解耗时.通过 : solve ? !!solve.耗时通过 : null}>
              {solve?.耗时毫秒 != null ? `${Number(solve.耗时毫秒).toFixed(0)} ms` : "—"}
            </Stamp>
          </div>
          <div className="v-item">
            <span>整包</span>
            <Stamp ok={pkgOk == null ? null : !!pkgOk}>
              {pkgOk == null ? "未跑" : pkgOk ? "齐" : missing.length ? `缺 ${missing.length}` : "未齐"}
            </Stamp>
          </div>
          <p className="v-note">{judgement}</p>
        </aside>
      </section>

      <section className="lower">
        <nav className="faces" aria-label="细况">
          {DETAIL.map((d) => (
            <button
              key={d.id}
              type="button"
              className={detail === d.id ? "face on" : "face"}
              onClick={() => setDetail(d.id)}
            >
              {d.title}
            </button>
          ))}
        </nav>
        <div className="sheet">{detailBody()}</div>
      </section>
    </div>
  );
}
