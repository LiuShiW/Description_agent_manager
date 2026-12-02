"""评测报告的纯函数：输入评测行，输出可读的汇总表。

刻意不依赖 src.*，这样评测口径本身可以被单独测试和复算。
"""
import statistics


def _pct(values, q):
    if not values:
        return None
    data = sorted(values)
    if len(data) == 1:
        return data[0]
    pos = (len(data) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(data) - 1)
    return data[lo] + (data[hi] - data[lo]) * (pos - lo)


def _fmt_ms(v):
    if v is None:
        return "—"
    return f"{v / 1000:.1f}s" if v >= 1000 else f"{int(v)}ms"


def summarize_rows(rows: list) -> dict:
    """rows: [{task, ok, duration_ms, tokens, missing, failure, mode, repeat}]"""
    by_task = {}
    for r in rows:
        by_task.setdefault(r.get("task", "?"), []).append(r)

    tasks = []
    for name, items in sorted(by_task.items()):
        ok = sum(1 for r in items if r.get("ok"))
        durs = [r["duration_ms"] for r in items if isinstance(r.get("duration_ms"), int)]
        toks = [r["tokens"] for r in items if isinstance(r.get("tokens"), int)]
        missing = sorted({m for r in items for m in (r.get("missing") or [])})
        tasks.append({
            "task": name,
            "runs": len(items),
            "ok": ok,
            "rate": ok / len(items) if items else None,
            "avg_ms": statistics.fmean(durs) if durs else None,
            "avg_tokens": statistics.fmean(toks) if toks else None,
            "missing": missing,
            "failure": next((r.get("failure") for r in items if r.get("failure")), None),
        })

    all_ok = sum(1 for r in rows if r.get("ok"))
    durs = [r["duration_ms"] for r in rows if isinstance(r.get("duration_ms"), int)]
    toks = [r["tokens"] for r in rows if isinstance(r.get("tokens"), int)]
    return {
        "runs": len(rows),
        "ok": all_ok,
        "rate": (all_ok / len(rows)) if rows else None,
        "p50_ms": _pct(durs, 0.5),
        "p95_ms": _pct(durs, 0.95),
        "avg_tokens": statistics.fmean(toks) if toks else None,
        "total_tokens": sum(toks) if toks else None,
        "tasks": tasks,
    }


def render_markdown(summary: dict, title: str = "评测结果") -> str:
    head = (
        f"{title}：{summary['runs']} 次运行｜成功 {summary['ok']}"
        + (f"｜收敛率 {summary['rate']:.0%}" if summary["rate"] is not None else "")
        + f"｜P50 {_fmt_ms(summary['p50_ms'])}｜P95 {_fmt_ms(summary['p95_ms'])}"
        + (f"｜平均 token {summary['avg_tokens']:.0f}" if summary["avg_tokens"] else "")
    )
    lines = [head, "",
             "| 任务 | 次数 | 成功 | 收敛率 | 平均耗时 | 平均 token | 缺失产物 |",
             "|---|---|---|---|---|---|---|"]
    for t in summary["tasks"]:
        rate = f"{t['rate']:.0%}" if t["rate"] is not None else "—"
        avg_tokens = f"{t['avg_tokens']:.0f}" if t["avg_tokens"] else "—"
        missing = ", ".join(t["missing"]) or "—"
        lines.append(
            f"| {t['task']} | {t['runs']} | {t['ok']} | {rate} | "
            f"{_fmt_ms(t['avg_ms'])} | {avg_tokens} | {missing} |"
        )
    failed = [t for t in summary["tasks"] if t["rate"] is not None and t["rate"] < 1]
    if failed:
        lines += ["", "未通过明细："]
        for t in failed:
            lines.append(f"- {t['task']}：{t['failure'] or '产物校验未通过'}")
    return "\n".join(lines)