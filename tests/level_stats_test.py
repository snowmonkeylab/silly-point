"""Level stats test: plays whole matches in a headless browser and checks the
played / won / best margins line on "Pick your match", old saves, and account sync.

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
MARGINS = ("byInns", "byRuns", "byWkts")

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
# and the right fielder when bowling; otherwise it guesses. `toss` is who
# bats first if you win the toss ('you' or 'opp'). Returns each innings played.
PLAY = """async ({skilled, toss, stopAfter}) => { const S = window.SillyPoint; S.stop(); let presses = 0;
  for (let i = 0; i < 60000; i++) {
    if (document.querySelector('#panel [data-v="@again"]'))
      return (S.X()?.done || []).map(d => ({side: d.side, runs: d.runs, wk: d.wk}));
    const b = [...document.querySelectorAll('#panel button:not(:disabled)')]
      .filter(b => b.dataset.v && b.dataset.v[0] !== '@');
    if (b.length) { if (presses++ === stopAfter) return null; 
      const right = skilled && b.find(x => S.by[x.dataset.v] && (/gap/.test(document.querySelector('#panel h2')?.textContent)
        ? !S.cover(S.by[x.dataset.v], S.field()) : x.dataset.v === S.target()));
      (right || b.find(x => x.dataset.v === toss) || b[Math.random() * b.length | 0]).click() }
    S.step(.25, false);
    await new Promise(r => setTimeout(r));
  }
  throw new Error('match never finished') }"""

failed = []


def win(done, inns):
    """(type, margin) if you won the match with these innings, else None."""
    you, opp = (sum(d["runs"] for d in done if d["side"] == s) for s in ("you", "opp"))
    if you <= opp:
        return None
    if len(done) < inns * 2:
        return "byInns", you - opp
    last = done[-1]
    return ("byWkts", 10 - last["wk"]) if last["side"] == "you" else ("byRuns", you - opp)


def line(played, won, best):
    """The stats line for these numbers; best is {type: margin}."""
    s = lambda n: "" if n == 1 else "s"
    short = {"byInns": lambda n: f"by inns & {n}", "byRuns": lambda n: f"by {n} run{s(n)}",
             "byWkts": lambda n: f"by {n} wkt{s(n)}"}
    text = " · ".join(short[k](best[k]) for k in MARGINS if k in best)
    return f"Played {played} · Won {won}" + (f" · Best: {text}" if text else "")


LONG = {"byInns": lambda n: f"by an innings and {n} run", "byRuns": lambda n: f"by {n} run",
        "byWkts": lambda n: f"by {n} wicket"}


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
            async def play(level, inns, played, won, best, skilled, toss):
                """Play one match, check the result and the stats line, return the new numbers."""
                await press(page, f"@lv{level}")
                w = win(await page.evaluate(PLAY, {"skilled": skilled, "toss": toss}), inns)
                head = await page.locator("#panel h2").first.inner_text()
                if w:
                    won, best = won + 1, {**best, w[0]: max(best.get(w[0], 0), w[1])}
                    check(f"result screen says {head!r}", head,
                          f"You won {LONG[w[0]](w[1])}" + ("" if w[1] == 1 else "s"))
                else:
                    check(f"result screen says {head!r}", head.startswith("You won"), False)
                check("  then the stats line", (await menu(page))[level], line(played + 1, won, best))
                return played + 1, won, best, w and w[0]

            # Village green until there is a match not won and a win by runs and by wickets
            played, won, best, seen = 3, 3, {}, set()
            for i in range(30):
                if seen >= {None, "byRuns", "byWkts"}:
                    break
                played, won, best, kind = await play(0, 1, played, won, best, i != 0,
                                                     "opp" if "byRuns" in seen else "you")
                seen.add(kind)
            check("saw a match not won and both kinds of win", seen, {None, "byRuns", "byWkts"})
            # Test matches until there is a win by an innings. One-over innings with no singles
            # given away make that common, so this doesn't take dozens of matches.
            await page.evaluate("Object.assign(window.SillyPoint.LEVELS[2],{overs:1,leak:0})")
            played, won, best = 0, 0, {}
            for i in range(30):
                if "byInns" in best:
                    break
                played, won, best, _ = await play(2, 2, played, won, best, True, "opp")
            check("saw a win by an innings", "byInns" in best, True)
            check("margins are saved", {k: v["tst"] for k in MARGINS
                                        if "tst" in (v := (await saved(page))[k])}, best)

            # Abandoned and Two captains matches change nothing
            before = await rows(page)
            await press(page, "@lv0")
            await page.evaluate(PLAY, {"stopAfter": 12})
            check("abandoned match doesn't count", await menu(page), before)
            await press(page, "@duel")
            check("Two captains shows no stats", await rows(page), [None] * 4)
            keep = {k: (await saved(page))[k] for k in ("played", "best", *MARGINS)}
            await press(page, "@lv0")
            await page.evaluate(PLAY, {})
            check("Two captains match doesn't count",
                  {k: (await saved(page))[k] for k in keep}, keep)

            # Sync: the higher value of each type wins in both directions, and goes back to the
            # account. Both copies still have `top`, which an earlier version kept.
            local = {**OLD_SAVE, "played": {"vil": 7, "cty": 2}, "top": {"vil": 40},
                     "byRuns": {"vil": 45, "cty": 3}, "byWkts": {"vil": 2}}
            cloud = {"m": {}, "nets": ALL_NETS, "best": {"vil": 2, "cty": 2},
                     "played": {"vil": 5, "cty": 9}, "top": {"vil": 64, "cty": 12},
                     "byRuns": {"vil": 12, "cty": 31}, "byWkts": {"vil": 8}, "byInns": {"tst": 20}}
            page = await start(local, cloud)
            await page.wait_for_timeout(1500)
            check("sync keeps the higher values", (await menu(page))[:2],
                  ["Played 7 · Won 3 · Best: by 45 runs · by 8 wkts",
                   "Played 9 · Won 2 · Best: by 31 runs"])
            doc = await page.evaluate("window.cloudDoc")
            check("merged stats reach the account", {k: v for k, v in doc.items() if k not in ("m", "nets")},
                  {"played": {"vil": 7, "cty": 9}, "best": {"vil": 3, "cty": 2},
                   "byRuns": {"vil": 45, "cty": 31}, "byWkts": {"vil": 8}, "byInns": {"tst": 20}})
            check("best innings total is gone from the save", "top" in await saved(page), False)
            page = await start(local, {"m": {}, "nets": ALL_NETS, "best": {"vil": 8}, "top": {"vil": 64}})
            await page.wait_for_timeout(1500)
            check("account saved by the old version", (await menu(page))[0],
                  "Played 8 · Won 8 · Best: by 45 runs · by 2 wkts")
            page = await start({**OLD_SAVE, "played": {"vil": 7}, "top": {"vil": 40}})
            check("old save with a best innings total", (await menu(page))[0], "Played 7 · Won 3")

            # Phone widths: runs and wickets fit on one line. With an innings win as well, the
            # whole "Best" part moves to a second line.
            levels = ("vil", "cty", "tst", "ash")
            big = {"played": dict.fromkeys(levels, 88), "best": dict.fromkeys(levels, 28),
                   "byRuns": dict.fromkeys(levels, 64), "byWkts": dict.fromkeys(levels, 10),
                   "byInns": {"tst": 104, "ash": 104}}
            for width in (320, 375):
                page = await start({**OLD_SAVE, **big}, width=width)
                await menu(page)
                await page.evaluate("document.fonts.ready")
                check(f"lines used at {width}px, with none split or cut off", await page.evaluate(
                    "[...document.querySelectorAll('#panel .rec')].map(e=>{const r=document.createRange(),"
                    "tops=n=>{r.selectNodeContents(n);return new Set([...r.getClientRects()].map(c=>Math.round(c.bottom))).size};"
                    "return e.scrollWidth<=e.clientWidth&&tops(e.querySelector('i').firstChild)===1"
                    "&&tops(e.firstChild)===1&&Math.round(e.clientHeight/parseFloat(getComputedStyle(e).fontSize))})"),
                    [1, 1, 2, 2])
                if shots:
                    shots.mkdir(parents=True, exist_ok=True)
                    await page.evaluate("document.querySelector('#panel').scrollTop=9999")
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
