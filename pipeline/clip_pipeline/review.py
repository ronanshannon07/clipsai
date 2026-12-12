"""A small page on your own computer to watch, edit and approve clips.

Nothing gets scheduled until you press Approve here."""
import json
import mimetypes
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import post, render

PAGE = """<!doctype html><html><head><meta charset="utf-8"><title>Review clips</title>
<style>
body{font-family:system-ui,sans-serif;background:#111;color:#eee;margin:0;padding:24px}
h1{margin:0 0 4px}.hint{color:#aaa;margin:0 0 24px}
.grid{display:flex;flex-wrap:wrap;gap:24px}
.card{background:#1c1c1c;border-radius:12px;padding:12px;width:300px;border:2px solid #333}
.card.approved{border-color:#2e7d32}.card.rejected{opacity:.45}.card.scheduled{border-color:#1565c0}
video{width:100%;border-radius:8px;background:#000;aspect-ratio:9/16}
label{display:block;font-size:12px;color:#aaa;margin-top:8px}
input,textarea{width:100%;box-sizing:border-box;background:#111;color:#eee;border:1px solid #444;border-radius:6px;padding:6px;font:inherit}
textarea{height:90px}.row{display:flex;gap:8px;margin-top:10px}
button{flex:1;padding:8px;border:0;border-radius:6px;font-weight:600;cursor:pointer}
.ok{background:#2e7d32;color:#fff}.no{background:#555;color:#fff}.save{background:#333;color:#eee}
.meta{font-size:12px;color:#888;margin-top:6px}
</style></head><body>
<h1>Review clips</h1>
<p class="hint">Watch each clip. Fix the hook text or caption if needed, then Approve or Reject.
Changing the hook re-renders the video (takes a few seconds). Close this tab when you're done.</p>
<div class="grid" id="grid"></div>
<script>
async function load(){
  const clips = await (await fetch('/api/clips')).json();
  const grid = document.getElementById('grid'); grid.innerHTML='';
  for (const c of clips){
    const d = document.createElement('div'); d.className='card '+(c.status||'');
    d.innerHTML = `<video controls preload="metadata" src="/video/${c.id}?v=${c.version||0}"></video>
      <label>Hook (big text at the top)</label><input class="hook">
      <label>Post caption (#ad and campaign tags are required)</label><textarea class="cap"></textarea>
      <div class="meta">${c.status||'pending'} · ${Math.round(c.end-c.start)}s · at ${new Date((c.stream_at ?? c.start)*1000).toISOString().substr(11,8)} in the stream · found by ${c.found_by}</div>
      <div class="row"><button class="save">Save</button><button class="no">Reject</button><button class="ok">Approve</button></div>`;
    d.querySelector('.hook').value = c.hook||''; d.querySelector('.cap').value = c.caption||'';
    const send = async (status) => {
      d.style.pointerEvents='none'; d.style.opacity=.6;
      await fetch('/api/clip/'+c.id,{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({status, hook:d.querySelector('.hook').value, caption:d.querySelector('.cap').value})});
      load();
    };
    d.querySelector('.save').onclick=()=>send(null);
    d.querySelector('.ok').onclick=()=>send('approved');
    d.querySelector('.no').onclick=()=>send('rejected');
    if (c.status==='scheduled'||c.status==='exported') d.querySelectorAll('button').forEach(b=>b.disabled=true);
    grid.appendChild(d);
  }
}
load();
</script></body></html>"""


def serve(project, port: int = 8765, open_browser: bool = True):
    lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _json(self, data, code=200):
            body = json.dumps(data).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/":
                body = PAGE.encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif self.path == "/api/clips":
                self._json([c for c in project.load_clips() if c.get("file")])
            elif self.path.startswith("/video/"):
                clip_id = self.path.split("/")[2].split("?")[0]
                clip = next((c for c in project.load_clips() if c["id"] == clip_id), None)
                if not clip or not Path(clip.get("file", "")).exists():
                    return self._json({"error": "not found"}, 404)
                self._send_file(Path(clip["file"]))
            else:
                self._json({"error": "not found"}, 404)

        def _send_file(self, path: Path):
            size = path.stat().st_size
            start, end = 0, size - 1
            header = self.headers.get("Range")
            if header and header.startswith("bytes="):
                first, _, last = header[6:].partition("-")
                start = int(first) if first else 0
                end = int(last) if last else size - 1
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            else:
                self.send_response(200)
            self.send_header("Content-Type", mimetypes.guess_type(path.name)[0] or "video/mp4")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(end - start + 1))
            self.end_headers()
            with open(path, "rb") as f:
                f.seek(start)
                left = end - start + 1
                try:
                    while left > 0:
                        chunk = f.read(min(1 << 16, left))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        left -= len(chunk)
                except ConnectionError:  # browser closed or skipped ahead (Windows: ConnectionAbortedError)
                    pass

        def do_POST(self):
            if not self.path.startswith("/api/clip/"):
                return self._json({"error": "not found"}, 404)
            clip_id = self.path.rsplit("/", 1)[1]
            data = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or "{}")
            with lock:
                clips = project.load_clips()
                clip = next((c for c in clips if c["id"] == clip_id), None)
                if not clip or clip.get("status") in ("scheduled", "exported"):
                    return self._json({"error": "cannot change this clip"}, 400)
                old_default = post.default_caption(clip, project)
                hook = (data.get("hook") or "").strip()
                if hook != clip.get("hook", ""):
                    clip["hook"] = hook
                    render.render(clip, project)
                    clip["version"] = clip.get("version", 0) + 1
                caption = (data.get("caption") or "").strip()
                if not caption or caption == old_default:
                    # Untouched caption follows the new hook.
                    caption = post.default_caption(clip, project)
                clip["caption"] = caption
                if data.get("status") in ("approved", "rejected"):
                    clip["status"] = data["status"]
                project.save_clips(clips)
            self._json(clip)

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{port}/"
    print(f"Review page: {url}  (press Ctrl+C here when you're done)")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
