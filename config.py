import os

# 爬取平台配置
PLATFORMS = [
    "全国公共资源交易中心",
    "中国政府采购网"
]

# 筛选条件
KEYWORDS = ["工程", "服务", "货物", "装修", "采购"]
REGIONS = []
EXCLUDE_KEYWORDS = ["废标"]

# 数据库配置
DB_PATH = "data.db"

# 输出配置
OUTPUT_PATH = "output.xlsx"

# 定时任务配置
SCHEDULE_TIME = "08:00"

# 微信推送配置（从环境变量读取，未设置则为空）
WECHAT_APP_ID = os.environ.get("WECHAT_APP_ID", "")
WECHAT_APP_SECRET = os.environ.get("WECHAT_APP_SECRET", "")

# 爬虫请求配置
REQUEST_TIMEOUT = 30
REQUEST_DELAY_MIN = 1.5
REQUEST_DELAY_MAX = 3.0
