"""
Kent Beck Newsletter Scraper & Parser using the shared SubstackScraper implementation.
Extracts public essays (audience == 'everyone') from newsletter.kentbeck.com.
"""

import os
import sys

current_dir = os.path.dirname(os.path.abspath(__file__))
project_root = os.path.abspath(os.path.join(current_dir, "..", ".."))
code_dir = os.path.join(project_root, "code")

for p in [code_dir, project_root]:
    if p not in sys.path:
        sys.path.insert(0, p)

from common.substack_scraper import SubstackScraper


class KentBeckScraper(SubstackScraper):
    """Ingest public posts from Kent Beck's Substack archive."""

    base_url = "https://newsletter.kentbeck.com"
    newsletter_name = "Kent Beck"
    article_id_prefix = "kb"
    log_name = "KentBeck"
    allowed_audiences = ("everyone",)
    allowed_post_types = ("newsletter", "podcast")
    require_own_domain = True
    extract_guest_authors = False
    enable_pulse_type = False
    default_author = "Kent Beck"
    max_posts_to_fetch = 20

    def __init__(self):
        super().__init__(source_dir=current_dir)


if __name__ == "__main__":
    scraper = KentBeckScraper()
    scraper.discover_and_ingest_posts()
