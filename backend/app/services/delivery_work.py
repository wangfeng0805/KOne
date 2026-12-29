from .delivery import DEV, INITIAL, check, require_access, can_qa, check_plan


def recalculate(c):
    for s in c.all('stories'):
        if s['status'] in INITIAL or s['status']=='已发布':
            continue
        tasks = c.tasks(s['id'])
        dev = [t for t in tasks if t['type'] in DEV]
        ui = [t for t in tasks if t['type']=='UI']
        test = next((t for t in tasks if t['type']=='测试'), None)
        accept = next((t for t in tasks if t['type']=='产品验收'), None)
        ready = dev and (not s['ui'] or ui) and all(t['status']=='已完成' for t in dev+ui)
        status, owner = ('开发中' if tasks else '待拆分'), c.p['lead']
        if ready and test:
            owner = test['assignee']
            status = '测试可启动' if test['status']=='未开始' else '测试中'
            if test['status']=='已完成' and not c.blocked(s['id']):
                owner = accept['assignee']
                status = '已验收' if accept['status']=='已完成' else '测试完毕'
        if status != s['status'] or owner != s['assignee']:
            c.update(s,status=status,assignee=owner)
            c.event(s,status)
    by_request = {}
    for story in c.all('stories'):
        for rid in (story['request_id'], *story.get('linked_request_ids', [])):
            by_request.setdefault(rid, []).append(story)
    for r in c.all('requests'):
        stories = by_request.get(r['id'])
        if stories:
            done = all(s['status']=='已发布' for s in stories)
            status = '已发布' if done else '已拆分'
            if status != r['status']:
                c.update(r,status=status,done_at=c.now if done else '')
                c.event(r,status)


def _check_sprint_version(c, version_id, end):
    if not version_id:
        return
    version = c.get('versions', version_id)
    check(version['status'] == '计划中', '只能关联计划中的版本')
    check(end <= version['date'], '迭代结束日期不能晚于目标发布日期')
    return version


def action(c):
    if c.op.startswith(("story_", "request_", "ticket_")):
        from .delivery_intake import intake
        return intake(c)
    if c.op.startswith("task_"):
        from .delivery_tasks import task
        return task(c)
    if c.op == 'version_create':
        c.require('产品')
        title = c.text('title',limit=80)
        check(not any(v['title'].casefold()==title.casefold() for v in c.all('versions')),
              "当前工作区内版本号不能重复")
        check(not any(x in title for x in ('/', '\\', '..','\n','\r',' ')), "请输入版本号，例如 V1.2.0")
        version = c.add('versions',title=title,date=c.date('date'),goal=c.text('goal',False),
                        branch='',status='计划中',assignee=c.p['release'])
        c.event(version,'建立版本',version['goal'])
        return version
    if c.op == 'version_release':
        require_access(c.uid == c.p['release'] and '发版' in c.roles())
        v = c.get('versions')
        check(v['status']=='计划中', "版本已发布")
        its = [i for i in c.all('iterations') if i['version_id']==v['id']]
        check(its and all(i['status']=='已完成' for i in its), "请先完成版本下的所有迭代")
        ids = {i['id'] for i in its}
        stories = [s for s in c.all('stories') if s['iteration_id'] in ids]
        verify_release(c, stories)
        from .delivery_evidence import release
        evidence = release(c, v, stories)
        note = c.text('note')
        c.update(v,status='已发布',branch='release/'+v['title'],done_at=c.now,
                 assignee=c.uid,done_by=c.uid,release_note=note,**evidence)
        c.event(v,'登记版本发布',note)
        if evidence['exception_reason']:
            c.event(v,'验收依据例外发布',evidence['exception_reason'])
        for s in stories:
            c.update(s,status='已发布',done_at=c.now,assignee=0)
            c.event(s,'随版本发布',v['branch'])
        return v
    check(c.op in ('iteration_create','iteration_start','iteration_finish','iteration_promise','iteration_version'),"不支持该操作")
    c.require('产品','研发负责人')
    if c.op=='iteration_create':
        start,end=c.date('start'),c.date('end')
        check(start<=end,"迭代结束日期不能早于开始日期")
        version_id = c.num('version_id')
        _check_sprint_version(c, version_id, end)
        it=c.add('iterations',title=c.text('title',limit=160),goal=c.text('goal'),version_id=version_id,
                 start=start,end=end,status='未开始',assignee=c.p['lead'],promised='')
        c.event(it,'规划迭代',it['goal'])
        return it
    it=c.get('iterations')
    current = c.get('versions', it['version_id']) if it['version_id'] else None
    check(not current or current['status'] != '已发布', '已发布版本的迭代不可修改')
    if c.op == 'iteration_version':
        # An omitted value must never detach a sprint from an upcoming release.
        version_id = c.num('version_id', None)
        check(version_id != it['version_id'], '请选择不同的版本')
        target = _check_sprint_version(c, version_id, it['end'])
        old = current['title'] if current else '未关联版本'
        new = target['title'] if target else '未关联版本'
        c.update(it, version_id=version_id)
        c.event(it, '调整关联版本', f'{old} → {new}')
        if current:
            c.event(current, '移出迭代', f"#{it['id']} {it['title']}")
        if target:
            c.event(target, '关联迭代', f"#{it['id']} {it['title']}")
    elif c.op=='iteration_promise':
        c.require('产品')
        old=it.get('promised') or '未设置'
        c.update(it,promised=c.date('promised'))
        c.event(it,'更新承诺交付日期',f"{old} → {it['promised']} "+c.text('note',False))
    elif c.op=='iteration_start':
        check(it['status']=='未开始',"该迭代已启动")
        c.update(it,status='进行中',started_at=c.now)
        c.event(it,'启动迭代',it['goal'])
    else:
        check(it['status']=='进行中',"请先启动迭代")
        verify_release(c,[s for s in c.all('stories') if s['iteration_id']==it['id']])
        c.update(it,status='已完成',done_at=c.now,retrospective=c.text('note'))
        c.event(it,'迭代复盘',it['retrospective'])
    return it


def verify_release(c, stories):
    check(stories,"当前范围内没有研发需求")
    for s in stories:
        check(s['status']=='已验收' and not c.blocked(s['id']) and
              all(t['status']=='已完成' for t in c.tasks(s['id'])),
              f"请完成需求 #{s['id']} 的任务、缺陷回归与产品验收")
        check_plan(c.db, s.get('plan_id',0))
