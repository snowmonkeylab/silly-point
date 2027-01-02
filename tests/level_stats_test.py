"""Level stats test: plays whole matches in a headless browser and checks the
played / won / best line on "Pick your match", old saves, and account sync.

Run from the repo root (same setup as smoke_test.py):
    python3 tests/level_stats_test.py          # exit 0 = every check passed
    python3 tests/level_stats_test.py shots/   # also save phone screenshots there
"""
import asyncio
import json
import pathlib
import re
import subprocess
import sys

from playwright.async_api import async_playwright

from smoke_test import ROOT, launch, local_three

PORT = 8773
URL = f"http://localhost:{PORT}/index.html"
ALL_NETS = {str(i): 3 for i in range(7)}
OLD_SAVE = {"m": {"mo": 3}, "nets": ALL_NETS, "best": {"vil": 3, "cty": 1}, "sound": False}

# Stand-in for the claude.ai account storage: one document, shown to the page on load.
CLOUD = """(doc => { let cb; window.cloudDoc = doc;
  const snap = () => ({exists: !!window.cloudDoc, data: () => window.cloudDoc,
                       metadata: {fromCache: false, hasPendingWrites: false}});
  const ref = {set: async o => { window.cloudDoc = JSON.parse(JSON.stringify(o)); cb(snap()) },
               onSnapshot: f => { cb = f; setTimeout(() => f(snap()), 50) }};
  window.claude = {use: async n => n === 'db' ? {doc: () => ref} : {id: async () => 'u1'}};
})(%s)"""

# Plays on from whatever screen is showing, as fast as the page allows, until the
# result (or until `stopAfter` button presses). `skilled` picks real gaps when batting
# and the right fielder when bowling; otherwise it guesses. Returns your innings totals.
PLAY = """async ({skilled, stopAfter}) => { const S = window.SillyPoint; S.stop(); let presses = 0;
  for (let i = 0; i < 60000; i++) {
    if (document.querySelector('#panel [data-v="@again"]'))
      return (S.X()?.done || []).filter(d => d.side === 'you').map(d => d.runs);
    const b = [...document.querySelectorAll('#panel button:not(:disabled)')]
      .filter(b => b.dataset.v && b.dataset.v[0] !== '@');
    if (b.length) { if (presses++ === stopAfter) return null; 
      const right = skilled && b.find(x => S.by[x.dataset.v] && (/gap/.test(document.querySelector('#panel h2')?.textContent)
        ? !S.cover(S.by[x.dataset.v], S.field()) : x.dataset.v === S.target()));
      (right || b[Math.random() * b.length | 0]).click() }
    S.step(.25, false);
    await new Promise(r => setTimeout(r));
  }
  throw new Error('match never finished') }"""

failed = []


def check(name, got, want):
    ok = got == want
    print(f"{'ok  ' if ok else 'FAIL'} {name}" + ("" if ok else f": got {got!r}, wanted {want!r}"))
    if not ok:
        failed.append(name)


async def main() -> int:
    shots = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else None
    cdn = re.search(r"https://cdn\.jsdelivr\.net/npm/three@[^\"' ]+",
                    (ROOT / "index.html").read_text()).group(0)
    three = local_three(cdn)
    srv = subprocess.Popen([sys.executable, "-m", "http.server", str(PORT)], cwd=ROOT,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    await asyncio.sleep(1)
    errors: list[str] = []
    try:
        async with async_playwright() as p:
            browser = await launch(p)

            async def start(save, cloud=None, width=375):
                for old in browser.contexts:  # each page renders constantly, so keep one at a time
                    await old.close()
                ctx = await browser.new_context(viewport={"width": width, "height": 800},
                                                device_scale_factor=2)
                page = await ctx.new_page()
                page.on("pageerror", lambda e: errors.append(str(e)))
                if three:
                    await page.route(cdn, lambda r: r.fulfill(
                        path=str(three), content_type="application/javascript"))
                await page.add_init_script(
                    "if(!localStorage.getItem('silly-point'))"
                    f"localStorage.setItem('silly-point',{json.dumps(json.dumps(save))})")
                if cloud is not None:
                    await page.add_init_script(CLOUD % json.dumps(cloud))
                await page.goto(URL)
                await page.wait_for_function("window.SillyPoint")
                return page

            async def press(page, v):
                await page.evaluate("v=>document.querySelector(`#panel [data-v='${v}']`).click()", v)

            async def menu(page):
                """The stats line (or lock label) of each level; None where there is none."""
                if await page.locator("#panel [data-v='@match']").count() == 0:
                    await page.evaluate("document.querySelector('#quit').click()")
                await press(page, "@match")
                return await rows(page)

            async def rows(page):
                return await page.evaluate("[...document.querySelectorAll('#panel .pick')]"
                                           ".map(b=>b.querySelector('em')?.textContent||null)")

            async def saved(page):
                return json.loads(await page.evaluate("localStorage.getItem('silly-point')"))

            # New player: everything locked, nothing extra
            page = await start({"sound": False})
            check("new player sees only locks", await menu(page), ["Locked"] * 4)

            # Old save, then real matches
            page = await start(OLD_SAVE)
            check("old save carries wins over", await menu(page),
                  ["Played 3 · Won 3", "Played 1 · Won 1", None, "Locked"])
            played, won, top = 3, 3, 0
            seen = set()
            for i in range(10):
                if i > 2 and len(seen) == 2:
                    break
                await press(page, "@lv0")
                totals = await page.evaluate(PLAY, {"skilled": i % 2 == 0})
                good = (await page.locator("#panel h2").first.inner_text()).startswith("You won")
                seen.add(good)
                played, won, top = played + 1, won + good, max(top, *totals)
                check(f"after a match ({'won' if good else 'not won'}, {totals[0]} runs)",
                      (await menu(page))[0], f"Played {played} · Won {won} · Best {top}")
            check("saw both a win and a match not won", seen, {True, False})
            await press(page, "@lv2")
            totals = await page.evaluate(PLAY, {})
            good = (await page.locator("#panel h2").first.inner_text()).startswith("You won")
            check("Test match made two innings", len(totals), 2)
            check(f"Test match keeps the best single innings of {totals}", (await menu(page))[2],
                  f"Played 1 · Won {int(good)} · Best {max(totals)}")

            # Abandoned and Two captains matches change nothing
            before = await rows(page)
            await press(page, "@lv0")
            await page.evaluate(PLAY, {"stopAfter": 12})
            check("abandoned match doesn't count", await menu(page), before)
            await press(page, "@duel")
            check("Two captains shows no stats", await rows(page), [None] * 4)
            keep = {k: (await saved(page))[k] for k in ("played", "best", "top")}
            await press(page, "@lv0")
            await page.evaluate(PLAY, {})
            check("Two captains match doesn't count",
                  {k: (await saved(page))[k] for k in keep}, keep)

            # Sync: the higher value wins in both directions, and goes back to the account
            local = {**OLD_SAVE, "played": {"vil": 7, "cty": 2}, "top": {"vil": 40, "cty": 31}}
            cloud = {"m": {}, "nets": ALL_NETS, "best": {"vil": 2, "cty": 2},
                     "played": {"vil": 5, "cty": 9}, "top": {"vil": 64, "cty": 12}}
            page = await start(local, cloud)
            await page.wait_for_timeout(1500)
            check("sync keeps the higher values", (await menu(page))[:2],
                  ["Played 7 · Won 3 · Best 64", "Played 9 · Won 2 · Best 31"])
            doc = await page.evaluate("window.cloudDoc")
            check("merged stats reach the account", [doc.get("played"), doc.get("best"), doc.get("top")],
                  [{"vil": 7, "cty": 9}, {"vil": 3, "cty": 2}, {"vil": 64, "cty": 31}])
            page = await start(local, {"m": {}, "nets": ALL_NETS, "best": {"vil": 8}})
            await page.wait_for_timeout(1500)
            check("account saved by the old version", (await menu(page))[0], "Played 8 · Won 8 · Best 40")

            # Phone widths, with the longest plausible numbers, on one line
            big = {k: {l: n for l in ("vil", "cty", "tst", "ash")}
                   for k, n in (("played", 888), ("best", 888), ("top", 144))}
            for width in (320, 375):
                page = await start({**OLD_SAVE, **big}, width=width)
                await menu(page)
                check(f"stats fit on one line at {width}px", await page.evaluate(
                    "[...document.querySelectorAll('#panel .rec')].map(e=>{const r=document.createRange();"
                    "r.selectNodeContents(e);return r.getClientRects().length===1&&e.scrollWidth<=e.clientWidth})"),
                    [True] * 4)
                if shots:
                    shots.mkdir(parents=True, exist_ok=True)
                    await page.screenshot(path=shots / f"levels-{width}.png")
            if shots:
                for w, h in ((375, 800), (1280, 800)):
                    page = await start({**local, "best": {"vil": 3, "cty": 1}}, width=w)
                    await menu(page)
                    await page.screenshot(path=shots / f"mixed-{w}.png")
            check("no page errors", errors, [])
            await browser.close()
    finally:
        srv.terminate()
    print(f"{len(failed)} failed" if failed else "all passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
