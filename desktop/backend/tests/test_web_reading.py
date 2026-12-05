import asyncio
import base64

import httpx
import pytest

from yumefriend.tools import bing_search, read_webpage


def test_bing_wrapper_resolves_to_original_page(monkeypatch):
    target = "https://example.org/article"
    encoded = base64.urlsafe_b64encode(target.encode()).decode().rstrip("=")
    html = f'<li class="b_algo"><h2><a href="https://www.bing.com/ck/a?u=a1{encoded}">原文</a></h2><div class="b_caption"><p>摘要</p></div></li>'
    client = httpx.AsyncClient
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text=html))
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: client(transport=transport, **kwargs))
    results = asyncio.run(bing_search("好奇"))
    assert results == [{"title": "原文", "url": target, "snippet": "摘要"}]


@pytest.mark.parametrize("content_type,html,expected", [
    ("text/html", "<title>标题</title><article><h1>正文标题</h1><p>实际正文</p><script>广告脚本</script></article><nav>导航</nav>", "正文标题\n实际正文"),
    ("text/html", "<body><p>普通网页正文</p><footer>页脚</footer></body>", "普通网页正文"),
    ("text/html", "<body><script>跳转脚本</script></body>", None),
    ("application/pdf", "<article>不是 HTML</article>", None),
])
def test_web_reading_extracts_visible_body_only(monkeypatch, content_type, html, expected):
    client = httpx.AsyncClient
    transport = httpx.MockTransport(lambda request: httpx.Response(
        200, text=html, headers={"content-type": content_type},
    ))
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: client(transport=transport, **kwargs))
    page = asyncio.run(read_webpage("https://example.org/article"))
    if expected is None:
        assert page is None
    else:
        assert page["text"] == expected
        assert page["url"] == "https://example.org/article"
