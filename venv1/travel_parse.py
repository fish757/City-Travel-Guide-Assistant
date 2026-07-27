# -*- coding: utf-8 -*-
"""travel_parse.py — 百科页面解析（纯 lxml，不依赖 crawl4ai）。

同时兼容百度百科「现代结构」与「旧版/服务端渲染结构」，以及维基百科结构。
被 crawl_travel.py（crawl4ai 路径）与 web_kimi.py 的 requests 回退路径共用，
保证两种抓取方式解析结果一致。
"""
from lxml import html as lxml_html


def _parse_baike(tree):
    """从百度百科 DOM 抽取 (summary_list, infobox_dict)。"""
    summary, infobox = [], {}

    # 摘要容器：现代结构 class 含 lemmaSummary / J-summary；旧结构 lemma-summary / summary-p
    sum_divs = tree.xpath(
        '//div[contains(@class,"lemma-summary")] | //div[contains(@class,"summary-p")]'
    )
    if not sum_divs:
        sum_divs = tree.xpath(
            '//div[contains(@class,"lemmaSummary")] | //div[contains(@class,"J-summary")]'
        )
    for div in sum_divs:
        for p in div.xpath('.//p'):
            txt = p.text_content().strip()
            if txt:
                summary.append(txt)
        if not summary:  # 没有 <p> 时退而取整个容器文本
            txt = div.text_content().strip()
            if txt:
                summary.append(txt)
        if len(summary) >= 3:
            break

    # 基本信息：现代结构 itemWrapper(dt=键, dd=值)
    items = tree.xpath('//div[contains(@class,"basic-info")]//div[contains(@class,"itemWrapper")]')
    if items:
        for item in items[:14]:
            dts = item.xpath('.//dt')
            dds = item.xpath('.//dd')
            if dts and dds:
                k = dts[0].text_content().strip()
                v = dds[0].text_content().strip()
                if k and v:
                    infobox[k] = v[:200]
    else:
        # 旧结构 tr/th/td 兜底
        for row in tree.xpath('//div[contains(@class,"basic-info")]//tr')[:14]:
            th = row.xpath('./th')
            td = row.xpath('./td')
            if th and td:
                k = th[0].text_content().strip()
                v = td[0].text_content().strip()
                if k and v:
                    infobox[k] = v[:200]
    return summary, infobox


def _parse_wiki(tree):
    """从维基百科 DOM 抽取 (summary_list, infobox_dict)。"""
    summary, infobox = [], {}
    for p in tree.xpath('//div[@id="mw-content-text"]//p'):
        txt = p.text_content().strip()
        if txt:
            summary.append(txt)
        if len(summary) >= 3:
            break
    for row in tree.xpath('//table[contains(@class,"infobox")]//tr')[:14]:
        th = row.xpath('./th')
        td = row.xpath('./td')
        if th and td:
            k = th[0].text_content().strip()
            v = td[0].text_content().strip()
            if k and v:
                infobox[k] = v[:200]
    return summary, infobox


# 常见旅游城市/目的地白名单，用于从 OTA 首页“热门城市”小部件中过滤出真实城市名
_HOT_KNOWN = set(
    "北京 上海 广州 深圳 杭州 成都 西安 三亚 厦门 重庆 武汉 南京 长沙 青岛 "
    "丽江 大理 苏州 天津 昆明 桂林 贵阳 拉萨 哈尔滨 沈阳 济南 郑州 合肥 南昌 福州 "
    "南宁 海口 兰州 西宁 银川 乌鲁木齐 呼和浩特 香港 澳门 大连 宁波 无锡 佛山 "
    "东莞 珠海 汕头 洛阳 开封 井冈山 延安 张家界 黄山 武夷山 普陀山 千岛湖 "
    "北戴河 太湖 西湖 外滩 故宫 长城 兵马俑 鼓浪屿 婺源 凤凰 喀什 伊犁 呼伦贝尔 "
    "香格里拉 九寨沟 峨眉山 泰山 华山 衡山 恒山 嵩山".split()
)


def _parse_hot_cities(tree, known=None):
    """从 OTA 首页“热门城市/热门目的地”小部件抽取有序城市榜单。

    策略：定位含关键词的容器（向上找祖先），收集其中已知城市链接（按文档顺序去重）。
    返回城市名列表（已去重、保序）。
    """
    known = known or _HOT_KNOWN
    cities = []
    for kw in ("热门城市", "热门目的地"):
        for node in tree.xpath(f'//*[contains(text(),"{kw}")]'):
            anc = node
            for _ in range(5):
                anc = anc.getparent()
                if anc is None:
                    break
                for a in anc.xpath('.//a'):
                    t = a.text_content().strip()
                    if t in known and t not in cities:
                        cities.append(t)
                if len(cities) >= 30:
                    break
            if len(cities) >= 30:
                break
    return cities
