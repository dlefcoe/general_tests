import time
from collections import deque
from html.parser import HTMLParser
from urllib.error import URLError
from urllib.parse import urljoin, urlparse
from urllib.request import Request, urlopen
from urllib.robotparser import RobotFileParser


class LinkExtractor(HTMLParser):
    """Extracts hyperlink URLs (`href` attributes) from HTML pages.

    Inherits from Python's built-in HTMLParser so we do not need third-party
    HTML parsing libraries just to find links.
    """

    def __init__(self) -> None:
        # Always call the parent class constructor first so internal parser state is initialized.
        super().__init__()
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Called automatically by HTMLParser whenever an opening tag like `<a ...>` is seen."""
        if tag.lower() != "a":
            return

        # Convert attribute pairs into a dictionary for easy lookup of `href`.
        attr_map = dict(attrs)
        href = attr_map.get("href")
        if href:
            self.links.append(href.strip())


class PoliteCrawler:
    """A small, ethical crawler that respects `robots.txt`, rate limits, and scope limits."""

    def __init__(
        self,
        start_url: str,
        user_agent: str = "PoliteDemoBot/1.0 (+https://example.invalid/bot-info)",
        delay_seconds: float = 1.0,
        max_pages: int = 10,
        timeout_seconds: float = 10.0,
    ) -> None:
        self.start_url = start_url
        self.user_agent = user_agent
        self.delay_seconds = delay_seconds
        self.max_pages = max_pages
        self.timeout_seconds = timeout_seconds

        # Lock crawling to the exact host of `start_url` so we do not wander onto unrelated sites.
        parsed_start = urlparse(start_url)
        self.allowed_netloc = parsed_start.netloc.lower()

        # `deque` provides fast O(1) pops from the front (`popleft`) for breadth-first crawling.
        self.queue: deque[str] = deque([self._normalize_url(start_url)])
        self.visited: set[str] = set()
        self.last_request_time: float = 0.0
        self.robot_parser = self._load_robots_txt(parsed_start.scheme, parsed_start.netloc)

    def _load_robots_txt(self, scheme: str, netloc: str) -> RobotFileParser:
            """Fetches and parses `robots.txt` for the target site.

            If `robots.txt` cannot be read, we fail closed by parsing a `Disallow: /`
            rule so `can_fetch()` returns `False` cleanly without touching private attributes.
            """
            parser = RobotFileParser()
            robots_url = f"{scheme}://{netloc}/robots.txt"
            parser.set_url(robots_url)

            try:
                req = Request(robots_url, headers={"User-Agent": self.user_agent})
                with urlopen(req, timeout=self.timeout_seconds) as response:
                    lines = response.read().decode("utf-8", errors="replace").splitlines()
                parser.parse(lines)
            except (URLError, TimeoutError, OSError, UnicodeDecodeError) as exc:
                print(f"[warn] Could not load {robots_url} ({exc}); defaulting to disallow.")
                # Public API fallback: block all paths for all user agents when unreadable.
                parser.parse(["User-agent: *", "Disallow: /"])

            return parser

    def _normalize_url(self, url: str) -> str:
        """Removes URL fragments (`#section`) and standardizes scheme/host casing.

        Fragments only tell a browser where to jump inside an already-loaded page;
        keeping them would treat the same page as multiple separate URLs.
        """
        parsed = urlparse(url)
        cleaned = parsed._replace(
            scheme=parsed.scheme.lower(),
            netloc=parsed.netloc.lower(),
            fragment="",
        )
        return cleaned.geturl()

    def _is_allowed_url(self, url: str) -> bool:
        """Checks whether a candidate URL is safe, in-scope, and permitted by `robots.txt`."""
        parsed = urlparse(url)

        # Only follow standard web links (`http` or `https`), skipping `mailto:`, `javascript:`, etc.
        if parsed.scheme not in ("http", "https"):
            return False

        # Stay strictly within the starting domain.
        if parsed.netloc.lower() != self.allowed_netloc:
            return False

        # Skip common non-HTML file extensions to avoid downloading large binaries or media.
        ignored_extensions = (
            ".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg",
            ".pdf", ".zip", ".tar", ".gz", ".mp4", ".mp3", ".css", ".js",
        )
        if parsed.path.lower().endswith(ignored_extensions):
            return False

        # Ask `RobotFileParser` whether our specific `User-Agent` may fetch this URL.
        return self.robot_parser.can_fetch(self.user_agent, url)

    def _wait_for_rate_limit(self) -> None:
        """Pauses execution if not enough time has passed since the previous HTTP request."""
        elapsed = time.monotonic() - self.last_request_time
        remaining = self.delay_seconds - elapsed
        if remaining > 0:
            time.sleep(remaining)

    def _fetch_html(self, url: str) -> str | None:
        """Downloads a single URL if its response `Content-Type` is HTML."""
        self._wait_for_rate_limit()
        self.last_request_time = time.monotonic()

        req = Request(
            url,
            headers={
                # Identify the bot clearly so site administrators can contact or block it cleanly.
                "User-Agent": self.user_agent,
                "Accept": "text/html,application/xhtml+xml",
            },
        )

        try:
            with urlopen(req, timeout=self.timeout_seconds) as response:
                content_type = response.headers.get("Content-Type", "").lower()
                if "text/html" not in content_type:
                    return None

                raw_bytes = response.read()
                # Use the charset declared in HTTP headers if present, falling back to UTF-8.
                charset = response.headers.get_content_charset() or "utf-8"
                return raw_bytes.decode(charset, errors="replace")
        except (URLError, TimeoutError, OSError, UnicodeDecodeError) as exc:
            print(f"[skip] Failed to fetch {url}: {exc}")
            return None

    def _extract_child_links(self, base_url: str, html: str) -> list[str]:
        """Parses HTML, resolves relative links against `base_url`, and filters valid URLs."""
        parser = LinkExtractor()
        parser.feed(html)

        discovered: list[str] = []
        for raw_href in parser.links:
            # Convert relative paths like `/about` or `page2.html` into full URLs.
            absolute_url = urljoin(base_url, raw_href)
            normalized = self._normalize_url(absolute_url)
            if normalized not in self.visited and self._is_allowed_url(normalized):
                discovered.append(normalized)

        return discovered

    def crawl(self) -> list[str]:
        """Runs the crawl loop until the queue is empty or `max_pages` is reached."""
        crawled_urls: list[str] = []

        while self.queue and len(crawled_urls) < self.max_pages:
            current_url = self.queue.popleft()
            if current_url in self.visited:
                continue

            # Mark as visited before fetching so a failing or non-HTML URL is not retried endlessly.
            self.visited.add(current_url)

            if not self._is_allowed_url(current_url):
                print(f"[disallowed] Skipping {current_url}")
                continue

            html = self._fetch_html(current_url)
            if html is None:
                continue

            crawled_urls.append(current_url)
            print(f"[crawled {len(crawled_urls)}/{self.max_pages}] {current_url}")

            for next_url in self._extract_child_links(current_url, html):
                if next_url not in self.visited:
                    self.queue.append(next_url)

        return crawled_urls


def main() -> None:
    """Entry point demonstrating a small, bounded crawl on a public documentation/test site."""
    crawler = PoliteCrawler(
        start_url="https://docs.python.org/3/library/urllib.robotparser.html",
        user_agent="EthicalPythonCrawlerDemo/1.0",
        delay_seconds=1.5,
        max_pages=5,
    )
    pages = crawler.crawl()
    print(f"Finished. Total pages crawled: {len(pages)}")


if __name__ == "__main__":
    main()