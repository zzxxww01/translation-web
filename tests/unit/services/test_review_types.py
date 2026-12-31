import pytest

from src.services.review_types import classify


def msg(text="", mime=""):
    return dict(text=text, files=[dict(mimetype=mime)] if mime else [])


@pytest.mark.parametrize("messages,expected", [
    ([msg("QRT launch")], "转发配文"),
    ([msg("News"), msg("<@U123> can we QT this <https://example.org> with …", "image/png")], "转发配文"),
    ([msg("News"), msg("<https://example.com>\nQT RT:\nquote")], "转发配文"),
    ([msg("<!subteam^S1> Notice\nPost 1 is a QT of <https://example.org>")], "转发配文"),
    ([msg("Post 1 quote-posts another post")], "转发配文"),
    ([msg("请帮忙翻译这条引用转发配文")], "转发配文"),
    ([msg("Draft"), msg("<@U123> reply to <https://example.test> with\n\nYes!", "image/png")], "回复文案"),
    ([msg("New reply")], "回复文案"),
    ([msg("<@U1> please reply to this DM")], "私信回复"),
    ([msg("帮我回复这条私信")], "私信回复"),
    ([msg("Please translate this DM into Chinese")], "文字帖"),
    ([msg("不用回复私信，翻译这条帖子即可")], "文字帖"),
    ([msg("How to reply to a DM")], "文字帖"),
    ([msg("帮我翻译这条评论回复")], "回复文案"),
    ([msg("不需要转发配文"), msg("Please don't reply to me.")], "文字帖"),
    ([msg("The report discusses the reply to a quote tweet in passing.")], "文字帖"),
    ([msg("General news"), msg("Looks good"), msg("Reply to https://example.com", "image/png")], "文字帖"),
    ([msg("New project"), msg("", "image/jpeg"), msg("", "video/mp4")], "视频配文"),
    ([msg("Audio", "audio/mpeg")], "音频配文"),
    ([msg("New report", "image/png")], "图文帖"),
    ([msg("See https://example.com/reply/qt")], "文字帖"),
    ([msg("Folks, if you are on the list you have not posted - need your posts ASAP!\n• <@U1>\n• <@U2>")], "内部提醒"),
    ([msg("If you are on the list you have not posted. Need your posts ASAP! <@U1>")], "文字帖"),
    ([msg("Post: if you are on the list you have not posted - need your posts. <@U1> <@U2>")], "文字帖"),
    ([msg("New chip progress <@U1> <@U2>")], "文字帖"),
])
def test_classification_is_about_the_requested_copy_not_later_discussion(messages, expected):
    assert classify("帖子", messages) == expected


def test_formats_and_unknown_material():
    assert classify("文章", [msg("News", "image/png")]) == "长文翻译"
    assert classify("短讯", [msg("Hi!")]) == "短讯"
    assert classify("短讯", [msg("reply")]) == "回复文案"
    assert classify("帖子", []) == "帖子"
    assert classify("海报", [msg()]) == "海报"
