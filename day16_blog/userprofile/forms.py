#!/usr/bin/env python
# -*- coding: utf-8 -*-  
'''
@author: xiaoshui
@contact: opsonly.com@gmail.com
@file: forms.py
@time: 2018/11/20 10:21
@desc:
'''

from django import  forms
from django.contrib.auth.models import User


class UserLoginForm(forms.Form):
    username = forms.CharField()
    password = forms.CharField()


class UserRegisterForm(forms.ModelForm):
    # 修复说明（对照原代码）：
    #   1. 原代码把 password 重复定义两次（第 22、23 行），第二次覆盖第一次；
    #   2. 缺 password2 字段，但模板里有这个输入框，Django 会忽略未声明的字段；
    #   3. clean_password2 因此永远不被调用 —— 确认密码形同虚设。
    # 修法：显式声明两个 PasswordInput 字段，clean 方法第一个参数必须是 self。
    password = forms.CharField(widget=forms.PasswordInput, label='设置密码')
    password2 = forms.CharField(widget=forms.PasswordInput, label='确认密码')

    class Meta:
        model = User
        fields = ('username', 'email')   # password 不在 Model 字段里，由上面显式声明

    def clean_password2(self):
        # Django 按字段声明顺序调用 clean_<field>()，password 先于 password2，
        # 所以这里 cleaned_data 里已经能读到 password。
        password = self.cleaned_data.get('password')
        password2 = self.cleaned_data.get('password2')
        if password and password2 and password != password2:
            raise forms.ValidationError('两次输入的密码不一致，请重新输入')
        return password2