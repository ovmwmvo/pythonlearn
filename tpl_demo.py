"""独立跑 Django 模板层，不启动 Day16 项目。

对照 Day16/Open-ITBlog/templates/ 的真实写法：
  extends / include / block / for / if / 过滤器 / {% url %} 反向解析
"""
import datetime
import os
import types

from django.conf import settings
from django.http import HttpResponse
from django.urls import include, path

BASE = os.path.dirname(os.path.abspath(__file__))
TPL_DIR = os.path.join(BASE, "tpl")


def dummy(request, *args, **kwargs):
    return HttpResponse("")


article_urls = types.ModuleType("demo_article_urls")
article_urls.app_name = "article"
article_urls.urlpatterns = [
    path("article-list/", dummy, name="article_list"),
    path("article-detail/<int:id>/", dummy, name="article_detail"),
    path("searchtag/<str:category>/", dummy, name="searchtag"),
]

urlpatterns = [path("article/", include(article_urls, namespace="article"))]

settings.configure(
    ROOT_URLCONF=__name__,
    STATIC_URL="/static/",
    INSTALLED_APPS=["django.contrib.staticfiles"],
    TEMPLATES=[{
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [TPL_DIR],
        "APP_DIRS": True,
        "OPTIONS": {"context_processors": []},
    }],
)

import django
django.setup()

from django.template import engines
from django.template.loader import get_template
from django.urls import NoReverseMatch, reverse


def main():
    print("=== 1. Day16 里的 {% load staticfiles %} 在 Django 6 下 ===")
    try:
        import django.templatetags.staticfiles
        print("  模块存在")
    except ModuleNotFoundError:
        print("  django.templatetags.staticfiles 模块已不存在（Django 3.0 移除）")
    try:
        engines["django"].engine.from_string("{% load staticfiles %}")
    except Exception as e:
        print("  加载该标签库 ->", type(e).__name__, str(e).splitlines()[0])
    print("  正确写法: {% load static %}\n")

    print("=== 2. 反向解析：name -> URL ===")
    print("  article:article_detail 1 ->", reverse("article:article_detail", args=[1]))
    print("  article:searchtag Python ->", reverse("article:searchtag", args=["Python"]))
    try:
        reverse("article:nope")
    except NoReverseMatch as e:
        print("  写错 name ->", type(e).__name__, "(模板渲染期就报错，不会静默变 404)")
    print()

    print("=== 3. 渲染继承模板（extends + include + block + 过滤器）===")
    articles = [
        {"id": 1, "title": "Django MTV 入门",
         "body": "本文讲解 Model Template View 三层分工与请求流转过程。" * 4,
         "created": datetime.date(2019, 6, 27), "category": "Python"},
        {"id": 2, "title": "无分类文章",
         "body": "短正文", "created": datetime.date(2019, 6, 28), "category": ""},
    ]
    ctx = {"articles": articles,
           "user": {"is_authenticated": True, "username": "小明"}}
    print(get_template("list.html").render(ctx))


if __name__ == "__main__":
    main()
