# AGENTS.md — 工程规约

> 本项目是「6 角色 AI 软件团队」流水线（Python + AutoGen + PySide6 + RAG）。
> 本文件是**可判定的硬规则**，不是口号。违反任何一条都会导致实际 bug。

## 硬约束（违反必出 bug）

1. **Agent name 必须 ASCII**：OpenAI 兼容接口的 `message.name` 只允许字母/数字/_/-。中文名放 `DISPLAY_NAMES`，不要进 Agent 的 name。
2. **非 OpenAI 模型必须传 `model_info`**，否则报 `model_info is required`。
3. **终止标记不进任务/交接文本**：`ARCH_DONE="交付完成"`、`QA_DONE="【全部完成】"` 只能由架构师/QA 在自身提示词里输出。任务文本或交接文本里出现字面量会立即触发终止（已踩过两次）。
4. **白名单不是唯一闸门**：`run_cmd` 先按 `&&/||/;/|` 拆段、逐段取首词查白名单，再拦危险参数（`python -c`、`node -e/-p`、`npx -c`、`find -delete/-exec`）与危险 git 子命令（`clean/checkout/reset/restore/push/gc/prune/...`）；白名单**不得**加入 `rm/del/rmdir` 等删除命令。
5. **文件工具只能落在 workspace 内**：`write_file/list_files/read_file` 统一经 `_safe_path()` 解析，相对路径挂到当前项目 workspace，绝对路径同样校验，越界返回 `[拒绝]` 而不是抛异常。
6. **命令输出必须容错解码**：Windows 下 cmd/pip/npm 输出多为 GBK，`_decode()` 按 UTF-8 → 系统编码 → GB18030 → Big5 依次尝试，禁止直接 `decode("utf-8")`（否则评审/QA 读到的是乱码）。
7. **快照不污染主线**：执行前快照用 `git stash create` + `git tag snapshot/<ts>`，不提交到当前分支；空仓库（无 HEAD）才做一次初始提交；`node_modules/` 等依赖目录必须被 workspace 的 `.gitignore` 挡住。
8. **项目类型用结构化声明**：架构师输出 `{"project_type": "backend|frontend|fullstack"}` 或中文「项目类型：xxx」。`_detect_project_type` 只把关键词当低置信度启发式兜底。
9. **并行开发写隔离子目录**：前后端并行时，后端写 `workspace/backend/`、前端写 `workspace/frontend/`，不得共写根目录（历史 bug：`run_backend()` 漏传 `parallel=True`）。
10. **评审/QA 结论必须可解析且能回退**：`_verdict`（评审）与 `_qa_verdict`（QA）**只看结论行**（`_verdict_segment` 取含「结论」的行，取不到才退回开头 800 字），失败词优先于通过词（「不通过」包含「通过」）；英文判定词必须整词匹配（`\bfail\b` 不能命中 `test_x_would_fail`）；判不出时按通过处理并打提示，避免死循环；回退轮数受 `MAX_REVIEW_ROUNDS=2` / `MAX_QA_ROUNDS=1` 约束，超限以 `review_rejected` / `qa_failed` 失败分类结束。
    > 2026-12-02 真实事故：旧实现全文子串匹配，终审正文里的 `test_glued_columns_would_fail` 命中 `fail`，把「结论：通过」判成不通过，白白跑满 2 轮回退后以 `review_rejected` 结束（311s / 119 万 token）。回归用例见 `tests/fixtures/reviewer_seq*.txt`。
11. **改 `src/` 必须跑测试**：`python -m pytest tests -q` 全绿才算完成；新增可判定逻辑要同步加测试（现有覆盖：命令白名单、路径越界、输出上限、结论解析、防循环窗口、记忆降级）。

## 约定（一致性）

- 记忆字段固定 8 个：`requirement / prd / leader_answers / architecture / backend / frontend / review / qa`。
- 长字段（>3000 字）走 RAG 检索（Milvus + embedding），短字段直接保留；检索失败降级截断，不得崩。
- **embedding 模型进程级单例**（`src/rag.py::_get_embedder`）：onnx 初始化是秒级开销，禁止每次 `context_for` 重建。
- **Milvus 客户端用完必须 close**：`MemoryRetriever.close()` 要在 `finally` 里调用，否则 Windows 锁住 `.rag_store/milvus.db`。
- **先落盘再发事件**：`memory.save()` / `store.append_run()` 要在对应 `done`/usage 事件发出之前，崩溃可恢复。
- **每次运行必须留日志**：`RunLog` 写 `logs/runs/<run_id>.jsonl`（事件流）+ `.ckpt.json`（阶段检查点），
  由 `run_pipeline` 统一创建，阶段完成调 `log.checkpoint()`；`--resume` 只复用「同需求 + 未收尾」的检查点。
- **评测隔离**：`AI_TEAM_HOME=<dir>` 时 `current_project()/current_workspace()/current_*_path()` 全部指向该目录，
  不读写 `projects.json`；`create_project/select_project` 在该模式下直接报错（评测不允许串项目）。
- DeepSeek 的 Anthropic 端点是 `/anthropic` 不是 `/v1`。

## 角色私聊自动路由（2026-10-26）

- `run_direct` 先经 `_route_instruction` 判断归属（pm/arch/backend/frontend/reviewer/qa/current）。
- 归属其他角色则**单次转交**（不递归，天然防循环），并发出 `stage` 路由事件。
- 解析失败 / 问询 / 讨论 → owner=current（保持原角色）。
- 路由判断异常时保持原角色（安全降级，不阻断私聊）。

## 群聊协作（Swarm）

- 用 AutoGen **Swarm（handoff）** 实现，不要用自由群聊循环（Selector 会空转）。
- 每个角色必须 handoff 或输出终止词（`已解决` / `@用户` / `需要用户确认`），否则流程卡死。
- 防循环两层：`LoopGuard`（交接对**滑动窗口** `window=8`、重复文本最近 6 条、工具调用按**实际调用数**累计 40）+ `MaxMessageTermination(30)`，外加各角色 `max_tool_iterations=8`。
- 交接对计数必须带窗口：评审「退回修改 → 再交评审」是正常返工，无窗口计数会把正常返工当死循环掐死。
- 群聊提示词放在 `config/agents.yaml` 的 `*_swarm` 段落，不要硬编码在代码里。
- **DeepSeek 多轮必须关闭 thinking**（`disable_thinking`），否则 reasoning_content 回传报 400。

## 禁止

- 禁止把删除类命令加入白名单。
- 禁止在任务文本里写「交付完成」「【全部完成】」字面量。
- 禁止自由群聊循环（Selector 会空转）；固定串行 SOP，只有前后端可并行。
- 禁止在 `core` 层引入 UI 依赖、在非 UI 层读 `process.env`（分层边界）。

## 关键文件

- `src/pipeline.py`：流水线、项目类型判断、前后端并行、评审/QA 回退
- `src/agents.py`：6 角色 + DISPLAY_NAMES
- `src/memory.py`：项目记忆 + RAG 检索式上下文
- `src/rag.py`：切片 + embedding（进程级单例）+ Milvus 向量检索
- `src/swarm_team.py`：群聊 Swarm + LoopGuard 防循环
- `src/tools/code_exec.py`：白名单命令 + 危险参数拦截 + 路径约束 + git 快照
- `src/runlog.py`：运行日志（JSONL）+ 阶段检查点 + 汇总表
- `evals/`：固定任务集 + 评测运行器（`python evals/run_evals.py --limit 1 -r 1`）
- `tests/`：pytest 单测（`python -m pytest tests -q`）
