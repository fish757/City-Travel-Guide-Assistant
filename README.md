# 城市旅游规划助手 (City Travel Guide Assistant)

基于 Streamlit 的旅游对话助手，集成天气 / 路线 / 景点百科等工具，并通过 Crawl4AI 实时抓取百度、维基百科内容在页面直接展示。

## 环境结构

本项目把依赖放在独立虚拟环境中，源码只保留在 `venv1/`：

| 目录 | 作用 |
| --- | --- |
| `venv/` | 主程序运行环境（Streamlit + LangChain + OpenAI） |
| `venv_crawl/` | 爬虫运行环境（Crawl4AI + Playwright） |
| `venv1/` | 应用源码（**需要提交的部分**） |

> 虚拟环境与密钥（`.env`）已在 `.gitignore` 中排除，不会进入版本库。

## 安装

```bash
# 1. 主程序环境
python -m venv venv
venv\Scripts\python.exe -m pip install -r requirements.txt

# 2. 爬虫环境
python -m venv venv_crawl
venv_crawl\Scripts\python.exe -m pip install -r requirements_crawl.txt
venv_crawl\Scripts\python.exe -m playwright install chromium
```

## 配置

复制 `venv1/.env.example` 为 `venv1/.env`，填入：

- `BAIDU_MAP_AK`：百度地图 API Key（https://lbsyun.baidu.com/）
- `TOKENHUB_API_KEY`：大模型 API Key

## 运行

```bash
venv\Scripts\python.exe -m streamlit run venv1/web_kimi.py --server.port 8501
```

打开 http://localhost:8501 即可使用。在「🔍 爬虫预览」面板输入景点名（或点快速按钮）即可直接抓取并显示百科内容。

## 说明

- 爬虫走 Crawl4AI + Chromium，首次需执行 `playwright install chromium`，否则会抓取失败。
- 页面爬虫面板使用同进程直接调用爬虫模块，避免跨虚拟环境子进程在 Web 环境下失效。
