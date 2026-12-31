"""One page shell for every page on the league server, with the same top navigation as
pokerbotleague.com: logo, Home, Starter kit, Rules, Leaderboard, Upload, My bot, then Discord (external) and Sign up;
hamburger menu on phones.
Colors and font match the marketing site (white, ink #16201b, red #c8262c, green #0d5c43, Times New Roman headings, Instrument Sans body)."""
from __future__ import annotations

import html
import re

from fastapi.responses import HTMLResponse

SITE = "https://pokerbotleague.com"
DISCORD = "https://discord.gg/2YMnwurePp"

NAV_CSS = """
@import url("https://fonts.googleapis.com/css2?family=Instrument+Sans:wght@400;500;600;700&family=Tinos:wght@400;700&display=swap");
html{overflow-y:scroll}
.pbl-nav{position:sticky;top:0;z-index:50;display:flex;align-items:center;gap:6px;
  padding:8px max(20px,5vw,calc((100% - 1200px)/2));background:#0b2a21;
  box-shadow:0 1px 0 rgba(255,255,255,.06);transition:background .2s,box-shadow .2s;
  font-family:"Instrument Sans",system-ui,-apple-system,"Segoe UI",sans-serif;line-height:1.2}
.pbl-nav a{text-decoration:none}
.pbl-home{display:flex;align-items:center;gap:8px;color:#fff;font-family:'Times New Roman',Tinos,Times,serif;font-weight:700;font-size:20px;letter-spacing:0;white-space:nowrap;margin-right:auto}
.pbl-home img{width:24px;height:24px;display:block}
.pbl-links{display:flex;align-items:center;gap:2px}
.pbl-links a{flex:none;padding:8px 10px;color:#fff;font-weight:600;font-size:15px;white-space:nowrap;border-radius:4px}
.pbl-links a:hover{background:rgba(255,255,255,.1)}
.pbl-links a[aria-current="page"]{color:#fff;box-shadow:inset 0 -2px 0 #fff;border-radius:0}
.pbl-links a.pbl-ext{display:inline-flex;align-items:center;gap:5px;color:rgba(255,255,255,.8);margin-left:8px;padding-left:16px;border-left:1px solid rgba(255,255,255,.25);border-radius:0}
.pbl-links a.pbl-ext:hover{color:#fff;background:none}
.pbl-ext svg{width:12px;height:12px;flex:none}
.pbl-ext-note{display:none}
.pbl-cta{flex:none;background:#c8262c;color:#fff;font-weight:600;font-size:15px;padding:8px 14px;margin-left:8px;white-space:nowrap;border-radius:999px}
.pbl-cta:hover{background:#b81f26}
.pbl-cta[aria-current="page"]{box-shadow:inset 0 -3px 0 #fff}
.pbl-toggle{position:absolute;opacity:0;width:1px;height:1px;pointer-events:none}
.pbl-burger{display:none}
@media (max-width:900px){
  .pbl-nav{flex-wrap:wrap;padding:8px 20px}
  .pbl-home span{font-size:15px}
  .pbl-cta{order:2;padding:8px 11px;font-size:15px}
  .pbl-burger{order:3;display:flex;flex-direction:column;justify-content:center;gap:4px;width:40px;height:38px;
    padding:0 10px;margin-left:2px;cursor:pointer;border:1.5px solid #fff}
  .pbl-burger span{display:block;height:2px;background:#fff;transition:transform .15s,opacity .15s}
  .pbl-toggle:focus-visible~.pbl-burger{outline:2px solid #fff;outline-offset:2px}
  .pbl-toggle:checked~.pbl-burger span:nth-child(1){transform:translateY(6px) rotate(45deg)}
  .pbl-toggle:checked~.pbl-burger span:nth-child(2){opacity:0}
  .pbl-toggle:checked~.pbl-burger span:nth-child(3){transform:translateY(-6px) rotate(-45deg)}
  .pbl-links{order:4;display:none;flex-direction:column;align-items:stretch;width:100%;gap:0;margin:8px 0 2px;border-top:1px solid rgba(255,255,255,.15)}
  .pbl-toggle:checked~.pbl-links{display:flex}
  .pbl-links a{padding:13px 4px;font-size:17px;border-bottom:1px solid rgba(255,255,255,.1);border-radius:0}
  .pbl-links a[aria-current="page"]{box-shadow:inset 3px 0 0 #fff;padding-left:12px}
  .pbl-links a.pbl-ext{margin:6px 0 0;padding:13px 4px;border-left:0;border-bottom:0;color:#fff}
  .pbl-ext-note{display:inline;color:rgba(255,255,255,.7);font-weight:400;font-size:15px;margin-left:auto}
}
@media (max-width:400px){.pbl-home span{font-size:15px}.pbl-home{gap:6px}}
"""

NAV_HTML = """<nav class="pbl-nav" aria-label="College Poker Bot League">
  <a class="pbl-home" href="https://pokerbotleague.com/"><img src="https://pokerbotleague.com/favicon.svg?v=2" alt="" width="24" height="24"><span>College Poker Bot League</span></a>
  <input type="checkbox" id="pbl-menu" class="pbl-toggle" aria-label="Menu">
  <label for="pbl-menu" class="pbl-burger" aria-hidden="true"><span></span><span></span><span></span></label>
  <div class="pbl-links">
    <a href="https://pokerbotleague.com/">Home</a>
    <a href="https://pokerbotleague.com/kit/">Starter kit</a>
    <a href="https://pokerbotleague.com/rules/">Rules</a>
    <a href="https://league.pokerbotleague.com/">Leaderboard</a>
    <a href="https://league.pokerbotleague.com/submit">Upload</a>
    <a href="https://league.pokerbotleague.com/status">My bot</a>
    <a class="pbl-ext" href="https://discord.gg/2YMnwurePp" target="_blank" rel="noopener" title="Opens Discord in a new tab">Discord<svg viewBox="0 0 12 12" aria-hidden="true"><path d="M4 2h6v6M10 2 2.5 9.5" fill="none" stroke="currentColor" stroke-width="1.6"/></svg><span class="pbl-ext-note">opens Discord</span><span style="position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0)"> (opens in a new tab)</span></a>
  </div>
  <a class="pbl-cta" href="https://league.pokerbotleague.com/register">Sign up</a>
</nav>"""

CSS = """
:root{--ink:#16201b;--soft:#5d6862;--line:#e2e6e3;--red:#c8262c;--blue:#0d5c43}
*{box-sizing:border-box}body{margin:0;background:#fff;color:var(--ink);font:17px/1.6 "Instrument Sans",system-ui,sans-serif}
.wrap{margin:0;padding:56px max(20px,5vw,calc((100% - 1200px)/2)) 48px}.wrap>*{max-width:820px}.wrap.wide>*{max-width:980px}
h1,h2,h3{font-family:'Times New Roman',Tinos,Times,serif;font-weight:700;letter-spacing:-0.005em}
h1{font-size:clamp(32px,5vw,46px);line-height:1.02;margin:0 0 6px}
:root{--t1:clamp(40px,5.6vw,68px);--t2:clamp(26px,2.8vw,34px);--t3:20px;--t4:17px;--t5:15px}
h1{font-size:var(--t1)}
h2{font-size:var(--t3);margin:22px 0 6px}
a{color:var(--blue)}
.season{display:inline-block;color:var(--soft);font-weight:600;font-size:15px;margin-bottom:12px}
p.sub{color:var(--ink);font-size:var(--t3);line-height:1.5;margin:14px 0 32px}
h1{margin:0;line-height:1.02}
.season{display:none}
/* the same small moving cards beside the title as the starter kit and rules pages */
main.wrap{position:relative}
main.wrap>h1,main.wrap>p.sub{max-width:820px}
canvas.trail{position:absolute;top:56px;right:max(20px,5vw,calc((100% - 1200px)/2));width:min(340px,calc(100% - 2 * max(20px,5vw,calc((100% - 1200px)/2)) - 860px));height:130px;pointer-events:none;max-width:none}
@media(max-width:1240px){canvas.trail{display:none}}
@media(prefers-reduced-motion:reduce){canvas.trail{display:none}}
h1+.err,h1+form{margin-top:24px}
@media(max-width:600px){.wrap{padding-top:36px}p.sub{font-size:var(--t4)}}

/* short signup form: one column, the same gap above every box */
form.short{max-width:520px}
form.short label{margin:16px 0 6px}
form.short .hint{margin-top:4px;min-height:0}
details.mate{margin-top:20px;border-top:1px solid var(--line);border-bottom:1px solid var(--line);padding:14px 0}
details.mate[open]{padding-bottom:20px}
details.mate summary{cursor:pointer;font-weight:600;color:var(--blue)}
details.mate summary small{color:var(--soft);font-weight:400}
form.short .go{margin-top:24px;display:flex;align-items:center;gap:14px}
form.short .free{color:var(--soft);font-size:15px}
form.short .school-known{margin:12px 0 0;font-size:15px;color:var(--soft)}
form.short .school-known b{color:var(--ink)}
.linkbtn{background:none;border:0;padding:0 0 0 6px;font:inherit;color:var(--blue);text-decoration:underline;cursor:pointer}
[hidden]{display:none!important}
/* Dark felt look (Dec 25): the title block sits on a full-width felt band */
.feltband{position:relative;margin:-56px 0 32px;padding:56px 0 40px;max-width:none!important;background:#0b2a21;box-shadow:0 0 0 100vmax #0b2a21;clip-path:inset(0 -100vmax)}
.feltband>*{max-width:820px}
.feltband h1{color:#fff}
.feltband p.sub{color:rgba(255,255,255,.86);margin-bottom:0}
.feltband a{color:#fff}
.feltband code{background:rgba(255,255,255,.14);color:#fff}
main.wrap>canvas.trail{z-index:2}
@media(max-width:600px){.feltband{margin-top:-36px;padding-top:36px}}
fieldset{border:0;border-top:2px solid var(--ink);margin:18px 0 0;padding:12px 0 0}legend{font-weight:800;padding-right:8px}
label{display:block;font-weight:600;font-size:15px;margin:12px 0 5px}label small{color:var(--soft);font-weight:400}
input[type=text],input[type=email],input[type=url],input[type=password]{width:100%;font:inherit;padding:11px 12px;border:2px solid var(--line);background:#fff;color:var(--ink)}
input[type=file]{font:inherit;margin:4px 0;max-width:100%}
input:focus{outline:none;border-color:var(--blue)}
.hint{font-size:15px;margin-top:4px;min-height:1.2em}.ok{color:#1d7a3a}.bad{color:var(--red)}
.err{background:#fdeced;border-left:4px solid var(--red);padding:10px 14px;margin:0 0 16px;font-weight:600}
.note{background:#eef4f1;border-left:4px solid var(--blue);padding:10px 14px;margin:0 0 16px}
.btn{display:inline-flex;align-items:center;justify-content:center;min-height:48px;padding:0 22px;border:2px solid var(--ink);border-radius:999px;font:700 17px "Instrument Sans",system-ui,sans-serif;text-decoration:none;background:#fff;color:var(--ink);cursor:pointer;margin:0 8px 10px 0}
.btn.main{background:var(--red);border-color:var(--red);color:#fff}
.btn{transition:background .15s,border-color .15s,color .15s}.btn:hover{border-color:var(--blue);color:var(--blue)}.btn.main:hover{background:#a81f25;border-color:#a81f25;color:#fff}
.token{border:2px solid var(--ink);padding:14px 16px;margin:18px 0 6px;display:flex;gap:12px;align-items:center;justify-content:space-between;flex-wrap:wrap}
.token code{font:700 20px/1.3 ui-monospace,Menlo,Consolas,monospace;word-break:break-all}
code{font-family:ui-monospace,Menlo,Consolas,monospace;background:#f2f4f3;padding:1px 5px}
pre{background:#f2f4f3;padding:10px;overflow:auto;font-size:14px}
.trap{position:absolute;left:-5000px;width:1px;height:1px;overflow:hidden}
.soft{color:var(--soft);font-size:15px}
ul.list{padding-left:20px}ul.list li{margin:6px 0}
.tablewrap{overflow-x:auto}.wrap>.tablewrap{max-width:none}
table{border-collapse:collapse;width:100%;font-size:15px}th,td{padding:9px 8px;border-bottom:1px solid var(--line);text-align:left;white-space:nowrap}
th{font-size:15px;color:var(--soft);font-weight:700;border-bottom:2px solid var(--ink)}
td.n,th.n{text-align:right;font-variant-numeric:tabular-nums}td small{color:var(--soft)}
"""


NAV_KEYS = {"kit": "https://pokerbotleague.com/kit/", "leaderboard": "https://league.pokerbotleague.com/",
            "submit": "https://league.pokerbotleague.com/submit", "status": "https://league.pokerbotleague.com/status",
            "register": "https://league.pokerbotleague.com/register"}


def nav(active: str = "") -> str:
    """The shared nav from the marketing site (same markup and CSS), with the current page marked."""
    out = NAV_HTML
    href = NAV_KEYS.get(active)
    if href:
        out = out.replace(f'href="{href}"', f'href="{href}" aria-current="page"', 1)
    return out


TRAIL_JS = """{
  // A card flipping along its path, drawn again at earlier points as echo frames.
  const cv = document.querySelector("canvas.trail");
  const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
  if (cv && !still) {
    const c = cv.getContext("2d");
    const INK = "#16201b", RED = "#c8262c", BLUE = "#0d5c43";
    let W = 0, H = 0;
    const size = () => {
      const d = Math.min(devicePixelRatio || 1, 2);
      W = cv.clientWidth; H = cv.clientHeight;
      cv.width = Math.round(W * d); cv.height = Math.round(H * d); c.setTransform(d, 0, 0, d, 0, 0);
    };
    const rr = (x, y, w, h, r) => { c.beginPath(); c.moveTo(x + r, y); c.arcTo(x + w, y, x + w, y + h, r); c.arcTo(x + w, y + h, x, y + h, r); c.arcTo(x, y + h, x, y, r); c.arcTo(x, y, x + w, y, r); c.closePath(); };
    let clock = 0, last = 0;
    const draw = dt => {
      clock += dt * (1 + 0.4 * Math.sin(clock * 0.0003));
      c.clearRect(0, 0, W, H);
      const s = H * 0.58, head = (clock / 12000) % 1, n = 18;
      for (let i = n - 1; i >= 0; i--) {
        const u = ((head - i * 0.035) % 1 + 1) % 1, t = u < 0.5 ? u * 2 : 2 - u * 2, m = s * 0.65;
        const x = m + (W - 2 * m) * t, y = H * 0.52 + Math.sin(u * Math.PI * 2) * H * 0.1, rot = u * Math.PI * 4;
        c.save(); c.translate(x, y); c.rotate(rot); c.globalAlpha = i === 0 ? 1 : 0.1 + 0.55 * (1 - i / n) ** 1.5;
        rr(-s * 0.35, -s / 2, s * 0.7, s, s * 0.07); c.fillStyle = "#fff"; c.fill(); c.lineWidth = 1.2; c.strokeStyle = INK; c.stroke();
        rr(-s * 0.29, -s * 0.44, s * 0.58, s * 0.88, s * 0.04); c.fillStyle = i % 2 ? RED : BLUE; c.fill();
        c.restore();
      }
      c.globalAlpha = 1;
    };
    const ro = new ResizeObserver(() => { size(); draw(0); });
    ro.observe(cv); size(); draw(0);
    const loop = t => { if (t - last > 33) { draw(Math.min(t - last, 100)); last = t; } requestAnimationFrame(loop); };
    requestAnimationFrame(loop);
  }
}"""


def render(title: str, inner: str, active: str = "", wide: bool = False, head: str = "") -> str:
    e = html.escape
    # Put the page title (and its intro line) on the felt band.
    m = re.match(r'\s*((?:<span class="season">.*?</span>\s*)?<h1>.*?</h1>(?:\s*<p class="sub">.*?</p>)?)', inner, re.S)
    if m:
        inner = f'<div class="feltband">{m.group(1)}</div>' + inner[m.end():]
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{e(title)} · College Poker Bot League</title>
{head}<link rel="icon" href="{SITE}/favicon.svg?v=2"><link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Instrument+Sans:wght@400;500;600;700&family=Tinos:wght@400;700&display=swap" rel="stylesheet">
<style>{NAV_CSS}
{CSS}</style></head><body>{nav(active)}
<main class="wrap{' wide' if wide else ''}"><canvas class="trail" aria-hidden="true"></canvas>{inner}</main>
<script>{TRAIL_JS}</script>
</body></html>"""


def page(title: str, inner: str, active: str = "", wide: bool = False, status_code: int = 200,
         head: str = "") -> HTMLResponse:
    return HTMLResponse(render(title, inner, active, wide, head), status_code=status_code)
