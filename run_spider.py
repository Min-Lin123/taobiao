#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
╔══════════════════════════════════════════════════════════════╗
║     招投标公告爬虫系统 — 独立运行入口 (VS Code 即开即用)    ║
╚══════════════════════════════════════════════════════════════╝

功能:
  1. 爬取全国公共资源交易平台 (ggzy.gov.cn)
  2. 爬取中国政府采购网 (ccgp.gov.cn)
  3. 自动分页、详情页提取、数据清洗
  4. 导出为 Excel (.xlsx) 或 CSV 文件

用法:
  python run_spider.py                          # 默认: 全部平台, 30天, 3页/平台
  python run_spider.py --days 7                 # 最近7天
  python run_spider.py --pages 5                # 每个平台爬5页
  python run_spider.py --no-detail              # 不抓详情页(仅列表, 速度快)
  python run_spider.py --format csv             # 输出CSV格式
  python run_spider.py --output my_result.xlsx  # 指定输出文件
  python run_spider.py --platform ggzy          # 只爬GGZY
  python run_spider.py --platform zfcg          # 只爬ZFCG
  python run_spider.py --dynamic                # 使用Selenium动态渲染

依赖安装:
  pip install requests beautifulsoup4 openpyxl
  (可选) pip install selenium   # 动态渲染需要
"""

import argparse
import logging
import sys
import os
import time
from datetime import datetime

# 确保项目根目录在 sys.path 中
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from spiders.ggzy_spider import GGZYSpider
from spiders.zfcg_spider import ZFCGSpider
from utils.excel_exporter import ExcelExporter

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    handlers=[
        logging.FileHandler("spider.log", encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger("run_spider")


def parse_args():
    p = argparse.ArgumentParser(
        description="招投标公告爬虫系统 — 支持GGZY/CCGP多平台爬取，导出Excel/CSV",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--platform", choices=["ggzy", "zfcg", "all"], default="all",
                   help="目标平台 (default: all)")
    p.add_argument("--days", type=int, default=30,
                   help="爬取最近N天的公告 (default: 30)")
    p.add_argument("--pages", type=int, default=3,
                   help="每个平台/分类最大爬取页数 (default: 3)")
    p.add_argument("--no-detail", action="store_true",
                   help="不抓取详情页（仅列表数据，速度快但字段不全）")
    p.add_argument("--output", "-o", type=str, default=None,
                   help="输出文件路径 (default: bidding_output_时间戳.xlsx)")
    p.add_argument("--format", "-f", choices=["xlsx", "csv"], default="xlsx",
                   help="输出格式 (default: xlsx)")
    p.add_argument("--dynamic", action="store_true",
                   help="使用Selenium动态渲染（需要浏览器驱动）")
    p.add_argument("--category", type=str, default="公开招标",
                   help="ZFCG公告类型: 公开招标/竞争性谈判/竞争性磋商/中标公告/更正公告等")
    return p.parse_args()


def main():
    args = parse_args()
    fetch_detail = not args.no_detail
    use_dynamic = args.dynamic

    logger.info("=" * 60)
    logger.info("  招投标公告爬虫系统 启动")
    logger.info(f"  平台: {args.platform} | 天数: {args.days} | 页数: {args.pages}")
    logger.info(f"  详情页: {fetch_detail} | 动态渲染: {use_dynamic}")
    logger.info("=" * 60)

    all_announcements = []
    start_time = time.time()

    # ── 平台1: 全国公共资源交易平台 ──
    if args.platform in ("ggzy", "all"):
        logger.info("▶ 开始爬取: 全国公共资源交易平台 (GGZY)")
        try:
            spider = GGZYSpider(use_selenium=use_dynamic)
            results = spider.fetch_announcements(
                days=args.days,
                max_pages=args.pages,
                fetch_detail=fetch_detail,
            )
            logger.info(f"  GGZY 结果: {len(results)} 条")
            all_announcements.extend(results)
        except Exception as e:
            logger.error(f"  GGZY 爬取异常: {e}", exc_info=True)

    # ── 平台2: 中国政府采购网 ──
    if args.platform in ("zfcg", "all"):
        logger.info(f"▶ 开始爬取: 中国政府采购网 (ZFCG) [{args.category}]")
        try:
            spider = ZFCGSpider(
                category=args.category,
                use_selenium=use_dynamic,
            )
            results = spider.fetch_announcements(
                max_pages=args.pages,
                fetch_detail=fetch_detail,
            )
            logger.info(f"  ZFCG 结果: {len(results)} 条")
            all_announcements.extend(results)
        except Exception as e:
            logger.error(f"  ZFCG 爬取异常: {e}", exc_info=True)

    elapsed = time.time() - start_time
    logger.info(f"  总计获取: {len(all_announcements)} 条 (耗时 {elapsed:.1f}s)")

    # ── 导出 ──
    if all_announcements:
        output_path = args.output
        if output_path is None:
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            ext = "xlsx" if args.format == "xlsx" else "csv"
            output_path = f"bidding_output_{ts}.{ext}"
        else:
            # 根据 --format 调整后缀
            if not output_path.endswith((".xlsx", ".csv")):
                output_path += ".xlsx" if args.format == "xlsx" else ".csv"

        exporter = ExcelExporter(output_path)
        saved_path = exporter.export(all_announcements, file_format=args.format)
        if saved_path:
            logger.info(f"  导出文件: {saved_path}")
    else:
        logger.warning("  没有获取到任何公告数据")

    logger.info("=" * 60)
    return all_announcements


if __name__ == "__main__":
    main()
