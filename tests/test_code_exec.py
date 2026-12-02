"""受控执行层测试：白名单、危险参数、路径越界、输出与规模上限。"""
import asyncio

import pytest

from src.tools import code_exec as ce


@pytest.mark.parametrize("cmd", [
    "rm -rf src",
    "del /f a.txt",
    "curl http://example.com",
    "python -c \"print(1)\"",
    "python3 -c 'x'",
    "node -e 'x'",
    "npx -c x",
    "find . -delete",
    "find . -exec rm {} \\;",
    "git clean -fdx",
    "git push origin main",
    "git reset --hard",
    "npm install && rm -rf src",
    "git status; del x.txt",
])
def test_rejects_dangerous(cmd):
    assert ce._reject_reason(cmd)


@pytest.mark.parametrize("cmd", [
    "git status",
    "python -m pytest",
    "python -m http.server --help",
    "npm install",
    "mkdir -p a/b",
    "ls -la",
])
def test_allows_safe(cmd):
    assert ce._reject_reason(cmd) is None


def test_decode_falls_back_to_locale():
    # GBK 中文按 UTF-8 解不出来，应该退到系统编码而不是变成乱码
    assert ce._decode("中文输出".encode("gbk")) == "中文输出"


def test_write_and_read_roundtrip(ws):
    assert "[已写入]" in asyncio.run(ce.write_file("a/b.txt", "hello"))
    assert (ws / "a" / "b.txt").read_text(encoding="utf-8") == "hello"
    assert asyncio.run(ce.read_file("a/b.txt")) == "hello"


def test_write_rejects_escape(ws):
    outside = ws.parent / "evil.txt"
    assert "[拒绝]" in asyncio.run(ce.write_file(str(outside), "x"))
    assert not outside.exists()


def test_read_rejects_escape(ws):
    (ws.parent / "secret.txt").write_text("s", encoding="utf-8")
    assert "[拒绝]" in asyncio.run(ce.read_file("../secret.txt"))


def test_list_rejects_escape(ws):
    assert "[拒绝]" in asyncio.run(ce.list_files(".."))


def test_list_prunes_dependency_dirs(ws):
    (ws / "src").mkdir()
    (ws / "src" / "main.py").write_text("x", encoding="utf-8")
    nm = ws / "node_modules" / "pkg"
    nm.mkdir(parents=True)
    (nm / "index.js").write_text("y", encoding="utf-8")

    out = asyncio.run(ce.list_files("")).replace("\\", "/")
    assert "src/main.py" in out
    assert "node_modules" not in out


def test_list_truncates(ws):
    for i in range(ce.MAX_LIST_ENTRIES + 20):
        (ws / f"f{i}.txt").write_text("x", encoding="utf-8")
    assert "已截断" in asyncio.run(ce.list_files(""))


def test_read_truncates(ws):
    (ws / "big.txt").write_text("a" * (ce.MAX_READ_CHARS + 100), encoding="utf-8")
    out = asyncio.run(ce.read_file("big.txt"))
    assert "已截断" in out
    assert len(out) < ce.MAX_READ_CHARS + 200


def test_read_skips_binary(ws):
    (ws / "b.bin").write_bytes(b"\x00\x01\x02")
    assert "[二进制文件]" in asyncio.run(ce.read_file("b.bin"))


def test_ensure_workspace_inits_git(ws):
    ce.ensure_workspace(ws)
    assert (ws / ".gitignore").exists()
    assert (ws / ".git").exists()
    # node_modules 被 .gitignore 挡住，不进快照
    assert "node_modules/" in (ws / ".gitignore").read_text(encoding="utf-8")


def test_run_cmd_rejects_cwd_escape(ws):
    assert "[拒绝]" in asyncio.run(ce.run_cmd("ls", cwd=str(ws.parent)))


def test_run_cmd_snapshots_before_exec(ws):
    ce.ensure_workspace(ws)
    (ws / "x.txt").write_text("1", encoding="utf-8")
    # 空仓库第一次只能做初始提交
    first = asyncio.run(ce.run_cmd("git status --short"))
    assert "[已快照]" in first
    # 有 HEAD 之后走 stash create + tag，且不污染主线历史
    (ws / "y.txt").write_text("2", encoding="utf-8")
    second = asyncio.run(ce.run_cmd("git status --short"))
    assert "snapshot/" in second
    assert "?? y.txt" in second