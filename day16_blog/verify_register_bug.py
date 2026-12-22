"""复现 userprofile/forms.py 的注册校验 bug。

现象：模板有 password2 输入框，但表单类里没有 password2 字段，
clean_password2() 永远不被调用 → 两次密码不一致照样注册成功。
"""
import os

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'my_blog.settings')

import django
django.setup()

from django.contrib.auth.models import User
from django.test import Client

from userprofile.forms import UserRegisterForm


def main():
    print('=== 表单结构 ===')
    form = UserRegisterForm()
    print('  字段:', list(form.fields.keys()), ' <- 没有 password2')
    print('  clean_password2 方法存在:', hasattr(form, 'clean_password2'),
          '<- 存在但永远不会被调用')

    print('\n=== 用不一致的密码提交注册 ===')
    c = Client()
    data = {
        'username': 'bugtest',
        'email': 'bug@example.com',
        'password': 'CorrectPass123',
        'password2': 'TotallyDifferent999',   # 故意不一致
    }
    resp = c.post('/userprofile/register/', data)
    print(f'  HTTP 状态: {resp.status_code} (302=注册成功并跳转，200=表单被拒)')
    print(f'  跳转目标: {resp.get("Location", "(无)")}')

    user = User.objects.filter(username='bugtest').first()
    if user:
        print(f'  [BUG 复现] 用户 bugtest 被创建，密码哈希前缀={user.password[:20]}...')
        print(f'  实际校验密码 CorrectPass123 -> {user.check_password("CorrectPass123")}')
        print(f'  错误密码 TotallyDifferent999 -> {user.check_password("TotallyDifferent999")}')
        print('  => 两次输入不一致却注册成功，确认密码形同虚设')
    else:
        print('  用户未创建（校验生效）')

    print('\n=== 清理测试数据 ===')
    n, _ = User.objects.filter(username='bugtest').delete()
    print(f'  删除 {n} 条记录')


if __name__ == '__main__':
    main()
