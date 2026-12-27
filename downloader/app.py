#!/usr/bin/env python3
"""Kua Downloader - YT + Insta link, title upar, quality chun kar Video / Audio only download.
YouTube bot-rok ka hal: PO token provider (bgutil) saath chalaya jata hai, login/cookie nahi."""
import os, tempfile, subprocess, json, urllib.request, urllib.parse, threading, time
from flask import Flask, request, jsonify, send_file, render_template_string

BASE = os.path.dirname(os.path.abspath(__file__))
app = Flask(__name__)
YTDLP = os.path.join(BASE, "venv", "bin", "yt-dlp")
if not os.path.exists(YTDLP):
    YTDLP = "yt-dlp"

def find_node():
    for p in [os.path.join(BASE, "runtime", "node", "bin", "node"), "/usr/bin/node", "/usr/local/bin/node"]:
        if os.path.exists(p):
            return p
    from shutil import which
    return which("node")

NODE = find_node()
FFMPEG = None
try:
    import imageio_ffmpeg
    FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
except Exception:
    from shutil import which
    FFMPEG = which("ffmpeg")

_pot_started = False
def ensure_pot():
    """PO token server (bgutil) background me chalao, agar taiyaar hai to."""
    global _pot_started
    if _pot_started:
        return
    _pot_started = True
    main_js = os.path.join(BASE, "bgutil", "server", "build", "main.js")
    if not NODE or not os.path.exists(main_js):
        print("PO token server nahi mila, bina uske chalega", flush=True)
        return
    try:
        urllib.request.urlopen("http://127.0.0.1:4416/ping", timeout=2)
        return
    except Exception:
        pass
    try:
        subprocess.Popen([NODE, main_js, "--port", "4416"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(30):
            try:
                urllib.request.urlopen("http://127.0.0.1:4416/ping", timeout=2)
                print("PO token server chal gaya", flush=True)
                return
            except Exception:
                time.sleep(1)
    except Exception as e:
        print("PO token server start fail:", e, flush=True)

threading.Thread(target=ensure_pot, daemon=True).start()

def base_args():
    args = []
    deno = os.path.join(BASE, "runtime", "deno")
    if os.path.exists(deno):
        args += ["--js-runtimes", f"deno:{deno}"]
    if FFMPEG:
        args += ["--ffmpeg-location", FFMPEG]
    return args

PAGE = """<!DOCTYPE html>
<html lang="hi"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Kua Downloader</title>
<style>
body{font-family:system-ui,sans-serif;background:#111;color:#eee;margin:0;padding:20px;text-align:center}
h1{color:#ffb300} input{width:92%;max-width:560px;padding:14px;font-size:16px;border-radius:10px;border:1px solid #444;background:#222;color:#fff}
button{padding:14px 22px;font-size:16px;border:0;border-radius:10px;margin:8px;cursor:pointer;font-weight:700}
#check{background:#ffb300;color:#111}.vid{background:#e53935;color:#fff}.aud{background:#43a047;color:#fff}
.q{background:#3949ab;color:#fff;padding:12px 18px}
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
<div id="qbtns"></div>
<div id="btns" style="display:none">
<button class="aud" onclick="dl('audio')">Audio Only Download</button>
</div>
<script>
let cur='';
async function check(){
  cur=document.getElementById('url').value.trim();
  if(!cur){alert('Pehle link dalo bhai');return;}
  document.getElementById('msg').textContent='Title dhoondh raha hoon...';
  document.getElementById('qbtns').innerHTML='';
  let r=await fetch('/api/info?url='+encodeURIComponent(cur));
  let d=await r.json();
  if(d.error){document.getElementById('msg').textContent=d.error;return;}
  document.getElementById('msg').textContent=d.note||'Quality chuno bhai:';
  document.getElementById('title').textContent=d.title;
  if(d.thumbnail){let t=document.getElementById('thumb');t.src=d.thumbnail;t.style.display='block';}
  let qs=d.qualities&&d.qualities.length?d.qualities:[720,480,360];
  let html='';
  qs.forEach(function(q){html+='<button class="q" onclick="dlq('+q+')">'+q+'p Video</button>';});
  document.getElementById('qbtns').innerHTML=html;
  document.getElementById('btns').style.display='block';
}
function dlq(q){
  document.getElementById('msg').textContent=q+'p download ban raha hai, ruko... badi quality me time lagega';
  window.location='/api/download?kind=video&q='+q+'&url='+encodeURIComponent(cur);
}
function dl(kind){
  document.getElementById('msg').textContent='Download ban raha hai, ruko...';
  window.location='/api/download?kind='+kind+'&url='+encodeURIComponent(cur);
}
</script></body></html>"""

# mweb + PO token pehle, fir baaki client
CLIENTS = [None, "mweb", "android_vr", "tv_embedded"]
def is_yt(url):
    return "youtube" in url or "youtu.be" in url

def run_info(url):
    last = "Link nahi chala"
    clients = CLIENTS if is_yt(url) else [None]
    for c in clients:
        cmd = [YTDLP] + base_args()
        if c:
            cmd += ["--extractor-args", f"youtube:player_client={c}"]
        cmd += ["--dump-single-json", "--no-playlist", url]
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
        if p.returncode == 0:
            return json.loads(p.stdout)
        last = p.stderr.strip().splitlines()[-1] if p.stderr.strip() else last
        print("info fail", c, last[:250], flush=True)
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
        heights = sorted({f.get("height") for f in d.get("formats", []) if f.get("height")}, reverse=True)
        qualities = [q for q in [1080, 720, 480, 360, 240, 144] if any(h >= q for h in heights)]
        return jsonify(title=title or "Title nahi mila",
                       thumbnail=d.get("thumbnail"),
                       duration=d.get("duration"),
                       uploader=d.get("uploader"),
                       qualities=qualities)
    except Exception as e:
        if is_yt(url):
            try:
                q = urllib.parse.quote(url, safe="")
                with urllib.request.urlopen(f"https://www.youtube.com/oembed?url={q}&format=json", timeout=15) as r:
                    d = json.loads(r.read().decode())
                return jsonify(title=d.get("title") or "Title nahi mila", thumbnail=d.get("thumbnail_url"),
                               duration=None, uploader=d.get("author_name"), qualities=[720, 480, 360],
                               note="Title mila, quality chuno — download try karo")
            except Exception:
                pass
        return jsonify(error="Title nahi mila: " + str(e)[:200]), 500

@app.route("/api/download")
def download():
    url = request.args.get("url", "").strip()
    kind = request.args.get("kind", "video")
    q = request.args.get("q", "720")
    if not q.isdigit():
        q = "720"
    if not url.startswith("http"):
        return "Sahi link dalo bhai", 400
    ensure_pot()
    tmp = tempfile.mkdtemp()
    out = os.path.join(tmp, "%(title).80s.%(ext)s")
    if kind == "audio":
        fmt = "ba[ext=m4a]/ba/b"
    else:
        fmt = (f"bv*[height<={q}][ext=mp4]+ba[ext=m4a]/bv*[height<={q}]+ba/"
               f"b[height<={q}][ext=mp4]/b[height<={q}]/b")
    p = None
    clients = CLIENTS if is_yt(url) else [None]
    for c in clients:
        cmd = [YTDLP] + base_args()
        if c:
            cmd += ["--extractor-args", f"youtube:player_client={c}"]
        cmd += ["--no-playlist", "-f", fmt, "--merge-output-format", "mp4", "-o", out, url]
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
        print("dl", c, p.returncode, (p.stderr.strip().splitlines() or [""])[-1][:250], flush=True)
        if p.returncode == 0:
            break
    files = [os.path.join(tmp, f) for f in os.listdir(tmp) if not f.endswith(".part")]
    if p is None or p.returncode != 0 or not files:
        err = p.stderr.strip().splitlines()[-1] if p and p.stderr.strip() else "galti"
        if "Sign in to confirm" in err:
            return ("YouTube ne server ko bot bol kar rok diya hai bhai. "
                    "Ye link Loki ko bhej do, wo download karke de dega. "
                    "Instagram download yahin chalega."), 500
        return "Download nahi hua: " + err, 500
    f = max(files, key=os.path.getsize)
    return send_file(f, as_attachment=True, download_name=os.path.basename(f))

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "8080")))
