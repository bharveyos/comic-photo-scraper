#!/usr/bin/env python3
"""Download and resize the Asperchu comic archive."""

from __future__ import annotations

import argparse
import io
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from PIL import Image, ImageOps
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

BASE_URL = "https://asperchu.thecomicseries.com"
ARCHIVE_URL = f"{BASE_URL}/archive/"
USER_AGENT = "comic-photo-scraper/1.0 (+https://asperchu.thecomicseries.com)"
INVALID_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*#]+')
WHITESPACE_RE = re.compile(r"\s+")
TRAILING_DOTS_RE = re.compile(r"[.\s]+$")


@dataclass(frozen=True)
class Chapter:
    name: str
    archive_url: str


@dataclass(frozen=True)
class ComicEntry:
    title: str
    page_url: str


@dataclass
class ScrapeStats:
    downloaded: int = 0
    skipped_downloads: int = 0
    resized: int = 0
    skipped_resize: int = 0
    failures: int = 0


class ScraperClient:
    def __init__(self, delay_seconds: float, timeout: float) -> None:
        self.delay_seconds = delay_seconds
        self.timeout = timeout
        self._last_request_at = 0.0
        self.session = self._build_session()

    def _build_session(self) -> requests.Session:
        session = requests.Session()
        session.headers.update({"User-Agent": USER_AGENT})
        retry = Retry(
            total=3,
            read=3,
            connect=3,
            status=3,
            backoff_factor=1,
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=frozenset({"GET", "HEAD"}),
            raise_on_status=False,
        )
        adapter = HTTPAdapter(max_retries=retry)
        session.mount("http://", adapter)
        session.mount("https://", adapter)
        return session

    def _throttle(self) -> None:
        elapsed = time.monotonic() - self._last_request_at
        wait_for = self.delay_seconds - elapsed
        if wait_for > 0:
            time.sleep(wait_for)

    def _request(self, url: str) -> requests.Response:
        self._throttle()
        response = self.session.get(url, timeout=self.timeout)
        self._last_request_at = time.monotonic()
        response.raise_for_status()
        return response

    def fetch_text(self, url: str) -> str:
        response = self._request(url)
        response.encoding = response.encoding or response.apparent_encoding
        return response.text

    def fetch_bytes(self, url: str) -> bytes:
        return self._request(url).content


def sanitize_component(value: str) -> str:
    cleaned = INVALID_FILENAME_CHARS.sub(" ", value)
    cleaned = cleaned.replace("&", "and")
    cleaned = WHITESPACE_RE.sub(" ", cleaned).strip()
    cleaned = TRAILING_DOTS_RE.sub("", cleaned)
    return cleaned or "untitled"


def chapter_folder_name(index: int, chapter_name: str, total_chapters: int) -> str:
    width = max(2, len(str(total_chapters)))
    return f"{index:0{width}d} - {sanitize_component(chapter_name)}"


def extract_extension(image_url: str) -> str:
    path = urlparse(image_url).path
    suffix = Path(path).suffix.lower()
    return suffix or ".jpg"


def build_image_filename(index: int, title: str, image_url: str, total_pages: int) -> str:
    width = max(3, len(str(total_pages)))
    return f"{index:0{width}d} - {sanitize_component(title)}{extract_extension(image_url)}"


def parse_archive_chapters(html: str) -> list[Chapter]:
    soup = BeautifulSoup(html, "html.parser")
    chapters: list[Chapter] = []
    for chapter_tag in soup.select("#archive-chapters .chapter"):
        title_tag = chapter_tag.select_one(".chapter-title h3")
        link_tag = chapter_tag.select_one('.chapter-more a[href^="/archive/"]')
        if title_tag is None or link_tag is None:
            continue
        name = title_tag.get_text(" ", strip=True)
        archive_url = urljoin(BASE_URL, link_tag["href"])
        chapters.append(Chapter(name=name, archive_url=archive_url))
    return chapters


def parse_chapter_comics(html: str) -> list[ComicEntry]:
    soup = BeautifulSoup(html, "html.parser")
    comics: list[ComicEntry] = []
    for link_tag in soup.select(".archivecomics .archivecomic .archivecomictitle"):
        href = link_tag.get("href")
        if not href:
            continue
        title = link_tag.get_text(" ", strip=True)
        comics.append(ComicEntry(title=title, page_url=urljoin(BASE_URL, href)))
    return comics


def extract_comic_image_url(html: str, page_url: str) -> str:
    soup = BeautifulSoup(html, "html.parser")
    image_tag = soup.select_one("#comicimage")
    if image_tag and image_tag.get("src"):
        return urljoin(page_url, image_tag["src"])
    meta_tag = soup.select_one('meta[property="og:image"]')
    if meta_tag and meta_tag.get("content"):
        return urljoin(page_url, meta_tag["content"])
    raise ValueError(f"Could not find comic image URL in {page_url}")


def calculate_resized_dimensions(width: int, height: int, target_width: int) -> tuple[int, int]:
    if width <= 0 or height <= 0:
        raise ValueError("Image dimensions must be positive.")
    target_height = max(1, round(height * (target_width / width)))
    return target_width, target_height


def dpi_matches(current_dpi: object, target_dpi: int) -> bool:
    if not isinstance(current_dpi, tuple) or not current_dpi:
        return False
    return all(abs(float(value) - target_dpi) < 1 for value in current_dpi[:2])


def infer_format(path: Path, pil_format: str | None) -> str:
    if pil_format:
        return pil_format
    suffix = path.suffix.lower()
    mapping = {
        ".jpg": "JPEG",
        ".jpeg": "JPEG",
        ".png": "PNG",
        ".gif": "GIF",
        ".webp": "WEBP",
        ".bmp": "BMP",
        ".tif": "TIFF",
        ".tiff": "TIFF",
    }
    if suffix in mapping:
        return mapping[suffix]
    raise ValueError(f"Could not infer image format for {path}")


def resize_image_in_place(path: Path, target_width: int, dpi: int) -> bool:
    with Image.open(path) as source_image:
        source_image.load()
        normalized = ImageOps.exif_transpose(source_image)
        output_format = infer_format(path, normalized.format or source_image.format)
        current_dpi = normalized.info.get("dpi")

        if normalized.width == target_width and dpi_matches(current_dpi, dpi):
            return False

        if normalized.width == target_width:
            output_image = normalized.copy()
        else:
            new_size = calculate_resized_dimensions(
                normalized.width, normalized.height, target_width
            )
            resampling = Image.Resampling.LANCZOS
            output_image = normalized.resize(new_size, resample=resampling)

        save_kwargs: dict[str, object] = {"format": output_format, "dpi": (dpi, dpi)}
        if output_format == "JPEG":
            if output_image.mode not in ("RGB", "L"):
                output_image = output_image.convert("RGB")
            save_kwargs["quality"] = 95
            save_kwargs["optimize"] = True

        temp_path = path.with_suffix(path.suffix + ".tmp")
        try:
            output_image.save(temp_path, **save_kwargs)
            temp_path.replace(path)
        finally:
            output_image.close()
            if temp_path.exists():
                temp_path.unlink()

    return True


def ensure_directory(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def download_image(client: ScraperClient, image_url: str, output_path: Path) -> None:
    content = client.fetch_bytes(image_url)
    output_path.write_bytes(content)


def iter_image_files(directory: Path) -> Iterable[Path]:
    for path in sorted(directory.iterdir()):
        if path.is_file():
            yield path


def process_chapter(
    client: ScraperClient,
    chapter: Chapter,
    chapter_index: int,
    total_chapters: int,
    output_dir: Path,
    *,
    force: bool,
    width_px: int,
    dpi: int,
) -> ScrapeStats:
    stats = ScrapeStats()
    folder_name = chapter_folder_name(chapter_index, chapter.name, total_chapters)
    chapter_dir = output_dir / folder_name
    ensure_directory(chapter_dir)
    print(f"[chapter {chapter_index}/{total_chapters}] {chapter.name}")

    chapter_html = client.fetch_text(chapter.archive_url)
    comics = parse_chapter_comics(chapter_html)

    for comic_index, comic in enumerate(comics, start=1):
        try:
            comic_html = client.fetch_text(comic.page_url)
            image_url = extract_comic_image_url(comic_html, comic.page_url)
            filename = build_image_filename(comic_index, comic.title, image_url, len(comics))
            output_path = chapter_dir / filename

            if output_path.exists() and not force:
                stats.skipped_downloads += 1
            else:
                download_image(client, image_url, output_path)
                stats.downloaded += 1
        except Exception as exc:  # noqa: BLE001
            stats.failures += 1
            print(f"  ! download failed for {comic.title}: {exc}", file=sys.stderr)

    for image_path in iter_image_files(chapter_dir):
        try:
            if resize_image_in_place(image_path, width_px, dpi):
                stats.resized += 1
            else:
                stats.skipped_resize += 1
        except Exception as exc:  # noqa: BLE001
            stats.failures += 1
            print(f"  ! resize failed for {image_path.name}: {exc}", file=sys.stderr)

    return stats


def scrape_archive(
    output_dir: Path,
    *,
    force: bool,
    delay_seconds: float,
    timeout: float,
    width_px: int,
    dpi: int,
) -> ScrapeStats:
    ensure_directory(output_dir)
    client = ScraperClient(delay_seconds=delay_seconds, timeout=timeout)
    archive_html = client.fetch_text(ARCHIVE_URL)
    chapters = parse_archive_chapters(archive_html)
    if not chapters:
        raise RuntimeError("No archive chapters were found.")

    total = len(chapters)
    combined = ScrapeStats()
    for index, chapter in enumerate(chapters, start=1):
        chapter_stats = process_chapter(
            client,
            chapter,
            index,
            total,
            output_dir,
            force=force,
            width_px=width_px,
            dpi=dpi,
        )
        combined.downloaded += chapter_stats.downloaded
        combined.skipped_downloads += chapter_stats.skipped_downloads
        combined.resized += chapter_stats.resized
        combined.skipped_resize += chapter_stats.skipped_resize
        combined.failures += chapter_stats.failures
    return combined


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Download every chapter from the Asperchu archive and resize the pages "
            "to 7.8in wide at 300 DPI by default."
        )
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        required=True,
        help="Directory where chapter folders and resized comic images will be stored.",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Redownload files even when the expected output file already exists.",
    )
    parser.add_argument(
        "--delay-seconds",
        type=float,
        default=0.5,
        help="Delay between HTTP requests to reduce load on the site. Default: 0.5",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=30,
        help="Per-request timeout in seconds. Default: 30",
    )
    parser.add_argument(
        "--width-px",
        type=int,
        default=2340,
        help="Target output width in pixels. Default: 2340",
    )
    parser.add_argument(
        "--dpi",
        type=int,
        default=300,
        help="DPI metadata to store on resized images. Default: 300",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        stats = scrape_archive(
            args.output_dir,
            force=args.force,
            delay_seconds=args.delay_seconds,
            timeout=args.timeout,
            width_px=args.width_px,
            dpi=args.dpi,
        )
    except KeyboardInterrupt:
        print("Interrupted.", file=sys.stderr)
        return 130
    except Exception as exc:  # noqa: BLE001
        print(f"Scrape failed: {exc}", file=sys.stderr)
        return 1

    print(
        "Finished. "
        f"Downloaded: {stats.downloaded}, "
        f"skipped downloads: {stats.skipped_downloads}, "
        f"resized: {stats.resized}, "
        f"skipped resize: {stats.skipped_resize}, "
        f"failures: {stats.failures}."
    )
    return 1 if stats.failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
