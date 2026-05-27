import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

import scrape_asperchu


FIXTURES_DIR = Path(__file__).parent / "fixtures"


def load_fixture(name: str) -> str:
    return (FIXTURES_DIR / name).read_text(encoding="utf-8")


def make_test_jpeg(width: int = 1000, height: int = 1300) -> bytes:
    image = Image.new("RGB", (width, height), color="white")
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG")
    image.close()
    return buffer.getvalue()


class ParseTests(unittest.TestCase):
    def test_parse_archive_chapters(self) -> None:
        chapters = scrape_asperchu.parse_archive_chapters(load_fixture("archive.html"))

        self.assertEqual(
            chapters,
            [
                scrape_asperchu.Chapter(
                    name="Unchaptered",
                    archive_url="https://asperchu.thecomicseries.com/archive/0",
                ),
                scrape_asperchu.Chapter(
                    name="Issue #0",
                    archive_url="https://asperchu.thecomicseries.com/archive/655",
                ),
                scrape_asperchu.Chapter(
                    name="Sub-Episode: Jivin",
                    archive_url="https://asperchu.thecomicseries.com/archive/704",
                ),
            ],
        )

    def test_parse_chapter_comics(self) -> None:
        comics = scrape_asperchu.parse_chapter_comics(load_fixture("chapter_issue1.html"))

        self.assertEqual(
            comics,
            [
                scrape_asperchu.ComicEntry(
                    title="ASPERCHU Issue #1 Cover",
                    page_url="https://asperchu.thecomicseries.com/comics/pl/23506/",
                ),
                scrape_asperchu.ComicEntry(
                    title="ASPERCHU Issue #1 Page 1",
                    page_url="https://asperchu.thecomicseries.com/comics/pl/23373/",
                ),
                scrape_asperchu.ComicEntry(
                    title="ASPERCHU Issue #1 Page 2",
                    page_url="https://asperchu.thecomicseries.com/comics/pl/23401/",
                ),
            ],
        )

    def test_extract_comic_image_url_prefers_main_image(self) -> None:
        image_url = scrape_asperchu.extract_comic_image_url(
            load_fixture("comic_page.html"),
            "https://asperchu.thecomicseries.com/comics/149/",
        )

        self.assertEqual(
            image_url,
            "https://img.comicfury.com/comics/example-primary.jpg",
        )


class NamingAndResizeTests(unittest.TestCase):
    def test_sanitize_and_folder_name(self) -> None:
        folder_name = scrape_asperchu.chapter_folder_name(3, "Issue #0: Prelude", 18)
        file_name = scrape_asperchu.build_image_filename(
            1,
            "ASPERCHU Issue #0: Cover",
            "https://img.comicfury.com/comics/example.png",
            42,
        )

        self.assertEqual(folder_name, "03 - Issue 0 Prelude")
        self.assertEqual(file_name, "001 - ASPERCHU Issue 0 Cover.png")

    def test_calculate_resized_dimensions(self) -> None:
        self.assertEqual(
            scrape_asperchu.calculate_resized_dimensions(1000, 1300, 2340),
            (2340, 3042),
        )

    def test_resize_image_in_place(self) -> None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            image_path = Path(tmp_dir) / "page.jpg"
            image_path.write_bytes(make_test_jpeg())

            resized = scrape_asperchu.resize_image_in_place(image_path, 2340, 300)

            self.assertTrue(resized)
            with Image.open(image_path) as image:
                self.assertEqual(image.size, (2340, 3042))
                self.assertTrue(scrape_asperchu.dpi_matches(image.info.get("dpi"), 300))


class IntegrationTests(unittest.TestCase):
    def test_scrape_archive_with_mocked_http(self) -> None:
        archive_html = """
        <div id="archive-chapters">
          <div class="chapter">
            <div class="chapter-data">
              <div class="chapter-title"><h3><a href="/comics/1">Issue #0</a></h3></div>
              <div class="chapter-more"><a href="/archive/655">Comics in this chapter</a></div>
            </div>
          </div>
        </div>
        """
        chapter_html = """
        <div class="archivecomics">
          <div class="archivecomic">
            <a class="archivecomictitle" href="/comics/pl/20003/">ASPERCHU Issue #0 Cover</a>
          </div>
        </div>
        """
        comic_html = """
        <html><body><img id="comicimage" src="https://img.comicfury.com/comics/test-page.jpg" /></body></html>
        """
        image_bytes = make_test_jpeg()

        def fake_fetch_text(self, url: str) -> str:
            mapping = {
                scrape_asperchu.ARCHIVE_URL: archive_html,
                "https://asperchu.thecomicseries.com/archive/655": chapter_html,
                "https://asperchu.thecomicseries.com/comics/pl/20003/": comic_html,
            }
            return mapping[url]

        def fake_fetch_bytes(self, url: str) -> bytes:
            assert url == "https://img.comicfury.com/comics/test-page.jpg"
            return image_bytes

        with tempfile.TemporaryDirectory() as tmp_dir:
            output_dir = Path(tmp_dir) / "downloads"
            with patch.object(scrape_asperchu.ScraperClient, "fetch_text", fake_fetch_text):
                with patch.object(
                    scrape_asperchu.ScraperClient, "fetch_bytes", fake_fetch_bytes
                ):
                    stats = scrape_asperchu.scrape_archive(
                        output_dir,
                        force=False,
                        delay_seconds=0,
                        timeout=30,
                        width_px=2340,
                        dpi=300,
                    )

            chapter_dir = output_dir / "01 - Issue 0"
            files = sorted(chapter_dir.iterdir())
            self.assertEqual(len(files), 1)
            self.assertEqual(files[0].name, "001 - ASPERCHU Issue 0 Cover.jpg")
            self.assertEqual(stats.downloaded, 1)
            self.assertEqual(stats.failures, 0)

            with Image.open(files[0]) as image:
                self.assertEqual(image.size, (2340, 3042))


if __name__ == "__main__":
    unittest.main()
