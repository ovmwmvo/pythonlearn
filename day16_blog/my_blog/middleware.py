"""自定义中间件：对照 Day10/itstyle/news/middleware.py 的 SimpleMiddleware。

Day10 原版的问题：
  1. print(request.method) / print(request.path) 调试残留
  2. 白名单写死 '/login/'，但 urls.py 里压根没有这个路由 -> 登录后也永远被弹回 '/'
  3. 手写 request.session.get('user') 做登录判断，绕过 Django 自带 auth
  4. 未登录一律 302 重定向，Ajax 请求拿到 302 后不会跳转页面，前端难处理

这里给两个现代版中间件：
  - RequestLogMiddleware：无副作用，默认启用，用 logging 记录请求与耗时
  - LoginRequiredMiddleware：对照原版做全局登录拦截，默认注释掉，可按需启用
"""
import logging
import time

from django.http import JsonResponse
from django.shortcuts import redirect
from django.urls import reverse

logger = logging.getLogger(__name__)


class RequestLogMiddleware:
    """现代 Django 中间件写法：__init__ + __call__，不依赖已废弃的 MiddlewareMixin。

    对照 Java：≈ Spring 的 OncePerRequestFilter / CommonsRequestLoggingFilter。
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        start = time.perf_counter()
        response = self.get_response(request)
        cost_ms = (time.perf_counter() - start) * 1000
        logger.info('%s %s -> %s (%.1fms)',
                    request.method, request.path, response.status_code, cost_ms)
        return response


class LoginRequiredMiddleware:
    """对照 Day10 SimpleMiddleware，修掉白名单、认证方式与 Ajax 三个问题。

    启用方式：把 'my_blog.middleware.LoginRequiredMiddleware' 加进 settings.MIDDLEWARE。
    """

    # 用 reverse 生成白名单，而不是硬编码字符串；reverse_lazy 风格的函数在请求时解析
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # 1. 白名单：登录页、注册页、静态资源、admin、Django 内置登出
        # 注意：根 urls.py 把 '' 和 'userprofile/login/' 都指向 user_login，
        # 所以两个登录入口都要放行，否则访问 '/' 会被自己重定向一次。
        path = request.path
        allowed = (
            path == '/',                                # 根路由也是登录页
            path == reverse('userprofile:login'),       # '/userprofile/login/'
            path.startswith(reverse('userprofile:register')),
            path.startswith('/static/'),
            path.startswith('/admin/'),
            path.startswith('/userprofile/logout'),
        )
        if any(allowed):
            return self.get_response(request)

        # 2. 用 Django auth 判断登录，而不是手写 session 的 'user' 键
        if request.user.is_authenticated:
            return self.get_response(request)

        # 3. Ajax 请求返回 401 JSON，浏览器页面返回 302 并带 ?next= 回跳
        is_ajax = request.headers.get('X-Requested-With') == 'XMLHttpRequest'
        if is_ajax:
            return JsonResponse({'error': '请先登录'}, status=401)

        login_url = reverse('userprofile:login')
        return redirect(f'{login_url}?next={path}')
