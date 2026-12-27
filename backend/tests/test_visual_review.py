"""Verify picture evidence in the same isolated DB as the HTTP request."""
from io import BytesIO

import pytest
from PIL import Image

from app.db import SessionLocal
from app.models import FeatureSpec
from app.services import feature_prd
from test_feature_specs import _new_prd, isolate_features, client


def _png(size=(64, 48)):
    buf = BytesIO()
    Image.new("1", size).save(buf, "PNG")
    return buf.getvalue()


def _picture(client, size=(64, 48)):
    url, _ = _new_prd(client)
    resp = client.post(url + '/images?diagram=true', files={'file': ('diagram.png', _png(size), 'image/png')})
    assert resp.status_code == 201, resp.text
    ref = resp.json()['url']
    assert client.put(url, json={'current_prd': f'![插图]({ref})'}).status_code == 200
    return url


def test_large_diagram_and_review(client, monkeypatch):
    url = _picture(client, (4000, 8000))
    from app.services import visual_review as vr
    calls = []
    def read(data, *, budget, **kwargs):
        calls.append(budget)
        return dict(text='待核对图片', nodes=[], edges=[], warnings=[], calls=0)
    monkeypatch.setattr(vr.visual_engine, 'analyze', read)
    target = url + '/reading'
    with SessionLocal() as db:
        assert vr.run_one(db)
    assert calls == [0]
    assert client.get(target+'?library_id=2').status_code == 404
    info = client.get(target).json()
    img = info['images'][0]
    assert img['status'] == 'ready' and not img['approved']
    assert img['graph']['text'] == '待核对图片'
    fid = int(url.split('/')[-1])
    with SessionLocal() as db:
        assert '待核对图片' not in feature_prd.publication(db.get(FeatureSpec, fid))[1]
    review = dict(action='approve', key=img['key'], revision=img['revision'],
                  text='30 分钟后停止退款', nodes=[dict(id='A', label='提交'), dict(id='B', label='拒绝')],
                  edges=[dict(source='A',target='B',condition='超时')])
    assert client.post(target, json=dict(review,edges=[dict(source='A',target='X')])).status_code == 422
    res = client.post(target, json=review)
    assert res.status_code == 200, res.text
    assert client.post(target, json=review).status_code == 409
    with SessionLocal() as db:
        result=feature_prd.publication(db.get(FeatureSpec, fid))[1]
        assert '30 分钟后停止退款' in result and '超时' in result and '/images/' not in result
    assert client.put(url, json={'current_prd':'已经改版'}).status_code==200
    assert not client.get(target).json()['images']
    with SessionLocal() as db:
        assert '30 分钟后' not in feature_prd.publication(db.get(FeatureSpec, fid))[1]


def test_duplicate_embeds_and_expanded_edge_limit(client, monkeypatch):
    from app.services import visual_review as vr
    url = _picture(client)
    monkeypatch.setattr(vr.visual_engine, "analyze", lambda *a, **kw: {"text": "候选", "calls": 0})
    with SessionLocal() as db:
        assert vr.run_one(db)
    img = client.get(url + "/reading").json()["images"][0]
    payload = dict(action="approve", key=img["key"], revision=img["revision"], text="退款例外",
                   nodes=[dict(id="A", label="提交" * 250), dict(id="B", label="拒绝" * 250)],
                   edges=[dict(source="A", target="B", condition=str(i)) for i in range(60)])
    assert client.post(url + "/reading", json=payload).status_code == 422
    payload["edges"] = payload["edges"][:1]
    assert client.post(url + "/reading", json=payload).status_code == 200
    body = f"![流程]({img['url']})\n" * 20
    assert client.put(url, json={"current_prd": body}).status_code == 200
    assert len(client.get(url + "/reading").json()["images"]) == 1
    with SessionLocal() as db:
        assert not vr.run_one(db)
        feat = db.get(FeatureSpec, int(url.split("/")[-1]))
        assert feature_prd.publication(feat)[1].count("退款例外") == 1


def test_reading_budget_optimistic_lock_and_reserved_prompt_space(client):
    from sqlalchemy.orm.exc import StaleDataError
    from app.services import visual_review as vr
    excerpt, truncated = vr.prompt_excerpt("正文" * 1000, "退款例外" * 30, 180)
    assert truncated and len(excerpt) == 180 and excerpt.startswith("正文") and "退款例外" in excerpt
    with SessionLocal() as db, SessionLocal() as other:
        batch = vr.ReadingBatch(actor="admin", mode="local", budget=2, remaining=2)
        db.add(batch)
        db.commit()
        stale = other.get(vr.ReadingBatch, batch.id)
        batch.remaining -= 1
        db.commit()
        stale.remaining -= 2
        with pytest.raises(StaleDataError):
            other.commit()
        other.rollback()
        assert other.get(vr.ReadingBatch, batch.id).remaining == 1
        db.delete(batch)
        db.commit()
