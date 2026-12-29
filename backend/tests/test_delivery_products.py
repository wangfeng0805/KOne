"""The delivery form and its commands share a catalog, even before the first project."""
from datetime import datetime, timezone

from test_core import client
from test_delivery import URL, member

from app.db import SessionLocal
from app.models import FeatureSpec, Library, Module, Profile, User
from app.services import delivery as rd


def _body(admin, **fields):
    defaults = dict(op='project_create', title='版本交付', product='订单管理',
                    pm=admin, lead=admin, release=admin, modules=['通用'],
                    roles={str(admin): ['产品', '研发负责人', '发版']})
    return {**defaults, **fields}


def test_delivery_catalog_uses_product_names_not_modules_or_document_contents(client):
    admin = client.get(URL).json()['me']
    qa, _ = member('delivery_catalog_tester')
    pm, _ = member('delivery_catalog_pm')
    now = datetime.now(timezone.utc)
    with SessionLocal() as db:
        db.add(Profile(user_id=qa, jobs=['QA']))
        db.add(Profile(user_id=pm, jobs=['PM']))
        lib = Library(name='产品目录测试库')
        db.add(lib)
        db.flush()
        root = Module(library_id=lib.id, name='订单管理系统')
        db.add(root)
        db.flush()
        db.add_all([Module(library_id=lib.id, name='只在目录中'),
                    Module(library_id=lib.id, parent_id=root.id, name='二级子模块'),
                    Module(library_id=lib.id, name='超' * 101)])
        for product in ['只在现行规格中', '只在目录中', '【定制】西九', '']:
            db.add(FeatureSpec(library_id=lib.id, product=product, name='内部标题',
                               created_at=now, updated_at=now))
        db.commit()
        groups = rd.product_groups(db, db.get(User, admin))
        assert groups == rd.product_groups(db, db.get(User, qa))
        assert list(groups) == ['标准产品', '定制', '其他']
        assert '订单管理' in groups['标准产品']
        assert '香港西九龙文化区' in groups['定制']
        assert {'只在目录中', '只在现行规格中'} <= set(groups['其他'])
        names = [name for group in groups.values() for name in group]
        assert len(set(names)) == len(names)
        assert not set(names).intersection({'订单管理系统', '【定制】西九', '内部标题',
                                            '二级子模块', '超' * 101, '产品目录测试库', ''})
        public = rd.product_groups(db, db.get(User, pm))
        assert '订单管理' in public['标准产品']
        assert '只在目录中' not in public['其他'] and '只在现行规格中' not in public['其他']


def test_delivery_rejects_unlisted_products_and_rechecks_stale_options(client):
    admin = client.get(URL).json()['me']
    for invalid in ['不在目录的名字', '订单管理系统', '']:
        assert client.post(URL, json=_body(admin, product=invalid)).status_code == 422
    name = '历史独立目录'
    with SessionLocal() as db:
        lib = db.query(Library).first()
        root = Module(library_id=lib.id, name=name)
        db.add(root)
        db.commit()
        created = client.post(URL, json=_body(admin, product=name)).json()['record']
        db.delete(root)
        db.commit()
    assert client.post(URL, json=_body(admin, title='另一项目', product=name)).status_code == 422
    edit = _body(admin, op='project_update', project_id=created['id'], revision=created['revision'],
                 title='沿用原项目', product=name)
    assert client.post(URL, json=dict(edit, product='伪造的新产品')).status_code == 422
    saved = client.post(URL, json=edit).json()['record']
    assert saved['product'] == name and saved['title'] == '沿用原项目'
    updated = client.post(URL, json=dict(edit, product='会员卡', revision=saved['revision']))
    assert updated.json()['record']['product'] == '会员卡'


def test_project_manager_cannot_select_unavailable_dynamic_product(client):
    admin = client.get(URL).json()['me']
    pm, headers = member('delivery_product_manager')
    with SessionLocal() as db:
        db.add(Profile(user_id=pm, jobs=['PM']))
        db.add(Module(library_id=db.query(Library.id).first()[0], name='受限目录'))
        db.commit()
    payload = _body(admin, title='受限项目', product='受限目录')
    payload['roles'][str(pm)] = ['项目管理员']
    created = client.post(URL, json=payload).json()['record']
    scope = {'project_id': created['id']}
    assert '受限目录' in client.get(URL, params=scope).json()['product_groups']['其他']
    data = client.get(URL, headers=headers, params=scope).json()
    assert data['project']['product'] == '受限目录'
    assert '受限目录' not in data['product_groups']['其他']
    assert '会员卡' in data['product_groups']['标准产品']
    edit = dict(payload, op='project_update', project_id=created['id'], revision=created['revision'])
    assert client.post(URL, json=edit, headers=headers).status_code == 200
    edit.update(revision=created['revision'] + 1, product='会员卡')
    assert client.post(URL, json=edit, headers=headers).status_code == 200
    edit.update(revision=created['revision'] + 2, product='受限目录')
    assert client.post(URL, json=edit, headers=headers).status_code == 422
