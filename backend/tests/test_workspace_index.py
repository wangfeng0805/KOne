"""本地索引只操作临时资料，不能触达业务库或用户目录。"""
import json

import pytest
from docx import Document
from openpyxl import Workbook

from runner import workspace_index as wi


@pytest.fixture
def folders(tmp_path):
    pm = tmp_path / "产品资料"
    dev = tmp_path / "研发方案"
    pm.mkdir()
    dev.mkdir()
    return tmp_path / "索引", pm, dev


def test_multiple_folders_local_memory_and_revocation(folders):
    cache, pm, dev = folders
    (pm / "退款.md").write_text("版本 3.1\n订单退款后，退回优惠券。")
    (dev / "Refund.java").write_text("// 订单退款逻辑\nclass Refund {}")
    index = wi.Index(cache, "site/pm/订单管理")
    root = index.add(pm)["roots"][0]["id"]
    assert index.add(pm)["count"] == 1
    state = index.add(dev)
    assert state["count"] == 2 and not state["changes"]
    assert index.scan()["parsed"] == 0
    found = index.search("帮我查一下订单退款逻辑")["results"]
    assert {it["path"] for it in found} == {"退款.md", "Refund.java"}
    assert all(it["version"] and it["locator"] and it["text"] for it in found)
    assert str(pm) not in json.dumps([state, found], ensure_ascii=False)
    resumed = wi.Index(cache, "site/pm/订单管理")
    assert resumed.status()["last_query"] == "帮我查一下订单退款逻辑"
    assert resumed.search("Refund.java")["results"][0]["path"] == "Refund.java"
    assert "优惠券" in resumed.read(root, "退款.md")["text"]
    assert not resumed.search("自动续期")["results"]
    for scope in ("site/qa/订单管理", "site/pm/会员管理", "other/pm/订单管理"):
        other = wi.Index(cache, scope)
        assert not other.status()["roots"]
        assert not other.status()["last_query"]
        assert not other.search("退款")["results"]
        with pytest.raises(ValueError):
            other.read(root, "退款.md")
        with pytest.raises(ValueError):
            other.remove(root)
    status = resumed.remove(root)
    assert status["count"] == 1 and not status["last_query"]
    assert not index.search("优惠券")["results"]
    assert (pm / "退款.md").exists()
    with pytest.raises(ValueError):
        index.read(root, "退款.md")


def test_incremental_change_citations_and_expiry(folders):
    cache, pm, _ = folders
    doc = pm / "规则.txt"
    doc.write_text("订单\n退款时退回优惠券")
    (pm / "不变.sql").write_text("SELECT 1")
    index = wi.Index(cache, "site/pm/订单管理")
    root = index.add(pm)["roots"][0]["id"]
    old = index.read(root, doc.name)["version"]
    doc.write_text("订单\n退款时保留优惠券")
    state = index.scan()
    assert state["parsed"] == 1
    change, = state["changes"]
    assert change["kind"] == "modified" and change["previous_version"] == old
    assert change["version"] != old and change["terms"]
    assert "退回" in change["before"] and "保留" in change["after"]
    with pytest.raises(ValueError, match="更新"):
        index.read(root, doc.name, old)
    assert index.scan()["parsed"] == 0 and index.status()["changes"]
    assert not index.ack()["changes"]
    (pm / "新用例.csv").write_text("步骤,预期\n退票,返回现金")
    assert index.scan()["changes"][0]["kind"] == "added"
    doc.unlink()
    assert not index.search("优惠券")["results"]
    removed = next(it for it in index.status()["changes"] if it["kind"] == "deleted")
    assert not removed["before"] and not removed["after"] and not removed["terms"]
    with pytest.raises(ValueError):
        index.read(root, doc.name)
    assert not index.remove(root)["changes"]


def test_link_traversal_secret_and_replacement_are_denied(folders):
    cache, pm, dev = folders
    outside = dev / "秘密.md"
    outside.write_text("外部私有")
    (pm / "凭据.md").symlink_to(outside)
    (pm / "hard.txt").hardlink_to(outside)
    (pm / "link").symlink_to(dev, target_is_directory=True)
    for name in [".env", ".secret.md", "credentials.json", "id_rsa", "token.txt", "production.pem"]:
        (pm / name).write_text("私有密钥")
    (pm / "a.md").write_text("普通文本")
    index = wi.Index(cache, "scope")
    with pytest.raises(ValueError):
        index.add(pm / "link")
    state = index.add(pm)
    assert state["count"] == 1
    root = state["roots"][0]["id"]
    for path in ("../研发方案/秘密.md", str(outside), "link/秘密.md", "凭据.md", "hard.txt", ".env"):
        with pytest.raises(ValueError):
            index.read(root, path)
    assert not index.search("私有")["results"]
    (pm / "a.md").unlink()
    (pm / "a.md").symlink_to(outside)
    with pytest.raises(ValueError):
        index.read(root, "a.md")
    pm.rename(pm.with_name("已移动"))
    pm.mkdir()
    (pm / "new.md").write_text("目录已替换")
    assert not index.search("目录已替换")["results"]
    assert index.status()["roots"][0]["offline"]


def test_formatted_document_citations_and_limits(folders, monkeypatch):
    cache, pm, _ = folders
    doc = Document()
    doc.add_paragraph("需求背景")
    doc.add_table(rows=1, cols=1).cell(0, 0).text = "线下核销"
    doc.save(pm / "规则.docx")
    book = Workbook()
    book.active.title = "回归表"
    book.active.append(["步骤", "结果"])
    book.active.append(["查询订单", "退款笔数"])
    book.save(pm / "用例.xlsx")
    (pm / "损坏.pdf").write_bytes(b"not a pdf")
    (pm / "binary.txt").write_bytes(b"\x00\x00")
    (pm / "超大.txt").write_bytes(b"z" * 250_000)
    monkeypatch.setattr(wi, "MAX_BYTES", 200_000)
    index = wi.Index(cache, "qa")
    state = index.add(pm)
    assert state["count"] == 2 and state["skipped"] >= 3
    result = index.search("退款笔数")["results"][0]
    assert result["path"] == "用例.xlsx" and "回归表" in result["locator"] and "2" in result["locator"]
    assert index.search("线下核销")["results"][0]["path"] == "规则.docx"


def test_binary_secret_rejection_is_cached_and_reversed_on_edit(folders, monkeypatch):
    cache, pm, _ = folders
    index = wi.Index(cache, "scope")
    source = pm / "配置.txt"
    source.write_text("password='do-not-read-this'")
    calls = []
    original = wi._extract

    def count_extract(data, ext):
        calls.append(ext)
        return original(data, ext)

    monkeypatch.setattr(wi, "_extract", count_extract)
    assert index.add(pm)["count"] == 0
    assert index.scan()["skipped"] == 1
    assert not index.search("password")["results"]
    assert calls == ["txt"]
    source.write_text("订单核销")
    found, = index.search("核销")["results"]
    source.touch()
    assert index.scan()["parsed"] == 0
    assert calls == ["txt", "txt"]
    source.write_text("password='another-secret'")
    with pytest.raises(ValueError):
        index.read(found["root_id"], found["path"])
    assert calls == ["txt", "txt", "txt"]
    assert not index.search("核销")["results"]


def test_pdf_and_nested_filename_only_query(folders):
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    cache, pm, _ = folders
    nested = pm / "旧版本"
    nested.mkdir()
    summary = nested / "Refund.pdf"
    writer = PdfWriter()
    page = writer.add_blank_page(width=200, height=100)
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"),
                             NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica")})
    page[NameObject("/Resources")] = DictionaryObject({
        NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
    stream = DecodedStreamObject()
    stream.set_data(b"BT /F1 10 Tf 1 30 Td (Order cancellation) Tj ET")
    page[NameObject("/Contents")] = stream
    writer.write(summary)
    index = wi.Index(cache, "scope")
    index.add(pm)
    found, = index.search("cancellation")["results"]
    assert found["locator"] == "第1页"
    assert found["path"] == "旧版本/Refund.pdf"
    assert index.search("旧版本")["results"][0]["path"] == found["path"]
    with pytest.raises(ValueError, match="包含"):
        index.add(nested)


def test_read_changes_when_capped_and_revoked(folders, monkeypatch):
    cache, pm, _ = folders
    monkeypatch.setattr(wi, "MAX_CHARS", 90)
    index = wi.Index(cache, "scope")
    source = pm / "README.md"
    source.write_text("退款" * 60)
    rid = index.add(pm)["roots"][0]["id"]
    file = index.read(rid, source.name)
    assert file["truncated"] and len(file["text"]) == 90
    source.chmod(0)
    assert not index.search("退款")["results"]
    source.chmod(0o600)
    assert index.scan()["count"] == 1
    index.remove(rid)
    assert b"\xe9\x80\x80\xe6\xac\xbe" not in index.db_path.read_bytes()


def test_recent_queries_reset_by_scope_and_explicit_forget(folders):
    cache, pm, _ = folders
    (pm / "read.txt").write_text("退款")
    index = wi.Index(cache, "scope")
    rid = index.add(pm)["roots"][0]["id"]
    for query in ["一", "二", "三", "四", "五", "六", "三", "  "]:
        index.search(query)
    same = wi.Index(cache, "scope")
    assert same.status()["history"] == ["三", "六", "五", "四", "二"]
    assert same.status()["last_query"] == "三"
    assert not wi.Index(cache, "dev").status()["history"]
    assert not same.forget()["last_query"]
    assert not index.status()["history"]
    index.search("退款")
    assert not index.remove(rid)["history"]


def test_ack_only_visible_rows_and_reject_stale(folders):
    cache, pm, _ = folders
    index = wi.Index(cache, "scope")
    index.add(pm)
    (pm / "order.md").write_text("一")
    original = index.scan()["changes_key"]
    (pm / "order.md").write_text("二")
    with pytest.raises(ValueError, match="新变化"):
        index.ack(original)
    assert index.status()["change_count"] == 1
    for i in range(100):
        (pm / f"doc-{i}.md").write_text("退款")
    state = index.scan()
    assert len(state["changes"]) == 100 and state["change_count"] == 101
    remaining = index.ack(state["changes_key"])
    assert remaining["change_count"] == 1
    assert remaining["changes"][0]["path"] == "order.md"
    assert not index.ack(remaining["changes_key"])["changes"]


def test_private_index_inside_user_selected_folder_cannot_be_searched(folders):
    _, pm, _ = folders
    cache = pm / "store"
    cache.mkdir()
    (cache / "private.txt").write_text("其他资料")
    index = wi.Index(cache, "scope")
    assert index.add(pm)["count"] == 0
    assert not index.search("其他资料")["results"]
    with pytest.raises(ValueError):
        wi.Index(cache, "other").add(cache)


def test_version_pinned_files_are_scoped_and_boost_only_matches(folders):
    cache, pm, _ = folders
    for file in ("a.txt", "b.txt"):
        (pm / file).write_text("退款")
    (pm / "z.txt").write_text("积分")
    index = wi.Index(cache, "scope")
    root = index.add(pm)["roots"][0]["id"]
    row = index.read(root, "b.txt")
    assert index.search("退款")["results"][0]["path"] == "a.txt"
    with pytest.raises(ValueError):
        index.pin(root, row["path"], "")
    state = index.pin(root, row["path"], row["version"])
    assert state["pins"] == [{k: row[k] for k in ("root_id", "root", "path", "version")}]
    same = wi.Index(cache, "scope")
    assert same.search("退款")["results"][0]["path"] == "b.txt"
    assert [item["path"] for item in same.search("积分")["results"]] == ["z.txt"]
    other = wi.Index(cache, "different")
    assert not other.status()["pins"]
    with pytest.raises(ValueError):
        other.pin(root, row["path"], row["version"])
    with pytest.raises(ValueError):
        other.unpin(root, row["path"])
    (pm / "b.txt").write_text("退款新规则")
    with pytest.raises(ValueError, match="更新"):
        index.pin(root, row["path"], row["version"])
    current, = index.status()["pins"]
    assert current["version"] != row["version"]
    assert not same.unpin(root, row["path"])["pins"]
    assert index.search("退款")["results"][0]["path"] == "a.txt"


def test_pin_limit_unreadable_deleted_and_revoked(folders):
    cache, pm, _ = folders
    for n in range(6):
        (pm / f"{n}.md").write_text("汇总")
    index = wi.Index(cache, "scope")
    rid = index.add(pm)["roots"][0]["id"]
    version = index.read(rid, "0.md")["version"]
    for n in range(5):
        index.pin(rid, f"{n}.md", version)
    state = index.pin(rid, "0.md", version)
    assert len(state["pins"]) == 5 and state["pins"][0]["path"] == "0.md"
    with pytest.raises(ValueError, match="5"):
        index.pin(rid, "5.md", version)
    (pm / "0.md").unlink()
    (pm / "1.md").chmod(0)
    assert {it["path"] for it in index.scan()["pins"]} == {"2.md", "3.md", "4.md"}
    assert not index.remove(rid)["pins"]


def test_related_files_use_local_cached_keywords_only(folders, monkeypatch):
    cache, pm, dev = folders
    (pm / "PRD.md").write_text("只允许原路退回")
    for n in range(8):
        (dev / f"check{n}.txt").write_text("退款退回优惠券逻辑")
    (dev / "退款逻辑.java").write_text("核对退款退回优惠券")
    (dev / "other.md").write_text("无关资料")
    index = wi.Index(cache, "scope")
    index.add(pm)
    second = index.add(dev)
    assert not second["related"]
    (pm / "PRD.md").write_text("部分退款退回优惠券")
    result = index.scan()
    assert result["parsed"] == 1 and len(result["related"]) == 6
    for item in result["related"]:
        assert item["root"] == dev.name and item["path"] != "other.md"
        assert "退款" in item["reason"] and "text" not in item
        assert index.read(item["root_id"], item["path"], item["version"])
    assert not wi.Index(cache, "outside").status()["related"]
    monkeypatch.setattr(wi, "_extract", lambda *_: pytest.fail("unchanged file re-parsed"))
    assert wi.Index(cache, "scope").scan()["related"] == result["related"]
    assert not index.ack(result["changes_key"])["related"]
    (pm / "PRD.md").unlink()
    assert not index.scan()["related"]


def test_validate_batch_checks_all_citations_in_one_refresh(folders, monkeypatch):
    cache, pm, _ = folders
    (pm / "one.txt").write_text("1")
    (pm / "two.txt").write_text("2")
    index = wi.Index(cache, "owner")
    index.add(pm)
    rows = [{k: item[k] for k in ("root_id", "path", "version")} for item in index.search("")["results"]]
    calls = []
    refresh = index._refresh

    def track(db, initial=None):
        calls.append(1)
        return refresh(db, initial)

    monkeypatch.setattr(index, "_refresh", track)
    assert index.validate(rows) == {"valid": True}
    assert len(calls) == 1
    for bad in ([], rows*3, [dict(rows[0], version="")], [dict(rows[0], text="extra")], [None]):
        with pytest.raises(ValueError):
            index.validate(bad)
    with pytest.raises(ValueError):
        wi.Index(cache, "dev").validate(rows)
    (pm / "two.txt").write_text("edited")
    with pytest.raises(ValueError, match="文件已更新"):
        index.validate(rows)
    assert index.status()["changes"][0]["kind"] == "modified"


def test_picker_identity_must_match_on_add(folders):
    cache, pm, _ = folders
    info = pm.stat()
    index = wi.Index(cache, "scope")
    pm.rename(pm.with_name("old"))
    pm.mkdir()
    with pytest.raises(ValueError):
        index.add(pm, expected_identity=(info.st_dev, info.st_ino))
    assert not index.status()["roots"]
    actual = pm.stat()
    assert index.add(pm, (actual.st_dev, actual.st_ino))["roots"]


def test_distinct_relative_citations_for_same_folder_name(folders):
    cache, pm, dev = folders
    index = wi.Index(cache, "scope")
    for parent in (pm, dev):
        (parent / "docs").mkdir()
        (parent / "docs" / "same.txt").write_text("摘要")
        index.add(parent / "docs")
    assert {row["root"] for row in index.search("摘要")["results"]} == {"docs", "docs (2)"}


def test_individual_file_grants_are_not_folder_grants(folders, monkeypatch):
    cache, pm, dev = folders
    first, second = pm / "次卡规则.md", pm / "转赠.txt"
    first.write_text("次卡每次核销扣减一次")
    second.write_text("转赠后有效期不变")
    (pm / "未选择.md").write_text("同目录的个人文件")
    (dev / "设计.md").write_text("核销需记录流水")
    index = wi.Index(cache, "personal/会员卡相关")
    with monkeypatch.context() as patch:
        patch.setattr(wi.os, "scandir", lambda *_: pytest.fail("单文件授权不得枚举目录"))
        state = index.add_files([first, second, first])
    assert state["count"] == 2 and len(state["roots"]) == 2 and not state["changes"]
    assert {r["kind"] for r in state["roots"]} == {"file"}
    assert str(pm) not in json.dumps(state, ensure_ascii=False)
    assert index.add_files([first])["count"] == 2
    state = index.add(dev)
    assert state["roots"][-1]["kind"] == "folder" and state["count"] == 3
    with pytest.raises(ValueError, match="包含"):
        index.add(pm)
    with pytest.raises(ValueError, match="包含"):
        index.add_files([dev / "设计.md"])
    resumed = wi.Index(cache, "personal/会员卡相关")
    assert not resumed.search("同目录")["results"]
    assert {r["path"] for r in resumed.search("次卡核销有什么规则？")["results"]} == {"次卡规则.md", "设计.md"}
    rid = state["roots"][0]["id"]
    version = resumed.read(rid, first.name)["version"]
    for invalid in ("未选择.md", "../产品资料/未选择.md", str(first)):
        with pytest.raises(ValueError):
            resumed.read(rid, invalid)
    with pytest.raises(ValueError):
        wi.Index(cache, "product/会员卡相关").read(rid, first.name)
    first.write_text("核销规则变更为周末暂停")
    with pytest.raises(ValueError, match="更新"):
        resumed.validate([dict(root_id=rid, path=first.name, version=version)])
    assert "周末暂停" in resumed.search("周末暂停")["results"][0]["text"]
    assert resumed.remove(rid)["count"] == 2 and first.exists()
    assert not resumed.search("周末暂停")["results"]
    assert index.read(state["roots"][1]["id"], second.name)["text"] == "转赠后有效期不变"


def test_file_grant_denies_invalid_inputs_and_replacements(folders, monkeypatch):
    cache, pm, dev = folders
    index = wi.Index(cache, "personal")
    picked = pm / "可读.md"
    picked.write_text("允许核销")
    hidden = pm / ".隐藏.md"
    blocked = pm / "credentials.json"
    outside = dev / "个人.md"
    unsupported = pm / "图.png"
    for target in (hidden, blocked, outside, unsupported):
        target.write_text("敏感材料")
    link, hard = pm / "link.md", pm / "hard.md"
    link.symlink_to(outside)
    hard.hardlink_to(outside)
    for bad in (pm, hidden, blocked, unsupported, link, hard):
        with pytest.raises(ValueError):
            index.add_files([picked, bad])
        assert not index.status()["roots"]
    with monkeypatch.context() as patch:
        patch.setattr(wi, "MAX_FILE_ROOTS", 1)
        another = pm / "另一个.md"
        another.write_text("有效期")
        with pytest.raises(ValueError, match="最多"):
            index.add_files([picked, another])
        assert not index.status()["roots"]
    root = index.add_files([picked])["roots"][0]["id"]
    picked.rename(pm / "原文件.md")
    picked.write_text("同名新文件")
    state = index.scan()
    assert state["roots"][0]["offline"] and state["count"] == 0
    with pytest.raises(ValueError):
        index.read(root, picked.name)
    picked.unlink()
    picked.symlink_to(outside)
    assert not index.search("敏感材料")["results"]
    assert not index.search("允许核销")["results"]


def test_existing_folder_index_migrates_to_typed_roots(folders):
    import sqlite3

    cache, pm, _ = folders
    (pm / "历史.md").write_text("旧目录")
    index = wi.Index(cache, "existing")
    rid = index.add(pm)["roots"][0]["id"]
    with sqlite3.connect(index.db_path) as db:
        if any(row[1] == "kind" for row in db.execute("PRAGMA table_info(roots)")):
            db.execute("ALTER TABLE roots DROP COLUMN kind")
        db.execute("PRAGMA user_version=1")
    restored = wi.Index(cache, "existing")
    assert restored.scan()["roots"][0]["kind"] == "folder"
    assert restored.read(rid, "历史.md")["text"] == "旧目录"


def test_personal_recall_is_relevant_stateless_and_selects_matching_passage(folders):
    cache, pm, _ = folders
    (pm / "次卡使用.md").write_text("次卡前言" + "。" * 600 + "\n核销后无法转赠次卡。")
    (pm / "设计.md").write_text("无关需求测试用例的规则和说明")
    index = wi.Index(cache, "home/qa/会员卡相关")
    rid = index.add(pm)["roots"][0]["id"]
    row = index.read(rid, "设计.md")
    index.pin(rid, row["path"], row["version"])
    index.search("手动搜索")
    result, = index.recall("帮我看看次卡核销后的转赠规则和测试用例？")["results"]
    assert result["path"] == "次卡使用.md" and "无法转赠" in result["text"]
    assert result["locator"] == "第2行"
    for query in ("", "  ", "请问这份文档里有哪些测试用例？", "退款流程的设计方案是什么？"):
        assert not index.recall(query)["results"]
    assert index.status()["history"] == ["手动搜索"]
    (pm / "次卡使用.md").unlink()
    assert not index.recall("核销")["results"]


def test_auto_lookup_ignores_generic_conversational_fragments(folders):
    cache, pm, _ = folders
    (pm / "员工.md").write_text("这些资料基于之前的一份银行卡的开户流程，列出所有证件。")
    (pm / "会员.md").write_text("核销次卡需要现场验证。")
    index = wi.Index(cache, "personal")
    index.add(pm)
    assert not index.recall("请帮我总结一下这些资料")["results"]
    assert not index.recall("基于之前的项目文档生成一份测试用例")["results"]
    result, = index.recall("请问次卡的核销规则是什么？")["results"]
    assert result["path"] == "会员.md"


def test_windows_handle_timestamp_difference_still_checks_identity(folders, monkeypatch):
    from types import SimpleNamespace
    _, pm, _ = folders
    file = pm / "样例.txt"
    file.write_bytes(b"test")
    meta = file.lstat()
    stamp = wi._stamp(meta)
    opened = SimpleNamespace(st_dev=meta.st_dev, st_ino=meta.st_ino, st_size=meta.st_size,
                             st_mtime_ns=meta.st_mtime_ns, st_ctime_ns=meta.st_ctime_ns+1)
    monkeypatch.setattr(wi, "WINDOWS", True, raising=False)
    monkeypatch.setattr(wi.os, "fstat", lambda _:opened)
    assert wi._load(file, None, stamp) == b"test"
    opened.st_ino += 1
    with pytest.raises(PermissionError):
        wi._load(file, None, stamp)
