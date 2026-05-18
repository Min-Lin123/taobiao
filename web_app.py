import json
import os
import threading
from flask import Flask, render_template, jsonify, request
from utils.database import Database
from scheduler.task_scheduler import TaskScheduler
import config

app = Flask(__name__)

SCHEDULE_FILE = os.path.join(os.path.dirname(__file__), "schedule_config.json")
_crawl_lock = threading.Lock()
_crawl_running = False
_crawl_status = {"running": False, "message": "", "last_time": "", "last_count": 0}

_scheduler = TaskScheduler()


def _load_schedule_time():
    """Load persisted schedule time, fallback to config default."""
    try:
        if os.path.exists(SCHEDULE_FILE):
            with open(SCHEDULE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                return data.get("schedule_time", config.SCHEDULE_TIME)
    except Exception:
        pass
    return config.SCHEDULE_TIME


def _save_schedule_time(time_str):
    with open(SCHEDULE_FILE, "w", encoding="utf-8") as f:
        json.dump({"schedule_time": time_str}, f)


def _get_db():
    return Database(getattr(config, "DB_PATH", "data.db"))


def _run_crawl():
    """Execute crawl in background thread."""
    global _crawl_running, _crawl_status
    with _crawl_lock:
        if _crawl_running:
            return
        _crawl_running = True
        _crawl_status = {"running": True, "message": "正在爬取...", "last_time": "", "last_count": 0}

    try:
        from spiders.ggzy_spider import GGZYSpider
        from spiders.zfcg_spider import ZFCGSpider
        from filters.filter import Filter
        from utils.excel_exporter import ExcelExporter
        from datetime import datetime

        ggzy = GGZYSpider()
        zfcg = ZFCGSpider()
        f = Filter(config.KEYWORDS, config.REGIONS, config.EXCLUDE_KEYWORDS)
        exporter = ExcelExporter(config.OUTPUT_PATH)
        db = _get_db()

        try:
            ggzy_items = ggzy.fetch_announcements()
            zfcg_items = zfcg.fetch_announcements()
            all_items = ggzy_items + zfcg_items

            filtered = f.apply_filters(all_items)
            for item in filtered:
                db.insert_announcement(item["title"], item["link"], item["platform"], item["source"], item["date"])

            exporter.export(filtered)

            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            _crawl_status = {
                "running": False,
                "message": f"爬取完成，共获取 {len(all_items)} 条，筛选后入库 {len(filtered)} 条",
                "last_time": now,
                "last_count": len(filtered),
            }
        finally:
            db.close()
    except Exception as e:
        from datetime import datetime
        _crawl_status = {
            "running": False,
            "message": f"爬取出错: {e}",
            "last_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "last_count": 0,
        }
    finally:
        with _crawl_lock:
            _crawl_running = False


# ── Web routes ──

@app.route("/")
def index():
    db = _get_db()
    try:
        keyword = request.args.get("keyword", "").strip()
        platform = request.args.get("platform", "").strip()
        source = request.args.get("source", "").strip()
        date_from = request.args.get("date_from", "").strip()
        date_to = request.args.get("date_to", "").strip()
        page = request.args.get("page", 1, type=int)
        per_page = request.args.get("per_page", 50, type=int)

        announcements, total = db.search_announcements(
            keyword=keyword or None,
            platform=platform or None,
            source=source or None,
            date_from=date_from or None,
            date_to=date_to or None,
            page=page,
            per_page=per_page,
        )
        platforms = db.get_platforms()
        total_pages = (total + per_page - 1) // per_page
        return render_template(
            "index.html",
            announcements=announcements,
            page=page,
            total_pages=total_pages,
            total=total,
            keyword=keyword,
            platform=platform,
            platforms=platforms,
            source=source,
            date_from=date_from,
            date_to=date_to,
            schedule_time=_load_schedule_time(),
            crawl_status=_crawl_status,
        )
    except Exception as e:
        return render_template("index.html", announcements=[], page=1, total_pages=0, total=0, error=str(e))
    finally:
        db.close()


@app.route("/api/announcements")
def api_announcements():
    db = _get_db()
    try:
        keyword = request.args.get("keyword", "").strip()
        platform = request.args.get("platform", "").strip()
        source = request.args.get("source", "").strip()
        date_from = request.args.get("date_from", "").strip()
        date_to = request.args.get("date_to", "").strip()
        page = request.args.get("page", 1, type=int)
        per_page = request.args.get("per_page", 50, type=int)

        announcements, total = db.search_announcements(
            keyword=keyword or None,
            platform=platform or None,
            source=source or None,
            date_from=date_from or None,
            date_to=date_to or None,
            page=page,
            per_page=per_page,
        )
        return jsonify({
            "total": total,
            "page": page,
            "per_page": per_page,
            "data": announcements,
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500
    finally:
        db.close()


@app.route("/api/crawl", methods=["POST"])
def api_crawl():
    """Manually trigger a crawl."""
    if _crawl_running:
        return jsonify({"ok": False, "message": "爬取任务正在进行中，请稍后再试"}), 409
    threading.Thread(target=_run_crawl, daemon=True).start()
    return jsonify({"ok": True, "message": "爬取任务已启动"})


@app.route("/api/crawl/status")
def api_crawl_status():
    return jsonify(_crawl_status)


@app.route("/api/schedule", methods=["GET", "POST"])
def api_schedule():
    if request.method == "POST":
        data = request.get_json() or {}
        time_str = data.get("time", "").strip()
        if not time_str:
            return jsonify({"ok": False, "message": "请提供时间，格式 HH:MM"}), 400
        _save_schedule_time(time_str)
        _scheduler.set_daily_job(_run_crawl, time_str)
        if not _scheduler._running:
            _scheduler.start()
        return jsonify({"ok": True, "schedule_time": time_str, "message": f"定时已设置为每天 {time_str}"})

    return jsonify({"ok": True, "schedule_time": _load_schedule_time()})


def init_scheduler():
    """Called once at startup to resume the persisted schedule."""
    saved_time = _load_schedule_time()
    _scheduler.set_daily_job(_run_crawl, saved_time)
    _scheduler.start()


if __name__ == "__main__":
    init_scheduler()
    app.run(debug=True)
