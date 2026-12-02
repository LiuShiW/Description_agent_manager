"""项目记忆测试：字段读写、按角色拼上下文、超长字段降级不崩。"""
from src.memory import FIELDS, ProjectMemory


def test_roundtrip(tmp_path):
    m = ProjectMemory(tmp_path / "memory.json")
    m.reset("做一个待办应用")
    m.set("prd", "PRD 正文")
    assert m.get("prd") == "PRD 正文"
    assert m.get("missing") == ""
    assert "做一个待办应用" in m.context_for("arch")


def test_all_fields_present_after_reset(tmp_path):
    m = ProjectMemory(tmp_path / "memory.json")
    m.reset("需求")
    for key in FIELDS:
        assert isinstance(m.get(key), str)


def test_long_field_falls_back_to_truncation(tmp_path, monkeypatch):
    # 屏蔽 RAG：模拟没有 fastembed / Milvus 的环境，必须降级而不是抛异常
    import src.rag as rag
    monkeypatch.setattr(rag, "MemoryRetriever", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("no rag")))

    m = ProjectMemory(tmp_path / "memory.json")
    m.reset("需求")
    m.set("architecture", "架构" * 7000)  # 14000 字符，超 MAX_FIELD_CHARS
    ctx = m.context_for("backend")
    assert "架构设计" in ctx
    assert "已截断" in ctx