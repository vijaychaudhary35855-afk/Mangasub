#!/usr/bin/env python3
"""Kua Downloader - YT + Insta link, title upar, Video / Audio only download."""
import os, re, tempfile, subprocess, json, urllib.request, urllib.parse
from flask import Flask, request, jsonify, send_file, render_template_string

app = Flask(__name__)
YTDLP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "venv", "bin", "yt-dlp")
if not os.path.exists(YTDLP):
    YTDLP = "yt-dlp"
EXTRA = ["--extractor-args", "youtube:player_client=android,ios,tv,web"]

PAGE = """<!DOCTYPE html>
<html lang="hi"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Kua Downloader</title>
<style>
body{font-family:system-ui,sans-serif;background:#111;color:#eee;margin:0;padding:20px;text-align:center}
h1{color:#ffb300} input{width:92%;max-width:560px;padding:14px;font-size:16px;border-radius:10px;border:1px solid #444;background:#222;color:#fff}
button{padding:14px 22px;font-size:16px;border:0;border-radius:10px;margin:8px;cursor:pointer;font-weight:700}
#check{background:#ffb300;color:#111}.vid{background:#e53935;color:#fff}.aud{background:#43a047;color:#fff}
#title{font-size:20px;font-weight:800;margin:18px auto;max-width:640px;line-height:1.4}
#thumb{max-width:340px;width:90%;border-radius:12px}
#msg{color:#ffcc80;min-height:24px}
</style></head><body>
<h1>Kua Downloader</h1>
<p>YouTube ya Instagram ka link dalo</p>
<input id="url" placeholder="Link yahan paste karo">
<br><button id="check" onclick="check()">Title Dekho</button>
<div id="msg"></div>
<div id="title"></div>
<img id="thumb" style="display:none">
<div id="btns" style="display:none">
<button class="vid" onclick="dl('video')">Video Download</button>
<button class="aud" onclick="dl('audio')">Audio Only Download</button>
</div>
<script>
let cur='';
async function check(){
  cur=document.getElementById('url').value.trim();
  if(!cur){alert('Pehle link dalo bhai');return;}
  document.getElementById('msg').textContent='Title dhoondh raha hoon...';
  let r=await fetch('/api/info?url='+encodeURIComponent(cur));
  let d=await r.json();
  if(d.error){document.getElementById('msg').textContent=d.error;return;}
  document.getElementById('msg').textContent='';
  document.getElementById('title').textContent=d.title;
  if(d.thumbnail){let t=document.getElementById('thumb');t.src=d.thumbnail;t.style.display='block';}
  document.getElementById('btns').style.display='block';
}
function dl(kind){
  document.getElementById('msg').textContent='Download ban raha hai, ruko...';
  window.location='/api/download?kind='+kind+'&url='+encodeURIComponent(cur);
}
</script></body></html>"""

CLIENTS = ["android_vr", "tv_embedded", "mediaconnect", "ios", "android", "tv", "web_safari", "mweb"]
def run_info(url):
    last = "Link nahi chala"
    for c in CLIENTS:
        p = subprocess.run([YTDLP, "--extractor-args", f"youtube:player_client={c}", "--impersonate", "chrome", "--dump-single-json", "--no-playlist", url],
                           capture_output=True, text=True, timeout=60)
        if p.returncode == 0:
            return json.loads(p.stdout)
        last = p.stderr.strip().splitlines()[-1] if p.stderr.strip() else last
        if "youtube" not in url and "youtu.be" not in url:
            break
    raise RuntimeError(last)

@app.route("/")
def home():
    return render_template_string(PAGE)

@app.route("/api/info")
def info():
    url = request.args.get("url", "").strip()
    if not url.startswith("http"):
        return jsonify(error="Sahi link dalo bhai"), 400
    try:
        d = run_info(url)
        title = d.get("title") or ""
        if title.lower().startswith("video by") and d.get("description"):
            title = d["description"].strip().splitlines()[0][:120]
        return jsonify(title=title or "Title nahi mila",
                       thumbnail=d.get("thumbnail"),
                       duration=d.get("duration"),
                       uploader=d.get("uploader"))
    except Exception as e:
        if "youtube" in url or "youtu.be" in url:
            try:
                q = urllib.parse.quote(url, safe="")
                with urllib.request.urlopen(f"https://www.youtube.com/oembed?url={q}&format=json", timeout=15) as r:
                    d = json.loads(r.read().decode())
                return jsonify(title=d.get("title") or "Title nahi mila", thumbnail=d.get("thumbnail_url"),
                               duration=None, uploader=d.get("author_name"),
                               note="YouTube cloud par download rok sakta hai, try karke dekho")
            except Exception:
                pass
        return jsonify(error="Title nahi mila: " + str(e)[:200]), 500

@app.route("/api/download")
def download():
    url = request.args.get("url", "").strip()
    kind = request.args.get("kind", "video")
    if not url.startswith("http"):
        return "Sahi link dalo bhai", 400
    tmp = tempfile.mkdtemp()
    out = os.path.join(tmp, "%(title).80s.%(ext)s")
    if kind == "audio":
        cmd = [YTDLP] + EXTRA + ["--no-playlist", "-f", "ba[ext=m4a]/ba/b", "-o", out, url]
    else:
        cmd = [YTDLP] + EXTRA + ["--no-playlist", "-f", "b[ext=mp4]/b", "-o", out, url]
    p = None
    for c in CLIENTS:
        cmd2 = [cmd[0], "--extractor-args", f"youtube:player_client={c}"] + cmd[3:]
        p = subprocess.run(cmd2, capture_output=True, text=True, timeout=600)
        if p.returncode == 0:
            break
        if "youtube" not in url and "youtu.be" not in url:
            break
    files = [os.path.join(tmp, f) for f in os.listdir(tmp)]
    if p.returncode != 0 or not files:
        return "Download nahi hua: " + (p.stderr.strip().splitlines()[-1] if p.stderr.strip() else "galti"), 500
    f = max(files, key=os.path.getsize)
    return send_file(f, as_attachment=True, download_name=os.path.basename(f))

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "8080")))
