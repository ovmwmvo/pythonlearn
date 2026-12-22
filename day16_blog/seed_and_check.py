"""给博客造测试数据，并用 Django 测试客户端逐页验证。

运行：
    .venv/Scripts/python.exe seed_and_check.py

它做三件事：
1. 建两个 User + 三篇文章（幂等，重复跑不会重复插）
2. 用 test.Client 请求核心页面，打印状态码和关键内容
3. 验证登录保护：未登录访问写文章页应被重定向到登录页
"""
import os

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'my_blog.settings')

import django
django.setup()

from django.contrib.auth.models import User
from django.test import Client

from article.models import ArticlePost

BODIES = [
    '# 第一篇\n\n这是 Django 6 下真正跑起来的第一篇文章。\n\n- 列表项 A\n- 列表项 B',
    '第二篇正文，用来验证列表页切片过滤器 |slice 和详情页 markdown 渲染。',
    '第三篇带分类的文章，分类是 Python，用于验证标签筛选页。',
]


def seed():
    user, _ = User.objects.get_or_create(
        username='demo',
        defaults={'email': 'demo@example.com'},
    )
    user.set_password('demo123456')  # set_password 才会正确哈希
    user.save()

    for i, body in enumerate(BODIES, start=1):
        ArticlePost.objects.get_or_create(
            title=f'测试文章 {i}',
            defaults={
                'author': user,
                'body': body,
                'category': 'Python' if i == 3 else '',
            },
        )
    print(f'种子数据：用户 {User.objects.count()} 个，文章 {ArticlePost.objects.count()} 篇')


def check_pages():
    c = Client()
    cases = [
        ('登录页', '/', 200, '忘记密码'),
        ('文章列表', '/article/article-list/', 200, '测试文章 1'),
        ('文章详情', '/article/article-detail/1/', 200, '第一篇'),
        ('标签筛选', '/article/searchtag/Python/', 200, '测试文章 3'),
        ('注册页', '/userprofile/register/', 200, '<title> 注册 </title>'),
    ]
    for name, url, expect_code, keyword in cases:
        resp = c.get(url)
        ok = resp.status_code == expect_code and keyword in resp.content.decode('utf-8', 'ignore')
        print(f'  [{"OK" if ok else "FAIL"}] {name:8s} {url:38s} '
              f'status={resp.status_code} 含"{keyword}"={keyword in resp.content.decode("utf-8", "ignore")}')

    print('  --- 登录保护 ---')
    resp = c.get('/article/article-create/')
    print(f'  未登录访问写文章页 -> {resp.status_code} '
          f'重定向到 {resp.get("Location", "(无)")}')

    c.login(username='demo', password='demo123456')
    resp = c.get('/article/article-create/')
    print(f'  登录后访问写文章页 -> {resp.status_code}')


if __name__ == '__main__':
    seed()
    print('\n=== 页面验证 ===')
    check_pages()
