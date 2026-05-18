from spiders.ggzy_spider import GGZYSpider
from spiders.zfcg_spider import ZFCGSpider
from filters.filter import Filter
from utils.excel_exporter import ExcelExporter
from utils.database import Database
from scheduler.task_scheduler import TaskScheduler
import config
import logging

logger = logging.getLogger(__name__)


def crawl_and_process():
    ggzy_spider = GGZYSpider()
    zfcg_spider = ZFCGSpider()
    data_filter = Filter(config.KEYWORDS, config.REGIONS, config.EXCLUDE_KEYWORDS)
    exporter = ExcelExporter(config.OUTPUT_PATH)
    db = Database(config.DB_PATH)

    try:
        logger.info("开始抓取数据...")

        ggzy_announcements = ggzy_spider.fetch_announcements()
        zfcg_announcements = zfcg_spider.fetch_announcements()
        all_announcements = ggzy_announcements + zfcg_announcements
        logger.info(f"共抓取 {len(all_announcements)} 条公告")

        filtered = data_filter.apply_filters(all_announcements)
        logger.info(f"筛选后 {len(filtered)} 条公告")

        for item in filtered:
            db.insert_announcement(item["title"], item["link"], item["platform"], item["source"], item["date"])

        exporter.export(filtered)
        logger.info("数据处理完成")
    except Exception as e:
        logger.error(f"爬取流程出错: {e}", exc_info=True)
    finally:
        db.close()


if __name__ == "__main__":
    logger.info("启动招投标公告爬虫系统...")

    import sys
    if "--once" in sys.argv:
        crawl_and_process()
    else:
        scheduler = TaskScheduler()
        scheduler.add_daily_job(crawl_and_process, config.SCHEDULE_TIME)
        logger.info(f"定时任务已设置，每天 {config.SCHEDULE_TIME} 执行")
        scheduler.run()
