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
    return mode if isinstance(mode, str) and mode in DISPLAY_MODES else DEFAULTS["display_mode"]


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
                footer="PAGE 1/1")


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
function text(s,x,y,size,color=white,align="left",width=700,bold=true,mono=false){
  ctx.font=(bold?"bold ":"")+size+"px "+(mono?"Consolas,monospace":'"'+font+'","Yu Gothic UI",sans-serif');
  ctx.textBaseline="middle";
  ctx.fillStyle=color;
  ctx.textAlign=align;
  ctx.fillText(String(s),x,y,width);
  return Math.min(width,ctx.measureText(String(s)).width);
}
// Python round() uses the even integer for a half-way value.
function nearest(v){
  const n=Math.floor(v);
  return v-n===.5 && n%2===0?n:Math.round(v);
}
function notes(s){
  text("TOTAL NOTES",47.5,85.5,11,muted,"center",69);
  text(s.total_notes??"---",47.5,110.5,26,white,"center",69);
  const left=90,width=385,base=143;
  const a=s.density||[],n=a.length;
  if(!n){text("---",left+width/2,103,12,white,"center",width,false);return;}
  ctx.fillStyle="#465264";
  ctx.fillRect(left,base,width,1);
  const peak=Math.max(48,...a),cols=Math.min(n,width),gap=Number(width>=3*cols);
  const dots=v=>v?Math.max(1,nearest(27*v/peak)):0;
  for(let i=0;i<cols;i++){
    let k=Math.floor(i*n/cols);
    for(let j=k+1;j<Math.floor((i+1)*n/cols);j++) if(a[j]>a[k]) k=j;
    const x=left+Math.floor(i*width/cols),w=left+Math.floor((i+1)*width/cols)-x-gap;
    const rows=dots(a[k]),red=dots(s.scratch_density?.[k]);
    for(let r=0;r<rows;r++){
      ctx.fillStyle=r<red?"#FF505A":"#E1FAFF";
      ctx.fillRect(x,base-2-3*r,w,2);
    }
  }
  const b=s.bpm_series||[],top=Math.max(0,...b);
  if(b.length===n && top>Math.min(...b)){
    ctx.beginPath();ctx.lineWidth=2;ctx.strokeStyle="#39E66B";
    b.forEach((v,i)=>ctx.lineTo(left+(i+.5)*width/n,base-79*v/top));
    ctx.stroke();
  }
}
function lanes(s){
  const right=s.play_side==="2P";
  const values=["scratch","k1","k2","k3","k4","k5","k6","k7"].map(k=>s.lane_counts?.[k]);
  const valid=values.every(v=>Number.isInteger(v)&&v>=0);
  for(let side=0;side<2;side++){
    const active=side===Number(right),x=13+side*235;
    box(x+.5,148.5,226,76,0,"#101522",active?accent:"#30394A");
    text("PLAYER 0"+(side+1)+" LANE",x+113.5,233.5,11,active?accent:"#8390A5","center");
    if(!active)continue;
    if(!valid){text("---",x+113.5,186.5,11,white,"center");continue;}
    // Inner LaneGraph: 221 x 73, 20 px above bars, 19 px for key labels.
    const peak=Math.max(1,...values),base=204;
    for(let i=0;i<8;i++){
      const k=right?7-i:i,value=values[k],h=nearest(34*value/peak);
      const cell=x+3+Math.floor(i*221/8),mid=cell+13.5;
      const tint=!k?"#FF727D":k%2?"#D2F7FF":"#529EFF";
      ctx.fillStyle=rgba("rgba(130, 170, 220, 28)");
      ctx.fillRect(cell+3,170,21,34);
      ctx.fillStyle=tint;
      ctx.fillRect(cell+3,base-h,21,h);
      text(value,mid,base-h-9,11,white,"center",27);
      text(k||"S",mid,base+9.5,11,tint,"center",27);
    }
  }
}
const marquee={title:null, start:0, frame:0, last:-Infinity};
function stopTitle(reset=false){
  if(marquee.frame)cancelAnimationFrame(marquee.frame);
  marquee.frame=0;
  if(reset)marquee.title=null;
}
function drawTitle(title){
  const x=129, width=475-x;
  const face='bold 19px "'+font+'","Yu Gothic UI",sans-serif';
  ctx.font=face;
  const length=ctx.measureText(title).width;
  if(title!==marquee.title){
    marquee.title=title;
    marquee.start=performance.now();
  }
  if(length<=width){
    text(title,x,22,19,white,"left",width);
    return;
  }
  const span=length+48, period=1200+span*25;
  // Snapshot only the blank title strip in backing-store pixels.
  const sx=view.width/700, sy=view.height/250;
  const left=Math.floor(x*sx), top=Math.floor(8*sy);
  const bg=ctx.getImageData(left,top,Math.ceil(475*sx)-left,Math.ceil(36*sy)-top);
  function paint(now){
    const phase=Math.max(0,now-marquee.start)%period;
    const offset=Math.max(0,phase-1200)*0.04;
    if(now-marquee.last>=32 && offset!==marquee.offset){
      marquee.last=now;
      marquee.offset=offset;
      ctx.putImageData(bg,left,top);
      ctx.save();
      ctx.beginPath();ctx.rect(x,8,width,28);ctx.clip();
      ctx.font=face;ctx.textAlign="left";ctx.textBaseline="middle";ctx.fillStyle=white;
      ctx.fillText(title,x-offset,22);
      ctx.fillText(title,x-offset+span,22);
      ctx.restore();
    }
    marquee.frame=requestAnimationFrame(paint);
  }
  marquee.last=-Infinity;
  marquee.offset=null;
  paint(performance.now());
}
function draw(s){
  stopTitle(s.mode==="selecting");
  // Map the 700 x 250 Qt card to the 720 x 250 browser source at 2x resolution.
  ctx.setTransform(view.width/700,0,0,view.height/250,0,0);
  ctx.clearRect(0,0,700,250);
  if(!s.visible||s.mode==="hidden")return;
  const t=s.theme||{};
  view.style.opacity=s.opacity??0.92;
  white=t.text_color||"#F0F4FF"; accent=t.accent_color||"#7CC4FF";
  muted=t.muted_color||"#9AA7C0";font=t.font_family||"Segoe UI";
  box(.5,.5,699,249,t.border_radius_px??10,
      rgba(t.bg_rgba||"rgba(16, 18, 26, 225)"),rgba(t.border_rgba||"rgba(90, 180, 255, 190)"));
  box(487,9,200,232,6,"#141D2D");
  text("MUSIC DATA",13,22,12,accent,"left",72);
  box(88,9,38,26,4,t.badge_bg||"#1F6FEB");
  text("SP",107,22,13,t.badge_fg||"#FFFFFF","center",22);
  if(s.mode==="selecting"){
    text("SELECTING...",129,22,17,"#77D9E9","left",148);
    text(s.countdown_text||"",475,22,15,"#77D9E9","right",68,true,true);
  }else drawTitle(s.title||"---");
  const diffWidth=text((s.difficulty||"---")+" ★"+(s.level||"---"),13,48,15,s.diff_color||white,"left",160);
  const versionX=13+diffWidth+10;
  const bpm=s.bpm_text||"BPM  ---";
  ctx.font='bold 13px "'+font+'","Yu Gothic UI",sans-serif';
  const bpmWidth=Math.min(150,ctx.measureText(bpm).width);
  text(s.version||"---",versionX,48,13,muted,"left",475-bpmWidth-10-versionX,false);
  text(bpm,475,48,13,"#71EB99","right",150);
  notes(s);lanes(s);
  if(s.right_panel==="radar" || (!s.right_panel && s.radar)){
    text("NOTES RADAR (EST)",497,27.5,13,accent,"left",180);
    if(s.radar?.no_data) text("NO DATA",587,130,16,muted,"center",180);
    (s.radar?.rows || []).forEach(([key,value,color],i)=>{
      const y=55+i*28;
      text(key,497,y,13,color,"left",100);
      text(value,677,y,15,color,"right",78);
    });
  }else{
  text("CPIデータ",497,27.5,13,accent);
  const colors=["#4CE87A","#4DB8FF","#FF5555","#FFD24D","#E070FF"];
  ["easy","normal","hard","exhard","fc"].forEach((key,i)=>{
    const y=[58,92,125.5,159,193][i],v=s.level===12?s.cpi?.[key]:null;
    text(key.toUpperCase(),497,y,13,colors[i]);
    text(typeof v==="number"?v.toFixed(2):v??"---",677,y,15,colors[i],"right",119);
  });
  }
  const footer=(s.footer||"").match(/PAGE \d+\/\d+$/)?.[0] || "PAGE 1/1";
  text(footer,497,223,12,muted,"left",180,false);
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
  }catch(e){if(typeof stopTitle==="function")stopTitle();invalidate();ctx.clearRect(0,0,720,250);}
  finally{clearTimeout(timer);pending=false;}
}
poll();setInterval(poll,200);
</script></html>""".encode("utf-8")

