"""
URL版 招标项目查询系统
======================
功能:
  1. 用户可配置多个招标网站URL，系统自动抓取招标公告列表
  2. 智能解析: 项目名称、公告类别、发布时间、来源网站、公告链接
  3. 公告类别支持4种: 招标公告 / 中标候选人公示 / 中标结果 / 终止公告
  4. 左侧导航栏: 招标项目查询 + 网站管理
  5. 主界面: 表格展示、按类别筛选、点击标题跳转原公告

技术栈: Flask + SQLAlchemy + requests + lxml/xpath
启动:   python app.py → http://127.0.0.1:5000
"""

import hashlib
import os
import re
import time
import random
import logging
from datetime import datetime, timezone
from urllib.parse import urljoin, urlparse

import requests
from lxml import etree, html as lxml_html
from flask import Flask, render_template, request, jsonify

# 禁用 SSL 警告（部分政府网站证书可能过期）
import urllib3
urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# ═══════════════════════════════════════════════════════════════
# Flask 应用初始化
# ═══════════════════════════════════════════════════════════════
from flask_sqlalchemy import SQLAlchemy

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", os.urandom(24).hex())
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///bidding_system.db"
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
db = SQLAlchemy(app)

# 日志
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[logging.StreamHandler()],
)
logger = logging.getLogger("bidding_system")

# ═══════════════════════════════════════════════════════════════
# 数据模型
# ═══════════════════════════════════════════════════════════════

class Website(db.Model):
    """用户配置的招标网站 — 一个网站URL对应一个招标公告列表页"""
    __tablename__ = "websites"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)       # 网站名称
    url = db.Column(db.String(1000), unique=True, nullable=False)  # 列表页URL
    added_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))
    last_crawled_at = db.Column(db.DateTime, nullable=True)
    crawl_status = db.Column(db.String(20), default="")     # success / error
    crawl_msg = db.Column(db.String(500), default="")       # 最近一次爬取信息

    def to_dict(self):
        return {
            "id": self.id,
            "name": self.name,
            "url": self.url,
            "added_at": self.added_at.isoformat() if self.added_at else None,
            "last_crawled_at": self.last_crawled_at.isoformat() if self.last_crawled_at else None,
            "crawl_status": self.crawl_status,
            "crawl_msg": self.crawl_msg,
        }


class Announcement(db.Model):
    """招标公告 — 从各网站抓取到的项目公告"""
    __tablename__ = "announcements"

    id = db.Column(db.Integer, primary_key=True)
    project_name = db.Column(db.String(500), nullable=False)   # 项目名称
    category = db.Column(db.String(50), nullable=False, default="招标公告")  # 公告类别
    publish_time = db.Column(db.String(100), default="")       # 发布时间
    source_website = db.Column(db.String(200), default="")     # 来源网站名称
    detail_url = db.Column(db.String(1000), default="")        # 公告详情链接
    content_hash = db.Column(db.String(64), default="")        # SHA256去重指纹
    website_id = db.Column(db.Integer, db.ForeignKey("websites.id", ondelete="SET NULL"), nullable=True)
    crawled_at = db.Column(db.DateTime, default=lambda: datetime.now(timezone.utc))

    # 去重约束: 同一 detail_url 只存一条
    __table_args__ = (db.UniqueConstraint("detail_url", name="uq_detail_url"),)

    def to_dict(self):
        return {
            "id": self.id,
            "project_name": self.project_name,
            "category": self.category,
            "publish_time": self.publish_time,
            "source_website": self.source_website,
            "detail_url": self.detail_url,
            "website_id": self.website_id,
            "crawled_at": self.crawled_at.isoformat() if self.crawled_at else None,
        }


# ═══════════════════════════════════════════════════════════════
# 爬虫引擎 — 使用 requests + lxml/xpath
# ═══════════════════════════════════════════════════════════════

# 请求头轮换池（防反爬）
USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36 Edg/125.0.0.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:127.0) Gecko/20100101 Firefox/127.0",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
]

# 公告类别关键词映射 → 4种标准类别
CATEGORY_KEYWORDS = {
    "终止公告": [
        "终止公告", "废标公告", "流标公告", "中止公告",
        "终止", "废标", "流标", "中止",
        "取消公告", "项目终止", "采购失败", "招标失败",
    ],
    "中标候选人公示": [
        "中标候选人公示", "中标候选人", "候选人公示",
        "评标结果公示", "评标结果", "预中标", "第一中标候选人",
    ],
    "中标结果": [
        "中标结果公告", "中标结果", "中标公告", "成交结果公告",
        "成交结果", "成交公告", "中标通知", "结果公告",
        "中标", "成交", "单一来源",
    ],
    "招标公告": [
        "招标公告", "公开招标公告", "采购公告", "竞争性谈判公告",
        "竞争性磋商公告", "询价公告", "公开招标", "竞争性谈判",
        "竞争性磋商", "询价采购", "资格预审公告", "征集公告",
        "比选公告", "更正公告", "变更公告",
    ],
}


def detect_category(text):
    """根据文本关键词检测公告类别，返回4种标准类别之一。
    优先级: 终止公告 > 中标候选人公示 > 中标结果 > 招标公告(默认)"""
    if not text:
        return "招标公告"
    # 按优先级检测
    for category, keywords in CATEGORY_KEYWORDS.items():
        for kw in keywords:
            if kw in text:
                return category
    return "招标公告"  # 默认


def extract_publish_time(text):
    """从文本中提取发布时间。支持多种中文日期格式。"""
    if not text:
        return ""
    patterns = [
        r'(\d{4}[年/-]\d{1,2}[月/-]\d{1,2}[日]?)',  # 2024年1月1日 / 2024-01-01
        r'(\d{4}-\d{2}-\d{2}\s*\d{1,2}:\d{2})',                   # 2024-01-01 09:30
        r'(\d{4}-\d{2}-\d{2})',                                    # 2024-01-01
        r'(\d{4}\.\d{2}\.\d{2})',                                  # 2024.01.01
        r'(\d{4}/\d{2}/\d{2})',                                    # 2024/01/01
    ]
    for p in patterns:
        m = re.search(p, text)
        if m:
            return m.group(1).strip()
    return ""


def clean_text(text):
    """清洗文本：去多余空白、换行、控制字符。"""
    if not text:
        return ""
    text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]', '', text)
    text = re.sub(r'\s+', ' ', text)
    return text.strip()


def fetch_page(url, timeout=20):
    """获取网页HTML，带请求头伪装、编码修复、重试。"""
    headers = {
        "User-Agent": random.choice(USER_AGENTS),
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        "Accept-Encoding": "gzip, deflate",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
    }

    last_error = None
    for attempt in range(3):
        try:
            # 随机延迟，模拟人类浏览
            if attempt > 0:
                time.sleep(random.uniform(1.5, 3.0))
            else:
                time.sleep(random.uniform(0.3, 1.0))

            resp = requests.get(url, headers=headers, timeout=timeout,
                               verify=False, allow_redirects=True)

            # 编码修复
            if resp.encoding and resp.encoding.upper() in ("ISO-8859-1", "LATIN-1", ""):
                if resp.apparent_encoding and resp.apparent_encoding.upper() not in ("ISO-8859-1", "LATIN-1"):
                    resp.encoding = resp.apparent_encoding
                else:
                    # 尝试常见中文编码
                    for enc in ("utf-8", "gbk", "gb2312", "gb18030"):
                        try:
                            resp.content.decode(enc)
                            resp.encoding = enc
                            break
                        except (UnicodeDecodeError, LookupError):
                            continue

            return resp.text

        except requests.Timeout:
            last_error = "请求超时"
            logger.warning(f"Timeout (attempt {attempt+1}/3): {url[:80]}")
        except requests.RequestException as e:
            last_error = str(e)[:200]
            logger.warning(f"Request error (attempt {attempt+1}/3): {e}")

    logger.error(f"抓取失败: {url[:80]} — {last_error}")
    return None


# ═══════════════════════════════════════════════════════════════
# 军队采购网 (plap.mil.cn) — API 专用爬虫
# ═══════════════════════════════════════════════════════════════

# plap.mil.cn RSA 公钥
_PLAP_PUBLIC_KEY = """-----BEGIN PUBLIC KEY-----
MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQCS2TZDs5+orLYCL5SsJ54+bPCV
s1ZQQwP2RoPkFQF2jcT0HnNNT8ZoQgJTrGwNi5QNTBDoHC4oJesAVYe6DoxXS9Nl
s8WbGE8ZNgOC5tVv1WVjyBw7k2x72C/qjPoyo/kO7TYl6Qnu4jqW/ImLoup/nsJp
pUznF0YgbyU/dFFNBQIDAQAB
-----END PUBLIC KEY-----"""

# plap.mil.cn 站点配置: URL路径关键词 → (channel, siteId)
_PLAP_SITE_CONFIG = {
    "cggg": ("a2399540-ac44-4c68-a612-9bdbdb3634e5", "404bb030-5be9-4070-85bd-c94b1473e8de"),
    "ggxx": ("a2399540-ac44-4c68-a612-9bdbdb3634e5", "404bb030-5be9-4070-85bd-c94b1473e8de"),
    "zhdt": ("c5bff13f-21ca-4dac-b158-cb40accd3035", "404bb030-5be9-4070-85bd-c94b1473e8de"),
    # 默认: 全部频道
    "_default": ("c5bff13f-21ca-4dac-b158-cb40accd3035", "404bb030-5be9-4070-85bd-c94b1473e8de"),
}

def _plap_get_config(url):
    """根据URL推断plap.mil.cn的channel和siteId"""
    for key, (channel, site_id) in _PLAP_SITE_CONFIG.items():
        if key in url:
            return channel, site_id
    return _PLAP_SITE_CONFIG["_default"]


def _plap_rsa_encrypt(plaintext):
    """RSA加密 — 用于plap.mil.cn API请求头 nsssjss"""
    try:
        from Crypto.PublicKey import RSA
        from Crypto.Cipher import PKCS1_v1_5
    except ImportError:
        logger.warning("pycryptodome 未安装, 无法使用 RSA 加密")
        return ""
    rsa_key = RSA.import_key(_PLAP_PUBLIC_KEY)
    cipher = PKCS1_v1_5.new(rsa_key)
    encrypted = cipher.encrypt(plaintext.encode())
    import base64
    return base64.b64encode(encrypted).decode()


def _crawl_plap_api(website):
    """
    通过 plap.mil.cn 内部API获取公告列表。
    API: /freecms/rest/v1/notice/selectInfoMoreChannel.do
    返回: 新增公告数量
    """
    channel, site_id = _plap_get_config(website.url)
    api_base = "https://www.plap.mil.cn/freecms"
    api_path = "/rest/v1/notice/selectInfoMoreChannel.do"
    api_url = api_base + api_path

    logger.info(f"开始爬取PLAP: {website.name} (channel={channel[:8]}...)")

    # 构建请求头
    api_headers = {
        "User-Agent": random.choice(USER_AGENTS),
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "Accept-Language": "zh-CN,zh;q=0.9",
        "Referer": "https://www.plap.mil.cn/freecms-glht/site/juncai/cggg/index.html",
        "X-Requested-With": "XMLHttpRequest",
    }

    # RSA 加密时间戳
    timestamp = str(int(time.time() * 1000))
    plaintext = api_url + '$$' + timestamp
    encrypted = _plap_rsa_encrypt(plaintext)
    if not encrypted:
        website.crawl_status = "error"
        website.crawl_msg = "pycryptodome 未安装，无法加密请求"
        website.last_crawled_at = datetime.now(timezone.utc)
        db.session.commit()
        return 0

    api_headers["nsssjss"] = encrypted

    all_items = []
    max_pages = 5  # 最多爬取5页
    page_size = 20

    for page in range(1, max_pages + 1):
        params = {
            "siteId": site_id,
            "channel": channel,
            "currPage": str(page),
            "pageSize": str(page_size),
            "noticeType": "",
        }

        try:
            resp = requests.get(api_url, params=params, headers=api_headers,
                               timeout=30, verify=False)
            data = resp.json()
        except requests.Timeout:
            logger.warning(f"PLAP API 第{page}页超时")
            break
        except requests.RequestException as e:
            logger.warning(f"PLAP API 第{page}页请求失败: {e}")
            break
        except ValueError as e:
            logger.warning(f"PLAP API 第{page}页 JSON 解析失败: {e}")
            break

        if data.get("code") != "200":
            logger.warning(f"PLAP API 第{page}页返回错误: {data.get('msg','')}")
            break

        records = data.get("data", [])
        if not records:
            break

        for item in records:
            title = (item.get("title") or "").strip()
            if not title:
                title = (item.get("shorttitle") or "").strip()
            if not title:
                continue

            notice_type = item.get("noticeType") or ""
            # 构建详情页URL
            pageurl = item.get("pageurl") or ""
            if not pageurl:
                htmlpath = item.get("htmlpath") or ""
                if htmlpath:
                    pageurl = "/freecms" + htmlpath
            if pageurl:
                detail_url = f"https://www.plap.mil.cn{pageurl}?noticeType={notice_type}&channel={channel}"
            else:
                detail_url = ""

            all_items.append({
                "title": title,
                "publish_time": (item.get("noticeTime") or "").strip(),
                "detail_url": detail_url,
                "notice_type": notice_type,
                "region": (item.get("regionName") or "").strip(),
                "purchase_manner": (item.get("purchaseManner") or "").strip(),
                "open_tender_code": (item.get("openTenderCode") or "").strip(),
                "product_category": (item.get("productCategoryName") or "").strip(),
            })

        logger.info(f"PLAP API 第{page}页 → {len(records)} 条 (累计 {len(all_items)})")

        if len(records) < page_size:
            break

        # 页面间延迟
        time.sleep(random.uniform(0.5, 1.5))
        # 每页需要新的加密 header
        timestamp = str(int(time.time() * 1000))
        plaintext = api_url + '$$' + timestamp
        encrypted = _plap_rsa_encrypt(plaintext)
        if not encrypted:
            break
        api_headers["nsssjss"] = encrypted

    if not all_items:
        website.crawl_status = "success"
        website.crawl_msg = "未找到公告条目"
        website.last_crawled_at = datetime.now(timezone.utc)
        db.session.commit()
        return 0

    # 写入数据库
    new_count = 0
    skip_count = 0
    now = datetime.now(timezone.utc)

    for item in all_items:
        existing = Announcement.query.filter_by(detail_url=item["detail_url"]).first()
        if existing:
            skip_count += 1
            continue

        # 综合判断分类
        category = detect_category(item["title"])
        # 如果没有标题关键词匹配，根据 notice_type 推断
        if category == "招标公告" and item.get("notice_type"):
            nt = item["notice_type"]
            # 001011 = 公开招标, 001012 = 邀请招标, 59 = 采购意向
            if nt in ("001002", "001004", "001006"):  # 中标相关
                category = detect_category(item["title"] + "中标")
            elif nt in ("001003", "001005"):  # 更正/终止
                category = detect_category(item["title"] + "更正")

        announcement = Announcement(
            project_name=item["title"],
            category=category,
            publish_time=item["publish_time"],
            source_website=website.name,
            detail_url=item["detail_url"],
            content_hash=hashlib.sha256(
                f"{item['title']}|{item['detail_url']}".encode()
            ).hexdigest(),
            website_id=website.id,
            crawled_at=now,
        )
        db.session.add(announcement)
        new_count += 1

    db.session.commit()

    website.crawl_status = "success"
    website.crawl_msg = f"新增 {new_count} 条，跳过 {skip_count} 条（重复）"
    website.last_crawled_at = now
    db.session.commit()

    logger.info(f"PLAP爬取完成: {website.name} → 新增{new_count}, 跳过{skip_count}")
    return new_count


def _is_plap_site(url):
    """判断URL是否为军队采购网"""
    return "plap.mil.cn" in url


def is_valid_announcement_link(title, href):
    """判断一个链接是否为有效的招标公告链接（过滤导航、分页、页脚等）。"""
    if not title or len(title) < 8:
        return False
    if not href or href.startswith("javascript:") or href.startswith("#"):
        return False
    # 过滤明显的非公告链接
    skip_words = [
        "首页", "上一页", "下一页", "尾页", "末页", "返回", "登录",
        "注册", "设为首页", "加入收藏", "网站地图", "联系我们",
        "关于我们", "版权", "免责", "跳转", "更多", "查看详细",
        "法律法规", "监督检查", "信息公告", "政策法规",
        "站点地图", "ICP", "主办单位", "政府网站", "无障碍",
    ]
    for w in skip_words:
        if w in title:
            return False
    # 过滤纯数字/字母过短标题或纯域名标题
    if len(title) < 10 and not any('一' <= c <= '鿿' for c in title):
        return False
    return True


def _resolve_url(href, base_url):
    """处理各种URL格式：相对路径、协议相对路径(//)、绝对路径。"""
    if not href:
        return ""
    href = href.strip()
    if href.startswith("http://") or href.startswith("https://"):
        return href
    if href.startswith("//"):
        return "https:" + href
    return urljoin(base_url, href)


def _score_container(container):
    """对容器评分：包含的有效公告链接越多、文本越像招标公告，分数越高。"""
    links = container.xpath('.//a[@href]')
    valid_count = 0
    for link in links:
        title = clean_text(''.join(link.itertext()))
        href = (link.get('href') or '').strip()
        if is_valid_announcement_link(title, href):
            valid_count += 1
    # 额外加分：容器文本中包含招标关键词
    container_text = clean_text(''.join(container.itertext()))
    keyword_bonus = sum(1 for kw in ['招标', '中标', '采购', '公告', '项目']
                        if kw in container_text)
    return valid_count * 10 + keyword_bonus


def parse_announcements(html_content, base_url, website_name):
    """
    使用 lxml/xpath 解析招标公告列表页。
    提取: 项目名称、公告类别、发布时间、来源网站、详情链接。

    策略:
      1. 优先匹配已知的招标网站列表容器 (class/id)
      2. 对所有候选容器评分，选择最佳容器
      3. 兜底: 在整个页面搜索
    """
    if not html_content:
        return []

    try:
        tree = lxml_html.fromstring(html_content)
    except Exception as e:
        logger.error(f"HTML解析失败: {e}")
        return []

    results = []
    seen_urls = set()

    # ── 策略1: 已知的招标网站列表容器（精确匹配）──
    known_selectors = [
        '//ul[contains(@class, "c_list_bid")]',       # CCGP
        '//ul[contains(@class, "list-bid")]',          # 变体
        '//div[contains(@class, "vList-wrap")]',        # 通用招标列表
        '//div[contains(@class, "vT_list")]',           # 通用招标列表
        '//div[contains(@class, "list_content")]',      # 通用
        '//ul[contains(@class, "vList")]',              # 通用
        '//div[contains(@class, "result-list")]',       # 结果列表
        '//div[contains(@class, "article-list")]',      # 文章列表
        '//div[contains(@class, "news-list")]',         # 新闻列表
        '//table[contains(@class, "table-bid")]',       # 表格型
    ]

    container = None
    for xp in known_selectors:
        try:
            candidates = tree.xpath(xp)
            for c in candidates:
                links = c.xpath('.//a[@href]')
                if len(links) >= 3:
                    container = c
                    logger.info(f"命中已知容器: {xp} → {len(links)} 条链接")
                    break
        except Exception:
            continue
        if container is not None:
            break

    # ── 策略2: 候选容器评分 ──
    if container is None:
        best_score = 0
        best_container = None

        # 收集所有可能的列表容器
        candidate_containers = []
        for xp in ['//ul[count(li) >= 3]', '//table//tbody[count(tr) >= 3]',
                    '//div[contains(@class, "list")]', '//div[contains(@id, "list")]',
                    '//div[contains(@class, "content")]//ul[count(li) >= 3]']:
            try:
                candidate_containers.extend(tree.xpath(xp))
            except Exception:
                continue

        # 去重（按内存地址）
        seen = set()
        unique_containers = []
        for c in candidate_containers:
            cid = id(c)
            if cid not in seen:
                seen.add(cid)
                unique_containers.append(c)

        for c in unique_containers:
            score = _score_container(c)
            if score > best_score:
                best_score = score
                best_container = c

        if best_container is not None and best_score > 20:  # 至少有一定数量有效链接
            container = best_container
            logger.info(f"评分选择容器: score={best_score}")

    # ── 策略3: 兜底 — 在整个页面搜索 ──
    if container is None:
        container = tree
        logger.info("使用全页面兜底搜索")

    # ── 提取公告链接 ──
    all_links = container.xpath('.//a[@href]')
    for link_el in all_links:
        title = clean_text(''.join(link_el.itertext()))
        href = (link_el.get('href') or '').strip()

        if not is_valid_announcement_link(title, href):
            continue

        # 拼接完整URL
        detail_url = _resolve_url(href, base_url)

        if detail_url in seen_urls:
            continue
        seen_urls.add(detail_url)

        # 获取链接所在父元素的全文（用于提取时间和类别）
        parent = link_el.getparent()
        parent_text = ""
        if parent is not None:
            parent_text = clean_text(''.join(parent.itertext()))
        # 也尝试获取整行/整单元格文本
        row_el = link_el.xpath('./ancestor::tr[1] | ./ancestor::li[1] | ./ancestor::div[contains(@class,"item")][1]')
        row_text = ""
        if row_el:
            row_text = clean_text(''.join(row_el[0].itertext()))

        # 综合分析文本
        combined_text = f"{title} {parent_text} {row_text}"

        # 提取字段
        category = detect_category(combined_text)
        publish_time = extract_publish_time(combined_text)
        # 如果标题中已有类别关键词，优先从标题判断
        title_category = detect_category(title)
        if title_category != "招标公告":  # 标题中有明确类别
            category = title_category
        # 从 row_text 再尝试提取时间
        if not publish_time and row_text:
            publish_time = extract_publish_time(row_text)

        results.append({
            "project_name": title,
            "category": category,
            "publish_time": publish_time,
            "source_website": website_name,
            "detail_url": detail_url,
        })

    logger.info(f"解析完成: {website_name} → {len(results)} 条公告")
    return results


def crawl_website(website):
    """
    爬取单个网站，返回新增公告数量。
    1. 抓取列表页HTML
    2. lxml解析提取公告列表
    3. 去重后存入数据库
    """
    logger.info(f"开始爬取: {website.name} ({website.url[:80]})")

    # plap.mil.cn 使用专用API爬虫
    if _is_plap_site(website.url):
        return _crawl_plap_api(website)

    html_content = fetch_page(website.url)
    if html_content is None:
        website.crawl_status = "error"
        website.crawl_msg = "页面抓取失败（网络错误或超时）"
        website.last_crawled_at = datetime.now(timezone.utc)
        db.session.commit()
        return 0

    # 检测是否为空白/占位页面
    if len(html_content) < 200:
        website.crawl_status = "error"
        website.crawl_msg = "页面内容过短，可能为JS动态渲染页面"
        website.last_crawled_at = datetime.now(timezone.utc)
        db.session.commit()
        return 0

    announcements = parse_announcements(html_content, website.url, website.name)

    if not announcements:
        website.crawl_status = "success"
        website.crawl_msg = "未找到公告条目（页面结构可能不标准）"
        website.last_crawled_at = datetime.now(timezone.utc)
        db.session.commit()
        return 0

    # 写入数据库（去重）
    new_count = 0
    skip_count = 0
    now = datetime.now(timezone.utc)

    for item in announcements:
        # 计算内容指纹（项目名称+链接）
        fingerprint = hashlib.sha256(
            f"{item['project_name']}|{item['detail_url']}".encode()
        ).hexdigest()

        # 检查是否已存在（按 detail_url 去重）
        existing = Announcement.query.filter_by(detail_url=item["detail_url"]).first()
        if existing:
            skip_count += 1
            continue

        announcement = Announcement(
            project_name=item["project_name"],
            category=item["category"],
            publish_time=item["publish_time"],
            source_website=item["source_website"],
            detail_url=item["detail_url"],
            content_hash=fingerprint,
            website_id=website.id,
            crawled_at=now,
        )
        db.session.add(announcement)
        new_count += 1

    db.session.commit()

    website.crawl_status = "success"
    website.crawl_msg = f"新增 {new_count} 条，跳过 {skip_count} 条（重复）"
    website.last_crawled_at = now
    db.session.commit()

    logger.info(f"爬取完成: {website.name} → 新增{new_count}, 跳过{skip_count}")
    return new_count


# ═══════════════════════════════════════════════════════════════
# Web 页面
# ═══════════════════════════════════════════════════════════════

@app.route("/")
def index():
    """主页面"""
    return render_template("index.html")


# ═══════════════════════════════════════════════════════════════
# API: 网站管理 (Website CRUD)
# ═══════════════════════════════════════════════════════════════

@app.route("/api/websites")
def api_get_websites():
    """获取所有网站列表"""
    sites = Website.query.order_by(Website.added_at.desc()).all()
    return jsonify([s.to_dict() for s in sites])


@app.route("/api/websites", methods=["POST"])
def api_add_website():
    """新增一个网站"""
    data = request.get_json(force=True)
    name = (data.get("name") or "").strip()
    url = (data.get("url") or "").strip()

    if not name:
        return jsonify({"ok": False, "error": "网站名称不能为空"}), 400
    if not url:
        return jsonify({"ok": False, "error": "URL不能为空"}), 400
    if not url.startswith(("http://", "https://")):
        return jsonify({"ok": False, "error": "URL必须以 http:// 或 https:// 开头"}), 400

    existing = Website.query.filter_by(url=url).first()
    if existing:
        return jsonify({"ok": False, "error": f"该URL已存在 (名称: {existing.name})"}), 409

    site = Website(name=name, url=url)
    db.session.add(site)
    db.session.commit()
    return jsonify({"ok": True, "data": site.to_dict()})


@app.route("/api/websites/<int:sid>", methods=["PUT"])
def api_update_website(sid):
    """编辑网站信息"""
    site = Website.query.get_or_404(sid)
    data = request.get_json(force=True)

    if "name" in data:
        name = (data["name"] or "").strip()
        if not name:
            return jsonify({"ok": False, "error": "名称不能为空"}), 400
        site.name = name
    if "url" in data:
        url = (data["url"] or "").strip()
        if not url:
            return jsonify({"ok": False, "error": "URL不能为空"}), 400
        dup = Website.query.filter(Website.url == url, Website.id != sid).first()
        if dup:
            return jsonify({"ok": False, "error": f"URL已存在 (ID: {dup.id})"}), 409
        site.url = url

    db.session.commit()
    return jsonify({"ok": True, "data": site.to_dict()})


@app.route("/api/websites/<int:sid>", methods=["DELETE"])
def api_delete_website(sid):
    """删除网站及其关联的所有公告"""
    site = Website.query.get_or_404(sid)
    Announcement.query.filter_by(website_id=sid).delete()
    db.session.delete(site)
    db.session.commit()
    return jsonify({"ok": True})


@app.route("/api/websites/batch-add", methods=["POST"])
def api_batch_add_websites():
    """批量增加网站 — 每行一个: 名称 空格/逗号 URL"""
    data = request.get_json(force=True)
    raw_text = (data.get("text") or "").strip()
    if not raw_text:
        return jsonify({"ok": False, "error": "请输入网站信息"}), 400

    lines = [l.strip() for l in raw_text.split("\n") if l.strip()]
    added, skipped = [], []

    for line in lines:
        # 尝试多种分隔符解析: "名称 URL" 或 "名称,URL" 或 "名称；URL"
        name, url = "", ""
        for sep in ["\t", "；", ";", "，", ","]:
            if sep in line:
                parts = line.split(sep, 1)
                name = parts[0].strip()
                url = parts[1].strip()
                break
        if not url:
            # 尝试空格分隔（最后一个空格作为分界）
            parts = line.rsplit(None, 1)
            if len(parts) == 2:
                name = parts[0].strip()
                url = parts[1].strip()
            else:
                url = line
                name = ""

        if not url.startswith(("http://", "https://")):
            skipped.append({"line": line, "reason": "URL格式无效"})
            continue

        exists = Website.query.filter_by(url=url).first()
        if exists:
            skipped.append({"line": line, "reason": f"URL已存在 ({exists.name})"})
            continue

        site = Website(name=name or urlparse(url).netloc, url=url)
        db.session.add(site)
        db.session.flush()
        added.append(site.to_dict())

    db.session.commit()
    return jsonify({
        "ok": True,
        "added": len(added),
        "skipped": len(skipped),
        "added_items": added,
        "skipped_items": skipped,
    })


@app.route("/api/websites/batch-delete", methods=["DELETE"])
def api_batch_delete_websites():
    """批量删除网站"""
    data = request.get_json(force=True)
    ids = data.get("ids", [])
    if not ids:
        return jsonify({"ok": False, "error": "未选择网站"}), 400

    Announcement.query.filter(Announcement.website_id.in_(ids)).delete(synchronize_session="fetch")
    deleted = Website.query.filter(Website.id.in_(ids)).delete(synchronize_session="fetch")
    db.session.commit()
    return jsonify({"ok": True, "deleted": deleted})


# ═══════════════════════════════════════════════════════════════
# API: 爬取控制
# ═══════════════════════════════════════════════════════════════

@app.route("/api/crawl/<int:sid>", methods=["POST"])
def api_crawl_one(sid):
    """爬取单个网站"""
    site = Website.query.get_or_404(sid)
    new_count = crawl_website(site)
    return jsonify({"ok": True, "new_count": new_count, "website": site.to_dict()})


@app.route("/api/crawl-all", methods=["POST"])
def api_crawl_all():
    """爬取所有网站"""
    sites = Website.query.all()
    if not sites:
        return jsonify({"ok": False, "error": "没有配置任何网站"}), 400

    total_new = 0
    results = []
    for site in sites:
        try:
            n = crawl_website(site)
            total_new += n
            results.append({"id": site.id, "name": site.name, "new_count": n, "status": "ok"})
        except Exception as e:
            results.append({"id": site.id, "name": site.name, "new_count": 0, "status": "error", "error": str(e)})
        time.sleep(random.uniform(1.0, 2.0))  # 网站间延迟

    return jsonify({"ok": True, "total_new": total_new, "results": results})


# ═══════════════════════════════════════════════════════════════
# API: 公告查询
# ═══════════════════════════════════════════════════════════════

@app.route("/api/announcements")
def api_get_announcements():
    """查询公告列表，支持按类别/关键词/网站筛选"""
    category = (request.args.get("category") or "").strip()
    keyword = (request.args.get("keyword") or "").strip()
    website_id = request.args.get("website_id", type=int)
    page = request.args.get("page", 1, type=int)
    per_page = request.args.get("per_page", 50, type=int)

    q = Announcement.query

    if category:
        q = q.filter(Announcement.category == category)
    if keyword:
        q = q.filter(
            Announcement.project_name.contains(keyword, autoescape=False) |
            Announcement.source_website.contains(keyword, autoescape=False)
        )
    if website_id:
        q = q.filter(Announcement.website_id == website_id)

    total = q.count()
    announcements = q.order_by(Announcement.crawled_at.desc()) \
                     .offset((page - 1) * per_page) \
                     .limit(per_page) \
                     .all()

    return jsonify({
        "ok": True,
        "total": total,
        "page": page,
        "per_page": per_page,
        "data": [a.to_dict() for a in announcements],
    })


@app.route("/api/announcements/stats")
def api_announcement_stats():
    """获取各分类统计数量"""
    from sqlalchemy import func
    rows = db.session.query(
        Announcement.category, func.count(Announcement.id)
    ).group_by(Announcement.category).all()

    stats = {row[0]: row[1] for row in rows}
    # 确保4种标准类别都在返回中
    for cat in ["招标公告", "中标候选人公示", "中标结果", "终止公告"]:
        if cat not in stats:
            stats[cat] = 0
    stats["全部"] = sum(stats.values())
    return jsonify(stats)


@app.route("/api/announcements/<int:aid>", methods=["DELETE"])
def api_delete_announcement(aid):
    """删除单条公告"""
    ann = Announcement.query.get_or_404(aid)
    db.session.delete(ann)
    db.session.commit()
    return jsonify({"ok": True})


@app.route("/api/announcements/clear", methods=["DELETE"])
def api_clear_announcements():
    """清空所有公告"""
    Announcement.query.delete()
    db.session.commit()
    return jsonify({"ok": True})


# ═══════════════════════════════════════════════════════════════
# 初始化与启动
# ═══════════════════════════════════════════════════════════════

def init_db():
    """初始化数据库和示例数据"""
    with app.app_context():
        db.create_all()

        # 添加预置招标网站（如果库为空）
        if Website.query.count() == 0:
            default_sites = [
                Website(
                    name="中国政府采购网-公开招标公告",
                    url="http://www.ccgp.gov.cn/cggg/dfgg/gkzb/index.htm",
                ),
                Website(
                    name="中国政府采购网-中标公告",
                    url="http://www.ccgp.gov.cn/cggg/dfgg/zbgg/index.htm",
                ),
                Website(
                    name="中国政府采购网-终止公告",
                    url="http://www.ccgp.gov.cn/cggg/dfgg/fbgg/index.htm",
                ),
                Website(
                    name="军队采购网-采购公告",
                    url="https://www.plap.mil.cn/freecms-glht/site/juncai/cggg/index.html",
                ),
            ]
            db.session.add_all(default_sites)
            db.session.commit()
            logger.info(f"已添加 {len(default_sites)} 个预置招标网站")


if __name__ == "__main__":
    init_db()
    print("\n" + "=" * 60)
    print("  URL版 招标项目查询系统 已启动")
    print("  打开浏览器访问: http://127.0.0.1:5000")
    print("=" * 60 + "\n")
    app.run(debug=True, port=5000)
