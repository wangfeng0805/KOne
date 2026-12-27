"""Synthetic fixtures only. No company data or model calls."""
import base64
import io
import json
from contextlib import nullcontext
from types import SimpleNamespace as NS

import pytest
from PIL import Image

from app.services import visual_engine as engine


def png(w=600, h=400):
    buf = io.BytesIO()
    Image.new("1", (w, h), 1).save(buf, "PNG")
    return buf.getvalue()


def responses(monkeypatch, *replies):
    calls = []
    client = object()
    monkeypatch.setattr(engine.llm, "vision_client", lambda: client)
    monkeypatch.setattr(engine.gateway, "track", lambda *_: nullcontext([]))

    def complete(active, key, **params):
        assert key == "kasiqa.vision" and active is client
        assert params["max_tokens"] >= 3000
        parts = params["messages"][-1]["content"]
        image = base64.b64decode(parts[1]["image_url"]["url"].split(",")[1])
        calls.append((Image.open(io.BytesIO(image)).size, parts[0]["text"]))
        answer = replies[len(calls) - 1]
        if isinstance(answer, Exception):
            raise answer
        stop = answer.pop("finish_reason", "stop")
        return NS(choices=[NS(message=NS(content=json.dumps(answer, ensure_ascii=False)), finish_reason=stop)])

    monkeypatch.setattr(engine.gateway, "complete", complete)
    return calls


def node(key, label, x):
    return {"id": key, "label": label, "box": [x, 300, 60, 80]}


def edge(a, b, label=""):
    return {"source": a, "target": b, "condition": label}


@pytest.fixture(autouse=True)
def stub_ocr(monkeypatch):
    monkeypatch.setattr(engine, "_ocr", lambda *_: [])


def test_no_budget_keeps_ocr_coordinates_without_touching_clients(monkeypatch):
    def unexpected():
        raise AssertionError("must never initialize a model")
    monkeypatch.setattr(engine.llm, "vision_client", unexpected)
    monkeypatch.setattr(engine, "_ocr", lambda *_: [
        {"text": "超过30分钟", "box": [10, 30, 90, 22], "confidence": .95}])
    result = engine.analyze(png(), actor="tester", budget=0)
    assert "超过30分钟" in result["text"] and result["calls"] == 0
    assert result["ocr"][0]["box"] == [10, 30, 90, 22]
    assert result["warnings"] and not result["edges"]


def test_large_image_uses_overview_and_merges_spatially_overlapping_nodes(monkeypatch):
    calls = responses(monkeypatch,
                      {"text": "审批流程", "nodes": [], "edges": []},
                      {"nodes": [node("a", "提交", 80), node("b", "审批", 895)],
                       "edges": [edge("a", "b", "有效")]},
                      {"nodes": [node("a", "审批", 45), node("b", "提交", 900)],
                       "edges": [edge("a", "b", "拒绝")]})
    result = engine.analyze(png(2100, 800), actor="tester", budget=3)
    assert result["calls"] == len(calls) == 3
    assert result["description"] == "审批流程" and "→" not in result["description"]
    assert max(calls[0][0]) <= 1600
    assert calls[1][0][0] < 1801 and calls[1][0][0] + calls[2][0][0] > 2100
    assert [n["label"] for n in result["nodes"]] == ["提交", "审批", "提交"]
    first, middle, last = result["nodes"]
    assert middle["box"][0] > 990 and last["box"][0] > 1900
    assert [(e["source"], e["target"], e["condition"]) for e in result["edges"]] == [
        (first["id"], middle["id"], "有效"), (middle["id"], last["id"], "拒绝")]


def test_full_resolution_ocr_vocabulary_numeric_conflict_visible(monkeypatch):
    monkeypatch.setattr(engine, "_ocr", lambda *_: [
        {"text": "30分钟", "box": [60, 120, 36, 32], "confidence": .98}])
    calls = responses(monkeypatch, {"nodes": [node("a", "3分钟", 100)], "edges": []})
    result = engine.analyze(png(), actor="tester", budget=1)
    assert "30分钟" in calls[0][1]
    assert "30分钟" in result["text"]
    assert any("30分钟" in w and "3分钟" in w for w in result["warnings"])


def test_budget_and_truncation_cannot_look_complete(monkeypatch):
    calls = responses(monkeypatch, {"text": "概览", "finish_reason": "length"})
    result = engine.analyze(png(2100, 800), actor="tester", budget=1)
    assert result["calls"] == len(calls) == 1
    warnings = "".join(result["warnings"])
    assert "截断" in warnings and "预算" in warnings
    assert result["incomplete"]


def test_uncertain_links_are_not_guessed_aggressive_input_is_bounded(monkeypatch):
    calls = responses(monkeypatch, {"nodes": [node("a", "申请", 10), node("b", "结束", 900),
                                                   3, {"id": "x", "label": "异常", "box": [1, 2, [], 1]}],
                                    "edges": [edge("a", "missing"), edge("a", "b"), edge("a", "b")]})
    result = engine.analyze(png(), actor="tester", budget=1)
    assert len(calls) == len(result["edges"]) == 1 and result["warnings"]
    assert {result["edges"][0]["source"], result["edges"][0]["target"]} == {n["id"] for n in result["nodes"]}


def test_model_failure_does_not_leak_or_discard_ocr(monkeypatch):
    monkeypatch.setattr(engine, "_ocr", lambda *_: [
        {"text": "退款", "box": [20, 50, 45, 20], "confidence": .9}])
    calls = responses(monkeypatch, RuntimeError("token_do_not_log"))
    result = engine.analyze(png(), actor="tester", budget=1)
    assert len(calls) == result["calls"] == 1
    assert "token_do_not_log" not in str(result)
    assert "退款" in result["text"] and result["warnings"]


def test_invalid_decodes_and_pixel_limit_do_not_invoke_models(monkeypatch):
    calls = responses(monkeypatch)
    with pytest.raises(ValueError):
        engine.analyze(b"not an image", actor="tester", budget=3)
    with pytest.raises(ValueError):
        engine.analyze(png(8100, 8000), actor="tester", budget=3)
    assert not calls


def test_coordinate_translation_preserves_duplicate_labels_in_different_regions():
    regions = engine._regions(2100, 800)
    warnings = []
    def word(x):
        return {"box": [x, .2, .05, .1], "text": "付款", "confidence": .99}
    found = engine._words([json.dumps([word(.89)]), json.dumps([word(.04), word(.82)])],
                          regions, warnings)
    assert len(found) == 2 and not warnings
    assert found[0]["box"][0] > 990 and found[1]["box"][0] > 1800
    assert len(engine._regions(4000, 8000)) == 18


def test_cross_tile_link_to_overview_node(monkeypatch):
    calls = responses(monkeypatch, {"nodes": [node("a", "创建订单", 120)]},
                      {"nodes": []},
                      {"nodes": [node("b", "支付成功", 220)], "edges": [edge("N1", "b")]})
    result = engine.analyze(png(2100, 800), actor="tester", budget=3)
    assert "N1 创建订单" in calls[2][1]
    assert result["edges"] == [edge("N1", "N2")]


def test_malformed_generated_arrays_and_bad_json_are_reviewable(monkeypatch):
    responses(monkeypatch, {"nodes": 3, "edges": {"bogus": 0}, "warnings": "缺字"})
    result = engine.analyze(png(), actor="tester", budget=1)
    assert not result["nodes"] and not result["edges"]
    assert "缺字" in result["warnings"]


def test_last_credit_cannot_trigger_hybrid_cloud_fallback(monkeypatch):
    monkeypatch.setattr(engine, "current_mode", lambda: "hybrid")
    monkeypatch.setattr(engine.model_settings, "choice", lambda *_: "auto")
    monkeypatch.setattr(engine.llm, "vision_client", lambda: engine.gateway.MANAGED)
    monkeypatch.setattr(engine.gateway, "track", lambda *_: nullcontext([]))
    started = []

    def send(client, *args, **kwargs):
        started.append(client)
        raise RuntimeError("offline")

    monkeypatch.setattr(engine.gateway, "complete", send)
    result = engine.analyze(png(), actor="tester", budget=1)
    assert started == [engine.ollama.LOCAL_ONLY] and result["calls"] == 1
