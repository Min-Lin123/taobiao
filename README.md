# 爬虫管理系统

基于 Flask + SQLAlchemy + Bootstrap 5 的通用网址爬取管理系统。

## 功能

- **网址管理**: 增删改查、批量添加、批量删除、批量编辑分类
- **爬虫**: 单个/批量/全部爬取，提取网页标题和正文，前端进度显示
- **分类过滤**: 导航栏动态分类，按分类筛选
- **结果展示**: 表格列表、详情模态框

## 安装运行

```bash
pip install -r requirements.txt
python app.py
```

浏览器打开 http://127.0.0.1:5000

## API

| 方法 | 路径 | 说明 |
|------|------|------|
| GET | /api/urls | 网址列表 (?category=可选) |
| POST | /api/urls | 新增 |
| PUT | /api/urls/<id> | 修改 |
| DELETE | /api/urls/<id> | 删除 |
| DELETE | /api/urls/batch | 批量删除 |
| PUT | /api/urls/batch-category | 批量改分类 |
| POST | /api/urls/batch-add | 批量添加 |
| POST | /api/crawl/<id> | 爬取单个 |
| POST | /api/crawl/batch | 批量爬取 |
| GET | /api/categories | 分类统计 |
