"""复现 article/views.py 的两处 bug（修复前运行）。

bug 1: article_detail 里 Remark.objects.filter(aid=id) 被下一行 .all() 覆盖
       -> view 层把全站评论都查出来，靠模板 {% if i.aid == article.id %} 兜底
bug 2: remark() 视图构造了 ctx 却漏传 -> message.html 拿不到 form/ties

用 patch 替换 django.shortcuts.render 来捕获传给模板的 context。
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

    Remark.objects.filter(text__startswith='[views-bug]').delete()
    r1 = Remark.objects.create(name='bug1', text='[views-bug] 属于文章1', aid=a1.id)
    r3 = Remark.objects.create(name='bug3', text='[views-bug] 属于文章3', aid=a3.id)
    print(f'造评论: id={r1.id} aid={a1.id}(文章1) / id={r3.id} aid={a3.id}(文章3)')

    print('\n=== bug 1: article_detail 传给模板的 remark ===')
    connection.queries_log.clear()
    with patch.object(av, 'render', fake_render):
        av.article_detail(RequestFactory().get(f'/article/article-detail/{a1.id}/'), a1.id)
    qs = CAPTURED['context']['remark']
    print(f'  传给模板的评论数: {qs.count()} (应为 1)')
    queries = [q['sql'] for q in connection.queries if 'remark' in q['sql'].lower()]
    print(f'  实际执行的 remark 查询数: {len(queries)} (filter+all 各一次)')
    ok1 = qs.count() == 1
    print(f'  [{"PASS" if ok1 else "BUG"}] view 层只传本篇评论')

    print('\n=== bug 2: remark() 视图是否传 ctx ===')
    CAPTURED.clear()
    with patch.object(av, 'render', fake_render):
        av.remark(RequestFactory().get('/x'))
    ctx = CAPTURED.get('context')
    print(f'  模板: {CAPTURED.get("template")}')
    print(f'  传给模板的 context: {ctx}')
    ok2 = isinstance(ctx, dict) and 'form' in ctx and 'ties' in ctx
    print(f'  [{"PASS" if ok2 else "BUG"}] ctx 已传给模板')

    print('\n=== 清理 ===')
    n, _ = Remark.objects.filter(text__startswith='[views-bug]').delete()
    print(f'删除 {n} 条测试评论')

    assert not ok1 and not ok2, '若两项都 PASS，说明 bug 已修复，本脚本是复现版'


if __name__ == '__main__':
    main()
