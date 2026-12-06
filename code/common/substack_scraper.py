"""Shared Substack newsletter discovery, API pagination, and parsing."""

import json
import os
import re
import urllib.parse
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

try:
    from common.base_scraper import BaseScraper
    from common.models import Article, ParsedIssueInfo, Quote
except ImportError:
    from code.common.base_scraper import BaseScraper
    from code.common.models import Article, ParsedIssueInfo, Quote


class SubstackScraper(BaseScraper):
    """
    Common implementation for newsletters and publications published on Substack.
    Uses Substack's public JSON API endpoint (/api/v1/archive?sort=new).
    """

    base_url: str = ""
    newsletter_name: str = ""
    article_id_prefix: str = ""
    log_name: str = "Substack"
    max_posts_to_fetch: int = 200
    page_limit: int = 20
    allowed_audiences: Optional[Tuple[str, ...]] = None
    allowed_post_types: Optional[Tuple[str, ...]] = None
    require_own_domain: bool = False
    extract_guest_authors: bool = True
    enable_pulse_type: bool = True
    default_author: Optional[str] = None

    def __init__(self, source_dir: str):
        super().__init__(source_dir=source_dir)

    def is_allowed_audience(self, post: Dict[str, Any]) -> bool:
        """
        Return True when post matches allowed_audiences (or when no restriction is set).
        """
        if not self.allowed_audiences:
            return True
        raw = post.get("audience")
        audience = raw.strip() if isinstance(raw, str) and raw.strip() else "everyone"
        return audience in self.allowed_audiences

    def is_allowed_post(self, post: Dict[str, Any]) -> bool:
        """
        Return True when post satisfies audience, post type, and domain filters.
        """
        if not self.is_allowed_audience(post):
            return False

        if self.allowed_post_types is not None:
            post_type = post.get("type")
            if post_type is not None and str(post_type).strip():
                if str(post_type).strip() not in self.allowed_post_types:
                    return False

        if self.require_own_domain and self.base_url:
            canonical_url = post.get("canonical_url")
            if isinstance(canonical_url, str) and canonical_url.strip():
                post_host = urllib.parse.urlparse(canonical_url.strip()).netloc.lower()
                base_host = urllib.parse.urlparse(self.base_url).netloc.lower()
                if post_host and base_host and post_host != base_host:
                    return False

        return True

    def extract_guest_author(self, title: str) -> Tuple[str, Optional[str]]:
        """
        Extracts guest author from title (e.g. 'Formal methods with Hillel Wayne' -> 'with Hillel Wayne').
        """
        author = None
        cleaned_title = title

        # Pattern 1: ", with [Guest Name]" or " - with [Guest Name]"
        match1 = re.search(r'[,–—\-]\s*((?i:with)\s+([A-Z][A-Za-z\s\.\,\'\-]+))$', title)
        if match1:
            author = match1.group(1).strip()
            cleaned_title = title[:match1.start()].strip()
            return cleaned_title, author

        # Pattern 2: "with [Guest Name]" at the end
        match2 = re.search(r'\b((?i:with)\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+)+))$', title)
        if match2:
            author = match2.group(1).strip()
            return cleaned_title, author

        return cleaned_title, author

    def detect_content_type(self, post: Dict[str, Any], raw_title: str) -> str:
        """
        Detect content type: pulse, video (podcast/AMA), or article.
        """
        lowered = raw_title.lower()
        if self.enable_pulse_type and (
            lowered.startswith("the pulse:") or lowered.startswith("the pulse ")
        ):
            return "pulse"
        if (
            post.get("podcast_url")
            or post.get("type") == "podcast"
            or re.search(r"\bAMA\b", raw_title)
            or "ask me anything" in lowered
        ):
            return "video"
        return "article"

    def parse_post_payload(self, post: Dict[str, Any]) -> Optional[Article]:
        """
        Parses a single Substack post object from the API into an Article domain model.
        """
        if not self.is_allowed_post(post):
            return None

        raw_title = post.get("title", "").strip()
        if not raw_title:
            return None

        canonical_url = post.get("canonical_url", "")
        if not canonical_url and post.get("slug"):
            canonical_url = f"{self.base_url.rstrip('/')}/p/{post['slug']}"

        clean_link = self.clean_url(canonical_url)
        if not clean_link:
            return None

        # Parse date from post_date (ISO 8601 string, e.g. 2026-08-20T17:53:01.239Z)
        post_date_str = post.get("post_date", "")
        try:
            dt = datetime.fromisoformat(post_date_str.replace("Z", "+00:00"))
        except (ValueError, TypeError) as exc:
            identity = post.get("id") or post.get("slug") or raw_title
            raise ValueError(
                f"{self.newsletter_name or 'Substack'} post {identity!r} has invalid post_date "
                f"{post_date_str!r}"
            ) from exc

        date_iso = dt.strftime("%Y-%m-%d")
        date_str = dt.strftime("%d %B %Y").lstrip("0")

        subtitle = post.get("subtitle", "") or ""
        subtitle = " ".join(subtitle.split()).replace('&amp;', 'and')

        content_type = self.detect_content_type(post, raw_title)
        guest_author = (
            self.extract_guest_author(raw_title)[1] if self.extract_guest_authors else None
        )

        category = self.auto_categorize(raw_title, subtitle)
        art_id = self.make_article_id(self.article_id_prefix, date_iso[:7], clean_link, raw_title)

        return Article(
            id=art_id,
            newsletter=self.newsletter_name,
            issue_number=None,
            issue_title=self.newsletter_name,
            issue_link=f"{self.base_url.rstrip('/')}/archive",
            date=date_iso,
            date_str=date_str,
            title=raw_title,
            link=clean_link,
            author=guest_author or self.default_author,
            description=subtitle,
            category=category,
            is_spotlight=False,
            type=content_type,
            hide=False,
            user_overrides=[],
            metadata={
                "audience": post.get("audience", "everyone"),
                "slug": post.get("slug", "")
            }
        )

    def discover_and_ingest_posts(self) -> int:
        """
        Fetches all published posts from Substack's API and merges into data.json.
        """
        print(f"[{self.log_name}] Querying Substack API for {self.newsletter_name} articles...")
        all_posts = []
        cursor = None
        seen_cursors = set()
        limit = min(self.page_limit, 20)
        existing_keys = {self._article_key(a) for a in self.articles}

        while True:
            api_url = f"{self.base_url.rstrip('/')}/api/v1/archive?sort=new&limit={limit}"
            if cursor:
                seen_cursors.add(cursor)
                api_url += f"&cursor={urllib.parse.quote(str(cursor))}"
            data = self.fetch_json(api_url)
            if isinstance(data, dict) and isinstance(data.get("posts"), list):
                batch = data["posts"]
                cursor = data.get("nextCursor")
            elif isinstance(data, list):
                batch = data
                cursor = None
            else:
                raise ValueError(
                    f"{self.newsletter_name} archive API returned {type(data).__name__}, expected list or dict with 'posts'"
                )
            if not batch:
                break
            all_posts.extend(batch)
            if (
                len(batch) < limit
                or len(all_posts) >= self.max_posts_to_fetch
                or not cursor
                or cursor in seen_cursors
            ):
                break
            if existing_keys:
                found_existing = False
                for tail_post in reversed(batch):
                    try:
                        tail_art = self.parse_post_payload(tail_post)
                    except ValueError:
                        continue
                    if tail_art and self._article_key(tail_art) in existing_keys:
                        found_existing = True
                        break
                if found_existing:
                    break

        print(f"[{self.log_name}] Retrieved {len(all_posts)} posts from Substack.")

        parsed_articles = []
        skipped_by_filter = 0
        for p in all_posts:
            if not self.is_allowed_post(p):
                skipped_by_filter += 1
                continue
            try:
                art = self.parse_post_payload(p)
            except ValueError as exc:
                print(f"[{self.log_name}] Skipping malformed post: {exc}")
                continue
            if art:
                parsed_articles.append(art)

        if skipped_by_filter:
            print(f"[{self.log_name}] Skipped {skipped_by_filter} posts outside configured filters.")

        eligible_posts = len(all_posts) - skipped_by_filter
        if eligible_posts > 0 and not parsed_articles:
            raise RuntimeError(
                f"{self.newsletter_name} API returned posts, but none could be parsed"
            )

        print(f"[{self.log_name}] Prepared {len(parsed_articles)} articles.")
        merged_count = self.merge_articles(parsed_articles)

        if self.definition and self.articles:
            self.sync_parsed_issues([
                {
                    "id": a.id,
                    "date": a.date,
                    "date_str": a.date_str or a.date,
                    "title": a.title,
                    "url": a.link,
                    "quotes": [],
                }
                for a in self.articles
            ])

        self.save_data()
        print(f"[{self.log_name}] Saved and synced {len(self.articles)} total articles.")
        return merged_count
