from datetime import datetime


class Filter:
    def __init__(self, keywords, regions, exclude_keywords):
        self.keywords = keywords
        self.regions = regions
        self.exclude_keywords = exclude_keywords

    def apply_filters(self, announcements):
        filtered = []
        for announcement in announcements:
            title = announcement.get("title", "")
            source = announcement.get("source", "")
            date = announcement.get("date", "")

            if self.keywords and not any(k in title for k in self.keywords):
                continue

            if self.regions and not any(r in title or r in source for r in self.regions):
                continue

            if self.exclude_keywords and any(e in title for e in self.exclude_keywords):
                continue

            try:
                for fmt in ("%Y-%m-%d", "%Y.%m.%d", "%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S"):
                    try:
                        announcement_date = datetime.strptime(date, fmt)
                        break
                    except ValueError:
                        continue
                else:
                    filtered.append(announcement)
                    continue

                if (datetime.now() - announcement_date).days > 30:
                    continue
            except (ValueError, TypeError):
                pass

            filtered.append(announcement)
        return filtered
