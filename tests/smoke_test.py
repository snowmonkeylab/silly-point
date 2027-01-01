"""Smoke test: load the game in a headless browser and fail on page errors.

Run from the repo root:
    pip install playwright && python3 -m playwright install chromium
    python3 tests/smoke_test.py

three.js normally loads from cdn.jsdelivr.net. Where that host is blocked (as in
some cloud sessions), the test fetches the same version from the npm registry
with `npm pack` and serves it in place of the CDN file.
"""
import asyncio
import pathlib
import re
import subprocess
import sys
import tarfile
import tempfile

from playwright.async_api import async_playwright

ROOT = pathlib.Path(__file__).resolve().parent.parent
PORT = 8772


def local_three(cdn_url: str) -> pathlib.Path | None:
    """Download the CDN's three.js version from npm; None if that fails."""
    m = re.search(r"three@([\d.]+)/(build/[\w.]+)", cdn_url)
    if not m:
        return None
    version, path = m.groups()
    tmp = pathlib.Path(tempfile.mkdtemp())
    try:
        subprocess.run(["npm", "pack", "-s", f"three@{version}"], cwd=tmp, check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
        with tarfile.open(next(tmp.glob("three-*.tgz"))) as tar:
            tar.extract(f"package/{path}", tmp, filter="data")
        return tmp / "package" / path
    except Exception:
        return None


async def launch(p):
    try:
        return await p.chromium.launch(channel="chrome")
    except Exception:
        return await p.chromium.launch()


async def main() -> int:
    html = (ROOT / "index.html").read_text()
    cdn = re.search(r"https://cdn\.jsdelivr\.net/npm/three@[^\"' ]+", html)
    three = local_three(cdn.group(0)) if cdn else None

    srv = subprocess.Popen([sys.executable, "-m", "http.server", str(PORT)], cwd=ROOT,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    await asyncio.sleep(1)
    try:
        async with async_playwright() as p:
            browser = await launch(p)
            page = await browser.new_page(viewport={"width": 1280, "height": 800})
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            if cdn and three:
                await page.route(cdn.group(0), lambda r: r.fulfill(
                    path=str(three), content_type="application/javascript"))
            await page.goto(f"http://localhost:{PORT}/index.html")
            await page.wait_for_timeout(4000)
            has_three = await page.evaluate("typeof THREE !== 'undefined'")
            canvases = await page.locator("canvas").count()
            print(f"three.js loaded: {has_three}, canvases: {canvases}, page errors: {errors}")
            await browser.close()
            return 0 if has_three and canvases and not errors else 1
    finally:
        srv.terminate()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
