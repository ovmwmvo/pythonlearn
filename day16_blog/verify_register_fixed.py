"""验证 userprofile/forms.py 修复后的注册校验。

对照 verify_register_bug.py（bug 复现版）：
  修复前：两次密码不一致照样 302 注册成功
  修复后：不一致 -> 表单拒绝、不创建用户；一致 -> 注册成功且密码正确哈希
"""
import os

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'my_blog.settings')

import django
django.setup()

from django.contrib.auth.models import User
from django.test import Client

from userprofile.forms import UserRegisterForm


def main():
    print('=== 表单结构（修复后）===')
    form = UserRegisterForm()
    print('  字段:', list(form.fields.keys()))
    assert 'password2' in form.fields, 'password2 字段缺失'

    c = Client()

    print('\n=== 用例 1：两次密码不一致 ===')
    resp = c.post('/userprofile/register/', {
        'username': 'fixed_mismatch',
        'email': 'mismatch@example.com',
        'password': 'CorrectPass123',
        'password2': 'TotallyDifferent999',
    })
    created = User.objects.filter(username='fixed_mismatch').exists()
    print(f'  HTTP 状态: {resp.status_code} (200=表单被拒，302=错误地注册成功)')
    print(f'  用户被创建: {created}')
    ok1 = resp.status_code == 200 and not created
    print(f'  [{"PASS" if ok1 else "FAIL"}] 不一致密码被拒绝，且不创建用户')

    print('\n=== 用例 2：两次密码一致 ===')
    resp = c.post('/userprofile/register/', {
        'username': 'fixed_ok',
        'email': 'ok@example.com',
        'password': 'SamePass123',
        'password2': 'SamePass123',
    })
    user = User.objects.filter(username='fixed_ok').first()
    print(f'  HTTP 状态: {resp.status_code} (302=注册成功并跳转)')
    print(f'  跳转目标: {resp.get("Location", "(无)")}')
    hashed = bool(user) and user.password.startswith('pbkdf2_sha256$')
    can_login = bool(user) and user.check_password('SamePass123')
    print(f'  用户被创建: {bool(user)}，密码已哈希: {hashed}，可正确登录: {can_login}')
    ok2 = resp.status_code == 302 and bool(user) and hashed and can_login
    print(f'  [{"PASS" if ok2 else "FAIL"}] 一致密码注册成功，密码正确哈希')

    print('\n=== 用例 3：表单层直接校验错误信息 ===')
    form = UserRegisterForm(data={
        'username': 'direct_test',
        'email': 'd@example.com',
        'password': 'AAA123',
        'password2': 'BBB456',
    })
    valid = form.is_valid()
    print(f'  is_valid(): {valid}')
    print(f'  错误信息: {form.errors.as_data().get("password2", [])}')
    ok3 = not valid and 'password2' in form.errors
    print(f'  [{"PASS" if ok3 else "FAIL"}] 错误挂在 password2 字段上')

    print('\n=== 清理测试数据 ===')
    n, _ = User.objects.filter(username__in=['fixed_mismatch', 'fixed_ok', 'direct_test']).delete()
    print(f'  删除 {n} 条记录')

    assert ok1 and ok2 and ok3, '存在失败的用例'
    print('\n全部通过：确认密码校验已真正生效')


if __name__ == '__main__':
    main()
