"""Level stats test: plays whole matches in a headless browser and checks the
played / won / last result line on "Pick your match", old saves, and account sync.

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
import time

from playwright.async_api import async_playwright

from smoke_test import ROOT, launch, local_three

PORT = 8773
URL = f"http://localhost:{PORT}/index.html"
ALL_NETS = {str(i): 3 for i in range(7)}
OLD_SAVE = {"m": {"mo": 3}, "nets": ALL_NETS, "best": {"vil": 3, "cty": 1}, "sound": False}
OLD_FIELDS = {"top": {"vil": 40}, "byInns": {"tst": 20}, "byRuns": {"vil": 45}, "byWkts": {"vil": 2}}
LEVELS = ("vil", "cty", "tst", "ash")

# Stand-in for the claude.ai account storage: one document, shown to the page on load.
CLOUD = """(doc => { let cb; window.cloudDoc = doc;
  const snap = () => ({exists: !!window.cloudDoc, data: () => window.cloudDoc,
                       metadata: {fromCache: false, hasPendingWrites: false}});
  window.cloudWrites = 0;
  const ref = {set: async o => { window.cloudWrites++; window.cloudDoc = JSON.parse(JSON.stringify(o)); cb(snap()) },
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


def outcome(done, inns):
    """The result of the match with these innings, from your side, in cricket wording."""
    you, opp = (sum(d["runs"] for d in done if d["side"] == s) for s in ("you", "opp"))
    if you == opp:
        return "match tied"
    winner, by = ("you" if you > opp else "opp"), abs(you - opp)
    count = lambda n, what: f"{n} {what}" + ("" if n == 1 else "s")
    if len(done) < inns * 2:
        how = f"an innings and {count(by, 'run')}"
    elif done[-1]["side"] == winner:
        how = count(10 - done[-1]["wk"], "wicket")
    else:
        how = count(by, "run")
    return f"{'won' if winner == 'you' else 'lost'} by {how}"


def kind(text):
    """An outcome without its number: 'won runs', 'lost innings', 'match tied'..."""
    return text if text == "match tied" else (
        f"{text.split()[0]} {'innings' if 'innings' in text else 'wickets' if 'wicket' in text else 'runs'}")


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
                                           ".map(b=>b.querySelector('em')?.innerText||null)")

            async def saved(page):
                return json.loads(await page.evaluate("localStorage.getItem('silly-point')"))

            # New player: everything locked, nothing extra
            page = await start({"sound": False})
            check("new player sees only locks", await menu(page), ["Locked"] * 4)

            # Old save, then real matches
            page = await start(OLD_SAVE, width=430)
            check("old save carries wins over", await menu(page),
                  ["Played 3 · Won 3", "Played 1 · Won 1", None, "Locked"])
            async def play(level, inns, played, won, skilled, toss):
                """Play one match, check the result screen and the stats line, return the new numbers."""
                await press(page, f"@lv{level}")
                text = outcome(await page.evaluate(PLAY, {"skilled": skilled, "toss": toss}), inns)
                head = await page.locator("#panel h2").first.inner_text()
                won += text.startswith("won")
                # "You won by 4 runs" / "<their name> won by 4 runs" / "A tie"
                want = "A tie" if text == "match tied" else text.replace("lost", "won", 1)
                check(f"result screen says {head!r}", head.endswith(want)
                      and head.startswith("You ") == text.startswith("won"), True)
                check(f"  then the stats line says {text!r}", (await menu(page))[level],
                      f"Played {played + 1} · Won {won} · Last: {text}")
                return played + 1, won, kind(text)

            # Village green until wins and losses by runs and by wickets have all been seen
            played, won, seen = 3, 3, set()
            want = {"won runs", "won wickets", "lost runs", "lost wickets"}
            for i in range(60):
                todo = sorted(want - seen)
                if not todo:
                    break
                bat_first = todo[0] in ("won runs", "lost wickets")
                played, won, k = await play(0, 1, played, won, todo[0].startswith("won"),
                                            "you" if bat_first else "opp")
                seen.add(k)
            check("saw wins and losses by runs and by wickets", want - seen, set())
            # Test matches until there is a win by an innings. One-over innings with no singles
            # given away make that common, so this doesn't take dozens of matches.
            await page.evaluate("Object.assign(window.SillyPoint.LEVELS[2],{overs:1,leak:0})")
            played, won, k = 0, 0, None
            for i in range(30):
                if k == "won innings":
                    break
                played, won, k = await play(2, 2, played, won, True, "opp")
            check("saw a win by an innings", k, "won innings")
            last = (await saved(page))["last"]["tst"]
            check("the result is saved with the time it finished",
                  (last["w"], last["k"], abs(last["at"] - time.time() * 1000) < 60000), ("you", "inns", True))

            # Abandoned and Two captains matches change nothing
            before = await rows(page)
            await press(page, "@lv0")
            await page.evaluate(PLAY, {"stopAfter": 12})
            check("abandoned match doesn't count", await menu(page), before)
            await press(page, "@duel")
            check("Two captains shows no stats", await rows(page), [None] * 4)
            keep = {k: (await saved(page))[k] for k in ("played", "best", "last")}
            await press(page, "@lv0")
            await page.evaluate(PLAY, {})
            check("Two captains match doesn't count",
                  {k: (await saved(page))[k] for k in keep}, keep)

            # Every wording, from a save; singular for 1
            res = lambda w, k=None, n=None, at=1000: {"w": w, "at": at, **({"k": k, "n": n} if k else {})}
            for results, want in (
                    ([res("you", "runs", 1), res("you", "wkts", 1), res("you", "inns", 1), res("")],
                     ["won by 1 run", "won by 1 wicket", "won by an innings and 1 run", "match tied"]),
                    ([res("opp", "runs", 45), res("opp", "wkts", 8), res("opp", "inns", 12), {"w": "you", "at": 5}],
                     ["lost by 45 runs", "lost by 8 wickets", "lost by an innings and 12 runs", None])):
                page = await start({**OLD_SAVE, "best": dict.fromkeys(LEVELS, 1), "last": dict(zip(LEVELS, results))}, width=430)
                check("wording", await menu(page),
                      ["Played 1 · Won 1" + (f" · Last: {w}" if w else "") for w in want])

            # Sync: counts keep the higher value; the last result is the most recently finished,
            # whichever side has it. Both copies still have fields that earlier versions kept.
            local = {**OLD_SAVE, **OLD_FIELDS, "played": {"vil": 7, "cty": 2},
                     "last": {"vil": res("opp", "runs", 9, 2000), "cty": res("you", "runs", 50, 1000)}}
            cloud = {"m": {}, "nets": ALL_NETS, "best": {"vil": 2, "cty": 2}, **OLD_FIELDS,
                     "played": {"vil": 5, "cty": 9},
                     "last": {"vil": res("you", "wkts", 8, 1000), "cty": res("", at=2000),
                              "tst": res("opp", "inns", 3, 1000)}}
            page = await start(local, cloud)
            await page.wait_for_timeout(1500)
            check("sync keeps the latest result", (await menu(page))[:2],
                  ["Played 7 · Won 3 · Last: lost by 9 runs", "Played 9 · Won 2 · Last: match tied"])
            doc = await page.evaluate("window.cloudDoc")
            check("merged stats reach the account", {k: v for k, v in doc.items() if k not in ("m", "nets")},
                  {"played": {"vil": 7, "cty": 9}, "best": {"vil": 3, "cty": 2},
                   "last": {"vil": local["last"]["vil"], "cty": cloud["last"]["cty"], "tst": cloud["last"]["tst"]}})
            check("old fields are gone from the save", set(OLD_FIELDS) & set(await saved(page)), set())
            writes = await page.evaluate("window.cloudWrites")
            await page.wait_for_timeout(2000)
            check("sync settles", await page.evaluate("window.cloudWrites"), writes)
            page = await start(local, {"m": {}, "nets": ALL_NETS, "best": {"vil": 8}, **OLD_FIELDS})
            await page.wait_for_timeout(1500)
            check("account saved by an old version", (await menu(page))[0],
                  "Played 8 · Won 8 · Last: lost by 9 runs")
            page = await start({**OLD_SAVE, **OLD_FIELDS, "played": {"vil": 7}})
            check("old save with best total and margins", (await menu(page))[0], "Played 7 · Won 3")

            # Every line fits on one row. Only an innings is shortened, where the panel is narrow:
            # phones, and the side panel on a desktop
            big = {"played": dict.fromkeys(LEVELS, 88), "best": dict.fromkeys(LEVELS, 28),
                   "last": dict(zip(LEVELS, (res("opp", "runs", 104), res("opp", "wkts", 10),
                                             res("opp", "inns", 104), res(""))))}
            for width, inns in ((320, "inns & 104"), (375, "inns & 104"), (412, "an innings and 104 runs"),
                                (1280, "inns & 104")):
                page = await start({**OLD_SAVE, **big}, width=width)
                check(f"wording at {width}px", await menu(page),
                      [f"Played 88 · Won 28 · {w}" for w in ("Last: lost by 104 runs",
                       "Last: lost by 10 wickets", f"Last: lost by {inns}", "Last: match tied")])
                await page.evaluate("document.fonts.ready")
                check(f"each fits on one row at {width}px", await page.evaluate(
                    "[...document.querySelectorAll('#panel .rec')].map(e=>e.scrollWidth<=e.clientWidth"
                    "&&Math.round(e.clientHeight/parseFloat(getComputedStyle(e).fontSize)))"), [1] * 4)
                if shots:
                    shots.mkdir(parents=True, exist_ok=True)
                    await page.evaluate("document.querySelector('#panel').scrollTop=9999")
                    await page.screenshot(path=shots / f"levels-{width}.png")
            check("no page errors", errors, [])
            await browser.close()
    finally:
        srv.terminate()
    print(f"{len(failed)} failed" if failed else "all passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
