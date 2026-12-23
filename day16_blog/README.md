# Day16 博客（Django 6 适配版）

从 `Day16/Open-ITBlog` 复制而来的可运行副本。原项目保持不动；这里只做让它在
**Django 6.1 + Python 3.14** 下真正跑起来的最小改动。

原教程简介：基于 Python 3.7 + Django 2.1 的多人博客系统，Bootstrap 4 前端，
支持注册/登录/删除、文章发布修改删除（Markdown + 代码高亮）、留言板、
多人评论和文章标签搜索。本次适配保留了除"密码重置"外的全部功能。

## 改了什么（对照原项目）

| # | 原代码 | 改动 | 原因 |
|---|---|---|---|
| 1 | 12 个模板写 `{% load staticfiles %}` | 全部改为 `{% load static %}` | 旧标签库在 Django 3.0 已移除，`{% static %}` 是唯一写法 |
| 2 | `INSTALLED_APPS` 含 `password_reset` | 注释掉该 app | 第三方包 `password_reset/urls.py` 用了已删除的 `django.conf.urls.url` |
| 3 | 根路由 `include('password_reset.urls')` | 注释掉 | 同上；重置密码功能非核心，登录/注册/文章 CRUD 不受影响 |
| 4 | 登录页有 `{% url 'password_reset_recover' %}` | 改成静态文字"忘记密码请联系管理员" | 对应路由已移除，否则模板渲染报 `NoReverseMatch` |
| 5 | `ALLOWED_HOSTS = []` | 加 `localhost` / `127.0.0.1` / `testserver` | 空列表在测试客户端下会 400 |
| 6 | settings 里明文邮箱密码 `dy930820` | 改为从 `EMAIL_*` 环境变量读取 | 不把凭据写进文件 |
| 7 | `register.html` 的 `<title>` 写成"登录" | 改为"注册" | 原教程复制粘贴笔误 |

项目**自身代码没有** `django.conf.urls.url`、没缺 `on_delete`、也没有其他过时 API——
障碍全部集中在模板标签和那个第三方包上。

## 怎么跑

```bash
cd D:/file_py/python/practice/day16_blog
../../.venv/Scripts/python.exe manage.py check
../../.venv/Scripts/python.exe manage.py migrate --noinput
../../.venv/Scripts/python.exe seed_and_check.py          # 造数据 + 测试客户端验证
../../.venv/Scripts/python.exe manage.py runserver 127.0.0.1:8899
```

浏览器打开 `http://127.0.0.1:8899/`：
- 登录页：`/`（种子账号 `demo` / `demo123456`）
- 文章列表：`/article/article-list/`
- 文章详情：`/article/article-detail/1/`
- 标签筛选：`/article/searchtag/Python/`
- 注册页：`/userprofile/register/`

## 验证结果

`seed_and_check.py` 用 Django 测试客户端逐页验证，全部通过：

```
[OK] 登录页 /                                 status=200
[OK] 文章列表 /article/article-list/          status=200
[OK] 文章详情 /article/article-detail/1/      status=200
[OK] 标签筛选 /article/searchtag/Python/      status=200
[OK] 注册页 /userprofile/register/            status=200
未登录访问写文章页 -> 302 重定向到 /userprofile/login/?next=/article/article-create/
登录后访问写文章页 -> 200
```

也用 `runserver` + `curl` 验证了真实 HTTP 请求，四个页面均返回 200。

## 第 11 课加餐：修复注册校验 bug

原 `userprofile/forms.py` 有两处问题（`article/views.py` 那三处仍留作挑错素材）：

- 第 22、23 行把 `password = forms.CharField()` **重复定义了两次**，第二次覆盖第一次
- 模板里有 `password2` 输入框，但表单类**没有声明该字段** → Django 直接忽略它；
  于是 `clean_password2()` 永远不触发，**确认密码形同虚设**

先在副本里复现危害，再修复并验证，两个脚本可对照运行：

```bash
../../.venv/Scripts/python.exe verify_register_bug.py      # 修复前：不一致密码照样 302 注册成功
../../.venv/Scripts/python.exe verify_register_fixed.py    # 修复后：3 个用例全 PASS
```

修复内容：显式声明 `password2 = forms.CharField(widget=forms.PasswordInput)`，
`clean_password2(self)` 改正参数名并真正校验两次输入。验证结果：

```
[PASS] 不一致密码被拒绝，且不创建用户（HTTP 200）
[PASS] 一致密码注册成功（302），密码已哈希 pbkdf2_sha256$，可正确登录
[PASS] 错误信息正确挂在 password2 字段上
```

对照 Java：这相当于在 Bean Validation 里写了个 `@AssertTrue` 方法但字段名写错，
校验器永远不会调用它——Python 动态语言下这类错更隐蔽，编译期毫无提示。

## 第 11 课加餐 2：修复 article/views.py 三处 bug

对应第 9 课的挑错题，先在副本里复现再修复：

```bash
../../.venv/Scripts/python.exe verify_views_bugs.py      # 复现版：2 处 bug 命中
../../.venv/Scripts/python.exe verify_views_fixed.py     # 修复版：3 用例全 PASS
```

| # | 原问题 | 修法 |
|---|---|---|
| 1 | `article_detail` 第 32 行 `filter(aid=id)` 被第 40 行 `.all()` 覆盖 | 删掉覆盖行，view 层只查本篇评论；SQL 从 2 条降到 1 条 |
| 2 | `remark()` 构造了 `ctx` 却漏传，模板拿不到 `form`/`ties`；且把表单字段赋给只有 `name/text/aid` 的真 `Remark`，全是无效赋值 | 补传 `ctx`；改用 `message.models.Message` 存留言，同步改 `message.html` 显示字段 |
| 3 | 导入区 4 处重复/通配符导入、`print(request.POST)` 调试残留、`forms.py` 里定义了错地方的假 `Remark` Model（还被 `admin.py` 误注册） | 全部显式具名导入；删调试语句；删假 Model 与错误 admin 注册 |

**一个要如实说明的点**：bug 1 在页面表现上其实被模板的
`{% if i.aid == article.id %}` 二次过滤兜住了，用户看不到串台评论；但 view 层
查询了全表数据再让模板丢弃，是典型的分层失守——数据过滤该在数据层做。
修复后传给模板的评论从 2 条降为 1 条，SQL 从 2 条降为 1 条。

对照 Java：相当于 Service 层 `findAll()` 查全表，再让 JSP/Thymeleaf 用 `if` 过滤——
结果虽对，但查了大量无用数据，且逻辑散落在两层，哪天模板改了就漏。

## 第 4 阶段选学：Day10 自定义中间件对照

`my_blog/middleware.py` 对照 `Day10/itstyle/news/middleware.py` 的 `SimpleMiddleware`，
给出两个现代版实现，验证脚本 `verify_middleware.py`：

```bash
../../.venv/Scripts/python.exe verify_middleware.py
```

| Day10 原版问题 | 现代版修法 |
|---|---|
| `print(request.method)` / `print(request.path)` 调试残留 | `RequestLogMiddleware` 用 `logging` 记录 method/path/status/耗时 |
| 白名单写死 `'/login/'`，但 `urls.py` 里没有该路由（实际登录页是 `'/'`）→ 访问任何页都被弹回，登录后也出不去 | `reverse()` 生成白名单，同时放行 `'/'` 和 `'/userprofile/login/'` |
| 手写 `request.session.get('user')` 绕过 Django auth | 用 `request.user.is_authenticated` |
| 未登录一律 302，Ajax 拿到 302 不会跳转 | `X-Requested-With == 'XMLHttpRequest'` 时返回 401 JSON，浏览器页面才 302 + `?next=` |
| 继承 `MiddlewareMixin`（旧式） | `__init__(get_response)` + `__call__(request)` 现代写法 |

`RequestLogMiddleware` 已在 `settings.MIDDLEWARE` 启用；`LoginRequiredMiddleware` 默认注释，
验证时用 `override_settings` 临时开启，不影响其他页面回归。

实测日志：`INFO:my_blog.middleware:GET / -> 200 (34.9ms)`；5 个用例全 PASS。
对照 Java：≈ Spring 的 `OncePerRequestFilter` / `HandlerInterceptor`，
前置钩子返回响应即短路，view 不执行；`process_exception` ≈ `HandlerExceptionResolver`。

## 与原项目的关系

- 原 `Day16/Open-ITBlog` 零改动，`git status` 里没有它的 diff。
- `db.sqlite3` 是运行产物，已在 practice 仓库的 `.gitignore` 中排除。
- `seed_and_check.py` 幂等：重复运行不会重复插入用户和文章。

## 这一课学到的

1. Django 模板标签的演进：`staticfiles` → `static`（3.0）
2. 第三方 app 是升级时的最大风险点：项目自身代码没问题，卡在一个包上
3. `ALLOWED_HOSTS` 的作用与测试客户端的 `testserver`
4. `@login_required` 的未登录行为：302 + `?next=` 参数
5. `set_password()` 与直接赋值 `password` 的区别（前者才做哈希）
