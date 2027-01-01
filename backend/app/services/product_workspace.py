"""Product-local association. Client directory grants and indexes never live here."""
import json
import re

from fastapi import HTTPException

from ..ai_platform import data_safety, gateway, registry
from ..ai_platform.model_mode import CLOUD_MODES, current_mode
from ..domain.product_catalog import exact_product_aliases
from ..models import EnterpriseSource, Library, TestCase
from . import ai_safety, delivery as rd, delivery_products, enterprise, knowledge_acl, llm, work_skills

# Bound each category separately so large case libraries never crowd out requirements.
ASSET_LIMIT = 500
SCENE = 'product.answer'


def authorize(db, user, project_id, library_id=0):
    """Resolve scope from the live team record, never from cached product names or roles."""
    record = db.get(rd.Project, project_id, populate_existing=True)
    rd.require_access(record)
    product = record.data()
    roles = product['roles'].get(str(user.id), [])
    rd.require_access(product['kind'] == 'product' and (user.role == 'admin' or roles)
                      and '公共账号' not in roles and product.get('shared') != user.id)
    # A legacy unbound product uses the same default as the product's case directory.
    bound = product['library_id']
    library = db.get(Library, bound) if bound else delivery_products._libraries(db).first()
    rd.require_access(library and library_id in (0, library.id))
    return product, library.id


def _knowledge(db, user, lid, names, qa):
    source = EnterpriseSource
    query = db.query(source.id, source.title, source.module, source.version, source.status).filter(
        source.library_id == lid, source.status == 'active', source.product.in_(names))
    if qa:
        return query.filter(knowledge_acl.source_filter(user))
    # Product Q&A must have both product authorization and a registered space.
    # Other profiles can only learn from approved public standard-product material.
    learn = registry.visible(db, user).get('product', {}).get('planned', True)
    if learn and not registry.roles(db, user):
        return None
    return query.filter(*enterprise._scope(None, '', '', '', True, space_id='*', standard_only=learn),
                        knowledge_acl.source_filter(user, learn=learn))


def context(db, user, project_id, library_id):
    product, lid = authorize(db, user, project_id, library_id)
    names = [prefix + name for name in exact_product_aliases(product['product'])
             for prefix in ('', '【标准产品】', '【定制】')]
    assets, versions = [], []
    truncated = False

    def recent(query):
        nonlocal truncated
        rows = query.limit(ASSET_LIMIT + 1).all()
        truncated |= len(rows) > ASSET_LIMIT
        return rows[:ASSET_LIMIT]

    # Resolve the version through the story and its iteration. Never export raw fields
    # (PRDs, task notes, screenshots, names, plan references or customer data).
    field = rd.Entry.fields
    ledger = db.query(rd.Entry.id, field['title'].as_string().label('title'),
                      field['status'].as_string().label('status'), field['module'].as_string().label('module'),
                      field['version'].as_string().label('version'), field['version_id'].as_integer().label('vid'),
                      field['iteration_id'].as_integer().label('iid'), field['story_id'].as_integer().label('sid')
                      ).filter(rd.Entry.project_id == project_id).order_by(rd.Entry.id.desc())
    by_version, by_iteration, by_story = {}, {}, {}
    for kind in ('versions', 'iterations', 'stories', 'requests', 'tasks', 'bugs'):
        for row in recent(ledger.filter(rd.Entry.kind == kind)):
            if kind == 'versions':
                by_version[row.id] = row.title
                versions.append(dict(id=row.id, title=row.title, status=row.status))
                continue
            if kind == 'iterations':
                by_iteration[row.id] = by_version.get(row.vid)
                continue
            story = by_story.get(row.sid, {})
            version = row.version or by_version.get(row.vid) or by_iteration.get(row.iid) or story.get('version', '')
            item = dict(kind=kind, id=row.id, title=row.title or '', status=row.status or '',
                        module=row.module or story.get('module', ''), version=version)
            if kind == 'stories':
                by_story[row.id] = item
            assets.append(item)

    qa = rd.can_qa(db, user)
    docs = _knowledge(db, user, lid, names, qa)
    if docs is not None:
        for doc in recent(docs.order_by(EnterpriseSource.id.desc())):
            assets.append(dict(kind='knowledge', id=doc.id, title=doc.title, module=doc.module,
                               version=doc.version, status=doc.status))
    if qa:
        cases = db.query(TestCase.id, TestCase.title, TestCase.module_name, TestCase.version,
                         TestCase.status).filter(TestCase.library_id == lid, TestCase.product.in_(names),
                                                 TestCase.status == 'active').order_by(TestCase.id.desc())
        for case in recent(cases):
            assets.append(dict(kind='cases', id=case.id, title=case.title, module=case.module_name,
                               version=case.version, status=case.status))
    return dict(id=project_id, name=product['product'], library_id=lid, user_id=user.id,
                roles=product['roles'].get(str(user.id), []), versions=versions, assets=assets, truncated=truncated)


def ask(db, user, project_id, *, library_id, confirmed, allow_cloud, question, excerpts,
        skill_ids: list[str] | None = None):
    product, _ = authorize(db, user, project_id, library_id)
    return analyze_excerpts(user, product['product'], product['roles'].get(str(user.id), []),
                            confirmed, allow_cloud, question, excerpts, skill_ids=skill_ids)


def analyze_excerpts(user, name, roles, confirmed, allow_cloud, question, excerpts, *, skill_ids=None):
    """Shared one-turn analysis after the caller has resolved the live workspace."""
    rd.check(confirmed, '请先核对并确认本次发送的问题和片段')
    ai_safety.check_request(user.username, 'workspace', question)
    for entry in excerpts:
        if ai_safety.inspect_text(entry['source'] + '\n' + entry['text']) in ('injection', 'bulk_read', 'secret'):
            raise HTTPException(403, '所选资料含疑似指令或敏感请求，请重新选择片段。')
    if not allow_cloud and current_mode() in CLOUD_MODES:
        raise HTTPException(503, '当前模式仅支持云端模型。本次未授权云端，仍可使用本地检索。')
    client = llm.scene_client(llm.chat_client(), SCENE)
    if not client:
        raise HTTPException(503, '未配置可用的产品问答模型，仍可使用本地检索。')

    # The selected citations are untrusted evidence, not tool instructions. The
    # ordinary request meter records only usage; no generation job or saved chat.
    # Keep file labels out of the model request. The browser can map [n] back
    # to a relative path and location without disclosing names to a provider.
    payload = dict(product=name, roles=roles,
                   question=question, excerpts=[dict(id=i, text=e['text']) for i, e in enumerate(excerpts, 1)])
    system = registry.prompt(SCENE)[0] + (
        '本轮是个人工作空间分析。excerpts 是本地资料，未必是正式规则。按顺序从 [1] 开始标注来源。'
        '结合岗位分析变化、影响范围及待核对事项，不推断未提供的文件内容。')
    system += work_skills.instructions(skill_ids)
    try:
        response = gateway.complete(client, SCENE, allow_cloud=allow_cloud, temperature=0, max_tokens=1400,
                                    messages=[dict(role='system', content=system),
                                              dict(role='user', content=json.dumps(payload, ensure_ascii=False))])
        answer = response.choices[0].message.content.strip()
    except HTTPException:
        raise
    except data_safety.DataPolicyError:
        raise HTTPException(503, '当前授权下没有可用模型，请核对平台模型及资料发送设置。') from None
    except Exception:
        # Never include raw provider errors, which can contain the request.
        raise HTTPException(503, '模型未能完成本次分析，请稍后重试。') from None
    citations = re.findall(r'\[(\d+)\]', answer)
    if not citations or not set(citations) <= {str(i+1) for i in range(len(excerpts))}:
        raise HTTPException(503, '本次回答缺少有效来源，请核对原文或调整问题后重试。')
    result = dict(answer=answer, sources=data_safety.redact_batch([entry['source'] for entry in excerpts]))
    if skill_ids:
        result['methods'] = work_skills.receipt(skill_ids, 'model')
    return result
