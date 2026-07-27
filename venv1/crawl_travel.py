# -*- coding: utf-8 -*-
"""crawl_travel.py — 使用 crawl4ai 抓取景点 / 城市百科信息。

本脚本运行在独立的 venv_crawl 环境（含 Playwright），由 web_kimi.py 通过
subprocess 调用，从而把重型爬虫依赖与现有 Streamlit 应用运行环境隔离。

用法:
    python crawl_travel.py <query>

标准输出(仅一行 JSON):
    {"ok": true, "source": "百度百科", "summary": "...", "infobox": {...}}
    {"ok": false, "source": "未找到", "summary": "", "infobox": {}}
"""
import sys
import os
import json
import asyncio
import urllib.parse

from crawl4ai import AsyncWebCrawler, BrowserConfig, CrawlerRunConfig, CacheMode
from lxml import html as lxml_html
from travel_parse import _parse_baike, _parse_wiki

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")


async def _fetch(url):
    """用 crawl4ai 抓取页面 HTML（已绕过基本反爬、执行 JS），失败返回 None。"""
    # 说明：Playwright 的 launch(headless=True) 会去加载独立的 chrome-headless-shell
    # 内核（需额外下载）。这里改用 headless=False + --headless=new，直接复用已下载好的
    # 完整 Chromium，既保持无头运行，又避免依赖缺失的无头壳。
    browser_conf = BrowserConfig(
        browser_type="chromium",
        headless=False,
        user_agent=UA,
        extra_args=["--headless=new"],
    )
    run_conf = CrawlerRunConfig(
        cache_mode=CacheMode.BYPASS,
        page_timeout=30000,
    )
    async with AsyncWebCrawler(config=browser_conf) as crawler:
        result = await crawler.arun(url=url, config=run_conf)
        if getattr(result, "success", False) and getattr(result, "html", None):
            return result.html
    return None


async def _run(query):
    title = query.strip()

    # 主源：百度百科（crawl4ai 可绕过其基础反爬）
    html = await _fetch("https://baike.baidu.com/item/" + urllib.parse.quote(title))
    if html:
        s, ib = _parse_baike(lxml_html.fromstring(html))
        if s or ib:
            return {"ok": True, "source": "百度百科",
                    "summary": "\n".join(s)[:1200], "infobox": ib}

    # 回退：维基百科中文
    html = await _fetch("https://zh.wikipedia.org/wiki/" + urllib.parse.quote(title))
    if html:
        s, ib = _parse_wiki(lxml_html.fromstring(html))
        if s or ib:
            return {"ok": True, "source": "维基百科",
                    "summary": "\n".join(s)[:1200], "infobox": ib}

    return {"ok": False, "source": "未找到", "summary": "", "infobox": {}}


def main():
    if len(sys.argv) < 2:
        print(json.dumps({"ok": False, "source": "未找到",
                          "summary": "", "infobox": {}}, ensure_ascii=False))
        return
    query = sys.argv[1]
    try:
        data = asyncio.run(_run(query))
    except Exception as e:  # 任何异常都降级，由调用方回退到 requests 逻辑
        data = {"ok": False, "source": "异常", "summary": str(e), "infobox": {}}
    print(json.dumps(data, ensure_ascii=False))


if __name__ == "__main__":
    main()
