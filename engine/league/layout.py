"""One page shell for every page on the league server, with the same top navigation as
pokerbotleague.com: logo (home), Starter kit & rules, Leaderboard, Sign up, Upload, My bot, Discord.
Colors and font match the marketing site (white, ink #0e1a40, red #d7262e, blue #1e47c9, Inter Tight)."""
from __future__ import annotations

import html

from fastapi.responses import HTMLResponse

SITE = "https://pokerbotleague.com"
DISCORD = "https://discord.gg/2YMnwurePp"

NAV_CSS = """
block into the page's <head> (or its stylesheet) and the <nav> right after <body>.
  Mark the current page by adding aria-current="page" to its link (the home link for the leaderboard
  page is fine to leave unmarked). All hrefs are absolute so the same markup works on both domains.
  Class names start with pbl- so they don't clash with page styles. No JavaScript needed.
-->
<style>
.pbl-nav{position:sticky;top:0;z-index:50;display:flex;align-items:center;justify-content:space-between;gap:16px;
  padding:8px max(5vw,16px);background:rgba(255,255,255,.96);-webkit-backdrop-filter:blur(6px);backdrop-filter:blur(6px);
  border-bottom:2px solid #d7262e;box-shadow:0 2px 0 #fff,0 4px 0 #1e47c9;
  font-family:"Inter Tight",system-ui,-apple-system,"Segoe UI",sans-serif;line-height:1.2}
.pbl-nav a{text-decoration:none}
.pbl-home{display:flex;align-items:center;gap:8px;color:#0e1a40;font-weight:800;font-size:16px;letter-spacing:-.01em;white-space:nowrap}
.pbl-home img{width:24px;height:24px;display:block}
.pbl-links{display:flex;align-items:center;gap:2px;overflow-x:auto;scrollbar-width:none;-webkit-overflow-scrolling:touch}
.pbl-links::-webkit-scrollbar{display:none}
.pbl-links a{padding:8px 10px;color:#0e1a40;font-weight:600;font-size:15px;white-space:nowrap;border-radius:4px}
.pbl-links a:hover{background:#eef2fb}
.pbl-links a[aria-current="page"]{color:#1e47c9;box-shadow:inset 0 -2px 0 #1e47c9;border-radius:0}
.pbl-links a.pbl-cta{background:#d7262e;color:#fff;margin-left:6px;border-radius:0}
.pbl-links a.pbl-cta:hover{background:#b81f26}
.pbl-short{display:none}
@media (max-width:760px){
  .pbl-nav{flex-wrap:wrap;gap:2px 12px;padding:8px 12px 6px}
  .pbl-links{width:100%;margin:0 -4px}
  .pbl-links a{padding:8px 8px;font-size:14px}
  .pbl-long{display:none}.pbl-short{display:inline}
}
"""

NAV_HTML = """<nav class="pbl-nav" aria-label="College Poker Bot League">
  <a class="pbl-home" href="https://pokerbotleague.com/"><img src="https://pokerbotleague.com/favicon.svg" alt="" width="24" height="24"><span>College Poker Bot League</span></a>
  <div class="pbl-links">
    <a href="https://pokerbotleague.com/kit/"><span class="pbl-long">Starter kit &amp; rules</span><span class="pbl-short">Kit &amp; rules</span></a>
    <a href="https://league.pokerbotleague.com/">Leaderboard</a>
    <a href="https://league.pokerbotleague.com/submit">Upload</a>
    <a href="https://league.pokerbotleague.com/status">My bot</a>
    <a href="https://discord.gg/2YMnwurePp" target="_blank" rel="noopener">Discord</a>
    <a class="pbl-cta" href="https://league.pokerbotleague.com/register">Sign up</a>
  </div>
</nav>"""

CSS = """
:root{--ink:#0e1a40;--soft:#5a6380;--line:#dfe2ea;--red:#d7262e;--blue:#1e47c9}
*{box-sizing:border-box}body{margin:0;background:#fff;color:var(--ink);font:17px/1.55 "Inter Tight",system-ui,sans-serif}
.wrap{max-width:640px;margin:34px auto 0;padding:0 20px 60px}.wrap.wide{max-width:1080px}
h1{font-size:clamp(30px,5vw,42px);line-height:1.05;letter-spacing:-0.02em;margin:0 0 8px}
h2{font-size:22px;margin:28px 0 8px}
a{color:var(--blue)}
.season{display:inline-block;background:var(--blue);color:#fff;font-weight:700;font-size:14px;padding:4px 9px;margin-bottom:14px}
p.sub{color:var(--soft);margin:0 0 22px}
fieldset{border:0;border-top:2px solid var(--ink);margin:22px 0 0;padding:14px 0 0}legend{font-weight:800;padding-right:8px}
label{display:block;font-weight:600;font-size:15px;margin:14px 0 5px}label small{color:var(--soft);font-weight:400}
input[type=text],input[type=email],input[type=url],input[type=password]{width:100%;font:inherit;padding:11px 12px;border:2px solid var(--line);background:#fff;color:var(--ink)}
input[type=file]{font:inherit;margin:4px 0}
input:focus{outline:none;border-color:var(--blue)}
.hint{font-size:14px;margin-top:4px;min-height:1.2em}.ok{color:#1d7a3a}.bad{color:var(--red)}
.err{background:#fdeced;border-left:4px solid var(--red);padding:10px 14px;margin:0 0 16px;font-weight:600}
.note{background:#eef2fc;border-left:4px solid var(--blue);padding:10px 14px;margin:0 0 16px}
.btn{display:inline-flex;align-items:center;justify-content:center;min-height:48px;padding:0 22px;border:2px solid var(--ink);font:700 16px "Inter Tight",system-ui,sans-serif;text-decoration:none;background:#fff;color:var(--ink);cursor:pointer;margin:0 8px 10px 0}
.btn.main{background:var(--red);border-color:var(--red);color:#fff}
.token{border:2px solid var(--ink);padding:14px 16px;margin:18px 0 6px;display:flex;gap:12px;align-items:center;justify-content:space-between;flex-wrap:wrap}
.token code{font:700 19px/1.3 ui-monospace,Menlo,Consolas,monospace;word-break:break-all}
code{font-family:ui-monospace,Menlo,Consolas,monospace;background:#f3f4f8;padding:1px 5px}
pre{background:#f3f4f8;padding:10px;overflow:auto;font-size:13px}
.trap{position:absolute;left:-5000px;width:1px;height:1px;overflow:hidden}
.soft{color:var(--soft);font-size:15px}
ul.list{padding-left:20px}ul.list li{margin:6px 0}
.tablewrap{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:15px}th,td{padding:9px 8px;border-bottom:1px solid var(--line);text-align:left;white-space:nowrap}
th{font-size:13px;color:var(--soft);font-weight:700;border-bottom:2px solid var(--ink)}
td.n,th.n{text-align:right;font-variant-numeric:tabular-nums}td small{color:var(--soft)}
footer.pf{max-width:1080px;margin:40px auto 0;padding:16px 20px 30px;border-top:4px solid var(--blue);color:var(--soft);font-size:14px}
footer.pf a{font-weight:600}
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


def render(title: str, inner: str, active: str = "", wide: bool = False) -> str:
    e = html.escape
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{e(title)} · College Poker Bot League</title>
<link rel="icon" href="{SITE}/favicon.svg"><link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Inter+Tight:wght@400;600;700;800&display=swap" rel="stylesheet">
<style>{NAV_CSS}
{CSS}</style></head><body>{nav(active)}
<main class="wrap{' wide' if wide else ''}">{inner}</main>
<footer class="pf"><a href="{SITE}">pokerbotleague.com</a> · <a href="{SITE}/kit/">Starter kit &amp; rules</a> · <a href="{DISCORD}">Discord</a> · <a href="/lost-token">Lost your token?</a></footer>
</body></html>"""


def page(title: str, inner: str, active: str = "", wide: bool = False, status_code: int = 200) -> HTMLResponse:
    return HTMLResponse(render(title, inner, active, wide), status_code=status_code)
