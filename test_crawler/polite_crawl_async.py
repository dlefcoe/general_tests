import asyncio
import html.parser
import time
from collections import defaultdict, deque
from urllib.parse import urljoin, urlparse
from urllib.robotparser import RobotFileParser

import httpx


class LinkExtractor(html.parser.HTMLParser):
    """Collects `href` values from `<a ...>` tags."""

    def __init__(self) -> None:
        super().__init__()
        self.links: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        # Only inspect anchor elements (`<a href="...">`).
        if tag.lower() != "a":
            return
        href = dict(attrs).get("href")
        if href:
            self.links.append(href.strip())


class DomainPolitenessManager:
    """Enforces per-domain `robots.txt` rules and minimum spacing between requests."""

    def __init__(self, user_agent: str, min_delay_seconds: float = 1.0) -> None:
        self.user_agent = user_agent
        self.min_delay_seconds = min_delay_seconds

        # One lock and one last-request timestamp per host so different domains do not block each other.
        self._domain_locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._last_request_at: dict[str, float] = defaultdict(float)
        self._robots_cache: dict[str, RobotFileParser] = {}
        self._robots_fetch_locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def get_robot_parser(self, client: httpx.AsyncClient, url: str) -> RobotFileParser:
        """Fetches and caches `robots.txt` once per `(scheme, host)`, failing closed on error."""
        parsed = urlparse(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"

        # Fast path: already loaded and cached.
        if origin in self._robots_cache:
            return self._robots_cache[origin]

        # Serialize `robots.txt` fetches per origin so concurrent workers do not fetch it twice.
        async with self._robots_fetch_locks[origin]:
            if origin in self._robots_cache:
                return self._robots_cache[origin]

            parser = RobotFileParser()
            robots_url = f"{origin}/robots.txt"
            parser.set_url(robots_url)

            try:
                resp = await client.get(robots_url, headers={"User-Agent": self.user_agent})
                resp.raise_for_status()
                parser.parse(resp.text.splitlines())
            except httpx.HTTPError:
                # Fail closed: if `robots.txt` is unreachable or errors, disallow crawling for safety.
                parser.parse(["User-agent: *", "Disallow: /"])

            self._robots_cache[origin] = parser
            return parser

    async def is_allowed(self, client: httpx.AsyncClient, url: str) -> bool:
        """Checks whether `robots.txt` allows fetching `url` for this crawler's `User-Agent`."""
        parser = await self.get_robot_parser(client, url)
        return parser.can_fetch(self.user_agent, url)

    async def wait_for_domain_slot(self, host: str) -> None:
        """Ensures at least `min_delay_seconds` elapses between requests to the same `host`."""
        async with self._domain_locks[host]:
            now = time.monotonic()
            elapsed = now - self._last_request_at[host]
            if elapsed < self.min_delay_seconds:
                await asyncio.sleep(self.min_delay_seconds - elapsed)
            # Record completion/dispatch time while still holding the per-host lock.
            self._last_request_at[host] = time.monotonic()


async def crawl_concurrently(
    seed_urls: list[str],
    allowed_domains: set[str],
    max_concurrency: int = 8,
    per_domain_delay: float = 1.0,
    max_pages: int = 20,
    user_agent: str = "PoliteAsyncCrawler/1.0",
) -> list[str]:
    """Crawls up to `max_pages` across `allowed_domains` with bounded concurrency."""
    politeness = DomainPolitenessManager(user_agent=user_agent, min_delay_seconds=per_domain_delay)
    global_semaphore = asyncio.Semaphore(max_concurrency)

    queue: deque[str] = deque()
    seen: set[str] = set()
    crawled: list[str] = []

    def enqueue(raw_url: str, base_url: str | None = None) -> None:
        """Normalizes, filters by scheme/domain/extension, and deduplicates candidate URLs."""
        target = urljoin(base_url, raw_url) if base_url else raw_url
        parsed = urlparse(target)
        # Drop `#fragment` so anchors on the same page are not treated as distinct URLs.
        clean = parsed._replace(scheme=parsed.scheme.lower(), netloc=parsed.netloc.lower(), fragment="").geturl()

        if clean in seen:
            return
        if parsed.scheme not in ("http", "https"):
            return
        if parsed.netloc.lower() not in allowed_domains:
            return
        if parsed.path.lower().endswith((".jpg", ".jpeg", ".png", ".gif", ".webp", ".pdf", ".zip", ".css", ".js")):
            return

        seen.add(clean)
        queue.append(clean)

    for seed in seed_urls:
        enqueue(seed)

    async def worker(client: httpx.AsyncClient, url: str) -> list[str]:
        """Fetches one URL under global concurrency and per-domain rate limits, returning new links."""
        host = urlparse(url).netloc.lower()

        # Acquire global worker slot first so total in-flight requests stay bounded.
        async with global_semaphore:
            if not await politeness.is_allowed(client, url):
                print(f"[disallowed] {url}")
                return []

            # Pace requests specifically to `host`; other hosts can proceed independently.
            await politeness.wait_for_domain_slot(host)

            try:
                resp = await client.get(url, headers={"User-Agent": user_agent})
                resp.raise_for_status()
            except httpx.HTTPError as exc:
                print(f"[skip] {url}: {exc}")
                return []

            content_type = resp.headers.get("content-type", "").lower()
            if "text/html" not in content_type:
                return []

            extractor = LinkExtractor()
            extractor.feed(resp.text)
            return extractor.links

    limits = httpx.Limits(max_connections=max_concurrency * 2, max_keepalive_connections=max_concurrency)
    async with httpx.AsyncClient(limits=limits, timeout=10.0, follow_redirects=True) as client:
        while queue and len(crawled) < max_pages:
            # Launch up to `max_concurrency` tasks in parallel, capped by remaining `max_pages` budget.
            batch_size = min(max_concurrency, max_pages - len(crawled), len(queue))
            batch_urls = [queue.popleft() for _ in range(batch_size)]

            results = await asyncio.gather(*(worker(client, u) for u in batch_urls))

            for url, discovered_links in zip(batch_urls, results):
                if discovered_links or url not in crawled:
                    crawled.append(url)
                    print(f"[crawled {len(crawled)}/{max_pages}] {url}")
                for link in discovered_links:
                    enqueue(link, base_url=url)

    return crawled


async def main() -> None:
    pages = await crawl_concurrently(
        seed_urls=["https://docs.python.org/3/library/asyncio.html"],
        allowed_domains={"docs.python.org"},
        max_concurrency=6,
        per_domain_delay=1.0,
        max_pages=10,
    )
    print(f"Done. Crawled {len(pages)} pages.")


if __name__ == "__main__":
    asyncio.run(main())