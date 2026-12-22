"""Read-only OBS browser source. Only the GUI thread builds snapshots."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import socket
from threading import Thread

DEFAULTS = {"enabled": False, "port": 18765, "preview_mode": False, "display_mode": "select"}
HIDDEN = b'{"visible":false,"mode":"hidden"}'


DISPLAY_MODES = {"select": "選曲画面中のみ", "play": "プレイ画面中のみ", "both": "選曲＋プレイ画面"}


def display_mode(cfg):
    section = cfg.get("obs")
    mode = section.get("display_mode") if isinstance(section, dict) else None
    return mode if isinstance(mode, str) and mode in DISPLAY_MODES else "select"


def preview_enabled(cfg):
    section = cfg.get("obs")
    return isinstance(section, dict) and section.get("preview_mode") is True


def sample():
    density = [12 + (i*7 % 11) + 5*((i//12)%5) for i in range(84)]
    scratch = [i % 5 for i in range(len(density))]
    keys = sum(density) - sum(scratch)
    lanes = {"scratch": sum(scratch)}
    lanes.update({f"k{i+1}": keys//7 + int(i < keys%7) + (i-3)*18 for i in range(7)})
    return dict(title="SAMPLE  /  位置調整テスト", difficulty="ANOTHER", level=12,
                version="OBS PREVIEW", diff_color="#FF6B6B", bpm_text="BPM  150-180",
                total_notes=sum(density), density=density, scratch_density=scratch,
                bpm_series=[150]*42+[180]*42, lane_counts=lanes,
                cpi=dict(easy=1450, normal=1510, hard=1580, exhard=1640, fc=1720),
                footer="SAMPLE   |   PAGE 1/1")


def options(cfg):
    section = cfg.get("obs")
    if not isinstance(section, dict):
        section = {}
    port = section.get("port", DEFAULTS["port"])
    valid = type(port) is int and 1024 <= port <= 65535
    return section.get("enabled") is True and valid, port if valid else DEFAULTS["port"]


def url(port):
    return f"http://127.0.0.1:{port}/overlay"


class _Loopback(ThreadingHTTPServer):
    allow_reuse_address = False
    request_queue_size = 16
    snapshot = HIDDEN

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        # Avoid HTTPServer's reverse DNS lookup.
        from socketserver import TCPServer
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address


class _Handler(BaseHTTPRequestHandler):
    timeout = 2

    def log_message(self, *args):
        pass

    def do_GET(self):
        if self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}":
            self.send_error(403)
            return
        if self.path == "/state":
            data, kind = self.server.snapshot, "application/json"
        elif self.path == "/overlay":
            data, kind = PAGE, "text/html"
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'")
        self.end_headers()
        try:
            self.wfile.write(data)
        except OSError:
            pass


class Server:
    def __init__(self, port):
        self.http = _Loopback(("127.0.0.1", port), _Handler)
        self.port = self.http.server_port
        self.thread = Thread(target=self.http.serve_forever, args=(.05,), daemon=True)
        try:
            self.thread.start()
        except Exception:
            self.http.server_close()
            raise

    def publish(self, state):
        try:
            self.http.snapshot = json.dumps(state, ensure_ascii=False, allow_nan=False).encode()
        except (TypeError, ValueError):
            self.http.snapshot = HIDDEN

    def close(self):
        self.http.snapshot = HIDDEN
        self.http.shutdown()
        self.http.server_close()
        self.thread.join()


PAGE = r"""<!doctype html>
<html lang="ja"><meta charset="utf-8"><title>INF Chart Overlay</title>
<style>
html,body{margin:0;width:100%;height:100%;background:transparent;overflow:hidden}
canvas{display:block;width:100%;height:100%;object-fit:contain}
</style>
<canvas id="view" width="1440" height="500"></canvas>
<script>
"use strict";
const view=document.getElementById("view"),ctx=view.getContext("2d");
ctx.scale(2,2);
let white="#F0F4FF", accent="#7CC4FF", muted="#9AA7C0", font="Segoe UI";
function rgba(value){
  return value.replace(/,\s*(\d+)\s*\)$/,(_,alpha)=>","+(Number(alpha)/255)+")");
}
function box(x,y,w,h,r,bg,edge){
  ctx.beginPath();
  ctx.roundRect(x,y,w,h,r);
  ctx.fillStyle=bg; ctx.fill();
  if(edge){ctx.strokeStyle=edge;ctx.lineWidth=1;ctx.stroke();}
}
function text(s,x,y,size,color=white,align="left",width=720,mono=false){
  ctx.font="bold "+size+"px "+(mono?"Consolas,monospace":'"'+font+'","Yu Gothic UI",sans-serif');
  ctx.fillStyle=color;ctx.textAlign=align;
  ctx.fillText(String(s),x,y,width);
}
function notes(s){
  text("TOTAL NOTES",60,96,11,muted,"center",94);
  text(s.total_notes??"---",60,125,26,white,"center",94);
  const left=116, width=360, base=148;
  const a=s.density,n=a.length,peak=Math.max(48,...a),cols=Math.min(n,width/2);
  for(let i=0;i<cols;i++){
    let k=Math.floor(i*n/cols);
    for(let j=k+1;j<Math.floor((i+1)*n/cols);j++) if(a[j]>a[k]) k=j;
    const x=left+Math.floor(i*width/cols),w=left+Math.floor((i+1)*width/cols)-x-1;
    const rows=Math.ceil(28*a[k]/peak),red=Math.ceil(28*(s.scratch_density[k]||0)/peak);
    for(let r=0;r<rows;r++){
      ctx.fillStyle=r<red?"#FF505A":"#E1FAFF";
      ctx.fillRect(x,base-2-3*r,w,2);
    }
  }
  const b=s.bpm_series,top=Math.max(0,...b);
  if(b.length===n && top>Math.min(...b)){
    ctx.beginPath();ctx.lineWidth=2;ctx.strokeStyle="#39E66B";
    b.forEach((v,i)=>ctx.lineTo(left+(i+.5)*width/n,base-1-81*v/top));
    ctx.stroke();
  }
}
function lanes(s){
  const right=s.play_side==="2P";
  const names=["scratch","k1","k2","k3","k4","k5","k6","k7"];
  const max=Math.max(1,...names.map(k=>s.lane_counts[k]||0));
  for(let side=0;side<2;side++){
    const active=side===Number(right),x=12+side*236;
    box(x+.5,155.5,227,68,0,"#101522",active?accent:"#30394A");
    text("PLAYER 0"+(side+1)+" LANE",x+114,239,11,active?accent:"#8390A5","center");
    if(!active)continue;
    for(let i=0;i<8;i++){
      const k=right?7-i:i,value=s.lane_counts[names[k]];
      if(value==null)continue;
      const mid=x+16+i*28,h=36*value/max;
      ctx.fillStyle=!k?"#ff727d":k%2?"#d2f7ff":"#529eff";
      ctx.fillRect(mid-10,206-h,20,h);
      text(value,mid,203-h,10,white,"center",26,true);
      text(k||"S",mid,219,10,muted,"center");
    }
  }
}
function draw(s){
  ctx.clearRect(0,0,720,250);
  if(!s.visible||s.mode==="hidden")return;
  const t=s.theme||{};
  view.style.opacity=s.opacity??0.92;
  white=t.text_color||"#F0F4FF"; accent=t.accent_color||"#7CC4FF";
  muted=t.muted_color||"#9AA7C0";font=t.font_family||"Segoe UI";
  box(.5,.5,719,249,t.border_radius_px??10,
      rgba(t.bg_rgba||"rgba(16, 18, 26, 225)"),rgba(t.border_rgba||"rgba(90, 180, 255, 190)"));
  ctx.fillStyle="rgba(124,196,255,.22)";ctx.fillRect(482,13,1,224);
  box(488,8,220,234,6,"#141D2D");
  text("MUSIC DATA",12,26,12,accent,"left",83);
  box(101,10,36,22,4,t.badge_bg||"#1F6FEB");
  text("SP",119,26,13,t.badge_fg||"#FFFFFF","center",30);
  if(s.mode==="selecting"){
    text("SELECTING...",146,27,17,"#77D9E9","left",148);
    text(s.countdown_text,476,26,15,"#77D9E9","right",68,true);
  }else text(s.title||"---",146,27,18,white,"left",330);
  text(s.version||"---",12,52,12,muted,"left",160);
  text((s.difficulty||"---")+" ★"+(s.level||"---"),185,52,14,s.diff_color||white,"left",158);
  text(s.bpm_text,476,52,13,"#71EB99","right",120);
  notes(s);lanes(s);
  text("CPIデータ",500,32,14,accent);
  const colors=["#4CE87A","#4DB8FF","#FF5555","#FFD24D","#E070FF"];
  ["easy","normal","hard","exhard","fc"].forEach((key,i)=>{
    const y=64+i*34,v=s.level===12?s.cpi[key]:null;
    text(key.toUpperCase(),500,y,13,colors[i]);
    text(typeof v==="number"?v.toFixed(2):v??"---",696,y,15,colors[i],"right",114,true);
  });
  text(s.footer||"---   |   PAGE 1/1",500,230,12,muted,"left",196);
}
let pending=false, lastState=null;
function invalidate(){lastState=null;}
document.addEventListener("visibilitychange",invalidate);
window.addEventListener("pageshow",invalidate);
ctx.canvas.addEventListener("contextrestored",invalidate);
async function poll(){
  if(pending)return;
  pending=true;
  const controller=new AbortController(), timer=setTimeout(()=>controller.abort(),800);
  try{
    const r=await fetch("/state",{cache:"no-store",signal:controller.signal});
    if(!r.ok)throw Error();
    const state=await r.json(), key=JSON.stringify(state);
    if(key!==lastState){
      draw(state);
      lastState=key;
    }
  }catch(e){invalidate();ctx.clearRect(0,0,720,250);}
  finally{clearTimeout(timer);pending=false;}
}
poll();setInterval(poll,200);
</script></html>""".encode("utf-8")

