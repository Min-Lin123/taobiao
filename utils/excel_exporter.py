"""
数据导出模块 — 支持 Excel (.xlsx) 和 CSV 两种格式。
• Excel: openpyxl (可选安装，失败时自动回退到CSV)
• CSV: 标准库 csv，UTF-8 BOM 编码，Excel可直接打开
"""
import csv
import logging
import os
from datetime import datetime

logger = logging.getLogger(__name__)

# 导出字段顺序（与爬虫输出字段对齐）
FIELD_ORDER = [
    "project_name",    # 项目名称
    "bid_number",      # 招标编号
    "publish_time",    # 公告发布时间
    "detail_url",      # 公告详情链接
    "platform",        # 来源平台
    "source_region",   # 来源地区
]

FIELD_HEADERS = [
    "项目名称",
    "招标编号",
    "公告发布时间",
    "公告详情链接",
    "来源平台",
    "来源地区",
]


class ExcelExporter:
    """数据导出器 — 支持 Excel / CSV"""

    def __init__(self, output_path=None):
        if output_path is None:
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            output_path = f"bidding_output_{ts}.xlsx"
        self.output_path = output_path

    def export(self, announcements, file_format=None):
        """
        导出公告数据。
        file_format: 'xlsx' / 'csv' / None (自动根据后缀判断)
        """
        if not announcements:
            logger.warning("没有数据可导出")
            return None

        # 确定格式
        if file_format is None:
            ext = os.path.splitext(self.output_path)[1].lower()
            file_format = "csv" if ext == ".csv" else "xlsx"

        # 规整数据：补齐缺失字段，统一长度
        rows = self._normalize_data(announcements)

        if file_format == "xlsx":
            return self._export_xlsx(rows)
        else:
            return self._export_csv(rows)

    def _normalize_data(self, announcements):
        """规整数据：字段对齐、缺失填充、去重清洗"""
        rows = []
        seen_urls = set()
        for item in announcements:
            url = (item.get("detail_url") or item.get("link") or "").strip()
            # 去重
            if url and url in seen_urls:
                continue
            if url:
                seen_urls.add(url)

            row = {}
            for field, header in zip(FIELD_ORDER, FIELD_HEADERS):
                val = item.get(field, "")
                if val is None:
                    val = ""
                # 数据清洗
                val = str(val).strip()
                val = val.replace("\n", " ").replace("\r", " ")
                # 去除Excel中的非法字符
                val = ''.join(c for c in val if ord(c) >= 32 or c in '\n\r\t')
                row[header] = val
            rows.append(row)
        return rows

    def _export_csv(self, rows):
        """导出为 CSV (UTF-8 BOM — Excel可直接打开)"""
        try:
            # 如果输出后缀是 .xlsx 但回退到csv，改为 .csv
            path = self.output_path
            if path.endswith(".xlsx"):
                path = path[:-5] + ".csv"

            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                writer = csv.DictWriter(f, fieldnames=FIELD_HEADERS)
                writer.writeheader()
                writer.writerows(rows)

            logger.info(f"✓ 已导出 {len(rows)} 条 → {os.path.abspath(path)} (CSV UTF-8)")
            return os.path.abspath(path)
        except Exception as e:
            logger.error(f"CSV导出失败: {e}")
            return None

    def _export_xlsx(self, rows):
        """导出为 Excel (.xlsx) — 需要 openpyxl"""
        try:
            from openpyxl import Workbook
            from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
            from openpyxl.utils import get_column_letter
        except ImportError:
            logger.warning("openpyxl 未安装，回退到 CSV 导出。pip install openpyxl")
            return self._export_csv(rows)

        wb = Workbook()
        ws = wb.active
        ws.title = "招标公告"

        # ── 表头样式 ──
        header_font = Font(name="微软雅黑", size=11, bold=True, color="FFFFFF")
        header_fill = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
        header_align = Alignment(horizontal="center", vertical="center", wrap_text=True)
        thin_border = Border(
            left=Side(style="thin"), right=Side(style="thin"),
            top=Side(style="thin"), bottom=Side(style="thin"),
        )

        # 写入表头
        for col_idx, header in enumerate(FIELD_HEADERS, 1):
            cell = ws.cell(row=1, column=col_idx, value=header)
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = header_align
            cell.border = thin_border

        # 写入数据
        data_font = Font(name="微软雅黑", size=10)
        data_align = Alignment(vertical="center", wrap_text=True)
        for row_idx, row in enumerate(rows, 2):
            for col_idx, header in enumerate(FIELD_HEADERS, 1):
                cell = ws.cell(row=row_idx, column=col_idx, value=row.get(header, ""))
                cell.font = data_font
                cell.alignment = data_align
                cell.border = thin_border

        # 自动列宽（取前50行估算）
        for col_idx in range(1, len(FIELD_HEADERS) + 1):
            max_width = len(FIELD_HEADERS[col_idx - 1]) * 2
            for row in ws.iter_rows(min_col=col_idx, max_col=col_idx,
                                    min_row=2, max_row=min(len(rows) + 1, 52)):
                for cell in row:
                    if cell.value:
                        char_len = sum(2 if ord(c) > 127 else 1 for c in str(cell.value))
                        max_width = max(max_width, char_len)
            ws.column_dimensions[get_column_letter(col_idx)].width = min(max_width + 4, 60)

        # 冻结首行
        ws.freeze_panes = "A2"
        # 筛选
        ws.auto_filter.ref = ws.dimensions

        try:
            wb.save(self.output_path)
            logger.info(f"✓ 已导出 {len(rows)} 条 → {os.path.abspath(self.output_path)} (Excel)")
            return os.path.abspath(self.output_path)
        except Exception as e:
            logger.error(f"Excel保存失败: {e}，回退到CSV")
            return self._export_csv(rows)
