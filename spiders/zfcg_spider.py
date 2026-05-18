"""
中国政府采购网爬虫 — ccgp.gov.cn
• 解析列表页获取公告条目（支持分页）
• 逐条抓取详情页，提取：项目名称、招标编号、发布时间、详情链接
• 支持: 公开招标、竞争性谈判、询价等公告类型
"""
import re
from spiders.base_spider import BaseSpider, logger


class ZFCGSpider(BaseSpider):
    """中国政府采购网 — www.ccgp.gov.cn"""

    BASE_URL = "http://www.ccgp.gov.cn"
    # 公告类型路径映射
    CATEGORY_PATHS = {
        "公开招标": "/cggg/dfgg/gkzb/",
        "竞争性谈判": "/cggg/dfgg/jzxtpgg/",
        "竞争性磋商": "/cggg/dfgg/jzxcs/",
        "询价公告": "/cggg/dfgg/xjgg/",
        "中标公告": "/cggg/dfgg/zbgg/",
        "更正公告": "/cggg/dfgg/gzgg/",
        "废标公告": "/cggg/dfgg/fbgg/",
    }

    def __init__(self, category="公开招标", use_selenium=False):
        super().__init__(self.BASE_URL, use_selenium=use_selenium)
        self.category = category
        self.list_base = self.BASE_URL + self.CATEGORY_PATHS.get(category,
                                                                 self.CATEGORY_PATHS["公开招标"])
        self.session.headers.update({
            "Referer": self.BASE_URL,
            "Origin": self.BASE_URL,
        })

    # ═══════════════════════════════════════════════════════════
    # 列表页获取（分页）
    # ═══════════════════════════════════════════════════════════
    def fetch_list_page(self, page=0):
        """
        获取单页列表。
        page=0 → index.htm (首页)
        page=1 → index_1.htm
        page=2 → index_2.htm ...
        """
        if page == 0:
            url = self.list_base + "index.htm"
        else:
            url = f"{self.list_base}index_{page}.htm"

        html = self.fetch_page(url, referer=self.BASE_URL)
        if not html:
            return [], False  # (items, has_more)

        soup = self.parse_html(html)
        if not soup:
            return [], False

        # ── CSS选择器：定位公告列表 ──────────────────────────
        items = soup.select("ul.c_list_bid > li")
        if not items:
            # 尝试备选选择器
            items = soup.select("ul.list-bid > li, div.vList-wrap > ul > li, "
                                "table.table-bid > tbody > tr, .list-container .list-item")

        results = []
        for item in items:
            a_tag = item.select_one("a")
            if not a_tag:
                continue

            title = self.clean_text(a_tag.get("title", "") or a_tag.get_text(strip=True))
            href = a_tag.get("href", "").strip()

            # 拼接完整URL（处理相对路径）
            detail_url = self.make_absolute_url(href)

            # 提取列表中的发布时间和地区（<em> 标签）
            publish_time = ""
            source_region = ""
            em_tags = item.find_all("em") or item.find_all("span")
            for em in em_tags:
                text = em.get_text(strip=True)
                prev = str(em.previous_sibling) if em.previous_sibling else ""
                if "发布时间" in prev or "时间" in prev:
                    publish_time = self.clean_text(text)
                elif "地域" in prev or "地区" in prev or "来源" in prev:
                    source_region = self.clean_text(text)
            # 如果没有 <em>，尝试从文本行提取
            if not publish_time or not source_region:
                item_text = self.clean_text(item.get_text())
                if not publish_time:
                    m = re.search(r'发布时间[：:]\s*(.+?)(?=\s|$)', item_text)
                    if m:
                        publish_time = m.group(1)
                if not source_region:
                    m = re.search(r'地区[：:]\s*(.+?)(?=\s|$)', item_text)
                    if m:
                        source_region = m.group(1)

            if title and detail_url:
                results.append({
                    "title": title,
                    "detail_url": detail_url,
                    "publish_time": publish_time,
                    "source_region": source_region,
                    "platform": "中国政府采购网",
                })

        has_more = len(items) >= 20  # CCGP 每页约20条
        logger.info(f"ZFCG [{self.category}] 第{page+1}页 → {len(results)} 条")
        return results, has_more

    def fetch_all_listings(self, max_pages=5):
        """获取所有分页列表数据"""
        all_items = []
        for page in range(max_pages):
            items, has_more = self.fetch_list_page(page)
            if not items:
                break
            all_items.extend(items)
            if not has_more:
                logger.info(f"ZFCG [{self.category}] 已到最后一页 (page={page+1})")
                break
        logger.info(f"ZFCG [{self.category}] 列表汇总: {len(all_items)} 条")
        return all_items

    # ═══════════════════════════════════════════════════════════
    # 详情页抓取 — 提取核心字段
    # ═══════════════════════════════════════════════════════════
    def fetch_detail(self, detail_url):
        """
        抓取CCGP详情页，精确提取:
        - project_name:  采购项目名称
        - bid_number:    项目编号
        - publish_time:  公告时间
        - source_region: 行政区域 / 地区
        """
        result = {
            "project_name": "",
            "bid_number": "",
            "publish_time": "",
            "source_region": "",
            "detail_url": detail_url,
        }
        if not detail_url:
            return result

        html = self.fetch_page(detail_url, referer=self.BASE_URL)
        if not html:
            return result

        soup = self.parse_html(html)
        if not soup:
            return result
        # 去除干扰
        for tag in soup(["script", "style", "nav", "footer"]):
            tag.decompose()

        text = self.clean_text(soup.get_text())

        # ── 策略1: 精确匹配公告概要表格中的字段 ─────────────────
        # CCGP详情页有 "公告概要：" 块，字段连续排列如:
        # "采购项目名称XXX品目采购单位XXX行政区域XXX公告时间XXX..."

        # 项目名称
        result["project_name"] = self._extract_field(text, [
            r'采购项目名称\s*([^品采行公获取投开预]{4,200}?)(?:品目|采购单位|行政区域|公告时间|获取|投标|开标|预算|项目编号)',
            r'项目名称\s*[：:]\s*(.+?)(?=采购方式|预算金额|最高限价|合同履行|本项目|获取招标|开标时间|投标截止)',
            r'项目名称\s*([^采预合本获]{4,200}?)(?:采购方式|预算金额|最高限价|合同履行期限|本项目)',
        ])
        # 如果从公告概要没提取到，尝试从"项目概况"段提取
        if not result["project_name"]:
            result["project_name"] = self._extract_field(text, [
                r'项目概况\s*.+?项目名称[：:]\s*(.+?)(?=采购方式|预算金额|招标项目的|潜在)',
            ])

        # 招标编号
        result["bid_number"] = self._extract_field(text, [
            r'项目编号\s*[：:]\s*([\w\-]{4,50})',
            r'采购计划编号\s*[：:]\s*([\w\-]{4,50})',
            r'招标编号\s*[：:]\s*([\w\-]{4,50})',
            r'采购编号\s*[：:]\s*([\w\-]{4,50})',
        ])

        # 发布时间
        result["publish_time"] = self._extract_field(text, [
            r'公告时间\s*(\d{4}[年/-]\d{1,2}[月/-]\d{1,2}[日]?\s*\d{1,2}:\d{2})',
            r'公告时间\s*([^获采]{6,30}?)(?:获取招标文件|采购|项目|投标|开标|联系)',
            r'发布时间\s*[：:]\s*(.+?)(?=获取|采购|项目|投标|开标|联系|\n)',
        ])

        # 来源地区
        result["source_region"] = self._extract_field(text, [
            r'行政区域\s*([^公获取投标联系采]{2,20})',
            r'所属地区\s*[：:]\s*(.+?)(?=公告|获取|采购|\n)',
            r'项目实施地点\s*[：:]\s*(.+?)(?=投标|获取|\n)',
        ])

        # ── 策略2: 从HTML结构提取（表格/定义列表）─────────────
        if not result["project_name"] or not result["bid_number"]:
            result.update(self._parse_detail_table(soup, result))

        # 清洗
        for key in result:
            result[key] = self.clean_text(result[key])

        return result

    def _parse_detail_table(self, soup, fallback):
        """从HTML表格结构提取字段（CCGP详情页布局）"""
        result = {}
        # 尝试 class="table" 或 <table> 中的字段标签
        rows = soup.select("table tr, .detail-table tr, .info-table tr, "
                           ".project-info tr, .vT_detail tr")
        if not rows:
            rows = soup.select(".detail-con table tr, #detail table tr, "
                               ".article-info table tr")

        label_map = {
            "项目名称": "project_name", "采购项目名称": "project_name",
            "项目编号": "bid_number", "招标编号": "bid_number",
            "采购编号": "bid_number", "计划编号": "bid_number",
        }
        for row in rows:
            cells = row.find_all(["td", "th"])
            if len(cells) >= 2:
                label = self.clean_text(cells[0].get_text())
                value = self.clean_text(cells[1].get_text())
                for lk, fk in label_map.items():
                    if lk in label and not fallback.get(fk):
                        result[fk] = value
        return result

    def _extract_field(self, text, patterns):
        """用多个正则依次尝试提取字段值"""
        for pattern in patterns:
            m = re.search(pattern, text, re.IGNORECASE)
            if m:
                val = m.group(1).strip()
                if len(val) > 200:
                    val = val[:200]
                return val
        return ""

    # ═══════════════════════════════════════════════════════════
    # 主流程
    # ═══════════════════════════════════════════════════════════
    def fetch_announcements(self, keywords=None, regions=None,
                            max_pages=3, fetch_detail=True):
        """
        主入口 — 获取所有公告（列表+详情）。
        返回统一结构: [{project_name, bid_number, publish_time, detail_url, platform, source_region}]
        """
        list_items = self.fetch_all_listings(max_pages=max_pages)
        if not list_items:
            logger.warning(f"ZFCG [{self.category}]: 未获取到列表数据")
            return []

        announcements = []
        total = len(list_items)
        for i, item in enumerate(list_items):
            logger.info(f"ZFCG 详情 [{i+1}/{total}] {item.get('title','')[:50]}...")

            if fetch_detail and item.get("detail_url"):
                detail = self.fetch_detail(item["detail_url"])
            else:
                detail = {"project_name": "", "bid_number": "",
                          "publish_time": "", "source_region": "",
                          "detail_url": item.get("detail_url", "")}

            announcements.append({
                "project_name": detail.get("project_name") or item.get("title", ""),
                "bid_number": detail.get("bid_number", ""),
                "publish_time": detail.get("publish_time") or item.get("publish_time", ""),
                "detail_url": detail.get("detail_url") or item.get("detail_url", ""),
                "platform": item.get("platform", "中国政府采购网"),
                "source_region": detail.get("source_region") or item.get("source_region", ""),
                "_list_title": item.get("title", ""),
                "_list_date": item.get("publish_time", ""),
            })

        logger.info(f"ZFCG [{self.category}] 完成: {len(announcements)} 条")
        return announcements
