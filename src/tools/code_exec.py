"""受控代码执行与文件查看工具。

- run_cmd：白名单 + 危险参数拦截 + 执行前 git 快照（不污染提交历史）
- write_file：把文本内容写入 workspace（越界路径直接拒绝）
- list_files / read_file：只读查看 workspace（限深、限量、限大小）
所有异常都被捕获并作为文本返回，绝不抛异常打断 Agent 会话。

安全边界（务必与 AGENTS.md 保持一致）：
1. 文件工具只能落在当前项目 workspace 内，绝对路径同样受约束。
2. 白名单只看首词是不够的：`python -c` / `node -e` / `git clean` 可绕过，
   因此再加一层「危险参数」拦截。
3. 这里仍然不是沙箱：run_cmd 走本机 shell。真正的隔离要靠容器/WSL。
"""
import datetime
import locale
import os
import re
import shlex
import subprocess
from pathlib import Path

from autogen_core.tools import FunctionTool

from ..projects import current_workspace

# 开发常用命令白名单。故意不含 rm/del/rmdir 等删除类命令。
WHITELIST = {
    "git", "python", "python3", "node", "npm", "npx", "pip", "pytest",
    "pwd", "ls", "dir", "cd", "echo", "cat", "type", "find", "grep",
    "head", "tail", "wc", "mkdir", "touch", "cp", "copy", "mv", "move",
}

# 首词合法但参数可以执行任意代码 / 删除文件的组合，单独拦。
_DENY_ARGS = {
    "python": {"-c"},
    "python3": {"-c"},
    "node": {"-e", "--eval", "-p", "--print"},
    "npx": {"-c", "--call"},
    "find": {"-delete", "-exec", "-execdir", "-ok"},
}
# 会丢工作区内容或改远端历史的 git 子命令。
_GIT_DENY = {"clean", "checkout", "reset", "restore", "push",
             "filter-branch", "update-ref", "gc", "prune"}

# 依赖 / 构建目录：list_files 跳过，workspace 的 .gitignore 也忽略。
IGNORED_DIRS = {
    ".git", "node_modules", ".venv", "venv", "env", "dist", "build",
    "__pycache__", ".next", ".nuxt", ".cache", ".pytest_cache",
    ".mypy_cache", ".ruff_cache", "coverage", "target", ".idea", ".vscode",
}

MAX_READ_CHARS = 200_000
MAX_LIST_ENTRIES = 300
MAX_LIST_DEPTH = 3

_SPLIT = re.compile(r"(&&|\|\||[;|])")

_GITIGNORE = """# 由 ai-dev-team 自动生成：依赖与构建产物不进快照
node_modules/
.venv/
venv/
env/
dist/
build/
__pycache__/
*.py[cod]
.next/
.nuxt/
.cache/
.pytest_cache/
.mypy_cache/
.ruff_cache/
coverage/
*.log
.rag_store/
.DS_Store
Thumbs.db
"""


def hidden_subprocess_kwargs() -> dict:
    """Windows 下隐藏子进程控制台窗口（打包成 GUI 程序时避免黑窗闪出）。"""
    if os.name != "nt":
        return {}
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = subprocess.SW_HIDE
    return {"creationflags": 0x08000000, "startupinfo": si}  # CREATE_NO_WINDOW


def _run(*args, **kwargs):
    for k, v in hidden_subprocess_kwargs().items():
        kwargs.setdefault(k, v)
    return subprocess.run(*args, **kwargs)


def _decode(raw: bytes) -> str:
    """按 UTF-8 → 系统编码 → GB18030 → Big5 的顺序解码（Windows cmd 通常是 GBK）。

    不能只依赖 locale.getpreferredencoding()：设了 PYTHONUTF8=1 之后它返回 utf-8，
    GBK 输出会一路解不出来变成乱码。中文编码必须显式列进来。
    """
    if not raw:
        return ""
    encs = ["utf-8"]
    pref = locale.getpreferredencoding(False)
    if pref and pref.lower() not in ("utf-8", "utf8", "cp65001"):
        encs.append(pref)
    encs += ["gb18030", "big5"]
    for enc in encs:
        try:
            return raw.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return raw.decode("utf-8", "replace")


def _segments(command: str) -> list[str]:
    out = []
    for seg in _SPLIT.split(command or ""):
        seg = seg.strip()
        if not seg or seg in ("&&", "||", ";", "|"):
            continue
        out.append(seg)
    return out


def _argv(seg: str) -> list[str]:
    try:
        parts = shlex.split(seg, posix=False)
    except ValueError:
        parts = seg.split()
    return [p.strip('"\'') for p in parts]


def _check_segment(argv: list[str]) -> str | None:
    """单个命令段：首词必须在白名单，且不得命中危险参数。"""
    if not argv:
        return "空命令"
    head = argv[0]
    exe = Path(head).stem.lower() if head.lower().endswith(".exe") else head.lower()
    if exe not in WHITELIST and head.lower() not in WHITELIST:
        return (f"[拒绝] 命令不在白名单: {head}\n"
                f"白名单: {sorted(WHITELIST)}")
    deny = _DENY_ARGS.get(exe) or _DENY_ARGS.get(head.lower())
    if deny:
        for tok in argv[1:]:
            if tok.lower() in deny:
                return f"[拒绝] {exe} 的参数 {tok} 可绕过白名单执行任意代码"
    if exe == "git" and len(argv) > 1 and argv[1].lower() in _GIT_DENY:
        return f"[拒绝] git {argv[1]} 会破坏工作区或远端历史，已禁用"
    return None


def _reject_reason(command: str) -> str | None:
    segs = _segments(command)
    if not segs:
        return "空命令"
    for seg in segs:
        reason = _check_segment(_argv(seg))
        if reason:
            return reason
    return None


def ensure_workspace(cwd: Path) -> str:
    """确保目录存在、有 .gitignore、是 git 仓库；返回绝对路径。"""
    cwd = Path(cwd)
    cwd.mkdir(parents=True, exist_ok=True)
    gi = cwd / ".gitignore"
    if not gi.exists():
        try:
            gi.write_text(_GITIGNORE, encoding="utf-8")
        except OSError:
            pass
    if not (cwd / ".git").exists():
        _run(["git", "init"], cwd=str(cwd), capture_output=True, timeout=30)
        # 快照 commit 需要身份；只在本地仓库生效，不改全局配置
        _run(["git", "-C", str(cwd), "config", "user.name", "ai-dev-team"],
             capture_output=True, timeout=30)
        _run(["git", "-C", str(cwd), "config", "user.email", "bot@local"],
             capture_output=True, timeout=30)
    return str(cwd)


def _safe_path(p: str) -> Path:
    """把相对路径解析到 workspace，并拒绝任何越界（含绝对路径）。"""
    base = current_workspace().resolve()
    raw = Path(p) if (p or "").strip() else base
    cand = raw if raw.is_absolute() else (base / raw)
    try:
        cand = cand.resolve()
    except OSError:
        cand = Path(os.path.abspath(str(cand)))
    if cand != base and base not in cand.parents:
        raise PermissionError(f"路径越界：{cand} 不在 workspace ({base}) 内")
    return cand


def _prune_tags(cwd: str, keep: int = 30):
    """快照 tag 只保留最近 keep 个，避免 refs 无限增长。"""
    try:
        p = _run(["git", "-C", cwd, "tag", "-l", "snapshot/*"],
                 capture_output=True, timeout=30, text=True)
        tags = sorted((p.stdout or "").split())
        for old in tags[:-keep] if len(tags) > keep else []:
            _run(["git", "-C", cwd, "tag", "-d", old],
                 capture_output=True, timeout=30)
    except Exception:
        pass


def _has_head(cwd: str) -> bool:
    """仓库里是否已有第一个 commit（空仓库没有 HEAD，stash create 会直接失败）。"""
    p = _run(["git", "-C", cwd, "rev-parse", "--verify", "HEAD"],
             capture_output=True, timeout=30)
    return p.returncode == 0


def _snapshot(cwd: str) -> str:
    """执行前快照：stash create 生成 commit 对象 + tag 引用，不污染主线历史。"""
    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]
    try:
        if not _has_head(cwd):
            _run(["git", "-C", cwd, "add", "-A"], capture_output=True, timeout=30)
            c = _run(["git", "-C", cwd, "commit", "-q", "-m", f"初始快照 {ts}"],
                     capture_output=True, timeout=30)
            if c.returncode == 0:
                return f"[已快照] 初始提交（回滚：git -C . reset --hard HEAD~1）\n"
            return f"[快照跳过] {_decode(c.stderr or b'').strip()[:200]}\n"

        _run(["git", "-C", cwd, "add", "-A"], capture_output=True, timeout=30)
        diff = _run(["git", "-C", cwd, "diff", "--cached", "--quiet"],
                    capture_output=True, timeout=30)
        if diff.returncode == 0:
            return "[快照] 无改动，跳过\n"

        created = _run(["git", "-C", cwd, "stash", "create"],
                       capture_output=True, timeout=30)
        sha = _decode(created.stdout or b"").strip()
        _run(["git", "-C", cwd, "reset", "-q"], capture_output=True, timeout=30)
        if sha:
            _run(["git", "-C", cwd, "tag", "-f", f"snapshot/{ts}", sha],
                 capture_output=True, timeout=30)
            _prune_tags(cwd)
            return f"[已快照] snapshot/{ts}（回滚：git -C . restore --source=snapshot/{ts} .）\n"
        return "[快照跳过] stash create 未返回 commit（可能无改动或仓库异常）\n"
    except Exception as e:
        return f"[快照跳过] {e}\n"


def _kill_tree(pid: int):
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)],
                       capture_output=True, **hidden_subprocess_kwargs())
    else:
        try:
            os.killpg(os.getpgid(pid), 9)
        except Exception:
            pass


async def run_cmd(command: str, cwd: str = "") -> str:
    reason = _reject_reason(command)
    if reason:
        return reason
    try:
        target = ensure_workspace(_safe_path(cwd))
    except PermissionError as e:
        return f"[拒绝] {e}"

    out = _snapshot(target)
    popen_kwargs = dict(hidden_subprocess_kwargs())
    if os.name != "nt":
        popen_kwargs["start_new_session"] = True
    try:
        p = subprocess.Popen(command, shell=True, cwd=target,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             **popen_kwargs)
    except Exception as e:
        return out + f"[错误] {e}"
    timed_out = False
    try:
        raw_out, raw_err = p.communicate(timeout=120)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_tree(p.pid)
        try:
            raw_out, raw_err = p.communicate(timeout=10)
        except Exception:
            raw_out, raw_err = b"", b""
    body = _decode(raw_out) + _decode(raw_err)
    if timed_out:
        body += "\n[超时] 命令超过 120 秒，已终止进程树"
    if p.returncode not in (0, None) and not timed_out:
        body += f"\n[退出码] {p.returncode}"
    return out + body


async def write_file(path: str, content: str) -> str:
    try:
        p = _safe_path(path)
    except PermissionError as e:
        return f"[拒绝] {e}"
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return f"[已写入] {p}（{len(content)} 字符）"
    except Exception as e:
        return f"[写入失败] {e}"


async def list_files(path: str = "") -> str:
    try:
        p = _safe_path(path)
    except PermissionError as e:
        return f"[拒绝] {e}"
    if not p.exists():
        return f"[不存在] {p}"
    if not p.is_dir():
        return str(p)

    base_depth = len(p.parts)
    items: list[str] = []
    truncated = False
    for root, dirs, files in os.walk(p):
        rootp = Path(root)
        depth = len(rootp.parts) - base_depth
        dirs[:] = sorted(d for d in dirs if d not in IGNORED_DIRS)
        if depth >= MAX_LIST_DEPTH:
            dirs[:] = []
        for f in sorted(files):
            if len(items) >= MAX_LIST_ENTRIES:
                truncated = True
                break
            items.append(str((rootp / f).relative_to(p)))
        if truncated:
            break

    text = "\n".join(items) or "[空目录]"
    if truncated:
        text += f"\n…（已截断：仅显示前 {MAX_LIST_ENTRIES} 项；用 list_files 指定子目录继续查看）"
    return text


async def read_file(path: str) -> str:
    try:
        p = _safe_path(path)
    except PermissionError as e:
        return f"[拒绝] {e}"
    if not p.exists() or p.is_dir():
        return f"[无法读取] {p}"
    try:
        raw = p.read_bytes()
    except Exception as e:
        return f"[错误] {e}"
    if b"\x00" in raw[:4096]:
        return f"[二进制文件] {p}（{len(raw)} 字节），已跳过"
    text = _decode(raw)
    if len(text) > MAX_READ_CHARS:
        text = text[:MAX_READ_CHARS] + (
            f"\n…（已截断：仅显示前 {MAX_READ_CHARS} 字符，原长 {len(text)}）")
    return text


code_tool = FunctionTool(
    run_cmd,
    name="run_cmd",
    description="在 workspace 执行白名单命令(git/python/npm/node/pytest/pip等)，"
                "拦截 -c/-e/git clean 等绕过写法，执行前自动 git 快照",
)
write_file_tool = FunctionTool(
    write_file,
    name="write_file",
    description="把文本内容写入 workspace 下的文件（覆盖写，path 相对 workspace，越界拒绝）",
)
list_files_tool = FunctionTool(
    list_files,
    name="list_files",
    description=f"列出 workspace 下的文件（跳过依赖目录，最多 {MAX_LIST_DEPTH} 层 / "
                f"{MAX_LIST_ENTRIES} 项）",
)
read_file_tool = FunctionTool(
    read_file,
    name="read_file",
    description=f"读取 workspace 下的文本文件（超过 {MAX_READ_CHARS} 字符会截断，二进制跳过）",
)
