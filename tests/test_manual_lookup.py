from pathlib import Path
import json
import subprocess
import sys

import pytest
import yaml

from zhanlu_worker.manual_cli import make_parser, read_reviewed

from .e2e.test_personal_loop import _run, _vault


@pytest.fixture
def lookup_vault(tmp_path: Path) -> Path:
    vault = _vault(tmp_path)
    notes = [
        ("topic:zz-exact", "ConcatD 布局校验", "## 排障入口\n\n检查输入形状，不要先换后端。"),
        ("topic:aa-prefix", "ConcatD 布局校验的实现", "## 设计\n\n输入校验属于准备阶段。"),
        ("topic:ab-repro", "布局异常定位", (
            "## 背景\n\n" + "背景资料。" * 100 +
            "\n\n## 诊断证据\n\n补丁在输入准备阶段新增 ConcatD 布局校验，未见回归执行记录。"
        )),
        ("topic:ac-navigation", "导航占位", (
            "<!-- knowledge-reading:start -->\n> 仅入口提示\n<!-- knowledge-reading:end -->\n\n"
            "<!-- knowledge-relations:start -->\n## 相关知识\n\n- 条目桥接\n<!-- knowledge-relations:end -->"
        )),
        ("topic:ad-long", "长正文检索", (
            "## 排查线索\n\n" + "固定场景。" * 100 + "L2Norm 选核早于绑定。"
        )),
        ("topic:ae-section", "执行阶段", "## Lumibug 诊断\n\nLumibug 先核对输入版本。"),
        ("topic:af-tpot", "TPOT 数值契约", "## 指标\n\n单 token 时长。"),
        ("topic:zz-tp", "并行 TP 策略", "## 配置\n\n根据并行度选择切分。"),
        ("topic:ime-body", "发布门禁", "## 诊断\n\nＲｏｏｆｌｉｎｅ 阶段出现 Cache 失配；先查看 callback（）。"),
    ]
    for identity, title, body in notes:
        path = vault / "knowledge" / (identity.split(":")[1] + ".md")
        record = {"id": identity, "type": "note", "status": "draft", "confidence": 0.8,
                  "sources": ["source:sha256:" + "a" * 64], "relations": [],
                  "created": "2026-12-08", "updated": "2026-12-08"}
        path.write_text("---\n" + yaml.safe_dump(record) + f"---\n\n# {title}\n\n{body}\n", encoding="utf-8")
    _run("git", "add", "knowledge", cwd=vault)
    _run("git", "commit", "-m", "Index lookup fixtures", cwd=vault)
    return vault


def search(vault: Path, query: str) -> list[dict]:
    return read_reviewed(make_parser().parse_args(["search", "--vault", str(vault), "--query", query]))["results"]


def test_search_prefers_exact_title_and_returns_matching_section(lookup_vault: Path) -> None:
    exact, prefix, body = search(lookup_vault, "ConcatD 布局校验")
    assert [r["id"] for r in (exact, prefix, body)] == ["topic:zz-exact", "topic:aa-prefix", "topic:ab-repro"]
    assert body["match"] == {"kind": "body", "section": "诊断证据"}
    assert "未见回归执行记录" in body["excerpt"]
    assert body["status"] == "draft"


@pytest.mark.parametrize("query", ["仅入口提示", "条目桥接"])
def test_search_does_not_treat_generated_navigation_as_article_content(lookup_vault: Path, query: str) -> None:
    assert search(lookup_vault, query) == []


def test_generated_block_is_excluded_with_crlf_storage(lookup_vault: Path) -> None:
    note = lookup_vault / "knowledge/ac-navigation.md"
    attributes = lookup_vault / "knowledge/.gitattributes"
    attributes.write_text("ac-navigation.md -text\n", encoding="utf-8")
    note.write_bytes(note.read_text(encoding="utf-8").replace("\n", "\r\n").encode("utf-8"))
    _run("git", "add", "knowledge", cwd=lookup_vault)
    _run("git", "commit", "-m", "Store a CRLF note without Git conversion", cwd=lookup_vault)
    assert search(lookup_vault, "条目桥接") == []


def test_excerpt_retains_late_match_on_long_line(lookup_vault: Path) -> None:
    match, = search(lookup_vault, "L2Norm")
    assert match["match"]["section"] == "排查线索"
    assert "L2Norm 选核早于绑定" in match["excerpt"]
    assert len(match["excerpt"]) <= 300


def test_search_prefers_matching_prose_over_its_section_heading(lookup_vault: Path) -> None:
    match, = search(lookup_vault, "Lumibug")
    assert match["excerpt"] == "Lumibug 先核对输入版本。"
    assert match["match"]["section"] == "Lumibug 诊断"


def test_full_width_ime_query_finds_existing_ascii_identifier(lookup_vault: Path) -> None:
    exact, *_ = search(lookup_vault, "ＣｏｎｃａｔＤ 布局校验")
    assert exact["id"] == "topic:zz-exact"


def test_mixed_width_committed_body_is_searchable(lookup_vault: Path) -> None:
    for query in ("Roofline Cache", "Roofline Ｃａｃｈｅ", "callback()"):
        match, = search(lookup_vault, query)
        assert match["id"] == "topic:ime-body"
    assert search(lookup_vault, "callback.*") == []


def test_whole_identifier_in_title_beats_embedded_substring(lookup_vault: Path) -> None:
    first, second = search(lookup_vault, "TP")
    assert [first["id"], second["id"]] == ["topic:zz-tp", "topic:af-tpot"]


def _lookup_cli(vault: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return _run(sys.executable, "-m", "zhanlu_worker", *args, "--vault", str(vault), cwd=vault)


def test_terminal_mode_does_not_change_default_json(lookup_vault: Path) -> None:
    args = ("search", "--query", "Lumibug")
    default = json.loads(_lookup_cli(lookup_vault, *args).stdout)
    assert default["results"][0]["id"] == "topic:ae-section"
    direct = _lookup_cli(lookup_vault, *args, "--format", "text").stdout
    assert "topic:ae-section" in direct and "Lumibug 先核对输入版本。" in direct
    assert "未验证" in direct or "不等于" in direct
    assert "未找到" in _lookup_cli(lookup_vault, "search", "--query", "nomatch", "--format", "text").stdout


def _source_fixture(vault: Path, folder: str) -> Path:
    path = vault / "sources" / folder / "source.md"
    path.parent.mkdir(parents=True)
    record = {
        "id": "source:sha256:" + "a" * 64, "kind": "git", "title": "Original fixed source",
        "content_sha256": "a" * 64, "ingested_at": "2026-12-08T00:00:00Z",
        "submitted_by": "test", "extractor": "git-snapshot-v1", "extraction_quality": "high",
        "data_policy": "personal",
        "git": {"repository": "example/modeling", "reference": "local:abc", "head": "b" * 40, "intent": "fix"},
    }
    path.write_text("---\n" + yaml.safe_dump(record) + "---\n\n# Evidence\n", encoding="utf-8")
    return path


def get_sources(vault: Path) -> list[dict]:
    data = _lookup_cli(vault, "get", "--id", "topic:zz-exact", "--with-sources")
    return json.loads(data.stdout)["document"]["source_details"]


def test_source_resolution_reads_same_commit_not_working_copy(lookup_vault: Path) -> None:
    source = _source_fixture(lookup_vault, "git/committed")
    _run("git", "add", "sources", cwd=lookup_vault)
    _run("git", "commit", "-m", "Add stable evidence", cwd=lookup_vault)
    source.write_text("Not the committed source", encoding="utf-8")
    details, = get_sources(lookup_vault)
    assert details["path"] == "sources/git/committed/source.md"
    assert details["git"]["head"] == "b" * 40
    assert details["title"] == "Original fixed source"
    assert details["resolution"] == "resolved"


def test_missing_and_duplicate_sources_are_explicit(lookup_vault: Path) -> None:
    assert get_sources(lookup_vault)[0]["resolution"] == "missing"
    _source_fixture(lookup_vault, "git/one")
    _source_fixture(lookup_vault, "git/two")
    _run("git", "add", "sources", cwd=lookup_vault)
    _run("git", "commit", "-m", "Add ambiguous sources", cwd=lookup_vault)
    detail, = get_sources(lookup_vault)
    assert detail["resolution"] == "ambiguous"
    assert "path" not in detail and "git" not in detail


def test_yaml_escaped_duplicate_source_is_not_silently_resolved(lookup_vault: Path) -> None:
    _source_fixture(lookup_vault, "git/one")
    escaped = _source_fixture(lookup_vault, "git/two")
    data = escaped.read_text(encoding="utf-8")
    data = data.replace("id: source:sha256:" + "a" * 64, 'id: "source:sha256:\\x61' + "a" * 63 + '"')
    escaped.write_text(data, encoding="utf-8")
    _run("git", "add", "sources", cwd=lookup_vault)
    _run("git", "commit", "-m", "Store a duplicate with an escaped YAML ID", cwd=lookup_vault)
    assert get_sources(lookup_vault)[0]["resolution"] == "ambiguous"


def test_malformed_source_never_becomes_a_confident_match(lookup_vault: Path) -> None:
    _source_fixture(lookup_vault, "git/one")
    invalid = _source_fixture(lookup_vault, "git/two")
    invalid.write_text(invalid.read_text(encoding="utf-8").replace(
        "id: ", '"id": ').replace("kind: git", "kind: corrupt"), encoding="utf-8")
    _run("git", "add", "sources", cwd=lookup_vault)
    _run("git", "commit", "-m", "Store a malformed duplicate", cwd=lookup_vault)
    assert get_sources(lookup_vault)[0]["resolution"] == "unreadable"
