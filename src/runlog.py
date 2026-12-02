"""运行日志与汇总：把一次运行落成可复盘的结构化记录。

设计取舍：
- 事件流写 JSONL（每行一条），崩溃只会丢最后一行，不需要事务；
- 每次运行额外写一个 `.ckpt.json`（阶段级检查点 + 记忆快照），支持断点续跑；
- 汇总只做机械统计（成功、耗时、token、失败分类），不做"质量打分"——
  质量要靠人看产物，机械指标只负责让"效果"这句话可被质疑。
"""
import datetime
import json
import os
import statistics
import time
from pathlib import Path

DEFAULT_DIR = Path("logs") / "runs"
MAX_TEXT = 4000


def _now_iso() -> str:
    return datetime.datetime.now().isoformat(timespec="seconds")


def new_run_id() -> str:
    return datetime.datetime.now().strftime("%Y%m%d-%H%M%S")


def _atomic_write(path: Path, data: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


class RunLog:
    """单次运行的事件日志 + 检查点。"""

    def __init__(self, mode: str, label: str = "", requirement: str = "",
                 log_dir=None, run_id: str = None):
        self.run_id = run_id or new_run_id()
        self.dir = Path(log_dir or DEFAULT_DIR)
        self.path = self.dir / f"{self.run_id}.jsonl"
        self.ckpt_path = self.dir / f"{self.run_id}.ckpt.json"
        self.mode = mode
        self.label = label or requirement[:60]
        self.requirement = requirement
        self._t0 = time.monotonic()
        self._seq = 0
        self._fh = None
        self._closed = False
        self.dir.mkdir(parents=True, exist_ok=True)
        self._fh = self.path.open("a", encoding="utf-8")
        self.event("start", mode=mode)

    # ---------- 写 ----------
    def event(self, kind: str, source: str = "", text: str = "", **extra):
        if self._closed or self._fh is None:
            return
        self._seq += 1
        rec = {
            "ts": _now_iso(),
            "run_id": self.run_id,
            "seq": self._seq,
            "kind": kind,
            "source": source or "",
            "text": (text or "")[:MAX_TEXT],
            "t_ms": int((time.monotonic() - self._t0) * 1000),
        }
        rec.update(extra)
        try:
            self._fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            self._fh.flush()
        except OSError:
            pass

    def checkpoint(self, stage: str, memory: dict):
        """阶段级检查点：记录已完成阶段与记忆快照，供 --resume 使用。"""
        ck = {
            "run_id": self.run_id,
            "mode": self.mode,
            "label": self.label,
            "requirement": self.requirement,
            "stage": stage,
            "memory": memory or {},
            "updated": _now_iso(),
        }
        try:
            _atomic_write(self.ckpt_path, ck)
        except OSError:
            pass
        self.event("checkpoint", "", stage)

    def finish(self, ok: bool, failure: str = None, usage: dict = None,
               workspace: str = ""):
        duration = int((time.monotonic() - self._t0) * 1000)
        self.event("summary", "", "", ok=bool(ok), failure=failure,
                   usage=usage or {}, workspace=workspace, duration_ms=duration)
        if self._fh is not None:
            try:
                self._fh.close()
            except OSError:
                pass
            self._fh = None
        self._closed = True

    def close(self, ok: bool = False, failure: str = None):
        if not self._closed:
            self.finish(ok, failure)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is not None:
            self.close(False, f"{exc_type.__name__}: {exc}")
        else:
            self.close(True)
        return False


# ---------- 读 / 汇总（纯函数，便于测试） ----------
def read_records(path) -> list[dict]:
    out = []
    p = Path(path)
    if not p.exists():
        return out
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except ValueError:
            continue
        if isinstance(rec, dict) and "kind" in rec:
            out.append(rec)
    return out


def _pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    data = sorted(values)
    if len(data) == 1:
        return data[0]
    pos = (len(data) - 1) * q
    lo, hi = int(pos), min(int(pos) + 1, len(data) - 1)
    return data[lo] + (data[hi] - data[lo]) * (pos - lo)


def summarize(records: list[dict]) -> dict:
    """按 run_id 聚合成一行一行的运行记录 + 总体指标。"""
    runs: dict[str, list[dict]] = {}
    for rec in records:
        runs.setdefault(rec.get("run_id", "?"), []).append(rec)

    rows = []
    for rid, evs in runs.items():
        summary = next((e for e in evs if e.get("kind") == "summary"), {})
        errors = [e for e in evs if e.get("kind") == "error"]
        usage = summary.get("usage") or {}
        stages = [e.get("text", "") for e in evs if e.get("kind") == "stage"]
        rework = [s for s in stages if "回退" in s]
        rows.append({
            "run_id": rid,
            "label": summary.get("label") or next(
                (e.get("label") for e in evs if e.get("label")), ""),
            "ok": bool(summary.get("ok")) if summary else not errors,
            "failure": summary.get("failure") or (
                (errors[-1].get("text", "") or "")[:120] if errors else None),
            "duration_ms": summary.get("duration_ms"),
            "tokens": usage.get("total_tokens"),
            "calls": usage.get("calls"),
            "events": len(evs),
            "stages": len(stages),
            "rework": len(rework),
        })

    durations = [r["duration_ms"] for r in rows if isinstance(r["duration_ms"], int)]
    tokens = [r["tokens"] for r in rows if isinstance(r["tokens"], int)]
    ok_count = sum(1 for r in rows if r["ok"])
    return {
        "count": len(rows),
        "ok": ok_count,
        "failed": len(rows) - ok_count,
        "success_rate": (ok_count / len(rows)) if rows else None,
        "p50_ms": _pct(durations, 0.5),
        "p95_ms": _pct(durations, 0.95),
        "avg_tokens": (statistics.fmean(tokens) if tokens else None),
        "total_tokens": sum(tokens) if tokens else None,
        "rows": sorted(rows, key=lambda r: r["run_id"]),
    }


def _fmt_ms(v):
    if v is None:
        return "—"
    return f"{v / 1000:.1f}s" if v >= 1000 else f"{int(v)}ms"


def render_markdown(summary: dict) -> str:
    lines = [
        f"运行数 {summary['count']}｜成功 {summary['ok']}｜失败 {summary['failed']}"
        + (f"｜成功率 {summary['success_rate']:.0%}" if summary["success_rate"] is not None else "")
        + f"｜P50 {_fmt_ms(summary['p50_ms'])}｜P95 {_fmt_ms(summary['p95_ms'])}"
        + (f"｜平均 token {summary['avg_tokens']:.0f}" if summary["avg_tokens"] else ""),
        "",
        "| run | 任务 | 结果 | 轮次 | 回退 | 耗时 | token | 失败 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in summary["rows"]:
        lines.append(
            f"| {r['run_id']} | {(r['label'] or '')[:24]} | "
            f"{'✅' if r['ok'] else '❌'} | {r['stages']} | {r['rework']} | "
            f"{_fmt_ms(r['duration_ms'])} | {r['tokens'] if r['tokens'] is not None else '—'} | "
            f"{(r['failure'] or '').replace('|', '/')[:40]} |"
        )
    return "\n".join(lines)


def find_resumable(requirement: str = "", log_dir=None) -> dict | None:
    """找最近一个"有检查点但没写完 summary"的运行，用于断点续跑。"""
    d = Path(log_dir or DEFAULT_DIR)
    if not d.exists():
        return None
    ckpts = sorted(d.glob("*.ckpt.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    for ck in ckpts:
        try:
            data = json.loads(ck.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if requirement and (data.get("requirement") or "") != requirement:
            continue
        log = d / f"{data.get('run_id', '')}.jsonl"
        recs = read_records(log)
        if any(r.get("kind") == "summary" for r in recs):
            continue  # 已经跑完
        return data
    return None