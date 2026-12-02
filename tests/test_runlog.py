"""运行日志 / 检查点 / 汇总的单元测试（不触网、不调模型）。"""
import json

from src.runlog import (RunLog, find_resumable, read_records, render_markdown,
                        summarize)


def test_runlog_roundtrip(tmp_path):
    log = RunLog("pipeline", label="做一个待办工具", requirement="做个待办",
                 log_dir=tmp_path)
    log.event("stage", "", "阶段一：需求 -> PRD")
    log.checkpoint("prd", {"prd": "x", "requirement": "做个待办"})
    log.event("error", "", "[review_rejected] 评审不通过")
    log.finish(False, "review_rejected", {"total_tokens": 1200, "calls": 7}, "/tmp/ws")

    recs = read_records(log.path)
    kinds = [r["kind"] for r in recs]
    assert kinds[0] == "start"
    assert "checkpoint" in kinds
    assert kinds[-1] == "summary"
    assert [r["seq"] for r in recs] == sorted(r["seq"] for r in recs)
    assert recs[-1]["ok"] is False
    assert recs[-1]["usage"]["total_tokens"] == 1200

    s = summarize(recs)
    assert s["count"] == 1
    assert s["ok"] == 0
    assert s["rows"][0]["failure"] == "review_rejected"
    assert s["rows"][0]["tokens"] == 1200
    assert "review_rejected" in render_markdown(s)


def test_summarize_multiple_runs_and_fallback_failure(tmp_path):
    ok = RunLog("pipeline", label="A", log_dir=tmp_path, run_id="20260101-000000")
    ok.event("stage", "", "阶段六：代码评审")
    ok.finish(True, None, {"total_tokens": 100})

    bad = RunLog("pipeline", label="B", log_dir=tmp_path, run_id="20260101-000001")
    bad.event("error", "", "[internal_error] boom")

    s = summarize(read_records(ok.path) + read_records(bad.path))
    assert s["count"] == 2 and s["ok"] == 1
    rows = {r["run_id"]: r for r in s["rows"]}
    assert rows["20260101-000001"]["ok"] is False
    assert "boom" in rows["20260101-000001"]["failure"]
    assert s["p50_ms"] is not None


def test_find_resumable_skips_finished(tmp_path):
    log = RunLog("pipeline", label="C", requirement="做个记账工具", log_dir=tmp_path)
    log.checkpoint("architecture", {"requirement": "做个记账工具", "architecture": "a"})
    found = find_resumable("做个记账工具", log_dir=tmp_path)
    assert found is not None and found["stage"] == "architecture"

    # 需求不匹配 -> 不复用
    assert find_resumable("别的需求", log_dir=tmp_path) is None

    log.finish(True)
    assert find_resumable("做个记账工具", log_dir=tmp_path) is None


def test_runlog_text_is_bounded(tmp_path):
    log = RunLog("pipeline", label="D", log_dir=tmp_path)
    log.event("text", "PM", "x" * 9000)
    log.finish(True)
    recs = read_records(log.path)
    assert len(recs[1]["text"]) == 4000


def test_read_records_tolerates_broken_lines(tmp_path):
    p = tmp_path / "x.jsonl"
    p.write_text('{"kind": "stage", "run_id": "r"}\nnot-json\n\n', encoding="utf-8")
    recs = read_records(p)
    assert len(recs) == 1 and recs[0]["kind"] == "stage"
    assert read_records(tmp_path / "missing.jsonl") == []


def test_checkpoint_file_is_valid_json(tmp_path):
    log = RunLog("pipeline", label="E", requirement="r", log_dir=tmp_path)
    log.checkpoint("qa", {"qa": "通过"})
    data = json.loads(log.ckpt_path.read_text(encoding="utf-8"))
    assert data["stage"] == "qa" and data["memory"]["qa"] == "通过"