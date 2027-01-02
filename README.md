# Silly Point

**Play it:** https://snowmonkeylab.github.io/silly-point/

![Silly Point](thumb.jpg)

A 3D cricket game that teaches the names of the fielding positions. You learn them in the nets, then captain a side through real matches: win the toss, bat an innings, bowl an innings.

It is one self-contained HTML file built with [three.js](https://threejs.org/). There is no build step. All sound is synthesised in the browser.

## Play

Open `index.html` in a browser. The three.js library loads from a CDN, so you need an internet connection the first time.

To serve it locally instead:

```sh
python3 -m http.server 8000
# then open http://localhost:8000
```

## How it works

**Nets.** Seven stages, from the four anchor positions (mid-off, mid-on, point, square leg) out to the close catchers. Each stage shows every position first, then tests you on them. You need every answer right to unlock the next stage. Tests mix three kinds of question:

- name the fielder the ball is going to
- place a fielder on a named spot
- find the gap as a batter

**Matches.** A coin toss, then a real innings each way, scored the Australian way (wickets/runs). Results are given as runs, wickets or an innings.

Before each match you pick your side, and your kit takes its colours: made-up villages and counties for the first two levels, the cricketing nations for a Test, and England or Australia for The Ashes. Your opponents are drawn from the rest.

| Level | Sides to pick from | Format | Opens when you |
|---|---|---|---|
| Village green | six villages, from Leg-Before-Wickham to Maiden Overton | 1 innings each, 3 overs | pass stages 1 and 2 |
| County | six counties, from Yorkershire to Notts Out | 1 innings each, 4 overs | pass stages 1 to 5 and win at Village green |
| Test match | twelve nations | 2 innings each, 3 overs | pass all seven stages and win at County |
| The Ashes | England or Australia | 2 innings each, 4 overs | win a Test match |

Batting: lofted down the ground or over cover and midwicket into an empty spot is six, a gap to the rope is four, and a fielder on the rope nearby cuts it to two. Hit a fielder and it is a dot ball, or out if the ball was in the air.

Every batter's runs are tracked. A fifty or a hundred stops play for a celebration, and the scorecard shows each innings' top score.

Bowling: a quick, right answer can take a wicket, a right one keeps it tight, a wrong one goes to the boundary.

**Your record.** On *Pick your match*, each level you have played shows matches played, matches won and your best winning margins, such as `Best: by 45 runs · by 8 wkts`. As in the record books, the biggest wins by an innings, by runs and by wickets are kept separately, and only the types you have won by are shown. Abandoned matches and Two captains games don't count.

**Two captains.** A shared-screen fielding contest: both players face the same 12 balls and the fewest runs conceded wins.

**Field guide.** Every position on the ground. Tap a fielder and the batter hits one there.

## Difficulty

Each level's settings sit in the `LEVELS` array near the top of the script:

- **When you bowl:** `T` and `P` are seconds to name or place a fielder. `leak` and `leak2` are the chances their batter still takes one or two off a right answer. `wkt` is the chance a quick, right answer is a wicket.
- **When you bat:** `bat.n` is how many names you choose from, `bat.deep` how many fielders stand on the rope, `bat.two` the chance of two gaps, and `bat.drop` the chance a mishit to a fielder is not caught (dropped at the lower levels, falls short at the top).

The values were tuned by simulating thousands of matches per level, so that you have about an even chance of winning if you know roughly this share of the positions:

| Level | Even chance at about |
|---|---|
| Village green | 47% |
| County | 56% |
| Test match | 67% |
| The Ashes | 73% |

## Saving progress

Progress is kept in the browser's local storage. When the page runs as a claude.ai artifact and the player is signed in, it is also saved to their account so it follows them between devices. Outside claude.ai only the local copy is used.
