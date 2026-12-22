"""验证 article/views.py 三处 bug 修复后的效果。

对照 verify_views_bugs.py（复现版）：
  bug 1 修复前：view 层把全站 2 条评论都传给模板 -> 修复后只传本篇 1 条
  bug 2 修复前：remark() 的 context=None -> 修复后含 form/ties
  bug 3: forms.py 假 Remark 已删除、导入区已清理（无通配符/调试残留）
"""
import os
from unittest.mock import patch

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'my_blog.settings')

import django
django.setup()

from django.db import connection
from django.test import RequestFactory

import article.views as av
from article.models import ArticlePost
from message.models import Message
from remark.models import Remark

CAPTURED = {}


def fake_render(request, template, context=None, **kwargs):
    CAPTURED['template'] = template
    CAPTURED['context'] = context
    from django.http import HttpResponse
    return HttpResponse('captured')


def main():
    a1 = ArticlePost.objects.get(title='测试文章 1')
    a3 = ArticlePost.objects.get(title='测试文章 3')

    Message.objects.filter(text__startswith='[views-test]').delete()
    Remark.objects.filter(text__startswith='[views-test]').delete()
    r1 = Remark.objects.create(name='t1', text='[views-test] 文章1的评论', aid=a1.id)
    r3 = Remark.objects.create(name='t3', text='[views-test] 文章3的评论', aid=a3.id)
    print(f'造评论: id={r1.id}->{a1.id} / id={r3.id}->{a3.id}')

    print('\n=== 用例 1：article_detail 只传本篇评论 ===')
    connection.queries_log.clear()
    with patch.object(av, 'render', fake_render):
        av.article_detail(RequestFactory().get(f'/article/article-detail/{a1.id}/'), a1.id)
    qs = CAPTURED['context']['remark']
    ids = [r.id for r in qs]
    queries = [q['sql'] for q in connection.queries if 'remark' in q['sql'].lower()]
    print(f'  传给模板的评论 id: {ids} (应只有 {r1.id})')
    print(f'  执行的 remark 查询数: {len(queries)} (修复前 filter+all 两次)')
    ok1 = ids == [r1.id] and len(queries) == 1
    print(f'  [{"PASS" if ok1 else "FAIL"}] 只查询并传递本篇评论')

    print('\n=== 用例 2：remark() 视图传 ctx，且留言写入 Message ===')
    CAPTURED.clear()
    from django.test import Client
    c = Client()
    before = Message.objects.count()
    form_data = {
        'subject': '[views-test] 标题',
        'mail': 't@example.com',
        'topic': 'level3',
        'message': '一条测试留言',
        'cc_myself': True,
    }
    with patch.object(av, 'render', fake_render):
        av.remark(RequestFactory().post('/x', form_data))
    ctx = CAPTURED.get('context')
    after = Message.objects.count()
    msg = Message.objects.filter(name__startswith='[views-test]').first()
    print(f'  context 含 form/ties: {isinstance(ctx, dict) and "form" in ctx and "ties" in ctx}')
    print(f'  Message 数: {before} -> {after} (修复前写入无效记录到 remark 表)')
    print(f'  写入内容: name={msg.name if msg else "(无)"} text={msg.text if msg else "(无)"}')
    ok2 = (isinstance(ctx, dict) and 'form' in ctx and 'ties' in ctx
           and after == before + 1 and msg is not None)
    print(f'  [{"PASS" if ok2 else "FAIL"}] ctx 已传，留言正确写入 Message')

    print('\n=== 用例 3：导入区清理 ===')
    import inspect
    src = inspect.getsource(av)
    has_wildcard = 'import *' in src
    has_debug = 'print(request.POST)' in src
    import article.forms as forms_mod
    has_fake_model = hasattr(forms_mod, 'Remark')
    print(f'  通配符导入: {has_wildcard} / print 调试残留: {has_debug} / forms 假 Remark: {has_fake_model}')
    ok3 = not has_wildcard and not has_debug and not has_fake_model
    print(f'  [{"PASS" if ok3 else "FAIL"}] 导入区与 forms.py 已清理')

    print('\n=== 清理 ===')
    n1, _ = Remark.objects.filter(text__startswith='[views-test]').delete()
    n2, _ = Message.objects.filter(name__startswith='[views-test]').delete()
    print(f'删除 {n1} 条评论 / {n2} 条留言')

    assert ok1 and ok2 and ok3, '存在失败用例'
    print('\n全部通过：views.py 三处 bug 已修复')


if __name__ == '__main__':
    main()
