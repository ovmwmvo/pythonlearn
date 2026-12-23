"""验证自定义中间件：对照 Day10 SimpleMiddleware 的四个改进点。

运行：
    .venv/Scripts/python.exe verify_middleware.py

验证内容：
  1. RequestLogMiddleware 用 logging 记录 method/path/status/耗时（不是 print）
  2. LoginRequiredMiddleware 白名单放行（/, /userprofile/register/, /static/）
  3. 未登录访问受保护页面 -> 302 + ?next=；已登录 -> 200
     （Day10 原版白名单写 '/login/' 但路由里没有，登录后也永远被弹回 '/'）
  4. Ajax 请求未登录 -> 401 JSON，而不是 302
"""
import os
import unittest

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'my_blog.settings')

import django
django.setup()

from django.conf import settings
from django.test import Client, override_settings

MW_WITH_LOGIN = settings.MIDDLEWARE + ['my_blog.middleware.LoginRequiredMiddleware']


def main():
    print('=== 0. 当前 MIDDLEWARE 链 ===')
    for m in settings.MIDDLEWARE:
        print('  ', m)

    print('\n=== 1. RequestLogMiddleware 日志输出（assertLogs 捕获）===')
    tc = unittest.TestCase()
    with tc.assertLogs('my_blog.middleware', level='INFO') as cm:
        Client().get('/')
    line = cm.output[0]
    print('  ', line)
    ok1 = 'GET / -> 200' in line and 'ms)' in line
    print(f'  [{"PASS" if ok1 else "FAIL"}] 通过 logging 记录方法/路径/状态码/耗时')

    with override_settings(MIDDLEWARE=MW_WITH_LOGIN):
        c = Client()

        print('\n=== 2. 白名单放行 ===')
        for name, url in [('登录页', '/'), ('注册页', '/userprofile/register/'),
                          ('静态资源', '/static/bootstrap/css/bootstrap.min.css')]:
            resp = c.get(url)
            redirected = resp.status_code == 302 and 'next=' in (resp.get('Location') or '')
            ok = not redirected
            print(f'  [{"PASS" if ok else "FAIL"}] {name:6s} {url:45s} status={resp.status_code}')

        print('\n=== 3. 未登录受保护页面 -> 302 + ?next= ===')
        resp = c.get('/article/article-list/')
        loc = resp.get('Location', '')
        print(f'  status={resp.status_code}  Location={loc}')
        ok3 = resp.status_code == 302 and '?next=/article/article-list/' in loc
        print(f'  [{"PASS" if ok3 else "FAIL"}] 未登录被拦截，且带 ?next= 回跳参数')

        print('\n=== 4. 登录后放行（Day10 原版会死循环）===')
        c.login(username='demo', password='demo123456')
        resp = c.get('/article/article-list/')
        ok4 = resp.status_code == 200
        print(f'  status={resp.status_code}  [{"PASS" if ok4 else "FAIL"}] 已登录可访问')

        print('\n=== 5. Ajax 未登录 -> 401 JSON ===')
        c2 = Client()
        resp = c2.get('/article/article-list/', HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        print(f'  status={resp.status_code}  body={resp.content.decode("utf-8")}')
        ok5 = resp.status_code == 401 and 'error' in resp.content.decode('utf-8')
        print(f'  [{"PASS" if ok5 else "FAIL"}] Ajax 返回 401 而非 302')

    assert ok1 and ok3 and ok4 and ok5, '存在失败用例'
    print('\n全部通过：两个中间件行为正确')


if __name__ == '__main__':
    main()
