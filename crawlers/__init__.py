"""Crawler thu thập tin tuyển dụng IT -> MinIO landing zone."""

from crawlers.careerlink import CareerLinkCrawler
from crawlers.careerviet import CareerVietCrawler
from crawlers.itviec import ITviecCrawler
from crawlers.vietnamworks import VietnamWorksCrawler

# Đăng ký nguồn: thêm crawler mới chỉ cần thêm một dòng ở đây.
CRAWLERS = {
    crawler.source: crawler
    for crawler in (VietnamWorksCrawler, ITviecCrawler, CareerVietCrawler, CareerLinkCrawler)
}

__all__ = ["CRAWLERS"]
