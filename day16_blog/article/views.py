import markdown
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.http import HttpResponse
from django.shortcuts import redirect, render

from .forms import ArticlePostForm, RemarkForm
from .models import ArticlePost
from message.models import Message
from remark.models import ArticleReply, Remark


# Create your views here.

def article_list(request):
    if request.user.is_authenticated:
        user_id = request.user.id
        #articles = ArticlePost.objects.filter(author_id=user_id)
        articles = ArticlePost.objects.all()
        context = { 'articles':articles }
        return  render(request,'article/list.html',context)
    else:
        articles = ArticlePost.objects.all()
        context = { 'articles':articles }
        return render(request,'article/list.html',context)

#login_required(login_url='/userprofile/login/')
def article_detail(request,id):
    article = ArticlePost.objects.get(id = id)
    remark = Remark.objects.filter(aid=id)   # 只取本篇评论
    article.body = markdown.markdown(article.body,
                                     extensions = [
                                         'markdown.extensions.extra',
                                         'markdown.extensions.codehilite',
                                         'markdown.extensions.toc',
                                     ])

    # 删掉原来的 remark = Remark.objects.all()：它覆盖了上面的过滤，
    # 让 view 层把全站评论都传给模板，全靠模板 {% if i.aid == article.id %} 兜底。
    articleReply = ArticleReply.objects.all()  # 模板里按 modelsid==评论id 嵌套匹配，无需在此过滤
    context = {
        'article': article,
        'remark': remark,
        'articleReply': articleReply,
    }
    return  render(request,'article/detail.html',context)



@login_required(login_url='/userprofile/login/')
def article_create(request):
    if request.method == "POST":
        article_post_form = ArticlePostForm(data=request.POST)
        if article_post_form.is_valid():
            new_article = article_post_form.save(commit=False)
            user_id = request.user.id
            new_article.author = User.objects.get(id=user_id)
            new_article.save()
            return redirect("article:article_list")
        else:
            return HttpResponse("表单内容有误，请重新填写。")
    else:
        article_post_form = ArticlePostForm()
        context = { 'article_post_form':article_post_form }
        return render(request,'article/create.html',context)

@login_required(login_url='/userprofile/login/')
def article_delete(request,id):
    article = ArticlePost.objects.get(id=id)
    article.delete()
    return redirect("article:article_list")

@login_required(login_url='/userprofile/login/')
def article_update(request,id):
    article = ArticlePost.objects.get(id=id)
    if request.method == 'POST':
        article_post_form = ArticlePostForm(data=request.POST)

        if article_post_form .is_valid():
            article.title = request.POST['title']
            article.body = request.POST['body']
            article.save()

            return redirect("article:article_detail",id = id)
        else:
            return HttpResponse("表单内容有误，请重新填写")

    else:
        article_post_form = ArticlePostForm()
        context = {'article':article,'article_post_form':article_post_form}
        return render(request,'article/update.html',context)

def remark(request):
    if request.method == "POST":
        form = RemarkForm(request.POST)
        if form.is_valid():
            # 原代码把 subject/mail/topic/message/cc_myself 赋给 remark.models.Remark，
            # 但那个 Model 只有 name/text/aid —— 这些赋值全部无效，save() 只会写入空记录。
            # 留言板真正的 Model 是 message.models.Message，改用并记录到 text。
            Message.objects.create(
                name=form.cleaned_data['subject'],
                email=form.cleaned_data['mail'],
                text='[{}] {}'.format(form.cleaned_data['topic'], form.cleaned_data['message']),
            )
    else:
        form = RemarkForm()

    ctx = {
        'form': form,
        'ties': Message.objects.all(),
    }

    return render(request, 'article/message.html', ctx)

def article_own(request):
    articles = ArticlePost.objects.filter(author_id=request.user.id)


    # articles.body = markdown.markdown(articles.body,
    #                                  extensions = [
    #                                      'markdown.extensions.extra',
    #                                      'markdown.extensions.codehilite',
    #                                      'markdown.extensions.toc',
    #                                  ])
    context = {'articles': articles}
    return  render(request,'article/own.html',context)


def searchtag(request,category):
    tag = category
    articles = ArticlePost.objects.filter(category=category)

    context = {
        'articles':articles,
    }
    return render(request,'article/tag.html',context)