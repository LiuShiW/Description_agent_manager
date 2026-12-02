# 评测基线

固定任务集 + 固定口径，只回答四个问题：**能不能收敛、多久、花多少 token、产物是否真的落盘**。

## 口径

- 任务集：`tasks.json`（10 条：后端 5 / 前端 3 / 前后端分离 2），每条带 Leader 预置答复与产物 glob。
- 每条任务跑在独立临时根目录（`AI_TEAM_HOME`），跑完删除，不污染默认项目。
- 单次判定 `ok`：无 error 事件 **且** 产物 glob 全部命中。
- 统计：收敛率（ok/runs）、P50/P95 耗时、平均 token、缺失产物、失败分类。
- 质量不靠模型自评：产物是否落盘由文件系统判定。

## 命令

```bash
python evals/run_evals.py --fake            # 不烧 API，验证链路（CI 用这个）
python evals/run_evals.py --limit 1 -r 1    # 单条试跑
python evals/run_evals.py                   # 全量 10 × 3
python evals/run_evals.py --render evals/results/<file>.jsonl   # 重算报告
```

## 首次基线（2026-12-02，deepseek-flash）

| 运行 | 任务 | 结果 | 耗时 | token | 说明 |
|---|---|---|---|---|---|
| `20261202-133401-pipeline.jsonl` | be-cli-todo ×1 | **失败** `review_rejected` | 311.4s | 1,192,760 | 评审第 3 轮实际已「通过」，但结论解析把正文标识符 `test_glued_columns_would_fail` 里的 `fail` 当成不通过 → 白跑 2 轮回退后判失败 |
| `20261202-134010-pipeline.jsonl` | be-cli-todo ×1 | **失败** `internal_error` | 119.4s | 12,519 | DeepSeek 账户余额不足（HTTP 402），失败分类与日志记录正常 |

两次运行的共同点：失败**都被正确分类并落盘**（`logs/runs/*.jsonl` 的 summary 行），不会静默卡死。

### 结论解析缺陷与修复

- 缺陷：`_verdict` 对全文做子串匹配，失败词优先。评审正文必然回述上一轮问题（「上轮 M1 不通过」）并引用测试函数名（`..._would_fail`），因此「结论通过」会被判成不通过。
- 修复：`_verdict_segment()` 只取含「结论」的行做判定，取不到才退回开头 800 字；英文判定词改为整词匹配（`\bfail\b` 不会命中 `_fail`）。
- 回归证据：`tests/fixtures/reviewer_seq85/121/139_20261202.txt` 是真实评审原文，`tests/test_pipeline.py` 断言 85→不通过、121→通过、139→通过。

### 已知成本问题（下一步）

单条 CLI 任务 37 次模型调用、输入 token 约 115 万：后端 Agent 33 次工具循环，每次都把不断变长的上下文整体重发。**成本主要来自上下文重发，不是输出。** 下一步优化方向：工具结果进上下文前做摘要/截断、`max_tool_iterations` 下调、重复读文件去重。