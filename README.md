# 一个自己写的 AI 开发团队小工具

> 6 个 Agent 按流程协作：产品经理、架构师、后端、前端、代码评审、QA。
> 本地桌面端，代码开源，自己也在用。

[![License](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/Python-3.12+-blue.svg)](https://www.python.org/)

## 为什么写这个

我一个人写项目，最烦的不是写代码，是来回切换：

先想需求，再画架构，然后前后端、评审、测试全得自己来。  
我想要的是一个固定流程：角色分工、人工审批、代码评审、QA 都不能少。

所以用 Microsoft Agent Framework 做编排、PySide6 做桌面端，拼了这么个东西。  
不是商业产品，也没有团队，就是自己用 + 开源出来。

## 现在能做什么

- 6 个角色按流程走：需求 → PRD → 架构（你审批）→ 开发 → 评审 → QA
- 自动判断：纯后端 / 纯前端 / 前后端并行
- Agent 真的读写本地文件、执行命令、跑测试，不是只给代码片段
- 项目记忆 `memory.json`、会话 `session.json`、Token 用量 `usage.json`
- **RAG 检索式上下文**（Milvus Lite；装了 fastembed 用 bge-small-zh 语义向量，否则降级关键词检索），长项目不再靠截断
- **双模式**：标准开发流程 / 群聊协作（TechLead 自动判断，自动 @ 转交）
- 多项目、独立工作目录、停止运行、会话恢复
- Markdown / 代码块渲染
- 用自己的 API Key（DeepSeek / Kimi），只付 token

## 它大概怎么跑

输入一句话，先自动判断该走哪条路，然后按对应流程推进。

```mermaid
flowchart TD
    U([你输入需求或问题]) --> C{自动判断任务类型}

    C -->|新项目 / 大需求| P1[产品经理出 PRD]
    P1 --> P2[你回答 PRD 里的问题]
    P2 --> P3[架构师出架构<br/>并声明项目类型]
    P3 --> P4{你审批架构}
    P4 -->|驳回| X1([流程结束])
    P4 -->|通过| T{项目类型}

    T -->|纯后端| BE[后端开发]
    T -->|纯前端| FE[前端开发]
    T -->|前后端| PAR[后端 ∥ 前端<br/>各写隔离子目录]

    BE --> RV[代码评审]
    FE --> RV
    PAR --> RV
    RV --> QA[QA 测试]
    QA --> D([交付])

    C -->|问题 / 小改 / 咨询| S1[架构师兼 TechLead<br/>判断该谁处理]
    S1 -->|handoff| S2[对应角色处理<br/>PM / 后端 / 前端 / 评审 / QA]
    S2 --> S3{还需要别人接手吗}
    S3 -->|需要| S1
    S3 -->|不需要| S4([已解决 / @用户 / 需要用户确认])
```

**左路：标准开发流程**

- 固定串行 SOP，评审和 QA 不会被跳过
- 架构审批是强卡点：不批准就直接结束，不会硬着头皮往下做
- 纯后端 → 评审 → QA；纯前端 → 评审 → QA
- 前后端 → 后端 ∥ 前端（两个独立子目录）→ 评审 → QA
- 并行时前端只依赖架构里的 API 契约，不等后端产出

**右路：群聊协作**

- 架构师兼 TechLead 判断归属，用结构化 handoff 把活交给对应角色，角色之间可以继续互转
- 收敛靠四道防循环：同一对 handoff 反复、handoff 总数超限、单角色重复输出、单角色工具调用超限；外面再套一个 24 条消息上限
- 终止词三种：`已解决` / `@用户` / `需要用户确认`

> CLI（`python main.py`）只走左路的标准流程，不走自动判断；桌面端才是两条路都会走的入口。

## 现在还不能做什么 / 已知问题

- **不是沙箱**：本机 `subprocess` + 命令白名单 + 危险参数拦截 + 路径约束 + Git 快照，能挡住常见误操作与提示词注入式越界（`write_file("C:\\...")`、`python -c ...`、`git clean` 都会被拒），但**不是安全隔离**，别在不可信环境跑
- **执行前快照**：每条命令前用 `git stash create` 打 tag（`snapshot/<时间戳>`，保留最近 30 个），不写进当前分支历史；误解后可 `git restore --source=snapshot/<ts> .` 回滚
- **项目类型判断**：优先读架构里的结构化声明，声明缺失才用关键词启发式兜底（会提示低置信度）
- **评审/QA 有回退**：评审不通过会带反馈回注修改（最多 2 轮），QA 失败最多修 1 轮；超限则以 `review_rejected` / `qa_failed` 结束并提示人工复核
- **UI 比较朴素**：还没做安装包、代码签名、自动更新
- **模型覆盖有限**：目前主要用 DeepSeek / Kimi 的 OpenAI 兼容接口，其他模型没充分测
- **测试清理**：Agent 在**它生成的项目**里跑完 QA 会删掉该项目的 `tests/`、`qa/`；本项目自身的 `tests/` 是单测，不会被删

## 快速开始

> 目前**没有提供现成的安装包 / Release**，两种方式：直接用源码跑，或自己打包成 exe。

### 前置条件

- Python 3.10+（开发环境是 3.12）
- Git（Agent 执行命令时会用它做快照）
- 一个 OpenAI 兼容的模型 Key（DeepSeek / Kimi）

### 方式一：源码运行（推荐）

```bash
git clone https://github.com/LiuShiW/Description_agent_manager.git
cd Description_agent_manager

python -m venv .venv
# Windows CMD:          .venv\Scripts\activate
# Windows PowerShell:   .venv\Scripts\Activate.ps1
# macOS / Linux:        source .venv/bin/activate

pip install -r requirements.txt
python app/desktop_app.py
```

首次启动会自动从 `config/models.example.yaml` 复制出 `config/models.yaml`，在「⚙ 设置」里填 API Key 就能用。

**可选：开启语义检索**

`requirements.txt` 里的 `fastembed` 是注释掉的（带 onnxruntime，体积较大）。装上会启用 bge-small-zh 语义向量；不装则自动降级成 TF-IDF 关键词检索，功能不受影响：

```bash
pip install fastembed
```

### 方式二：CLI（固定流程，不自动分流）

```bash
python main.py "做一个待办应用"
```

CLI 走的是标准开发流程，需要你在终端里回答产品经理的问题、输入 `y` 审批架构。桌面端才是自动判断「标准流程 / 群聊协作」的入口。

### 方式三：网页原型（保留，非主入口）

```bash
streamlit run app/streamlit_app.py
```

### 自己打包 Windows exe

```bash
build_exe.bat
```

脚本会自动安装 PyInstaller、备份并恢复 `workspace/` 与用户配置、清理旧的 `dist`，产物在 `dist/AI软件团队/AI软件团队.exe`（onedir，整个目录一起分发）。

打包后可以跑一次冒烟测试，退出码 0 表示能正常启动：

```bash
"dist/AI软件团队/AI软件团队.exe" --smoke-test
```

## 配置

`config/models.yaml`：

```yaml
default:
  provider: deepseek
  model: deepseek-flash          # 或 deepseek-v4-pro
  api_key: "sk-..."
  base_url: "https://api.deepseek.com/v1"
  temperature: 0.2

# 每个角色可单独配置模型 / Key / Base URL
roles:
  arch:
    model: deepseek-v4-pro
  backend:
    model: deepseek-v4-pro
    # api_key: sk-another-key
    # base_url: https://api.deepseek.com/v1
```

也可以直接用桌面端的「⚙ 设置」修改。

## 技术栈

| 层 | 选型 |
|---|---|
| 编排 | Microsoft Agent Framework（autogen-agentchat） |
| 桌面端 | PySide6（Qt） |
| 模型 | DeepSeek / Kimi（BYOK，OpenAI 兼容接口） |
| 代码执行 | 本机 subprocess + 命令白名单 + Git 快照 |
| 记忆 | 项目级 `memory.json` + `session.json` |
| 检索 | Milvus Lite（pymilvus + milvus-lite）+ bge-small-zh（fastembed） |
| 协作 | AutoGen Swarm（handoff）：群聊协作模式 |
| 用量 | 项目级 `usage.json`（只统计 token） |

## 项目结构

```
├── app/
│   ├── desktop_app.py      # 原生桌面工作台（主入口）
│   └── streamlit_app.py    # 网页原型
├── src/
│   ├── pipeline.py         # 流水线 / 项目类型判断 / 群聊协作 / 统一入口
│   ├── swarm_team.py       # Swarm 团队 + LoopGuard 防循环
│   ├── agents.py           # 6 角色定义 + handoff 目标
│   ├── memory.py           # 项目记忆与 RAG 检索式上下文
│   ├── rag.py              # 切片 + embedding + Milvus 向量检索
│   ├── projects.py         # 多项目 / 工作目录
│   ├── usage.py            # Token 统计
│   ├── runlog.py           # 运行日志（JSONL）+ 阶段检查点 + 汇总表
│   ├── models.py           # 模型客户端工厂
│   └── tools/code_exec.py  # 命令 / 文件工具
├── config/
│   ├── agents.yaml         # 6 角色提示词
│   └── models.example.yaml # 模型配置模板
├── evals/                  # 固定任务集 + 评测运行器（tasks.json / run_evals.py）
├── logs/runs/              # 运行日志与检查点（不入库）
├── tests/                  # pytest 单测（白名单 / 路径 / 结论解析 / 防循环 / 日志）
├── AGENTS.md               # 工程规约（可判定硬规则）
├── workspace/              # 运行时产出（不入库）
├── build_exe.bat           # 一键打包（自动备份/恢复）
└── scripts/build_exe.py
```

## 运行日志与续跑

每次运行都会在 `logs/runs/` 留两样东西：

- `<run_id>.jsonl`：完整事件流（阶段、模型输出、工具调用、工具结果、usage、错误），最后一行是 `summary`（成功与否、失败分类、耗时、token）。崩溃只会丢最后一行。
- `<run_id>.ckpt.json`：阶段级检查点，含当时的项目记忆快照。每完成一个阶段写一次。

断点续跑只复用「同一需求 + 没有 summary」的最新检查点：

```bash
python main.py --resume "之前那条需求原文"
```

> 续跑跳过的是已有产出的阶段（PRD / 架构 / 开发 / 评审通过 / QA 通过）。评审没通过、QA 没通过的阶段不会被跳过——那正是需要重跑的部分。

## 效果基线与评测

这个项目里所有"效果"描述都应该能复现。`evals/` 是一套固定任务集（10 条，覆盖纯后端 / 纯前端 / 前后端分离），同一份输入重复 N 次，只报四个数：**收敛率、平均耗时、平均 token、产物是否真的落盘**。

```bash
python evals/run_evals.py --fake          # 不烧 API，验证评测链路与报告渲染
python evals/run_evals.py --limit 2 -r 1  # 真跑前 2 条，各 1 次（约几毛钱）
python evals/run_evals.py                 # 全量 10 条 × 3 次
python evals/run_evals.py --render evals/results/xxx.jsonl  # 只重算报告
```

每条任务在独立临时根目录（`AI_TEAM_HOME`）里跑，跑完删除，不污染默认项目的 workspace / memory / usage。结果写到 `evals/results/<时间戳>-<mode>.jsonl|.md`。

改评测口径（任务、校验规则、统计方式）时同步改 `evals/tasks.json` 与 `evals/report.py`，并跑 `tests/test_eval_report.py`——口径变了却不改测试，数字就又会变成"一次性观察"。

## 开发与测试

```bash
python -m pytest tests -q      # 63 个用例：命令白名单、路径越界、输出上限、结论解析、防循环窗口、记忆降级、运行日志与检查点、评测口径
python -m compileall -q src app main.py evals
```

改动 `src/` 之后这两条都要绿。新增「可判定」的逻辑（白名单、结论解析、上限、终止条件）时同步补测试——这几处正是最容易写着写着就偏离文档的地方。

## License

[Apache-2.0](LICENSE)。第三方组件许可见 [NOTICE](NOTICE)。

## 反馈

有问题直接提 Issue，或者到仓库主页看最新进度：

https://github.com/LiuShiW/Description_agent_manager
