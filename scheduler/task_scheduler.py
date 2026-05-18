import schedule
import time
import threading
import logging

logger = logging.getLogger(__name__)


class TaskScheduler:
    def __init__(self):
        self._jobs = []
        self._thread = None
        self._running = False
        self._schedule_time = None

    @property
    def schedule_time(self):
        return self._schedule_time

    def set_daily_job(self, func, time_str):
        """Replace all existing jobs with a single daily job at time_str."""
        schedule.clear()
        self._jobs = []
        job = schedule.every().day.at(time_str).do(func)
        self._jobs.append(job)
        self._schedule_time = time_str
        logger.info(f"定时任务已更新: 每天 {time_str} 执行")

    def start(self):
        """Start the scheduler loop in a background daemon thread."""
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        logger.info("调度器已在后台启动")

    def stop(self):
        self._running = False
        schedule.clear()

    def _loop(self):
        while self._running:
            schedule.run_pending()
            time.sleep(1)
