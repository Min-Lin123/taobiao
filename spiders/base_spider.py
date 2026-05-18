"""
通用爬虫基类 — 提供请求头伪装、编码修复、重试、限速等基础能力。
适配: 静态网页(requests+BS4) / JS动态渲染(selenium)
"""
import re
import time
import random
import logging
import requests
from bs4 import BeautifulSoup
from urllib.parse import urljoin

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    handlers=[
        logging.FileHandler("spider.log", encoding="utf-8"),
        logging.StreamHandler(),
    ],
)
logger = logging.getLogger("bidding_spider")

# ── User-Agent 轮换池（降低反爬拦截概率）─────────────────────────
USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36 Edg/125.0.0.0",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:127.0) Gecko/20100101 Firefox/127.0",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36",
]


class BaseSpider:
    """爬虫基类 — 封装请求、解析、重试、编码修复"""

    def __init__(self, base_url, use_selenium=False):
        self.base_url = base_url
        self.use_selenium = use_selenium
        self.session = requests.Session()
        self._reset_session_headers()
        # 重试配置
        self.max_retries = 3
        self.retry_backoff = 2  # 秒, 指数退避基数
        # 限速配置
        self.delay_min = 1.5
        self.delay_max = 3.5

    # ── 请求头伪装 ─────────────────────────────────────────────
    def _reset_session_headers(self):
        """重置/轮换请求头，模拟真实浏览器"""
        ua = random.choice(USER_AGENTS)
        self.session.headers.update({
            "User-Agent": ua,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Accept-Encoding": "gzip, deflate, br",
            "Cache-Control": "no-cache",
            "Pragma": "no-cache",
            "Sec-Ch-Ua": '"Chromium";v="126", "Google Chrome";v="126", "Not/A)Brand";v="99"',
            "Sec-Ch-Ua-Mobile": "?0",
            "Sec-Ch-Ua-Platform": '"Windows"',
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Site": "none",
            "Sec-Fetch-User": "?1",
            "Upgrade-Insecure-Requests": "1",
        })

    # ── 请求限速 ───────────────────────────────────────────────
    def delay(self, min_s=None, max_s=None):
        """随机延时，模拟人类浏览节奏"""
        t = random.uniform(min_s or self.delay_min, max_s or self.delay_max)
        time.sleep(t)

    # ── 编码智能修复 ───────────────────────────────────────────
    @staticmethod
    def _fix_encoding(response):
        """修复响应编码：自动检测中文编码，解决乱码问题"""
        if response.encoding and response.encoding.upper() not in ("ISO-8859-1", "LATIN-1", ""):
            return  # 已经是明确编码
        # 策略1: apparent_encoding
        if response.apparent_encoding and response.apparent_encoding.upper() not in ("ISO-8859-1", "LATIN-1"):
            response.encoding = response.apparent_encoding
            return
        # 策略2: 从内容探测
        content = response.content[:4096]
        for enc in ("utf-8", "gbk", "gb2312", "gb18030", "utf-16"):
            try:
                content.decode(enc)
                response.encoding = enc
                return
            except (UnicodeDecodeError, LookupError):
                continue
        # 策略3: 兜底 utf-8
        response.encoding = "utf-8"

    # ── HTTP 请求（带重试）─────────────────────────────────────
    def fetch_page(self, url, method="GET", referer=None, **kwargs):
        """获取网页HTML，失败自动重试（指数退避）"""
        if referer:
            self.session.headers["Referer"] = referer
        kwargs.setdefault("timeout", 30)

        last_exc = None
        for attempt in range(1, self.max_retries + 1):
            try:
                self.delay()
                resp = self.session.request(method, url, **kwargs)
                resp.raise_for_status()
                self._fix_encoding(resp)
                logger.debug(f"✓ {url[:80]} [{resp.status_code}] (attempt {attempt})")
                return resp.text
            except requests.HTTPError as e:
                status = e.response.status_code if e.response is not None else "?"
                logger.warning(f"HTTP {status} — {url[:80]} (attempt {attempt}/{self.max_retries})")
                if status in (404, 410, 403):
                    return None  # 不可恢复
                last_exc = e
            except requests.Timeout as e:
                logger.warning(f"Timeout — {url[:80]} (attempt {attempt}/{self.max_retries})")
                last_exc = e
            except requests.RequestException as e:
                logger.warning(f"Request error: {e} — {url[:80]} (attempt {attempt}/{self.max_retries})")
                last_exc = e

            if attempt < self.max_retries:
                sleep_s = self.retry_backoff ** attempt
                logger.debug(f"  等待 {sleep_s}s 后重试...")
                time.sleep(sleep_s)

        logger.error(f"× 请求最终失败: {url[:80]} — {last_exc}")
        return None

    def fetch_json(self, url, method="POST", referer=None, **kwargs):
        """获取JSON数据，失败自动重试"""
        if referer:
            self.session.headers["Referer"] = referer
        kwargs.setdefault("timeout", 30)

        last_exc = None
        for attempt in range(1, self.max_retries + 1):
            try:
                self.delay()
                resp = self.session.request(method, url, **kwargs)
                resp.raise_for_status()
                self._fix_encoding(resp)
                data = resp.json()
                logger.debug(f"✓ JSON {url[:80]} (attempt {attempt})")
                return data
            except (requests.HTTPError, requests.Timeout, requests.RequestException, ValueError) as e:
                logger.warning(f"{type(e).__name__}: {e} — {url[:80]} (attempt {attempt}/{self.max_retries})")
                last_exc = e
            if attempt < self.max_retries:
                time.sleep(self.retry_backoff ** attempt)

        logger.error(f"× JSON请求最终失败: {url[:80]} — {last_exc}")
        return None

    # ── HTML 解析 ──────────────────────────────────────────────
    @staticmethod
    def parse_html(html):
        return BeautifulSoup(html, "html.parser")

    # ── Selenium 动态渲染页面 (可选) ───────────────────────────
    def fetch_page_dynamic(self, url, wait_selector=None, wait_time=5):
        """
        使用 Selenium 抓取 JS 动态渲染页面。
        需要: pip install selenium + 对应浏览器驱动
        驱动自动查找: Chrome → chromedriver / Edge → msedgedriver
        """
        try:
            from selenium import webdriver
            from selenium.webdriver.support.ui import WebDriverWait
            from selenium.webdriver.support import expected_conditions as EC
            from selenium.webdriver.common.by import By
            from selenium.webdriver.chrome.options import Options as ChromeOpts
            from selenium.webdriver.edge.options import Options as EdgeOpts
        except ImportError:
            logger.error("selenium 未安装，无法使用动态渲染。pip install selenium")
            return None

        driver = None
        try:
            # 自动选择可用浏览器驱动
            for browser_cls, opts_cls in [
                (webdriver.Chrome, ChromeOpts),
                (webdriver.Edge, EdgeOpts),
            ]:
                try:
                    opts = opts_cls()
                    opts.add_argument("--headless=new")
                    opts.add_argument("--disable-gpu")
                    opts.add_argument("--no-sandbox")
                    opts.add_argument("--disable-blink-features=AutomationControlled")
                    opts.add_argument("--window-size=1920,1080")
                    opts.add_experimental_option("excludeSwitches", ["enable-automation"])
                    opts.add_experimental_option("useAutomationExtension", False)
                    driver = browser_cls(options=opts)
                    break
                except Exception:
                    continue

            if driver is None:
                logger.error("未找到可用的浏览器驱动 (Chrome/Edge)")
                return None

            driver.get(url)
            if wait_selector:
                WebDriverWait(driver, wait_time).until(
                    EC.presence_of_element_located((By.CSS_SELECTOR, wait_selector))
                )
            else:
                time.sleep(wait_time)

            return driver.page_source
        except Exception as e:
            logger.error(f"动态渲染失败: {e}")
            return None
        finally:
            if driver:
                try:
                    driver.quit()
                except Exception:
                    pass

    # ── URL 工具 ───────────────────────────────────────────────
    def make_absolute_url(self, href):
        """将相对路径拼接为完整URL"""
        if not href:
            return ""
        href = href.strip().lstrip("./")
        if href.startswith("http://") or href.startswith("https://"):
            return href
        return urljoin(self.base_url, href)

    # ── 数据清洗 ───────────────────────────────────────────────
    @staticmethod
    def clean_text(text):
        """去除多余空白、换行、零宽字符"""
        if not text:
            return ""
        text = re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\xa0​-‏ - ﻿]', '', text)
        text = re.sub(r'\s+', ' ', text)
        return text.strip()
