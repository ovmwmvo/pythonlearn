from django.contrib import admin

from .models import ArticlePost

admin.site.register(ArticlePost)

# 原代码在这里从 .forms 导入了一个 Remark Model 并注册到 admin，
# 但那是定义在 forms.py 里的死代码（不会建表），list_display 的字段也都不存在。
# 真正的评论 Model 在 remark.models.Remark，由 remark app 自行注册。