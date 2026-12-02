"""评测基线：跑固定任务集，产出可复现的效果表。

为什么要有这个：项目里所有"效果"描述（收敛快、返工少、代码能跑）此前都是
一次性观察。评测把口径固定成——同一批任务、同一份输入、重复 N 次，只报
收敛率 / 耗时 / token / 产物是否真的落盘。

用法：
  python evals/run_evals.py --fake              # 不烧 API，验证评测链路与报告
  python evals/run_evals.py --limit 2 -r 1      # 真跑前 2 条，各 1 次
  python evals/run_evals.py                     # 全量 10 条 × 3 次
  python evals/run_evals.py --render evals/results/xxx.jsonl   # 只重算报告

每条任务在独立的临时根目录里跑（AI_TEAM_HOME 指向它，跑完删除），
所以不会污染默认项目的 workspace / memory / usage。
"""
import argparse
import asyncio
import fnmatch
import json
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for p in (str(ROOT), str(HERE)):
    if p not in sys.path:
        sys.path.insert(0, p)

from report import render_markdown, summarize_rows          # noqa: E402
from src.pipeline import run_auto, run_pipeline            # noqa: E402
from src.projects import ENV_HOME                          # noqa: E402
from src.usage import UsageTracker                          # noqa: E402

RESULTS = HERE / "results"
DEFAULT_TASKS = HERE / "tasks.json"


def load_tasks(path, limit=None):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    tasks = data.get("tasks") if isinstance(data, dict) else data
    tasks = list(tasks or [])
    return tasks[:limit] if limit else tasks


def make_ask(answers):
    """把任务预置答复当成 Leader 输入：先按序消费，用完后给安全默认值。"""
    canned = list(answers or [])
    state = {"i": 0}

    async def ask(prompt, kind):
        if state["i"] < len(canned):
            out = str(canned[state["i"]])
            state["i"] += 1
            return out
        return "y" if kind == "approve" else "按默认假设执行。"
    return ask


def list_files_under(root: Path) -> list[Path]:
    return [p for p in root.rglob("*") if p.is_file() and ".git" not in p.parts]


def check_files(root: Path, patterns) -> list[str]:
    """产物校验：按文件名或相对路径匹配（容忍 backend/ frontend/ 子目录）。"""
    files = list_files_under(root)
    names = [p.name for p in files]
    rels = [str(p.relative_to(root)).replace("\\", "/") for p in files]
    missing = []
    for pat in patterns or []:
        tail = str(pat).split("**/")[-1]
        hit = any(fnmatch.fnmatch(n, tail) for n in names) or \
            any(fnmatch.fnmatch(r, str(pat).lstrip("./")) for r in rels)
        if not hit:
            missing.append(str(pat))
    return missing


def _row(task, mode, idx, ok, missing, failure, duration_ms, usage_snap, root):
    return {
        "task": task.get("id", "?"),
        "title": task.get("title", ""),
        "mode": mode,
        "repeat": idx,
        "ok": bool(ok),
        "missing": missing,
        "failure": failure,
        "duration_ms": duration_ms,
        "tokens": usage_snap.get("total_tokens"),
        "calls": usage_snap.get("calls"),
        "files": len(list_files_under(root)),
    }


async def run_one(task, mode: str, idx: int, keep: bool = False) -> dict:
    root = Path(tempfile.mkdtemp(prefix=f"eval-{task.get('id', 'task')}-"))
    prev = os.environ.get(ENV_HOME)
    os.environ[ENV_HOME] = str(root)
    events = []
    usage = UsageTracker()

    def on_event(kind, source="", text=""):
        events.append((kind, (text or "")[:500]))

    t0 = time.monotonic()
    crash = None
    try:
        ask = make_ask(task.get("answers"))
        if mode == "auto":
            await run_auto(task["requirement"], on_event, ask, usage=usage)
        else:
            await run_pipeline(task["requirement"], on_event, ask, usage=usage)
    except Exception as e:  # 评测不因单条任务炸掉整轮
        crash = f"{type(e).__name__}: {e}"
        events.append(("error", crash))
    finally:
        duration = int((time.monotonic() - t0) * 1000)
        if prev is None:
            os.environ.pop(ENV_HOME, None)
        else:
            os.environ[ENV_HOME] = prev

    errors = [t for k, t in events if k == "error"]
    failure = crash or (errors[-1] if errors else None)
    missing = check_files(root, task.get("files"))
    ok = not errors and not missing
    row = _row(task, mode, idx, ok, missing, failure, duration, usage.snapshot(), root)
    if not keep:
        shutil.rmtree(root, ignore_errors=True)
    return row


def fake_row(task, mode: str, idx: int) -> dict:
    """--fake：不发一次 LLM 请求，只为验证评测链路与报告渲染。"""
    missing = []
    return {
        "task": task.get("id", "?"),
        "title": task.get("title", ""),
        "mode": f"{mode}-fake",
        "repeat": idx,
        "ok": True,
        "missing": missing,
        "failure": None,
        "duration_ms": 1000 + idx * 250,
        "tokens": 0,
        "calls": 0,
        "files": len(task.get("files") or []),
    }


def write_outputs(rows, mode: str, out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = time.strftime("%Y%m%d-%H%M%S")
    jsonl = out_dir / f"{stem}-{mode}.jsonl"
    with jsonl.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    summary = summarize_rows(rows)
    md = out_dir / f"{stem}-{mode}.md"
    md.write_text(render_markdown(summary, f"评测结果（mode={mode}）"), encoding="utf-8")
    return jsonl, md


def read_rows(path) -> list:
    rows = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="跑固定任务集，输出效果表")
    ap.add_argument("--tasks", default=str(DEFAULT_TASKS))
    ap.add_argument("--limit", type=int, default=0, help="只跑前 N 条任务")
    ap.add_argument("-r", "--repeat", type=int, default=3, help="每条任务重复次数")
    ap.add_argument("--mode", choices=["pipeline", "auto"], default="pipeline",
                    help="pipeline=直接走标准流程；auto=含任务分类器（多一次 LLM 调用）")
    ap.add_argument("--fake", action="store_true", help="不调用 LLM，仅验证评测链路")
    ap.add_argument("--keep", action="store_true", help="保留每条任务的临时工作目录")
    ap.add_argument("--out", default=str(RESULTS))
    ap.add_argument("--render", default="", help="只根据已有 jsonl 重算报告")
    args = ap.parse_args(argv)

    if args.render:
        rows = read_rows(args.render)
        print(render_markdown(summarize_rows(rows), "评测结果（复算）"))
        return 0

    tasks = load_tasks(args.tasks, args.limit or None)
    if not tasks:
        print(f"没有任务：{args.tasks}")
        return 2

    rows = []
    for task in tasks:
        for idx in range(max(1, args.repeat)):
            if args.fake:
                row = fake_row(task, args.mode, idx)
            else:
                row = asyncio.run(run_one(task, args.mode, idx, keep=args.keep))
            rows.append(row)
            flag = "OK " if row["ok"] else "FAIL"
            print(f"[{flag}] {row['task']} #{idx} {row['duration_ms']}ms "
                  f"tok={row['tokens']} files={row['files']}"
                  + (f" 缺失={row['missing']}" if row["missing"] else "")
                  + (f" 失败={row['failure']}" if row["failure"] else ""), flush=True)

    jsonl, md = write_outputs(rows, "fake" if args.fake else args.mode, Path(args.out))
    print()
    print(render_markdown(summarize_rows(rows), "评测结果"))
    print()
    print(f"明细：{jsonl}")
    print(f"报告：{md}")
    return 0 if all(r["ok"] for r in rows) else 1


if __name__ == "__main__":
    raise SystemExit(main())