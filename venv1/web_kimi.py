# pip install langchain-openai langchain-core langchain streamlit requests
import sys
import os
try:
    sys.stdout.reconfigure(encoding='utf-8')
except (AttributeError, OSError, ValueError):
    # stdout 不支持 reconfigure（如 Streamlit 接管后、或被重定向到管道）时忽略
    pass
from dotenv import load_dotenv
load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), '.env'))
import streamlit as st
from datetime import datetime
st.set_page_config(layout="wide", page_title="Kimi旅游助手", page_icon="🌍")
from langchain_openai import ChatOpenAI
from langchain_core.messages import HumanMessage, SystemMessage, AIMessage, ToolMessage
from langchain_core.tools import tool
import requests, random, json, uuid, time, subprocess, asyncio

BAIDU_MAP_AK = os.getenv("BAIDU_MAP_AK", "X7SwCb0Ns8gVDpJ5ZzvbWIdvDBcoRniM")

# 防止模型无限调用工具：单轮对话中工具调用的最大轮次
MAX_TOOL_ROUNDS = 4

HOT_CITIES = ["北京", "上海", "广州", "深圳", "杭州", "成都", "西安", "三亚", "厦门", "重庆"]

# crawl4ai 爬虫（独立 venv_crawl，可绕过基本反爬）—— 与现有 app 运行环境隔离
_CRAWL_DIR = os.path.dirname(os.path.abspath(__file__))                       # venv1 目录
_CRAWL_SCRIPT = os.path.join(_CRAWL_DIR, "crawl_travel.py")
_CRAWL_PY = os.path.normpath(os.path.join(_CRAWL_DIR, "..", "venv_crawl", "Scripts", "python.exe"))
_CRAWL_HOT_SCRIPT = os.path.join(_CRAWL_DIR, "crawl_hotcities.py")
# 让主 venv 也能 import venv_crawl 里安装的 crawl4ai / lxml，用于同进程直接调用（避开 subprocess 在 Streamlit 中的偶发问题）
_CRAWL_VENV_ROOT = os.path.normpath(os.path.join(_CRAWL_DIR, "..", "venv_crawl"))
_CRAWL_SITE_PACKAGES = os.path.join(_CRAWL_VENV_ROOT, "Lib", "site-packages")

def baidu_api_request(service_url, params):
    if not BAIDU_MAP_AK or BAIDU_MAP_AK == "你的百度地图AK":
        return "未配置百度地图AK，请前往 https://lbsyun.baidu.com 注册获取免费密钥"
    base_url = "https://api.map.baidu.com"
    params["ak"] = BAIDU_MAP_AK
    try:
        response = requests.get(f"{base_url}{service_url}", params=params, timeout=15)
        print(f"API URL: {base_url}{service_url}")
        print(f"API Params: {params}")
        print(f"API Response status: {response.status_code}")
        print(f"API Response text length: {len(response.text)}")
        print(f"API Response text: {response.text[:1000]}")
        if not response.text.strip():
            return f"网络请求失败：响应为空，状态码={response.status_code}"
        data = response.json()
        if data.get("status") != 0:
            msg = data.get("message", "未知错误")
            err_map = {"AK参数不存在":"百度地图AK未配置或配置错误","请求被限制":"接口请求被限流，请稍后重试","INVALID_REQUEST":"无效的请求参数","APP服务被禁用":"APP服务被禁用，请检查AK权限配置"}
            return err_map.get(msg, f"API调用失败：{msg}")
        return json.dumps(data, ensure_ascii=False)
    except requests.exceptions.Timeout: return "请求超时，请稍后重试"
    except requests.exceptions.RequestException as e: return f"网络请求失败：{str(e)}"
    except Exception as e: return f"请求异常：{str(e)}"

@st.cache_data(show_spinner=False, ttl=3600)
def geocoding(city_name):
    result = baidu_api_request("/geocoding/v3", {"address": city_name, "output": "json"})
    if result.startswith(("未配置", "百度地图AK", "请求", "网络", "API调用")): return result
    try:
        data = json.loads(result)
        if not data.get("result"): return f"未找到城市：{city_name}"
        loc = data["result"].get("location", {})
        return json.dumps({"city": city_name, "location": {"lat": loc.get("lat", ""), "lng": loc.get("lng", "")}, "district": data["result"].get("addressComponent", {}).get("district", ""), "formatted_address": data["result"].get("formatted_address", "")}, ensure_ascii=False)
    except: return f"地理编码解析失败：{city_name}"

def check_baidu_ak_validity():
    if not BAIDU_MAP_AK or BAIDU_MAP_AK == "你的百度地图AK":
        return {"status": "error", "message": "❌ 百度AK未配置，请填写代码顶部的BAIDU_MAP_AK变量"}
    try:
        result = baidu_api_request("/geocoding/v3", {"address": "北京", "output": "json"})
        if result.startswith(("未配置", "百度地图AK", "请求", "网络", "API调用")):
            return {"status": "error", "message": f"❌ {result}"}
        return {"status": "success", "message": "✅ 百度地图AK配置正常，天气/路线工具可正常运行"}
    except Exception as e:
        return {"status": "error", "message": f"❌ 网络异常，工具调用功能将失效：{str(e)}"}

@tool
def get_weather(city_name: str):
    """查询城市多日天气预报"""
    geocode_result = geocoding(city_name)
    if geocode_result.startswith(("未配置", "百度地图AK", "请求", "网络", "API调用", "未找到", "地理编码")): return geocode_result
    try:
        geocode_data = json.loads(geocode_result)
        loc = geocode_data["location"]
        result = baidu_api_request("/weather/v1/", {"location": f"{loc['lng']},{loc['lat']}", "output": "json", "ak": BAIDU_MAP_AK, "data_type": "all"})
        if result.startswith(("未配置", "百度地图AK", "请求", "网络", "API调用")): return result
        data = json.loads(result)
        if not data.get("result"): return "天气数据获取失败"
        w = data["result"]
        
        map_url = build_static_map_url(loc["lng"], loc["lat"], zoom=10)
        
        return json.dumps({"city": city_name, "now": {"temp": w.get("now", {}).get("temp", ""), "text": w.get("now", {}).get("text", ""), "wind_dir": w.get("now", {}).get("wind_dir", ""), "wind_scale": w.get("now", {}).get("wind_scale", ""), "humidity": w.get("now", {}).get("humidity", "")}, "forecast": w.get("forecasts", [])[:5], "update_time": w.get("update_time", ""), "map_url": map_url}, ensure_ascii=False)
    except Exception as e: return f"天气查询异常：{str(e)}"

@tool
def get_travel_route(city: str, day_num: int = 3):
    """获取城市景点、美食、住宿信息及路线规划"""
    try:
        geocode_result = geocoding(city)
        if geocode_result.startswith(("未配置", "百度地图AK", "请求", "网络", "API调用", "未找到", "地理编码")):
            loc = {"lng": 0, "lat": 0}
        else:
            geocode_data = json.loads(geocode_result)
            loc = geocode_data.get("location", {"lng": 0, "lat": 0})
        
        llm_summary = ChatOpenAI(model="kimi-k2.7-code", api_key=st.session_state.get("tokenhub_key") or os.getenv("TOKENHUB_API_KEY", "sk-riRZBSOBkpfsAUQFYBh0VsX2jYUr9WbV6WxuVFJbgIWKZClh"), base_url="https://tokenhub.tencentmaas.com/v1", temperature=1, max_tokens=3000)
        prompt = f"""请为{city}{day_num}日游提供详细的旅游攻略，包括：
1. 必去景点（6个）
2. 特色美食（4个）
3. 推荐住宿（4个）
4. {day_num}天行程规划建议

请以JSON格式返回，不要包含任何额外文字。JSON结构如下：
{{
    "city": "{city}",
    "day_num": {day_num},
    "location": {{}},
    "attractions": [{{"name": "景点名", "address": "地址", "type": "类型"}}],
    "food": [{{"name": "美食名", "address": "推荐店铺", "type": "类型"}}],
    "hotels": [{{"name": "酒店名", "address": "地址", "type": "类型"}}],
    "suggestion": "行程建议"
}}"""
        result = llm_summary.invoke([HumanMessage(content=prompt)])
        content = str(result.content).strip()
        if content.startswith('```json'):
            content = content.replace('```json', '').replace('```', '').strip()
        
        try:
            travel_data = json.loads(content)
            attractions = travel_data.get("attractions", [])
            markers = []
            
            for i, attr in enumerate(attractions):
                name = attr.get("name", "")
                address = attr.get("address", "")
                search_addr = f"{city}{address}" if address else f"{city}{name}"
                geo_result = geocoding(search_addr)
                if not geo_result.startswith(("未配置", "百度地图AK", "请求", "网络", "API调用", "未找到", "地理编码")):
                    try:
                        geo_data = json.loads(geo_result)
                        attr_loc = geo_data.get("location", {})
                        if attr_loc.get("lng") and attr_loc.get("lat"):
                            markers.append({
                                "lng": attr_loc["lng"],
                                "lat": attr_loc["lat"],
                                "color": "blue",
                                "label": str(i+1)
                            })
                    except:
                        pass
            
            if markers and loc.get("lng") and loc.get("lat"):
                map_url = build_static_map_url(loc["lng"], loc["lat"], zoom=12, markers=markers)
                travel_data["map_url"] = map_url
                travel_data["center"] = loc
                travel_data["markers"] = markers
            
            return json.dumps(travel_data, ensure_ascii=False)
        except:
            return content
    except Exception as e: return f"旅游路线查询异常：{str(e)}"

@tool
def get_driving_route(origin: str, destination: str):
    """计算两地之间的驾车路线规划"""
    for name, val in [("起点", origin), ("终点", destination)]:
        geo = geocoding(val)
        if geo.startswith(("未配置", "百度地图AK", "请求", "网络", "API调用", "未找到", "地理编码")):
            return f"{name}位置解析失败：{geo}"
        if name == "起点": origin_data = json.loads(geo)
        else: dest_data = json.loads(geo)
    try:
        origin_loc, dest_loc = origin_data["location"], dest_data["location"]
        origin_region = origin_data.get("district", origin) if origin_data.get("district") else origin
        dest_region = dest_data.get("district", destination) if dest_data.get("district") else destination
        result = baidu_api_request("/direction/v2/driving", {"origin": f"{origin_loc['lng']},{origin_loc['lat']}", "destination": f"{dest_loc['lng']},{dest_loc['lat']}", "output": "json", "origin_region": origin_region, "destination_region": dest_region})
        if result.startswith(("未配置", "百度地图AK", "请求", "网络", "API调用")): return result
        data = json.loads(result)
        if not data.get("result"): return "路线规划失败"
        route = data["result"].get("routes", [])[0] if data["result"].get("routes") else {}
        
        path_points = []
        steps = route.get("steps", [])[:10]
        for step in steps:
            path = step.get("path", "")
            if path:
                coords = path.split(";")
                for coord in coords:
                    if coord:
                        lng, lat = coord.split(",")
                        path_points.append({"lng": float(lng), "lat": float(lat)})
        
        center_lng = (origin_loc["lng"] + dest_loc["lng"]) / 2
        center_lat = (origin_loc["lat"] + dest_loc["lat"]) / 2
        
        markers = [
            {"lng": origin_loc["lng"], "lat": origin_loc["lat"], "color": "green", "label": "起"},
            {"lng": dest_loc["lng"], "lat": dest_loc["lat"], "color": "red", "label": "终"}
        ]
        
        paths = [{"points": path_points}]
        
        map_url = build_static_map_url(center_lng, center_lat, zoom=10, markers=markers, paths=paths)
        
        return json.dumps({"origin": origin, "destination": destination, "distance": route.get("distance", ""), "duration": route.get("duration", ""), "steps": steps, "origin_location": origin_loc, "destination_location": dest_loc, "map_url": map_url}, ensure_ascii=False)
    except Exception as e: return f"驾车路线规划异常：{str(e)}"

@tool
def get_web_travel_info(query: str):
    """从公开百科（百度百科/维基百科）抓取景点或城市的百科介绍、基本信息（地址、开放时间、门票等）。优先使用 crawl4ai 绕过基础反爬，失败则回退到 requests。"""
    title = query.strip()
    data = _crawl4ai_fetch(title)        # 优先：crawl4ai（venv_crawl，可绕过基本反爬）
    if data is None:
        data = _requests_fetch(title)    # 回退：原始 requests + lxml 逻辑
    if not data or (not data.get("summary") and not data.get("infobox")):
        return f"未找到「{title}」的百科信息，请尝试更标准的名称（如：故宫、西湖、外滩）。"
    return json.dumps({
        "tool": "get_web_travel_info",
        "query": title,
        "source": data["source"],
        "summary": data["summary"][:1200],
        "infobox": data["infobox"],
    }, ensure_ascii=False)


def _requests_fetch(query: str):
    """原始请求方式（requests + lxml），作为 crawl4ai 不可用时的回退。返回 dict 或 None。"""
    try:
        import urllib.parse
        from lxml import html as lxml_html
        from travel_parse import _parse_baike, _parse_wiki

        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept-Language": "zh-CN,zh;q=0.9",
        }
        title = query.strip()
        summary_parts = []
        infobox = {}
        src = "未找到"

        # 主源：百度百科（国内可直连，服务端渲染）
        baike_url = "https://baike.baidu.com/item/" + urllib.parse.quote(title)
        try:
            r = requests.get(baike_url, headers=headers, timeout=15)
            r.encoding = "utf-8"
            if r.status_code == 200 and "验证" not in r.text[:500]:
                tree = lxml_html.fromstring(r.text)
                summary_parts, infobox = _parse_baike(tree)
                src = "百度百科"
        except requests.exceptions.RequestException:
            pass

        # 回退：维基百科中文
        if not summary_parts and not infobox:
            wiki_url = "https://zh.wikipedia.org/wiki/" + urllib.parse.quote(title)
            try:
                r2 = requests.get(wiki_url, headers=headers, timeout=15)
                r2.encoding = r2.apparent_encoding or "utf-8"
                if r2.status_code == 200:
                    tree2 = lxml_html.fromstring(r2.text)
                    summary_parts, infobox = _parse_wiki(tree2)
                    src = "维基百科"
            except requests.exceptions.RequestException:
                pass

        if not summary_parts and not infobox:
            return None
        return {"source": src, "summary": "\n".join(summary_parts), "infobox": infobox}
    except Exception:
        return None


def _run_crawl4ai_async(coro):
    """在兼容 Streamlit 事件循环的环境下运行一个 asyncio coroutine，返回结果。"""
    try:
        return asyncio.run(coro)
    except RuntimeError:
        # 当前线程已有事件循环（常见于 Streamlit/Tornado），新建线程跑独立 loop
        import threading
        result = {}
        def target():
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            try:
                result["data"] = loop.run_until_complete(coro)
            finally:
                loop.close()
        t = threading.Thread(target=target)
        t.start()
        t.join(timeout=100)
        return result.get("data")


def _crawl4ai_fetch(query: str):
    """优先用 crawl4ai（venv_crawl）抓取百科；同进程直接调用优先，失败再回退 subprocess / requests。"""
    # 方案 1：同进程直接 import crawl_travel（避免 Windows subprocess 在 Streamlit 中的权限/IO 问题）
    if os.path.isdir(_CRAWL_SITE_PACKAGES) and os.path.exists(_CRAWL_SCRIPT):
        inserted = []
        try:
            for p in (_CRAWL_SITE_PACKAGES, _CRAWL_DIR):
                if p not in sys.path:
                    sys.path.insert(0, p)
                    inserted.append(p)
            from crawl_travel import _run as _crawl_travel_run
            data = _run_crawl4ai_async(_crawl_travel_run(query))
            if data and data.get("ok"):
                return {"source": data.get("source", "未知"),
                        "summary": data.get("summary", ""),
                        "infobox": data.get("infobox", {})}
        except Exception:
            pass
        finally:
            for p in inserted:
                try:
                    sys.path.remove(p)
                except ValueError:
                    pass

    # 方案 2：subprocess 调用独立 venv_crawl 解释器（兼容隔离部署）
    if os.path.exists(_CRAWL_PY) and os.path.exists(_CRAWL_SCRIPT):
        try:
            proc = subprocess.run(
                [_CRAWL_PY, _CRAWL_SCRIPT, query],
                capture_output=True, text=True, timeout=90, cwd=_CRAWL_DIR,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                data = json.loads(proc.stdout)
                if data.get("ok"):
                    return {"source": data.get("source", "未知"),
                            "summary": data.get("summary", ""),
                            "infobox": data.get("infobox", {})}
        except Exception:
            pass
    return None


@tool
def get_hot_cities():
    """获取当前旅游热点城市榜单（来自同程/携程等 OTA 热门城市榜）。无需参数；当用户询问“热门旅游城市”“哪些城市最火”“旅游热点”时强制调用。"""
    data = _crawl4ai_hot()          # 优先：crawl4ai（venv_crawl，可绕过基本反爬）
    if data is None:
        data = _requests_hot()      # 回退：原始 requests + lxml 逻辑
    if not data or not data.get("cities"):
        return "暂时无法获取旅游热点城市榜单，请稍后重试。"
    return json.dumps({
        "tool": "get_hot_cities",
        "source": data["source"],
        "cities": data["cities"][:20],
    }, ensure_ascii=False)


def _requests_hot():
    """原始请求方式（requests + lxml），作为 crawl4ai 不可用时的回退。返回 dict 或 None。"""
    try:
        from lxml import html as lxml_html
        from travel_parse import _parse_hot_cities
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept-Language": "zh-CN,zh;q=0.9",
        }
        r = requests.get("https://www.ly.com/", headers=headers, timeout=15)
        r.encoding = "utf-8"
        if r.status_code == 200:
            cities = _parse_hot_cities(lxml_html.fromstring(r.text))
            if cities:
                return {"source": "同程旅行", "cities": cities}
    except Exception:
        return None
    return None


def _crawl4ai_hot():
    """优先用 crawl4ai（venv_crawl）抓取热门城市；同进程直接调用优先，失败再回退 subprocess / requests。"""
    # 方案 1：同进程直接 import crawl_hotcities
    if os.path.isdir(_CRAWL_SITE_PACKAGES) and os.path.exists(_CRAWL_HOT_SCRIPT):
        inserted = []
        try:
            for p in (_CRAWL_SITE_PACKAGES, _CRAWL_DIR):
                if p not in sys.path:
                    sys.path.insert(0, p)
                    inserted.append(p)
            from crawl_hotcities import _run as _crawl_hot_run
            data = _run_crawl4ai_async(_crawl_hot_run())
            if data and data.get("ok"):
                return {"source": data.get("source", "未知"), "cities": data.get("cities", [])}
        except Exception:
            pass
        finally:
            for p in inserted:
                try:
                    sys.path.remove(p)
                except ValueError:
                    pass

    # 方案 2：subprocess 回退
    if os.path.exists(_CRAWL_PY) and os.path.exists(_CRAWL_HOT_SCRIPT):
        try:
            proc = subprocess.run(
                [_CRAWL_PY, _CRAWL_HOT_SCRIPT],
                capture_output=True, text=True, timeout=90, cwd=_CRAWL_DIR,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                data = json.loads(proc.stdout)
                if data.get("ok"):
                    return {"source": data.get("source", "未知"), "cities": data.get("cities", [])}
        except Exception:
            pass
    return None


def generate_tool_call_id(tool_name: str):
    return f"{tool_name}_{random.randint(100000, 999999)}_{random.randint(100000, 999999)}"

def build_static_map_url(center_lng, center_lat, zoom=12, width=600, height=320, markers=None, paths=None, overlay=None):
    base_url = "https://api.map.baidu.com/staticimage/v2"
    params = {
        "ak": BAIDU_MAP_AK,
        "width": width,
        "height": height,
        "center": f"{center_lng},{center_lat}",
        "zoom": zoom,
        "imageType": "png",
        "darkMode": 1
    }
    
    if markers:
        marker_strs = []
        for i, m in enumerate(markers[:50]):
            color = m.get("color", "blue")
            size = m.get("size", "mid")
            label = m.get("label", str(i+1))
            marker_strs.append(f"{m['lng']},{m['lat']},{color},{size},{label}")
        params["markers"] = "|".join(marker_strs)
    
    if paths:
        path_strs = []
        for p in paths[:10]:
            points = p.get("points", [])
            color = p.get("color", "#4096ff")
            weight = p.get("weight", 4)
            if points:
                coords = ",".join([f"{pt['lng']},{pt['lat']}" for pt in points])
                path_strs.append(f"{coords},0xFF0000,{weight}")
        if path_strs:
            params["paths"] = "|".join(path_strs)
    
    url = base_url + "?" + "&".join([f"{k}={v}" for k, v in params.items()])
    
    if len(url) > 2048:
        if markers and len(markers) > 20:
            return build_static_map_url(center_lng, center_lat, zoom, width, height, markers[:20], paths)
        elif paths and len(paths) > 1:
            return build_static_map_url(center_lng, center_lat, zoom, width, height, markers, paths[:1])
    
    return url

def build_multi_maps(markers, center_lng, center_lat, zoom=12):
    maps = []
    max_markers = 20
    
    for i in range(0, len(markers), max_markers):
        chunk = markers[i:i+max_markers]
        url = build_static_map_url(center_lng, center_lat, zoom, markers=chunk)
        maps.append({"url": url, "start_idx": i+1, "end_idx": min(i+max_markers, len(markers))})
    
    return maps

def format_time():
    return datetime.now().strftime("%H:%M")

def display_weather_card(weather_data):
    try:
        data = json.loads(weather_data)
        if not isinstance(data, dict) or "city" not in data:
            return weather_data
        
        st.markdown('<div class="weather-card">', unsafe_allow_html=True)
        st.markdown(f'<h3>🌤️ {data["city"]}天气</h3>', unsafe_allow_html=True)
        
        if "now" in data:
            now = data["now"]
            st.markdown(f'<div class="weather-main">', unsafe_allow_html=True)
            st.markdown(f'<span class="temp">{now.get("temp", "")}°C</span>', unsafe_allow_html=True)
            st.markdown(f'<span class="weather-text">{now.get("text", "")}</span>', unsafe_allow_html=True)
            st.markdown('</div>', unsafe_allow_html=True)
            st.markdown(f'<div class="weather-detail">', unsafe_allow_html=True)
            if now.get("wind_dir"):
                st.markdown(f'<span>🌬️ {now["wind_dir"]} {now.get("wind_scale", "")}级</span>', unsafe_allow_html=True)
            if now.get("humidity"):
                st.markdown(f'<span>💧 湿度 {now["humidity"]}%</span>', unsafe_allow_html=True)
            st.markdown('</div>', unsafe_allow_html=True)
        
        if "map_url" in data and data["map_url"]:
            st.markdown('<div class="map-container">', unsafe_allow_html=True)
            st.markdown(f'<img src="{data["map_url"]}" class="map-image" alt="城市地图" />', unsafe_allow_html=True)
            st.markdown(f'<a href="{data["map_url"]}" download="city_map.png" class="download-btn">⬇️ 下载城市图</a>', unsafe_allow_html=True)
            st.markdown('</div>', unsafe_allow_html=True)
        
        if "forecast" in data and data["forecast"]:
            st.markdown('<div class="forecast-container">', unsafe_allow_html=True)
            for day in data["forecast"]:
                st.markdown('<div class="forecast-day">', unsafe_allow_html=True)
                st.markdown(f'<span class="forecast-date">{day.get("date", "")}</span>', unsafe_allow_html=True)
                st.markdown(f'<span class="forecast-text">{day.get("text_day", "")}</span>', unsafe_allow_html=True)
                st.markdown(f'<span class="forecast-temp">{day.get("high", "")}/{day.get("low", "")}</span>', unsafe_allow_html=True)
                st.markdown('</div>', unsafe_allow_html=True)
            st.markdown('</div>', unsafe_allow_html=True)
        
        if "update_time" in data:
            st.markdown(f'<div class="update-time">更新时间: {data["update_time"]}</div>', unsafe_allow_html=True)
        
        st.markdown('</div>', unsafe_allow_html=True)
        return None
    except:
        return weather_data

def display_travel_card(travel_data):
    try:
        data = json.loads(travel_data)
        if not isinstance(data, dict) or "city" not in data:
            return travel_data
        
        st.markdown('<div class="travel-card">', unsafe_allow_html=True)
        st.markdown(f'<h3>🗺️ {data["city"]}{data.get("day_num", 3)}日游路线</h3>', unsafe_allow_html=True)
        
        if "attractions" in data and data["attractions"]:
            st.markdown('<div class="travel-section">', unsafe_allow_html=True)
            st.markdown('<h4>🏞️ 推荐景点</h4>', unsafe_allow_html=True)
            for idx, attr in enumerate(data["attractions"], 1):
                st.markdown(f'<div class="travel-item">', unsafe_allow_html=True)
                st.markdown(f'<span class="item-num">{idx}</span>', unsafe_allow_html=True)
                st.markdown(f'<span class="item-name">{attr.get("name", "")}</span>', unsafe_allow_html=True)
                if attr.get("address"):
                    st.markdown(f'<span class="item-addr">{attr["address"]}</span>', unsafe_allow_html=True)
                st.markdown('</div>', unsafe_allow_html=True)
            st.markdown('</div>', unsafe_allow_html=True)
        
        if "food" in data and data["food"]:
            st.markdown('<div class="travel-section">', unsafe_allow_html=True)
            st.markdown('<h4>🍜 特色美食</h4>', unsafe_allow_html=True)
            for food_item in data["food"]:
                st.markdown(f'<div class="food-item">', unsafe_allow_html=True)
                st.markdown(f'🍽️ {food_item.get("name", "")}', unsafe_allow_html=True)
                if food_item.get("address"):
                    st.markdown(f'<span class="food-addr">{food_item["address"]}</span>', unsafe_allow_html=True)
                st.markdown('</div>', unsafe_allow_html=True)
            st.markdown('</div>', unsafe_allow_html=True)
        
        if "hotels" in data and data["hotels"]:
            st.markdown('<div class="travel-section">', unsafe_allow_html=True)
            st.markdown('<h4>🏨 推荐住宿</h4>', unsafe_allow_html=True)
            for hotel in data["hotels"]:
                st.markdown(f'<div class="hotel-item">', unsafe_allow_html=True)
                st.markdown(f'🏠 {hotel.get("name", "")}', unsafe_allow_html=True)
                if hotel.get("address"):
                    st.markdown(f'<span class="hotel-addr">{hotel["address"]}</span>', unsafe_allow_html=True)
                st.markdown('</div>', unsafe_allow_html=True)
            st.markdown('</div>', unsafe_allow_html=True)

        st.markdown('</div>', unsafe_allow_html=True)
        # ---- 景点地图：百度静态图 ----
        # 说明：pydeck 默认底图(CARTO)与 OSM 在国内网络均不可达(实测超时)，会导致只显示橙色散点、无地图轮廓。
        # 改用百度静态图，国内稳定，自带路网轮廓与编号标记。
        if data.get("map_url"):
            st.image(data["map_url"], use_container_width=True, caption="景点分布地图（百度地图）")
            st.markdown(f'<a href="{data["map_url"]}" download="attractions_map.png" class="download-btn">⬇️ 下载景点静态图</a>', unsafe_allow_html=True)
        return None
    except:
        return travel_data

def display_driving_card(driving_data):
    try:
        data = json.loads(driving_data)
        if not isinstance(data, dict) or "origin" not in data:
            return driving_data
        
        st.markdown('<div class="driving-card">', unsafe_allow_html=True)
        st.markdown(f'<h3>🚗 驾车路线规划</h3>', unsafe_allow_html=True)
        st.markdown(f'<div class="route-info">', unsafe_allow_html=True)
        st.markdown(f'<span>📍 起点: {data["origin"]}</span>', unsafe_allow_html=True)
        st.markdown(f'<span>🏁 终点: {data["destination"]}</span>', unsafe_allow_html=True)
        if "distance" in data and data["distance"]:
            km = int(data["distance"]) / 1000 if isinstance(data["distance"], (int, float)) else data["distance"]
            st.markdown(f'<span>📏 距离: {km}公里</span>', unsafe_allow_html=True)
        if "duration" in data and data["duration"]:
            minutes = int(data["duration"]) / 60 if isinstance(data["duration"], (int, float)) else data["duration"]
            st.markdown(f'<span>⏱️ 预计时间: {round(minutes, 1)}分钟</span>', unsafe_allow_html=True)
        st.markdown('</div>', unsafe_allow_html=True)
        
        if "map_url" in data and data["map_url"]:
            st.markdown('<div class="map-container">', unsafe_allow_html=True)
            st.markdown(f'<img src="{data["map_url"]}" class="map-image" alt="路线地图" />', unsafe_allow_html=True)
            st.markdown(f'<a href="{data["map_url"]}" download="route_map.png" class="download-btn">⬇️ 下载路线图</a>', unsafe_allow_html=True)
            st.markdown('</div>', unsafe_allow_html=True)
        
        if "steps" in data and data["steps"]:
            st.markdown('<div class="steps-container">', unsafe_allow_html=True)
            st.markdown('<h4>📍 行驶步骤</h4>', unsafe_allow_html=True)
            for idx, step in enumerate(data["steps"], 1):
                st.markdown(f'<div class="step-item">', unsafe_allow_html=True)
                st.markdown(f'<span class="step-num">{idx}</span>', unsafe_allow_html=True)
                st.markdown(f'<span class="step-text">{step.get("instruction", "")}</span>', unsafe_allow_html=True)
                if step.get("distance"):
                    dist = int(step["distance"])
                    if dist > 1000:
                        st.markdown(f'<span class="step-dist">{dist/1000:.1f}公里</span>', unsafe_allow_html=True)
                    else:
                        st.markdown(f'<span class="step-dist">{dist}米</span>', unsafe_allow_html=True)
                st.markdown('</div>', unsafe_allow_html=True)
            st.markdown('</div>', unsafe_allow_html=True)
        
        st.markdown('</div>', unsafe_allow_html=True)
        return None
    except:
        return driving_data

def display_web_card(web_data):
    try:
        data = json.loads(web_data)
        if not isinstance(data, dict) or "query" not in data:
            return web_data

        # 使用单一 HTML 块渲染整张卡片，避免多个 st.markdown 把开闭标签拆成独立元素
        parts = ['<div class="web-card">']
        parts.append(
            f'<h3>📚 {data["query"]} · 百科信息 '
            f'<span style="font-size:0.62em;font-weight:600;color:#94a3b8;border:1px solid #94a3b8;padding:1px 8px;border-radius:10px;vertical-align:middle;margin-left:0.4rem;">🔍 爬虫实时抓取</span></h3>'
        )
        parts.append(f'<div class="web-source">来源：{data.get("source", "未知")}</div>')

        if data.get("summary"):
            parts.append('<div class="web-summary">')
            for para in data["summary"].split("\n"):
                if para.strip():
                    parts.append(f'<p>{para.strip()}</p>')
            parts.append('</div>')

        if data.get("infobox"):
            parts.append('<div class="web-info">')
            parts.append('<h4>📋 基本信息</h4>')
            for k, v in data["infobox"].items():
                parts.append(f'<div class="web-info-row"><span class="web-info-k">{k}</span><span class="web-info-v">{v}</span></div>')
            parts.append('</div>')

        parts.append('</div>')
        st.markdown("".join(parts), unsafe_allow_html=True)
        return None
    except Exception:
        return web_data

def display_hot_cities_card(data):
    """渲染旅游热点城市榜单卡片。成功返回 None，失败回退原始字符串。"""
    try:
        d = json.loads(data)
        if not isinstance(d, dict) or "cities" not in d:
            return data
        st.markdown('<div class="web-card">', unsafe_allow_html=True)
        st.markdown(f'<h3>🔥 旅游热点城市榜单</h3>', unsafe_allow_html=True)
        st.markdown(f'<div class="web-source">来源：{d.get("source", "未知")} · 共 {len(d["cities"])} 城</div>', unsafe_allow_html=True)
        st.markdown('<div class="hot-grid">', unsafe_allow_html=True)
        for i, c in enumerate(d["cities"], 1):
            st.markdown(f'<span class="hot-chip">{i}. {c}</span>', unsafe_allow_html=True)
        st.markdown('</div>', unsafe_allow_html=True)
        st.markdown('</div>', unsafe_allow_html=True)
        return None
    except:
        return data

def render_typing(text, container_class="assistant-message"):
    """打字机效果：逐字渲染 AI 回复，保留气泡样式并带闪烁光标。"""
    if not text:
        return
    placeholder = st.empty()
    total = len(text)
    step = max(1, total // 220)
    delay = max(0.005, 2.0 / max(total // step, 1))
    i = 0
    while i < total:
        shown = text[:i + step]
        placeholder.markdown(
            f'<div class="{container_class}">{shown}<span class="typing-cursor">▋</span></div>',
            unsafe_allow_html=True,
        )
        time.sleep(delay)
        i += step
    placeholder.markdown(
        f'<div class="{container_class}">{text}<div class="time-stamp">{format_time()}</div></div>',
        unsafe_allow_html=True,
    )


def save_keys_to_env(baidu_ak: str, tokenhub_key: str):
    """把密钥写入脚本同目录的 .env（仅更新这两个键，保留其它已有配置）。"""
    env_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    data = {}
    if os.path.exists(env_path):
        with open(env_path, encoding="utf-8") as f:
            for line in f:
                line = line.rstrip("\n")
                if not line.strip() or line.strip().startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                data[k.strip()] = v.strip()
    data["BAIDU_MAP_AK"] = baidu_ak
    data["TOKENHUB_API_KEY"] = tokenhub_key
    with open(env_path, "w", encoding="utf-8") as f:
        for k, v in data.items():
            f.write(f"{k}={v}\n")


def main():
    for k in ["tool_logs", "messages"]:
        if k not in st.session_state:
            st.session_state[k] = []
    for k in ["error_msg", "theme"]:
        if k not in st.session_state:
            st.session_state[k] = "dark" if k == "theme" else None
    if "chat_history" not in st.session_state:
        st.session_state["chat_history"] = []
    if "current_chat_id" not in st.session_state:
        st.session_state["current_chat_id"] = None
    if "is_new_chat" not in st.session_state:
        st.session_state["is_new_chat"] = True
    if "baidu_ak" not in st.session_state:
        st.session_state["baidu_ak"] = os.getenv("BAIDU_MAP_AK", "")
    if "tokenhub_key" not in st.session_state:
        st.session_state["tokenhub_key"] = os.getenv("TOKENHUB_API_KEY", "")
    
    if st.session_state["theme"] == "dark":
        bg_color = "#11141c"
        sidebar_bg = "#0c0f15"
        chat_bg = "#171b26"
        card_bg = "#1e2330"
        border_color = "#2a3042"
        text_color = "#e6e8f0"
        text_secondary = "#a1a6b8"
        text_tertiary = "#70768c"
        accent_color = "#4096ff"
        accent_light = "#42b8ff"
        accent_orange = "#ff9547"
        accent_green = "#36d399"
        user_bubble = "#4096ff"
    else:
        bg_color = "#f8fafc"
        sidebar_bg = "#f1f5f9"
        chat_bg = "#ffffff"
        card_bg = "#f8fafc"
        border_color = "#e2e8f0"
        text_color = "#1e293b"
        text_secondary = "#64748b"
        text_tertiary = "#94a3b8"
        accent_color = "#3b82f6"
        accent_light = "#60a5fa"
        accent_orange = "#f97316"
        accent_green = "#10b981"
        user_bubble = "#3b82f6"

    st.markdown(f"""
    <style>
    body{{background:{bg_color};color:{text_color};font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif}}
    .stApp{{max-width:99.5%;margin:0 auto;padding:0.75rem;background:{bg_color}}}
    [data-testid="stMainBlockContainer"]{{padding:1.25rem 1.25rem 140px;background:{chat_bg};max-width:100%;border-radius:12px;border:1px solid {border_color};margin-top:0.5rem}}
    [data-testid="stHorizontalBlock"]{{gap:0.75rem}}
    [data-testid="stVerticalBlock"]{{gap:0.5rem}}
    [data-testid="stVerticalBlock"]>[data-testid="stElementContainer"]{{margin-bottom:0}}
    [data-testid="stAlert"]{{margin-bottom:0.75rem;padding:0.6rem 0.85rem;border-radius:8px}}
    [data-testid="stSidebar"]{{background-color:{sidebar_bg};border-right:1px solid {border_color}}}
    .user-bubble{{background:{user_bubble};color:#fff;border-radius:12px 12px 4px 12px;padding:0.85rem 1.25rem;margin-bottom:0.85rem;text-align:right;width:100%;word-wrap:break-word;white-space:pre-wrap;box-shadow:0 4px 12px rgba(64,150,255,0.18);animation: fadeInRight 0.2s ease}}
    .assistant-bubble,.assistant-message{{background:{card_bg};color:{text_color};border-radius:12px 12px 12px 4px;padding:0.85rem 1.25rem;margin-bottom:0.85rem;width:100%;word-wrap:break-word;white-space:pre-wrap;border:1px solid {border_color};box-shadow:0 3px 10px rgba(0,0,0,0.08);animation: fadeInLeft 0.2s ease}}
    .tool-bubble,.tool-message{{background:rgba(255,149,71,0.08);color:{accent_orange};border-radius:8px;padding:0.6rem 0.85rem;margin-bottom:0.6rem;font-family:monospace;font-size:0.8rem;width:100%;border:1px solid rgba(255,149,71,0.15)}}
    [data-testid="stChatInput"]{{position:fixed;bottom:0;left:23%;right:0;width:77%;background:{card_bg};border-top:1px solid {border_color};border-radius:12px 12px 0 0;padding:0.85rem 1.75rem;z-index:1000;box-shadow:0 -3px 15px rgba(0,0,0,0.08);margin:0;max-width:none}}

@media (max-width: 768px) {{
  [data-testid="stChatInput"]{{left:0;right:0;width:100%;padding:0.85rem 1rem}}
  [data-testid="stSidebar"]{{min-width:auto;width:auto}}
}}
    [data-testid="stChatInput"] input{{background:{card_bg};color:{text_color};border:1px solid {border_color};border-radius:8px;padding:0.6rem 1.25rem;box-shadow:inset 0 2px 6px rgba(0,0,0,0.08)}}
    [data-testid="stChatInput"] input::placeholder{{color:{text_tertiary};opacity:0.4}}
    [data-testid="stChatInput"] button{{background:{accent_color};color:#fff;border:none;border-radius:6px;padding:0.5rem 1rem;transition:all 0.2s ease}}
    [data-testid="stChatInput"] button:hover{{background:#3388ff;box-shadow:0 0 15px rgba(64,150,255,0.5);transform:scale(1.05)}}
    [data-testid="stChatInput"] button:active{{transform:scale(0.92)}}
    .light-blue-card{{background:{card_bg};border-radius:12px;padding:1.25rem;margin-bottom:0.75rem;border:1px solid {border_color};color:{text_color};box-shadow:0 3px 10px rgba(0,0,0,0.08)}}
    .placeholder-text{{background:{chat_bg};border:1px solid {border_color};border-radius:12px;padding:4rem 3rem;text-align:center;color:{text_secondary};min-height:350px;display:flex;flex-direction:column;justify-content:center;align-items:center;box-shadow:0 4px 12px rgba(0,0,0,0.08);position:relative;overflow:hidden;margin:2.5rem 0}}
    .placeholder-text::before{{content:'';position:absolute;top:0;left:0;right:0;bottom:0;background:linear-gradient(135deg, rgba(64,150,255,0.04), rgba(66,184,255,0.02), rgba(54,211,153,0.01));pointer-events:none}}
    .placeholder-text strong{{color:#ffffff;font-size:1.5rem;display:block;margin-bottom:2rem;background:linear-gradient(135deg, {text_color}, {accent_light});-webkit-background-clip:text;-webkit-text-fill-color:transparent;background-clip:text;font-weight:800}}
    .placeholder-text .guide-card{{background:{card_bg};border:1px solid {border_color};border-radius:8px;padding:0.85rem 1.25rem;margin-bottom:0.75rem;color:{text_color};text-align:left;width:100%;max-width:360px}}
    .placeholder-text .guide-card span{{color:{accent_light};margin-right:0.5rem;font-size:1.1rem}}
    .tool-log-item{{background:{card_bg};border-radius:8px;padding:0.6rem;margin-bottom:0.4rem;font-size:0.75rem;font-family:monospace;color:{accent_color};border:1px solid {border_color}}}
    [data-testid="stExpander"]{{margin-bottom:0.85rem;background:transparent}}
    [data-testid="stExpander"]>div:first-child{{background:{card_bg};border-radius:12px;padding:0.85rem 1.25rem;border:1px solid {border_color};color:{text_color};font-weight:700;font-size:1rem;cursor:pointer;transition:all 0.2s ease}}
    [data-testid="stExpander"]>div:first-child:hover{{border-color:{accent_color};box-shadow:0 0 15px rgba(64,150,255,0.08)}}
    [data-testid="stExpander"]>div:last-child{{background:{sidebar_bg};color:{text_color};padding:1rem 1.25rem}}
    .stTextArea textarea{{background:{card_bg};color:{text_color};border:1px solid {border_color};border-radius:8px;padding:0.85rem;font-family:'Consolas','Monaco',monospace;font-size:0.85rem;line-height:1.6;box-shadow:inset 0 3px 6px rgba(0,0,0,0.08);transition:all 0.2s ease}}
    .stTextArea textarea:focus{{border-color:{accent_color};box-shadow:inset 0 3px 6px rgba(0,0,0,0.3), 0 0 0 3px rgba(64,150,255,0.1)}}
    .stTextArea textarea::-webkit-scrollbar{{width:5px}}
    .stTextArea textarea::-webkit-scrollbar-track{{background:{chat_bg}}}
    .stTextArea textarea::-webkit-scrollbar-thumb{{background:{border_color};border-radius:3px}}
    .stTextArea textarea::-webkit-scrollbar-thumb:hover{{background:{text_tertiary}}}
    .stSlider{{padding:0.6rem 0}}
    .stSlider [role="slider"]{{width:20px;height:20px;border-radius:50%;background:{accent_color};border:2px solid rgba(255,255,255,0.3);box-shadow:0 0 12px rgba(64,150,255,0.6);transition:all 0.2s ease}}
    .stSlider [role="slider"]:hover{{transform:scale(1.15);box-shadow:0 0 18px rgba(64,150,255,0.8)}}
    .stSlider .css-183lzff{{background:{border_color};height:6px;border-radius:3px}}
    .stSlider .css-183lzff > div:first-child{{background:linear-gradient(90deg, {accent_color}, {accent_light});border-radius:3px}}
    [data-testid="stButton"] button{{border-radius:6px;padding:0.5rem 1.3rem;font-weight:600;font-size:0.85rem;transition:all 0.2s ease;border:none;cursor:pointer}}
    [data-testid="stButton"][key="theme_btn"] button{{background:{accent_color};color:#fff;border-radius:9999px}}
    [data-testid="stButton"][key="theme_btn"] button:hover{{background:#3388ff;box-shadow:0 0 15px rgba(64,150,255,0.45);transform:scale(1.03)}}
    [data-testid="stButton"][key="theme_btn"] button:active{{transform:scale(0.96);box-shadow:inset 0 2px 4px rgba(0,0,0,0.2)}}
    [data-testid="stButton"][key="clear_btn"] button{{background:rgba(255,149,71,0.12);color:{accent_orange};border:1px solid rgba(255,149,71,0.25);border-radius:9999px}}
    [data-testid="stButton"][key="clear_btn"] button:hover{{background:rgba(255,149,71,0.22);box-shadow:0 0 15px rgba(255,149,71,0.3);transform:scale(1.03)}}
    [data-testid="stButton"][key="clear_btn"] button:active{{transform:scale(0.96);box-shadow:inset 0 2px 4px rgba(0,0,0,0.2)}}
    h1,h2,h3,h4,h5,h6{{color:{text_color};margin-bottom:0.6rem}}
    hr{{border-color:{border_color};margin:1rem 0}}
    ::-webkit-scrollbar{{width:6px;height:6px}}
    ::-webkit-scrollbar-track{{background:{chat_bg}}}
    ::-webkit-scrollbar-thumb{{background:#2a3042;border-radius:3px}}
    ::-webkit-scrollbar-thumb:hover{{background:#3a4155}}
    .time-stamp{{font-size:0.65rem;color:{text_tertiary};margin-top:0.3rem}}
    .weather-card{{background:{card_bg};border-radius:12px;padding:1.5rem;margin-bottom:0.85rem;border:1px solid {border_color};box-shadow:0 4px 12px rgba(0,0,0,0.1);overflow:hidden}}
    .weather-card h3{{color:{text_color};margin:0 0 1.25rem 0;font-size:1.15rem;font-weight:700}}
    .weather-main{{display:flex;align-items:center;gap:2rem;margin-bottom:1.25rem}}
    .weather-main .temp{{font-size:3.25rem;font-weight:700;color:{accent_light}}}
    .weather-main .weather-text{{font-size:1.35rem;color:{text_color}}}
    .weather-detail{{display:flex;gap:2.5rem;margin-bottom:1.25rem;color:{text_secondary}}}
    .forecast-container{{display:flex;gap:0.85rem;overflow-x:auto;padding-bottom:0.5rem}}
    .forecast-day{{flex-shrink:0;background:{chat_bg};border-radius:8px;padding:0.85rem;text-align:center;min-width:75px;border:1px solid {border_color}}}
    .forecast-date{{display:block;font-size:0.75rem;color:{text_tertiary};margin-bottom:0.35rem}}
    .forecast-text{{display:block;font-size:1rem;color:{text_color};margin-bottom:0.35rem}}
    .forecast-temp{{display:block;font-size:0.85rem;color:{text_secondary}}}
    .update-time{{font-size:0.75rem;color:{text_tertiary};margin-top:1.25rem;text-align:right}}
    .travel-card{{background:{card_bg};border-radius:12px;padding:1.5rem;margin-bottom:0.85rem;border:1px solid {border_color};box-shadow:0 4px 12px rgba(0,0,0,0.1)}}
    .travel-card h3{{color:{text_color};margin:0 0 1.25rem 0;font-size:1.15rem;font-weight:700}}
    .travel-card h4{{color:{text_color};margin:1.25rem 0 0.85rem 0;font-size:1rem;font-weight:600}}
    .travel-section{{margin-bottom:1.25rem}}
    .travel-item{{display:flex;align-items:flex-start;gap:0.85rem;margin-bottom:0.6rem;padding:0.65rem;background:{chat_bg};border-radius:8px;border:1px solid {border_color}}}
    .item-num{{background:{accent_orange};color:#fff;width:26px;height:26px;border-radius:50%;display:flex;align-items:center;justify-content:center;font-size:0.8rem;font-weight:600;flex-shrink:0}}
    .item-name{{font-weight:600;color:{text_color}}}
    .item-addr{{display:block;font-size:0.8rem;color:{text_secondary};margin-top:0.35rem}}
    .food-item,.hotel-item{{padding:0.65rem;background:{chat_bg};border-radius:8px;margin-bottom:0.5rem;color:{text_color};border:1px solid {border_color}}}
    .food-addr,.hotel-addr{{display:block;font-size:0.8rem;color:{text_secondary};margin-top:0.25rem}}
    .driving-card{{background:{card_bg};border-radius:12px;padding:1.5rem;margin-bottom:0.85rem;border:1px solid {border_color};box-shadow:0 4px 12px rgba(0,0,0,0.1)}}
    .driving-card h3{{color:{text_color};margin:0 0 1.25rem 0;font-size:1.15rem;font-weight:700}}
    .driving-card h4{{color:{text_color};margin:1.25rem 0 0.85rem 0;font-size:1rem;font-weight:600}}
    .route-info{{display:flex;flex-wrap:wrap;gap:1.75rem;margin-bottom:1.25rem;color:{text_color}}}
    .steps-container{{max-height:300px;overflow-y:auto}}
    .step-item{{display:flex;align-items:flex-start;gap:0.85rem;margin-bottom:0.6rem;padding:0.65rem;background:{chat_bg};border-radius:8px;border:1px solid {border_color}}}
    .step-num{{background:{accent_green};color:#fff;width:26px;height:26px;border-radius:50%;display:flex;align-items:center;justify-content:center;font-size:0.8rem;font-weight:600;flex-shrink:0}}
    .step-text{{flex:1;color:{text_color};font-size:0.9rem}}
    .step-dist{{font-size:0.8rem;color:{text_secondary}}}
    [data-testid="stButton"][key^="city_"] button{{background:#ec4899;color:#fff;border:none;border-radius:6px;padding:0.55rem 1.1rem;font-size:0.85rem;cursor:pointer;transition:all 0.2s ease;margin:0.25rem}}
    [data-testid="stButton"][key^="city_"] button:hover{{background:#be185d;box-shadow:0 0 12px rgba(236,72,153,0.4);transform:scale(1.04)}}
    [data-testid="stButton"][key^="city_"] button:active{{transform:scale(0.96);box-shadow:inset 0 2px 4px rgba(0,0,0,0.2)}}
    .header-title{{font-size:2rem;font-weight:800;text-align:center;margin-bottom:1.25rem;background:linear-gradient(135deg, {text_color}, {accent_light});-webkit-background-clip:text;-webkit-text-fill-color:transparent;background-clip:text}}
    .theme-toggle{{background:{card_bg};border:1px solid {border_color};color:{text_color};border-radius:6px;padding:0.35rem 0.7rem;font-size:0.8rem;cursor:pointer}}
    [data-testid="stSuccess"]{{background:linear-gradient(135deg, rgba(54,211,153,0.12), rgba(54,211,153,0.05));border:1px solid rgba(54,211,153,0.25);border-radius:8px;padding:0.85rem;color:{accent_green};font-weight:700;font-size:0.9rem}}
    [data-testid="stError"]{{background:linear-gradient(135deg, rgba(239,68,68,0.12), rgba(239,68,68,0.05));border:1px solid rgba(239,68,68,0.25);border-radius:8px;padding:0.85rem;color:#ef4444;font-weight:700;font-size:0.9rem}}
    .tool-icon-weather{{background:rgba(66,184,255,0.15);color:{accent_light};width:26px;height:26px;border-radius:50%;display:flex;align-items:center;justify-content:center;font-size:0.85rem;flex-shrink:0}}
    .tool-icon-travel{{background:rgba(255,149,71,0.15);color:{accent_orange};width:26px;height:26px;border-radius:50%;display:flex;align-items:center;justify-content:center;font-size:0.85rem;flex-shrink:0}}
    .tool-icon-driving{{background:rgba(54,211,153,0.15);color:{accent_green};width:26px;height:26px;border-radius:50%;display:flex;align-items:center;justify-content:center;font-size:0.85rem;flex-shrink:0}}
    .map-container{{margin:1rem 0;border-radius:10px;overflow:hidden;border:1px solid {border_color};background:{chat_bg}}}
    .map-image{{width:100%;height:auto;display:block;border:none;border-radius:8px}}
    .download-btn{{display:block;text-align:center;background:{accent_color};color:#fff;text-decoration:none;padding:0.5rem 1rem;border-radius:6px;margin:0.75rem 1rem;font-size:0.85rem;font-weight:600;transition:all 0.2s ease}}
    .download-btn:hover{{background:#3388ff;box-shadow:0 0 12px rgba(64,150,255,0.4);transform:scale(1.02)}}
    .download-btn:active{{transform:scale(0.98)}}
    @keyframes fadeInRight{{from{{opacity:0;transform:translateX(10px)}}to{{opacity:1;transform:translateX(0)}}}}
    @keyframes fadeInLeft{{from{{opacity:0;transform:translateX(-10px)}}to{{opacity:1;transform:translateX(0)}}}}
    .typing-cursor{{display:inline-block;color:{accent_color};animation:blink 1s step-end infinite;margin-left:1px}}
    .web-card{{background:{card_bg};border-radius:12px;padding:1.5rem;margin-bottom:0.85rem;border:1px solid {border_color};box-shadow:0 4px 12px rgba(0,0,0,0.1)}}
    .web-card h3{{color:{text_color};margin:0 0 0.75rem 0;font-size:1.15rem;font-weight:700}}
    .web-card h4{{color:{text_color};margin:1rem 0 0.6rem 0;font-size:1rem;font-weight:600}}
    .web-source{{font-size:0.78rem;color:{text_tertiary};margin-bottom:0.85rem}}
    .web-summary p{{color:{text_color};line-height:1.7;font-size:0.92rem;margin:0 0 0.6rem 0}}
    .web-info{{background:{chat_bg};border-radius:8px;padding:0.85rem;border:1px solid {border_color}}}
    .web-info-row{{display:flex;gap:0.85rem;padding:0.4rem 0;border-bottom:1px solid {border_color};font-size:0.85rem}}
    .web-info-row:last-child{{border-bottom:none}}
    .web-info-k{{color:{text_secondary};flex-shrink:0;width:84px;font-weight:600}}
    .web-info-v{{color:{text_color};flex:1}}
    .hot-grid{{display:flex;flex-wrap:wrap;gap:0.5rem;margin-top:0.6rem}}
    .hot-chip{{background:{accent_color}20;color:{text_color};border:1px solid {border_color};border-radius:999px;padding:0.35rem 0.8rem;font-size:0.85rem}}
    @keyframes blink{{50%{{opacity:0}}}}
    </style>
    """, unsafe_allow_html=True)

    ak_status = check_baidu_ak_validity()
    left_col, right_col = st.columns([0.23, 0.77], gap="small")

    with left_col:
        if st.button("➕ 新对话", key="new_chat_btn", use_container_width=True):
            st.session_state["messages"] = []
            st.session_state["tool_logs"] = []
            st.session_state["error_msg"] = None
            st.session_state["current_chat_id"] = None
            st.session_state["is_new_chat"] = True
            st.rerun()

        if st.session_state["chat_history"]:
            st.markdown(f'<strong style="color:{text_color};font-size:0.95rem;font-weight:700;margin-top:1rem;display:block;">历史记录</strong>', unsafe_allow_html=True)
            st.markdown('<div style="max-height:200px;overflow-y:auto;">', unsafe_allow_html=True)
            for chat in reversed(st.session_state["chat_history"]):
                chat_name = chat.get("name", "未命名对话")
                chat_id = chat.get("id", "")
                is_active = st.session_state["current_chat_id"] == chat_id
                bg_style = f"background:{accent_color};" if is_active else f"background:{card_bg};"
                text_style = "color:#fff;" if is_active else f"color:{text_color};"
                if st.button(chat_name, key=f"history_{chat_id}", use_container_width=True):
                    st.session_state["messages"] = chat.get("messages", [])
                    st.session_state["tool_logs"] = chat.get("tool_logs", [])
                    st.session_state["current_chat_id"] = chat_id
                    st.session_state["is_new_chat"] = False
                    st.rerun()
                st.markdown(f'<style>[data-testid="stButton"][key="history_{chat_id}"] button{{{bg_style}{text_style}border-radius:8px;padding:0.55rem 0.85rem;font-size:0.85rem;text-align:left;transition:all 0.2s ease;border:1px solid {border_color};white-space:nowrap;overflow:hidden;text-overflow:ellipsis}}[data-testid="stButton"][key="history_{chat_id}"] button:hover{{background:{accent_color}30;transform:translateX(4px)}}</style>', unsafe_allow_html=True)
            st.markdown('</div>', unsafe_allow_html=True)
            st.divider()

        with st.expander("模型配置", expanded=True):
            st.markdown(f'<strong style="color:{text_color};font-size:1.1rem;font-weight:800;">模型名称</strong>', unsafe_allow_html=True)
            st.markdown(f'<span style="color:{text_color};font-size:0.9rem;">kimi-k2.7-code</span>', unsafe_allow_html=True)
            st.markdown(f'<strong style="color:{text_color};font-size:1.1rem;font-weight:800;">System Prompt</strong>', unsafe_allow_html=True)
            system_prompt = st.text_area("System Prompt", value="你是专业旅游对话助手，仅能调用下方5个固定工具，调用函数名必须一字不差，禁止修改、简写、自创工具。\n\n## 可用工具清单\n\n1. get_weather(city_name)\n功能：查询城市多日天气预报，必填参数city_name（完整城市名）\n触发场景：询问天气、气温、降雨、穿搭时强制调用\n\n2. get_travel_route(city, day_num)\n功能：获取城市景点、美食、住宿、N日游行程\n必填参数：city（城市名）、day_num（数字，游玩天数）\n触发场景：用户询问XX三日游、XX两日游、城市游玩攻略时，必须调用此工具\n\n3. get_driving_route(origin, destination)\n功能：两地自驾路线查询，必填origin出发城市、destination目的地城市\n触发场景：询问开车、自驾路线、两地车程时强制调用\n\n4. get_web_travel_info(query)\n功能：从公开百科（百度百科/维基百科）抓取景点或城市的百科介绍、基本信息（地址、开放时间、门票等）\n必填参数：query（景点名或城市名，如“故宫”“西湖”）\n触发场景：用户询问某景点或城市的背景介绍、百科知识、基本旅游信息时强制调用\n\n5. get_hot_cities()\n功能：获取当前旅游热点城市榜单（来自同程/携程等 OTA 热门城市榜）\n必填参数：无\n触发场景：用户询问“热门旅游城市”“哪些城市最火”“旅游热点”时强制调用\n\n## 硬性强制规则\n\n1. 匹配以上场景必须输出工具调用，绝对不能直接编造文字回答；\n2. 工具名称严格原样书写：get_weather / get_travel_route / get_driving_route / get_web_travel_info / get_hot_cities，不能改动任何字符；\n3. 参数名严格按定义填写，不能简写；\n4. 仅无关旅游问题才直接文字回复，不调用工具；\n5. 输出标准Function Call格式，不要额外解释文字。", height=220, key="system_prompt")
            st.markdown(f'<strong style="color:{text_color};font-size:1.1rem;font-weight:800;">Temperature</strong>', unsafe_allow_html=True)
            st.markdown(f'<span style="color:{accent_light};font-size:1rem;font-weight:800;">1.0</span><span style="color:{text_tertiary};font-size:0.75rem;opacity:0.6;">（固定）</span>', unsafe_allow_html=True)
            max_tokens = st.slider("Max Tokens", min_value=500, max_value=4000, value=2000, step=100, key="max_tokens")
            st.markdown(f'<span style="color:{accent_light};font-size:1rem;font-weight:800;">{max_tokens}</span>', unsafe_allow_html=True)
            st.divider()
            if st.button("清空全部对话", key="clear_btn"):
                st.session_state["messages"] = []; st.session_state["tool_logs"] = []; st.session_state["error_msg"] = None; st.rerun()
            
            st.markdown('<div style="margin-top:1rem;">', unsafe_allow_html=True)
            if st.button("🌓 切换主题", key="theme_btn"):
                st.session_state["theme"] = "light" if st.session_state["theme"] == "dark" else "dark"
                st.rerun()
            st.markdown('</div>', unsafe_allow_html=True)

        with st.expander("已启用工具", expanded=True):
            st.markdown(f'• <span style="display:inline-flex;align-items:center;gap:0.5rem;"><span class="tool-icon-weather">🌤️</span><strong style="color:{text_color};font-size:0.9rem;">get_weather(city_name)</strong></span>', unsafe_allow_html=True)
            st.markdown(f'<span style="color:{text_tertiary};font-size:0.75rem;margin-left:2.2rem;opacity:0.7;">查询城市多日天气预报</span>', unsafe_allow_html=True)
            st.markdown(f'• <span style="display:inline-flex;align-items:center;gap:0.5rem;"><span class="tool-icon-travel">🗺️</span><strong style="color:{text_color};font-size:0.9rem;">get_travel_route(city, day_num)</strong></span>', unsafe_allow_html=True)
            st.markdown(f'<span style="color:{text_tertiary};font-size:0.75rem;margin-left:2.2rem;opacity:0.7;">获取景点、美食、住宿信息</span>', unsafe_allow_html=True)
            st.markdown(f'• <span style="display:inline-flex;align-items:center;gap:0.5rem;"><span class="tool-icon-driving">🚗</span><strong style="color:{text_color};font-size:0.9rem;">get_driving_route(origin, destination)</strong></span>', unsafe_allow_html=True)
            st.markdown(f'<span style="color:{text_tertiary};font-size:0.75rem;margin-left:2.2rem;opacity:0.7;">计算两地驾车路线</span>', unsafe_allow_html=True)
            st.markdown(f'• <span style="display:inline-flex;align-items:center;gap:0.5rem;"><span class="tool-icon-web">📚</span><strong style="color:{text_color};font-size:0.9rem;">get_web_travel_info(query)</strong></span>', unsafe_allow_html=True)
            st.markdown(f'<span style="color:{text_tertiary};font-size:0.75rem;margin-left:2.2rem;opacity:0.7;">抓取景点/城市百科介绍与基本信息</span>', unsafe_allow_html=True)
            st.markdown(f'• <span style="display:inline-flex;align-items:center;gap:0.5rem;"><span class="tool-icon-hot">🔥</span><strong style="color:{text_color};font-size:0.9rem;">get_hot_cities()</strong></span>', unsafe_allow_html=True)
            st.markdown(f'<span style="color:{text_tertiary};font-size:0.75rem;margin-left:2.2rem;opacity:0.7;">获取旅游热点城市榜单（同程/携程）</span>', unsafe_allow_html=True)

        with st.expander("🔑 API 密钥管理", expanded=False):
            st.markdown(f'<span style="color:{text_tertiary};font-size:0.76rem;line-height:1.4;">已自动载入你的 API 密钥（默认隐藏为星号）；留空则使用 <code>.env</code> 或内置默认值，点击保存可写入 .env 并立即生效。</span>', unsafe_allow_html=True)
            show_keys = st.checkbox("👁 显示密钥（取消勾选则星号隐藏）", value=False, key="show_keys_toggle")
            _ktype = "default" if show_keys else "password"
            new_baidu = st.text_input("百度地图 AK", value=st.session_state.get("baidu_ak", ""), type=_ktype, key="inp_baidu", placeholder="留空则用 .env 默认值")
            new_token = st.text_input("TokenHub API Key", value=st.session_state.get("tokenhub_key", ""), type=_ktype, key="inp_token", placeholder="留空则用 .env 默认值")
            if st.button("💾 保存并生效", key="save_keys", use_container_width=True):
                if new_baidu.strip():
                    st.session_state["baidu_ak"] = new_baidu.strip()
                if new_token.strip():
                    st.session_state["tokenhub_key"] = new_token.strip()
                global BAIDU_MAP_AK
                BAIDU_MAP_AK = st.session_state.get("baidu_ak", "")
                save_keys_to_env(st.session_state.get("baidu_ak", ""), st.session_state.get("tokenhub_key", ""))
                st.success("密钥已保存并立即生效")
                st.rerun()

    with right_col:
        st.markdown('<h1 class="header-title">Kimi-K2.7-Code 旅游对话助手</h1>', unsafe_allow_html=True)
        (st.success if ak_status["status"] == "success" else st.error)(ak_status["message"])

        st.markdown('<div style="margin:1.25rem 0;padding:0.75rem 0;border-top:1px solid rgba(42,48,66,0.5);border-bottom:1px solid rgba(42,48,66,0.5);">', unsafe_allow_html=True)
        st.markdown(f'<strong style="font-size:0.95rem;color:{text_color};">热门城市：</strong>', unsafe_allow_html=True)
        city_buttons = []
        city_cols = st.columns(len(HOT_CITIES))
        for idx, city in enumerate(HOT_CITIES):
            with city_cols[idx]:
                if st.button(city, key=f"city_{city}", use_container_width=True):
                    city_buttons.append(city)
        st.markdown('</div>', unsafe_allow_html=True)

        # ===== 独立爬虫预览面板：不依赖 AI，直接调用 crawl_travel.py 抓取并展示百科 =====
        with st.expander("🔍 爬虫预览 · 手动抓取百科（绕过 AI 直接展示）", expanded=True):
            st.markdown(
                f'<div style="font-size:0.78rem;color:{text_tertiary};margin-bottom:0.5rem;line-height:1.5;">'
                '直接调用 <code>crawl_travel.py</code>（venv_crawl 环境）抓取百度/维基百科，'
                '爬到的摘要与基本信息实时展示在下方，无需等待 AI 回复。</div>',
                unsafe_allow_html=True,
            )

            # 初始化状态（避免 KeyError，并保证 widget 与 state 一致）
            for _k, _v in {"crawl_query": "", "crawl_preview": None, "crawl_error": None, "crawl_do_run": None}.items():
                if _k not in st.session_state:
                    st.session_state[_k] = _v

            # 快速抓取按钮行：点击直接以标准词条名触发爬取
            QUICK_CRAWLS = ["故宫", "西湖", "张家界", "黄山", "兵马俑", "外滩"]
            st.markdown(f'<strong style="color:{text_color};font-size:0.85rem;">快速抓取：</strong>', unsafe_allow_html=True)

            def _set_quick_crawl(q):
                st.session_state["crawl_query"] = q
                st.session_state["crawl_preview"] = None
                st.session_state["crawl_error"] = None
                st.session_state["crawl_do_run"] = q

            quick_cols = st.columns(len(QUICK_CRAWLS))
            for idx, q in enumerate(QUICK_CRAWLS):
                with quick_cols[idx]:
                    st.button(q, key=f"quick_crawl_{q}", use_container_width=True,
                              on_click=_set_quick_crawl, args=(q,))
            st.markdown(
                f'<div style="font-size:0.72rem;color:{text_tertiary};margin:0.25rem 0 0.75rem 0;">'
                '点按钮直接爬标准词条；也支持在下方输入任意景点/城市名。</div>',
                unsafe_allow_html=True,
            )

            def _run_crawl_input():
                st.session_state["crawl_preview"] = None
                st.session_state["crawl_error"] = None
                st.session_state["crawl_do_run"] = st.session_state.get("crawl_query", "")

            c1, c2 = st.columns([0.78, 0.22])
            with c1:
                st.text_input(
                    "景点或城市名",
                    placeholder="如：故宫 / 西湖 / 外滩",
                    key="crawl_query", label_visibility="collapsed",
                )
            with c2:
                st.button("🚀 爬取", key="crawl_btn", use_container_width=True,
                          on_click=_run_crawl_input)

            # 执行爬取（由按钮 on_click 设置 crawl_do_run 触发）
            _run_query = st.session_state.get("crawl_do_run")
            if _run_query:
                st.session_state["crawl_do_run"] = None
                query = str(_run_query).strip()
                if query:
                    with st.spinner("🔄 正在抓取百科（crawl4ai）..."):
                        try:
                            # 优先 crawl4ai（venv_crawl），失败回退 requests + lxml
                            data = _crawl4ai_fetch(query) or _requests_fetch(query)
                            # 简单归一化：原词找不到时，尝试去掉常见口语化后缀
                            norm_used = None
                            if not (data and (data.get("summary") or data.get("infobox"))):
                                for suffix in ("的景点", "景点介绍", "旅游景点", "旅游攻略", "旅游", "攻略", "简介"):
                                    if query.endswith(suffix):
                                        norm = query[:-len(suffix)].strip()
                                        if norm and norm != query:
                                            norm_data = _crawl4ai_fetch(norm) or _requests_fetch(norm)
                                            if norm_data and (norm_data.get("summary") or norm_data.get("infobox")):
                                                data = norm_data
                                                norm_used = norm
                                                break
                            display_query = norm_used if norm_used else query
                            if data and (data.get("summary") or data.get("infobox")):
                                st.session_state["crawl_preview"] = {
                                    "query": display_query,
                                    "source": data.get("source", "未知"),
                                    "summary": data.get("summary", ""),
                                    "infobox": data.get("infobox", {}),
                                }
                                st.session_state["crawl_error"] = None
                            else:
                                st.session_state["crawl_preview"] = {"query": query, "notfound": True}
                                st.session_state["crawl_error"] = None
                        except Exception as _e:
                            st.session_state["crawl_preview"] = None
                            st.session_state["crawl_error"] = f"爬取异常：{_e}"
                else:
                    st.session_state["crawl_error"] = "请输入要抓取的景点或城市名称"

            # 显示结果或错误
            if st.session_state.get("crawl_error"):
                st.error(f"❌ {st.session_state['crawl_error']}")
            if st.session_state.get("crawl_preview"):
                pv = st.session_state["crawl_preview"]
                if pv.get("notfound"):
                    st.error(f"❌ 未找到「{pv['query']}」的百科信息。请尝试更标准的景点/城市名（如：故宫、西湖、张家界），或直接点击上方快速抓取按钮。")
                else:
                    display_web_card(json.dumps(pv, ensure_ascii=False))
                    # 调试：可展开查看原始 JSON
                    with st.expander("查看原始爬取数据（调试用）", expanded=False):
                        st.json(pv)
                if st.button("🧹 清除预览", key="clear_crawl_preview", use_container_width=True):
                    st.session_state["crawl_preview"] = None
                    st.session_state["crawl_error"] = None
                    st.rerun()

        # 提前获取输入，便于下方占位符判断（避免首条消息时欢迎卡片残留）
        prompt = st.chat_input("输入旅游相关问题，如：广州三日游，出行7月18日")
        if city_buttons:
            prompt = f"{city_buttons[0]}三日游"

        if st.session_state["messages"]:
            for msg in st.session_state["messages"]:
                if msg["role"] == "user":
                    st.markdown(f'<div class="user-bubble">{msg["content"]}<div class="time-stamp">{format_time()}</div></div>', unsafe_allow_html=True)
                elif msg["role"] == "tool":
                    content = msg["content"]
                    if "get_weather" in content or "天气" in content:
                        remaining = display_weather_card(content)
                        if remaining:
                            st.markdown(f'<div class="tool-bubble">工具返回：{remaining}</div>', unsafe_allow_html=True)
                    elif "get_travel_route" in content or "旅游" in content:
                        remaining = display_travel_card(content)
                        if remaining:
                            st.markdown(f'<div class="tool-bubble">工具返回：{remaining}</div>', unsafe_allow_html=True)
                    elif "get_driving_route" in content or "驾车" in content:
                        remaining = display_driving_card(content)
                        if remaining:
                            st.markdown(f'<div class="tool-bubble">工具返回：{remaining}</div>', unsafe_allow_html=True)
                    elif "get_web_travel_info" in content or "百科" in content:
                        remaining = display_web_card(content)
                        if remaining:
                            st.markdown(f'<div class="tool-bubble">工具返回：{remaining}</div>', unsafe_allow_html=True)
                    elif "get_hot_cities" in content or "热门城市" in content or "热点城市" in content:
                        remaining = display_hot_cities_card(content)
                        if remaining:
                            st.markdown(f'<div class="tool-bubble">工具返回：{remaining}</div>', unsafe_allow_html=True)
                    else:
                        st.markdown(f'<div class="tool-bubble">工具返回：{content}</div>', unsafe_allow_html=True)
                elif msg.get("content") and not msg["content"].startswith("调用工具："):
                    st.markdown(f'<div class="assistant-bubble">{msg["content"]}<div class="time-stamp">{format_time()}</div></div>', unsafe_allow_html=True)
        elif not prompt:
            st.markdown(f'<div class="placeholder-text"><strong>欢迎使用旅游对话助手</strong><div class="guide-card"><span>🌤️</span>北京今天天气怎么样？</div><div class="guide-card"><span>🗺️</span>推荐广州三日游路线</div><div class="guide-card"><span>🚗</span>从上海到杭州的驾车路线</div><div style="margin-top:1.5rem;color:{text_secondary};font-size:0.85rem;">也可以点击上方热门城市快速开始！</div></div>', unsafe_allow_html=True)

        if st.session_state["tool_logs"]:
            with st.expander("工具调用日志", expanded=False):
                for log in st.session_state["tool_logs"]:
                    st.markdown(f'<div class="tool-log-item">{log}</div>', unsafe_allow_html=True)

        if prompt:
            st.markdown(f'<div class="user-bubble">{prompt}<div class="time-stamp">{format_time()}</div></div>', unsafe_allow_html=True)
            st.session_state["messages"].append({"role": "user", "content": prompt})

            if st.session_state["is_new_chat"] and len(st.session_state["messages"]) == 1:
                chat_name = prompt[:30] + "..." if len(prompt) > 30 else prompt
                chat_id = str(uuid.uuid4())
                st.session_state["current_chat_id"] = chat_id
                st.session_state["is_new_chat"] = False
                st.session_state["chat_history"].append({
                    "id": chat_id,
                    "name": chat_name,
                    "messages": st.session_state["messages"].copy(),
                    "tool_logs": st.session_state["tool_logs"].copy(),
                    "created_at": datetime.now().isoformat()
                })

            messages_for_api = []
            if system_prompt.strip(): messages_for_api.append(SystemMessage(content=system_prompt.strip()))
            for msg in st.session_state["messages"]:
                if msg["role"] == "user": messages_for_api.append(HumanMessage(content=str(msg["content"])))
                elif msg["role"] == "assistant" and not msg.get("tool_calls"):
                    messages_for_api.append(AIMessage(content=str(msg.get("content", ""))))

            llm = ChatOpenAI(model="kimi-k2.7-code", api_key=st.session_state.get("tokenhub_key") or os.getenv("TOKENHUB_API_KEY", "sk-riRZBSOBkpfsAUQFYBh0VsX2jYUr9WbV6WxuVFJbgIWKZClh"), base_url="https://tokenhub.tencentmaas.com/v1", temperature=1, max_tokens=max_tokens, streaming=True)

            tool_list = [get_weather, get_travel_route, get_driving_route, get_web_travel_info, get_hot_cities]
            tool_names = ["get_weather", "get_travel_route", "get_driving_route", "get_web_travel_info", "get_hot_cities"]

            def _parse_tool_call(tc):
                """统一解析不同格式的 tool_call（dict / OpenAI function 对象），返回 (name, args, id)。"""
                if isinstance(tc, dict):
                    return str(tc.get('name', '')), tc.get('args', {}), str(tc.get('id', ''))
                if hasattr(tc, 'function'):
                    name = str(tc.function.name) if hasattr(tc.function, 'name') else ''
                    if hasattr(tc.function, 'arguments'):
                        args = tc.function.arguments
                    elif hasattr(tc.function, '__dict__') and 'arguments' in tc.function.__dict__:
                        args = tc.function.__dict__['arguments']
                    else:
                        args = {}
                    return name, args, str(tc.id) if hasattr(tc, 'id') else ''
                return str(tc.get('function', {}).get('name', '')), tc.get('function', {}).get('arguments', {}), str(tc.get('id', ''))

            tool_call_id_map = {}
            try:
                tool_round = 0        # 已执行的工具调用轮次
                last_tool_result = "" # 最近一次工具返回，用于达到上限时兜底总结
                response = None
                # 工具调用循环：最多 MAX_TOOL_ROUNDS 轮，防止模型无限调用工具
                while tool_round < MAX_TOOL_ROUNDS:
                    response = llm.bind_tools(tool_list).invoke(messages_for_api)

                    # 调试信息
                    debug_info = []
                    debug_info.append(f"第 {tool_round + 1} 轮 / 上限 {MAX_TOOL_ROUNDS}")
                    debug_info.append(f"Response type: {type(response)}")
                    debug_info.append(f"Has tool_calls: {hasattr(response, 'tool_calls')}")
                    if hasattr(response, 'tool_calls'):
                        debug_info.append(f"tool_calls count: {len(response.tool_calls) if response.tool_calls else 0}")
                    response_content = str(response.content)[:500] if hasattr(response, 'content') else 'N/A'
                    debug_info.append(f"Response content: {response_content}")
                    st.markdown('<div style="background:{card_bg};padding:1rem;border-radius:8px;margin-bottom:1rem;color:{text_color};font-size:0.8rem;border:1px solid {border_color}">', unsafe_allow_html=True)
                    st.markdown('<strong>调试信息：</strong>', unsafe_allow_html=True)
                    for info in debug_info:
                        st.markdown(f'• {info}', unsafe_allow_html=True)
                    st.markdown('</div>', unsafe_allow_html=True)

                    # 每次工具调用前检查 tool_calls 是否为空：为空则退出循环，直接生成最终回复
                    if not (hasattr(response, 'tool_calls') and response.tool_calls):
                        break

                    # ---- 解析并显示本轮的工具调用 ----
                    all_tool_names = []
                    st.markdown('<div style="background:{card_bg};padding:1rem;border-radius:8px;margin-bottom:1rem;color:{text_color};font-size:0.8rem;border:1px solid {border_color}">', unsafe_allow_html=True)
                    st.markdown(f'<strong>工具调用详情（第 {tool_round + 1} 轮）：</strong>', unsafe_allow_html=True)

                    tool_calls_data = []
                    for tc in response.tool_calls:
                        tool_name, tool_args, tool_call_id = _parse_tool_call(tc)
                        st.markdown(f'• name=\'{tool_name}\', args=\'{tool_args}\', id=\'{tool_call_id}\'', unsafe_allow_html=True)
                        if isinstance(tool_args, str):
                            try: tool_args = json.loads(tool_args)
                            except: tool_args = {}
                        tool_call_id_map[tool_call_id] = tool_call_id
                        all_tool_names.append(tool_name)
                        tool_calls_data.append({'name': tool_name, 'args': tool_args if isinstance(tool_args, dict) else {}, 'id': tool_call_id})
                    st.markdown('</div>', unsafe_allow_html=True)

                    st.session_state["messages"].append({"role": "assistant", "content": f"调用工具：{', '.join(all_tool_names)}", "tool_calls": tool_calls_data})

                    # ---- 执行本轮的工具调用 ----
                    for tc in response.tool_calls:
                        tool_name, tool_args, tool_call_id = _parse_tool_call(tc)
                        st.session_state["tool_logs"].append(f"Processing: name='{tool_name}', args='{tool_args}'")
                        if isinstance(tool_args, str):
                            try: tool_args = json.loads(tool_args)
                            except: tool_args = {}

                        mapped_id = tool_call_id_map.get(tool_call_id, tool_call_id)
                        if tool_name not in tool_names:
                            st.error(f"未知工具：{tool_name}")
                            continue

                        tool_index = tool_names.index(tool_name)
                        _SPINNER_MSGS = {
                            "get_weather": "🌤️ 正在查询天气...",
                            "get_travel_route": "🗺️ 正在查询旅游路线...",
                            "get_driving_route": "🚗 正在规划驾车路线...",
                            "get_web_travel_info": "📚 正在抓取百科...",
                            "get_hot_cities": "🔥 正在获取热门城市...",
                        }
                        with st.spinner(_SPINNER_MSGS.get(tool_name, "⏳ 正在处理...")):
                            result = tool_list[tool_index].invoke(tool_args)

                        last_tool_result = str(result)
                        content = last_tool_result
                        if "get_weather" in tool_name:
                            remaining = display_weather_card(content)
                            if remaining:
                                st.markdown(f'<div class="tool-message">工具返回：{remaining}</div>', unsafe_allow_html=True)
                        elif "get_travel_route" in tool_name:
                            remaining = display_travel_card(content)
                            if remaining:
                                st.markdown(f'<div class="tool-message">工具返回：{remaining}</div>', unsafe_allow_html=True)
                        elif "get_driving_route" in tool_name:
                            remaining = display_driving_card(content)
                            if remaining:
                                st.markdown(f'<div class="tool-message">工具返回：{remaining}</div>', unsafe_allow_html=True)
                        elif "get_web_travel_info" in tool_name:
                            remaining = display_web_card(content)
                            if remaining:
                                st.markdown(f'<div class="tool-message">工具返回：{remaining}</div>', unsafe_allow_html=True)
                        elif "get_hot_cities" in tool_name:
                            remaining = display_hot_cities_card(content)
                            if remaining:
                                st.markdown(f'<div class="tool-message">工具返回：{remaining}</div>', unsafe_allow_html=True)
                        else:
                            st.markdown(f'<div class="tool-message">工具返回：{content}</div>', unsafe_allow_html=True)

                        st.session_state["messages"].append({"role": "tool", "content": str(result), "tool_call_id": mapped_id})
                        # 将工具调用与返回追加到对话上下文，供下一轮 LLM 参考
                        messages_for_api.append(AIMessage(content="", tool_calls=[{
                            'name': tool_name,
                            'args': tool_args if isinstance(tool_args, dict) else {},
                            'id': mapped_id,
                            'type': 'tool'
                        }]))
                        messages_for_api.append(ToolMessage(content=str(result), tool_call_id=mapped_id))

                    tool_round += 1

                # ---- 循环结束后生成最终回复 ----
                if response and (not hasattr(response, 'tool_calls') or not response.tool_calls):
                    # 模型主动结束工具调用，直接使用其文本回复
                    full_response = str(response.content) if hasattr(response, 'content') else ""
                else:
                    # 达到 MAX_TOOL_ROUNDS 上限，强制基于已有工具结果生成总结
                    st.warning(f"已达到工具调用上限（{MAX_TOOL_ROUNDS} 轮），正在基于已有信息生成回复...")
                    summary_prompt = f"请总结以下工具返回的结果，以友好的旅游助手口吻回复用户：\n\n用户问题：{prompt}\n\n工具返回：\n{last_tool_result}\n\n请用自然、友好的语言总结给用户。"
                    summary_response = llm.invoke([HumanMessage(content=summary_prompt)])
                    full_response = str(summary_response.content) if hasattr(summary_response, 'content') else last_tool_result

                if full_response:
                    render_typing(full_response, "assistant-message")
                    st.session_state["messages"].append({"role": "assistant", "content": full_response})
                st.session_state["error_msg"] = None
            except Exception as e:
                error_msg = f"调用大模型失败：{str(e)}"
                st.markdown(f'<div class="assistant-message">{error_msg}</div>', unsafe_allow_html=True)
                st.session_state["messages"].append({"role": "assistant", "content": error_msg})
                st.session_state["error_msg"] = error_msg

            if st.session_state["current_chat_id"]:
                for chat in st.session_state["chat_history"]:
                    if chat["id"] == st.session_state["current_chat_id"]:
                        chat["messages"] = st.session_state["messages"].copy()
                        chat["tool_logs"] = st.session_state["tool_logs"].copy()
                        break

if __name__ == "__main__":
    main()