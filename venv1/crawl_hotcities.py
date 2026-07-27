# -*- coding: utf-8 -*-
"""crawl_hotcities.py — 使用 crawl4ai 抓取 OTA（同程/携程）首页的"热门旅游城市"榜单。

运行在独立 venv_crawl 环境（含 Playwright），由 web_kimi.py 通过 subprocess 调用，
把重型爬虫依赖与现有 Streamlit 应用运行环境隔离。

用法:
    python crawl_hotcities.py

标准输出(仅一行 JSON):
    {"ok": true, "source": "同程旅行", "cities": ["广州", "三亚", ...]}
    {"ok": false, "source": "未找到", "cities": []}
"""
import sys
import os
import json
import asyncio
import urllib.parse

from crawl4ai import AsyncWebCrawler, BrowserConfig, CrawlerRunConfig, CacheMode
from lxml import html as lxml_html
from travel_parse import _parse_hot_cities

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

# 主源：同程旅行首页；回退：携程首页
SOURCES = [
    ("同程旅行", "https://www.ly.com/"),
    ("携程", "https://www.ctrip.com/"),
]


async def _fetch(url):
    """用 crawl4ai 抓取页面 HTML（已绕过基本反爬、执行 JS），失败返回 None。"""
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


async def _run():
    for source_name, url in SOURCES:
        html = await _fetch(url)
        if not html:
            continue
        cities = _parse_hot_cities(lxml_html.fromstring(html))
        if cities:
            return {"ok": True, "source": source_name, "cities": cities[:20]}
    return {"ok": False, "source": "未找到", "cities": []}


def main():
    try:
        data = asyncio.run(_run())
    except Exception as e:
        data = {"ok": False, "source": "异常", "cities": [], "error": str(e)}
    print(json.dumps(data, ensure_ascii=False))


if __name__ == "__main__":
    main()
