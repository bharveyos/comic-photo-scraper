# Asperchu Archive Scraper

This project downloads every chapter from the Asperchu archive and resizes each saved comic image to `7.8in` wide at `300 DPI` by default.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Usage

```bash
python3 scrape_asperchu.py --output-dir ./downloads
```

Optional flags:

- `--force` redownloads files that already exist
- `--delay-seconds` sets the pause between HTTP requests, default `0.5`
- `--timeout` sets the per-request timeout in seconds, default `30`
- `--width-px` sets the resize width, default `2340`
- `--dpi` sets the saved DPI metadata, default `300`

The output directory will contain one folder per archive chapter in archive order, and each folder will contain ordered, resized comic image files.
