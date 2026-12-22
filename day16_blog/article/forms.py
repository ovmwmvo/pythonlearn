#!/usr/bin/env python
# -*- coding: utf-8 -*-  
'''
@author: xiaoshui
@contact: opsonly.com@gmail.com
@file: forms.py
@time: 2018/11/19 16:39
'''

from django import forms
from .models import ArticlePost

class ArticlePostForm(forms.ModelForm):
    class Meta:
        model = ArticlePost
        fields = ('title','body','category')


TOPIC_CHOICES=(
    ('level1','Bad'),
    ('level2','Soso'),
    ('level3','Good'),
)

class RemarkForm(forms.Form):
    subject=forms.CharField(max_length=100,label='Mark Board')
    mail=forms.EmailField(label='email')
    topic=forms.ChoiceField(choices=TOPIC_CHOICES,label='choose one topic')
    message=forms.CharField(label='content for mark',widget=forms.Textarea)
    cc_myself=forms.BooleanField(required=False,label='watch this tie')

# 原代码在这里还定义了一个 class Remark(models.Model)，但 Model 必须定义在
# models.py 里才会被 makemigrations 登记建表；放在 forms.py 里是死代码，
# 且与 remark.models.Remark 同名不同结构，极易混淆。已删除。
