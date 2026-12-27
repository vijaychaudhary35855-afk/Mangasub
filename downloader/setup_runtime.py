#!/usr/bin/env python3
"""Render build me chalega: Node + PO token provider (bgutil 2.0.2) taiyaar karta hai.
Login/cookie nahi chahiye. Fail ho to bhi app chalegi, sirf YT rok sakta hai."""
import os, subprocess, sys, tarfile, urllib.request, shutil

BASE = os.path.dirname(os.path.abspath(__file__))
NODE_VER = "v22.14.0"
NODE_DIR = os.path.join(BASE, "runtime", "node")

def run(cmd, cwd=None):
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=cwd, check=True)

try:
    node = shutil.which("node")
    if node:
        print("Node pehle se hai:", node)
        os.makedirs(os.path.join(BASE, "runtime"), exist_ok=True)
    else:
        url = f"https://nodejs.org/dist/{NODE_VER}/node-{NODE_VER}-linux-x64.tar.xz"
        tar_path = "/tmp/node.tar.xz"
        print("Node download:", url, flush=True)
        urllib.request.urlretrieve(url, tar_path)
        os.makedirs(os.path.join(BASE, "runtime"), exist_ok=True)
        with tarfile.open(tar_path) as t:
            t.extractall(os.path.join(BASE, "runtime"))
        os.rename(os.path.join(BASE, "runtime", f"node-{NODE_VER}-linux-x64"), NODE_DIR)
        node = os.path.join(NODE_DIR, "bin", "node")
    npm = os.path.join(os.path.dirname(node), "npm")
    npx = os.path.join(os.path.dirname(node), "npx")
    env_path = os.path.dirname(node) + ":" + os.environ.get("PATH", "")

    bg = os.path.join(BASE, "bgutil")
    if not os.path.exists(os.path.join(bg, "server", "build", "main.js")):
        if os.path.exists(bg):
            shutil.rmtree(bg)
        run(["git", "clone", "--single-branch", "--branch", "2.0.2",
             "https://github.com/Brainicism/bgutil-ytdlp-pot-provider.git", bg])
        server = os.path.join(bg, "server")
        subprocess.run([npm, "ci", "--silent"], cwd=server, check=True,
                       env={**os.environ, "PATH": env_path})
        subprocess.run([npx, "tsc"], cwd=server, check=True,
                       env={**os.environ, "PATH": env_path})
    deno_path = os.path.join(BASE, "runtime", "deno")
    if not os.path.exists(deno_path):
        import zipfile
        url = "https://github.com/denoland/deno/releases/latest/download/deno-x86_64-unknown-linux-gnu.zip"
        print("Deno download:", url, flush=True)
        urllib.request.urlretrieve(url, "/tmp/deno.zip")
        os.makedirs(os.path.join(BASE, "runtime"), exist_ok=True)
        with zipfile.ZipFile("/tmp/deno.zip") as z:
            z.extractall(os.path.join(BASE, "runtime"))
        os.chmod(deno_path, 0o755)
    print("PO token provider taiyaar hai")
except Exception as e:
    print("setup_runtime fail (app fir bhi chalegi):", e)
    sys.exit(0)
