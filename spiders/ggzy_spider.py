"""
全国公共资源交易平台爬虫 — ggzy.gov.cn
• 通过 API 获取公告列表（支持分页）
• 逐条抓取详情页，提取：项目名称、招标编号、发布时间、详情链接
• 自动处理相对路径、数据清洗、缺失字段填充
"""
import re
from datetime import datetime, timedelta
from spiders.base_spider import BaseSpider, logger


class GGZYSpider(BaseSpider):
    """全国公共资源交易平台 — www.ggzy.gov.cn"""

    API_URL = "https://www.ggzy.gov.cn/information/pubTradingInfo/getTradList"
    BASE_URL = "https://www.ggzy.gov.cn"

    def __init__(self, use_selenium=False):
        super().__init__(self.BASE_URL, use_selenium=use_selenium)
        self.session.headers.update({
            "Content-Type": "application/x-www-form-urlencoded",
            "Referer": "https://www.ggzy.gov.cn/deal/dealList.html",
            "Origin": "https://www.ggzy.gov.cn",
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "X-Requested-With": "XMLHttpRequest",
        })
        # DEAL_CLASSIFY: 01=工程建设, 02=政府采购, 03=土地矿权, 04=国有产权
        self.classify_list = ("01", "02", "03", "04")

    # ═══════════════════════════════════════════════════════════
    # 公告列表获取（分页）
    # ═══════════════════════════════════════════════════════════
    def fetch_list_page(self, classify, page=1, days=30):
        """获取单页列表数据"""
        end_date = datetime.now().strftime("%Y-%m-%d")
        start_date = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
        params = {
            "DEAL_CLASSIFY": classify,
            "DEAL_TIME": "06",
            "TIMEBEGIN": start_date,
            "TIMEEND": end_date,
            "PAGENUMBER": str(page),
        }
        data = self.fetch_json(self.API_URL, data=params)
        if not data or data.get("code") != 200:
            logger.warning(f"GGZY classify={classify} 第{page}页 请求失败: {data}")
            return []
        records = data.get("data", {}).get("records", [])
        logger.info(f"GGZY classify={classify} 第{page}页 → {len(records)} 条")
        return records

    def fetch_all_listings(self, days=30, max_pages=3):
        """获取所有分类、所有页的列表数据"""
        all_items = []
        for classify in self.classify_list:
            for page in range(1, max_pages + 1):
                records = self.fetch_list_page(classify, page, days)
                if not records:
                    break
                for item in records:
                    detail_url = item.get("url", "")
                    if detail_url and not detail_url.startswith("http"):
                        detail_url = self.make_absolute_url(detail_url)
                    # 尝试从API获取招标编号（tenderProjectCode 字段）
                    api_bid_number = item.get("tenderProjectCode", "") or ""
                    all_items.append({
                        "title": self.clean_text(item.get("title", "")),
                        "detail_url": detail_url,
                        "publish_time": self.clean_text(item.get("publishTime", "")),
                        "source_region": self.clean_text(item.get("provinceText", "")),
                        "platform": "全国公共资源交易平台",
                        "classify": classify,
                        "_api_bid_number": self.clean_text(api_bid_number),
                        "_info_type": self.clean_text(item.get("informationTypeText", "")),
                    })
        logger.info(f"GGZY 列表汇总: {len(all_items)} 条")
        return all_items

    # ═══════════════════════════════════════════════════════════
    # 详情页抓取 — 提取核心字段
    # ═══════════════════════════════════════════════════════════
    def fetch_detail(self, detail_url):
        """
        抓取详情页，解析核心字段:
        - project_name:  项目名称  (h4.h4_o → title tag → regex)
        - bid_number:    招标项目编号 (span → p.p_o → regex)
        - publish_time:  公告发布时间  (fully_toggle_cont → regex)
        - source_region: 信息来源 (span → label#platformName)
        """
        result = {
            "project_name": "",
            "bid_number": "",
            "publish_time": "",
            "detail_url": detail_url,
            "source_region": "",
        }
        if not detail_url:
            return result

        html = self.fetch_page(detail_url, referer=self.BASE_URL)
        if not html:
            # 静态抓取失败 → 尝试 Selenium 动态渲染
            logger.info(f"GGZY 静态请求失败，尝试动态渲染: {detail_url[:80]}")
            html = self.fetch_page_dynamic(detail_url, wait_time=5)
        if not html:
            return result

        # 检测是否为JS占位页（"页面生成中"/"暂时无法访问"）→ 切换动态渲染
        if ("页面生成中" in html or "暂时无法访问" in html or len(html) < 500):
            logger.info(f"GGZY 检测到JS占位页，切换动态渲染: {detail_url[:80]}")
            html = self.fetch_page_dynamic(detail_url, wait_time=5)
            if not html:
                return result

        soup = self.parse_html(html)
        if not soup:
            return result

        # ── 策略1: 精确CSS选择器提取 (GGZY标准详情页布局) ──────────
        # 项目名称: <h4 class="h4_o"> 正文标题
        h4 = soup.select_one("h4.h4_o")
        if h4:
            result["project_name"] = self.clean_text(h4.get_text())

        # 项目名称 备选: <title> 标签 (格式: "项目名_交易公开_国家公共资源交易平台")
        if not result["project_name"]:
            title_tag = soup.select_one("title")
            if title_tag:
                title_text = self.clean_text(title_tag.get_text())
                if "_" in title_text:
                    # 去除尾部平台后缀
                    for suffix in ["_交易公开_国家公共资源交易平台", "_交易公开"]:
                        if title_text.endswith(suffix):
                            title_text = title_text[:-len(suffix)]
                            break
                    result["project_name"] = title_text

        # 招标编号: <span>招标项目编号：VALUE</span>
        spans = soup.select("span")
        for span in spans:
            span_text = self.clean_text(span.get_text())
            for label in ["招标项目编号：", "招标项目编号:", "项目编号：", "项目编号:",
                          "招标编号：", "招标编号:"]:
                if label in span_text:
                    bn = span_text.split(label, 1)[1].strip()
                    # 截断到纯编号（去除后续标签污染）
                    bn = re.split(r'[\s一-鿿]', bn)[0] if re.search(r'[一-鿿]', bn) else bn
                    bn = re.match(r'([\w\-]+)', bn)
                    if bn:
                        result["bid_number"] = bn.group(1)
                    break
            if result["bid_number"]:
                break

        # 招标编号 备选: <p class="p_o"> (格式: "招标项目编号：VALUE信息来源：VALUE")
        if not result["bid_number"]:
            p_o = soup.select_one("p.p_o")
            if p_o:
                p_text = self.clean_text(p_o.get_text())
                for pattern in [r'招标项目编号[：:]\s*([\w\-]+)',
                                r'项目编号[：:]\s*([\w\-]+)']:
                    m = re.search(pattern, p_text)
                    if m:
                        result["bid_number"] = m.group(1)
                        break

        # 来源地区: <span>信息来源：VALUE</span> 或 <label id="platformName">
        for span in spans:
            span_text = self.clean_text(span.get_text())
            if "信息来源：" in span_text or "信息来源:" in span_text:
                sr = span_text.split("信息来源：", 1)[-1].split("信息来源:", 1)[-1].strip()
                if sr:
                    result["source_region"] = sr
                break
        if not result["source_region"]:
            label = soup.select_one("label#platformName")
            if label:
                result["source_region"] = self.clean_text(label.get_text())

        # 发布时间: 从关联公告列表中找到匹配当前项目名称的日期
        toggle_divs = soup.select("div.fully_toggle_cont")
        pn_compact = result["project_name"].replace(" ", "")
        for div in toggle_divs:
            a_tag = div.select_one("a")
            span_tag = div.select_one("span")
            if a_tag and span_tag:
                a_text = self.clean_text(a_tag.get_text()).replace(" ", "")
                if a_text == pn_compact or pn_compact in a_text or a_text in pn_compact:
                    result["publish_time"] = self.clean_text(span_tag.get_text())
                    break

        # ── 策略2: 纯文本正则兜底（处理非标准页面布局）────────────
        for tag in soup(["script", "style", "nav", "footer", "header"]):
            tag.decompose()
        text = self.clean_text(soup.get_text())

        if not result["project_name"]:
            result["project_name"] = self._extract_field(text, [
                r'项目名称\s*[：:]\s*(.+?)(?=招标项目编号|项目编号|招标编号|信息来源|二、|三、|四、|投标|获取|采购|联系人|地址|电话|\n|$)',
                r'招标项目名称\s*[：:]\s*(.+?)(?=招标项目编号|项目编号|招标编号|信息来源|投标|获取|采购|\n|$)',
            ])

        if not result["bid_number"]:
            result["bid_number"] = self._extract_field(text, [
                r'招标项目编号\s*[：:]\s*([\w\-]+)',
                r'项目编号\s*[：:]\s*([\w\-]+)',
                r'招标编号\s*[：:]\s*([\w\-]+)',
            ])

        if not result["publish_time"]:
            result["publish_time"] = self._extract_field(text, [
                r'公告发布时间\s*[：:]\s*(.+?)(?=项目|投标|获取|采购|招标|\n|$)',
                r'发布时间\s*[：:]\s*(.+?)(?=项目|投标|获取|招标|\n|$)',
                r'公告时间\s*[：:]\s*(.+?)(?=项目|投标|获取|\n|$)',
            ])

        if not result["source_region"]:
            result["source_region"] = self._extract_field(text, [
                r'信息来源[：:]\s*(.+?)(?=招标|公告|投标|\n|$)',
                r'所属地区\s*[：:]\s*(.+?)(?=公告|投标|获取|\n|$)',
            ])

        # 最终清洗
        for key in result:
            result[key] = self.clean_text(result[key])

        # 招标编号 最后兜底: 从标题中提取
        if not result["bid_number"] and result["project_name"]:
            pn = result["project_name"]
            # 模式1: XX-YYYY-... (如: HBZH-202605SZ-007002, HBSJ-202602FJ-032001)
            m = re.search(r'([A-Z][\w]*-\d[\w\-]{6,30})', pn)
            # 模式2: 字母+数字混合码 (如: DQGY202504, LSGP2026-005, GP2026-08)
            if not m:
                m = re.search(r'([A-Z]{2,}[\d\-]{4,}[\w\-]*)', pn)
            # 模式3: 纯数字+字母长编码 ≥10位 (如: 230109007008GB00111)
            if not m:
                m = re.search(r'([\dA-Z]{10,})', pn)
            # 模式4: 括号编号格式 (如: 【2026】01号, [2026]110号, (2026)01号)
            if not m:
                m = re.search(r'([［【\[\(（][\d]{4}[］】\]\)）][\d]+号?)', pn)
            if m:
                result["bid_number"] = m.group(1)

        return result

    def _extract_field(self, text, patterns):
        """用多个正则依次尝试提取字段值，返回第一个匹配"""
        for pattern in patterns:
            m = re.search(pattern, text, re.IGNORECASE)
            if m:
                val = m.group(1).strip()
                # 截断过长的结果（通常字段值不超过200字符）
                if len(val) > 200:
                    val = val[:200]
                return val
        return ""

    # ═══════════════════════════════════════════════════════════
    # 主流程：列表 + 详情
    # ═══════════════════════════════════════════════════════════
    def fetch_announcements(self, keywords=None, regions=None, days=30,
                            max_pages=3, fetch_detail=True):
        """
        主入口 — 获取公告列表，可选择抓取详情页。
        返回统一结构: [{project_name, bid_number, publish_time, detail_url, platform, source_region, ...}]
        """
        # Step 1: 获取列表
        list_items = self.fetch_all_listings(days=days, max_pages=max_pages)
        if not list_items:
            logger.warning("GGZY: 未获取到任何列表数据")
            return []

        # Step 2: 抓取详情页（提取完整字段）
        announcements = []
        for i, item in enumerate(list_items):
            logger.info(f"GGZY 详情 [{i+1}/{len(list_items)}] {item.get('title','')[:50]}...")

            if fetch_detail and item.get("detail_url"):
                detail = self.fetch_detail(item["detail_url"])
            else:
                detail = {"project_name": "", "bid_number": "",
                          "publish_time": "", "detail_url": item.get("detail_url", ""),
                          "source_region": ""}

            announcements.append({
                "project_name": detail.get("project_name") or item.get("title", ""),
                "bid_number": detail.get("bid_number") or item.get("_api_bid_number", ""),
                "publish_time": detail.get("publish_time") or item.get("publish_time", ""),
                "detail_url": detail.get("detail_url") or item.get("detail_url", ""),
                "platform": item.get("platform", "全国公共资源交易平台"),
                "source_region": detail.get("source_region") or item.get("source_region", ""),
                "_list_title": item.get("title", ""),
                "_list_date": item.get("publish_time", ""),
                "_info_type": item.get("_info_type", ""),
            })

        logger.info(f"GGZY 完成: 共获取 {len(announcements)} 条公告")
        return announcements
