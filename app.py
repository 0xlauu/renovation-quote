#!/usr/bin/env python3
"""
装修报价助手 v3 — 交互式户型图
运行: python3 app.py  →  http://localhost:5001
"""
import os, sys, math, json, tempfile, shutil
from pathlib import Path
from flask import Flask, request, jsonify, render_template_string

app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 200 * 1024 * 1024
ODA = "/Applications/ODAFileConverter.app/Contents/MacOS/ODAFileConverter"


# ─── CAD loading ──────────────────────────────────────────────────
def load_doc(file_path):
    import ezdxf
    ext = Path(file_path).suffix.lower()
    if ext == '.dxf':
        return ezdxf.readfile(file_path)
    dxf2 = shutil.which("dwg2dxf")
    if dxf2:
        import subprocess, tempfile as tf
        d = tf.mkdtemp()
        subprocess.run([dxf2, file_path, "-o", d + "/"], capture_output=True, timeout=60)
        out = Path(d) / (Path(file_path).stem + ".dxf")
        if out.exists():
            return ezdxf.readfile(str(out))
    if os.path.isfile(ODA):
        ezdxf.options.set("odafc-addon", "unix_exec_path", ODA)
        from ezdxf.addons import odafc
        return odafc.readfile(file_path)
    raise RuntimeError("无法读取 DWG，请确认已安装 LibreDWG 或 ODA File Converter")


# ─── Geometry helpers ─────────────────────────────────────────────
def shoelace(pts):
    n = len(pts)
    return abs(sum(pts[i][0]*pts[(i+1)%n][1]-pts[(i+1)%n][0]*pts[i][1] for i in range(n)))/2

def centroid(pts):
    return sum(p[0] for p in pts)/len(pts), sum(p[1] for p in pts)/len(pts)

def perimeter_len(pts):
    return sum(math.hypot(pts[(i+1)%len(pts)][0]-pts[i][0],
                          pts[(i+1)%len(pts)][1]-pts[i][1]) for i in range(len(pts)))


# ─── Extract floor plan data ──────────────────────────────────────
def extract_floorplan(doc):
    WALL_KW = ["WALL","墙"]
    DOOR_KW = ["DOOR","门"]
    WIN_KW  = ["WINDOW","窗"]

    lines, arcs, texts = [], [], []
    rooms, seen = [], set()
    xs, ys = [], []

    def visit(blk):
        for e in blk:
            try:
                lyr = e.dxf.layer
                lup = lyr.upper()
                is_wall = any(k in lup for k in WALL_KW)
                is_door = any(k in lup for k in DOOR_KW)
                is_win  = any(k in lup for k in WIN_KW)
                is_struct = is_wall or is_door or is_win

                # ── Wall / door lines ──
                if e.dxftype() == "LINE" and is_struct:
                    s, en = e.dxf.start, e.dxf.end
                    t = "door" if is_door else ("win" if is_win else "wall")
                    lines.append({"x1":s.x,"y1":s.y,"x2":en.x,"y2":en.y,"t":t})
                    xs.extend([s.x, en.x]); ys.extend([s.y, en.y])

                elif e.dxftype() == "LWPOLYLINE":
                    pts = [(p[0],p[1]) for p in e.get_points()]
                    if not pts: continue
                    if is_struct:
                        t = "door" if is_door else ("win" if is_win else "wall")
                        segs = list(zip(pts, pts[1:]))
                        if e.closed: segs.append((pts[-1], pts[0]))
                        for (ax,ay),(bx,by) in segs:
                            lines.append({"x1":ax,"y1":ay,"x2":bx,"y2":by,"t":t})
                        xs.extend(p[0] for p in pts); ys.extend(p[1] for p in pts)

                    # ── Closed polyline → potential room ──
                    if e.closed and len(pts) >= 4:
                        a = shoelace(pts)
                        cx, cy = centroid(pts)
                        key = (round(cx,-2), round(cy,-2), round(a,-3))
                        if key not in seen and 1e6 <= a <= 3e8:  # 1㎡–300㎡ in mm²
                            seen.add(key)
                            rooms.append({
                                "pts": [[round(p[0],1),round(p[1],1)] for p in pts],
                                "area": round(a*1e-6, 2),  # mm² → m²
                                "perimeter": round(perimeter_len(pts)*0.001, 2),
                                "cx": round(cx,1), "cy": round(cy,1),
                                "layer": lyr,
                            })

                elif e.dxftype() == "ARC" and (is_door or is_wall):
                    c = e.dxf.center
                    arcs.append({"cx":c.x,"cy":c.y,"r":e.dxf.radius,
                                 "sa":e.dxf.start_angle,"ea":e.dxf.end_angle,
                                 "t":"door"})
                    xs.append(c.x); ys.append(c.y)

                elif e.dxftype() in ("TEXT","MTEXT"):
                    t = (e.dxf.text if e.dxftype()=="TEXT" else e.plain_mtext()).strip()
                    if t and len(t) < 20:
                        p = e.dxf.insert
                        texts.append({"x":p.x,"y":p.y,"t":t})
            except: pass

    visit(doc.modelspace())

    # Label rooms with nearest text
    for r in rooms:
        best, bd = "", 1e9
        for tx in texts:
            d = math.hypot(tx["x"]-r["cx"], tx["y"]-r["cy"])
            if d < bd: bd, best = d, tx["t"]
        r["name"] = best or r["layer"]

    if not xs:
        return None, None

    pad = max((max(xs)-min(xs))*0.02, (max(ys)-min(ys))*0.02, 1000)
    bounds = {
        "xmin": min(xs)-pad, "xmax": max(xs)+pad,
        "ymin": min(ys)-pad, "ymax": max(ys)+pad,
    }
    return {"lines": lines, "arcs": arcs, "rooms": rooms, "bounds": bounds}, bounds


# ─── Flask routes ─────────────────────────────────────────────────
@app.route('/')
def index():
    return render_template_string(HTML)

def _do_analyze(file_path, fname):
    doc = load_doc(file_path)
    data, _ = extract_floorplan(doc)
    if not data:
        return jsonify({"error": "图纸中未找到墙体数据"}), 400
    data["file"] = fname
    return jsonify(data)

@app.route('/analyze', methods=['POST'])
def analyze_upload():
    if 'file' not in request.files:
        return jsonify({'error': '未收到文件'}), 400
    f = request.files['file']
    suf = Path(f.filename).suffix.lower()
    if suf not in ('.dwg', '.dxf'):
        return jsonify({'error': '仅支持 .dwg / .dxf'}), 400
    tmp = tempfile.mktemp(suffix=suf)
    f.save(tmp)
    try:
        return _do_analyze(tmp, f.filename)
    except Exception as e:
        return jsonify({'error': str(e)}), 500
    finally:
        try: os.unlink(tmp)
        except: pass

@app.route('/analyze_path', methods=['POST'])
def analyze_path():
    data = request.json or {}
    path = os.path.expanduser((data.get('path') or '').strip())
    if not path: return jsonify({'error': '路径为空'}), 400
    if not os.path.exists(path): return jsonify({'error': f'文件不存在: {path}'}), 404
    try:
        return _do_analyze(path, os.path.basename(path))
    except Exception as e:
        return jsonify({'error': str(e)}), 500


# ─── HTML ─────────────────────────────────────────────────────────
HTML = r"""<!DOCTYPE html>
<html lang="zh">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>装修报价助手</title>
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="https://fonts.googleapis.com/css2?family=Noto+Serif+SC:wght@300;400;600&family=JetBrains+Mono:wght@300;400;500&family=Noto+Sans+SC:wght@300;400;500&display=swap" rel="stylesheet">
<style>
:root {
  --bg:#0b0d12; --surface:#111318; --card:#161921; --border:#1e2330;
  --gold:#c9a84c; --gold2:#8a6d2a; --text:#e4e2db; --muted:#5a6275;
  --accent:#e07b39; --green:#4db87a; --red:#e05a5a; --blue:#4a8fd4;
  --plan-bg:#0d1520;
}
*,*::before,*::after{box-sizing:border-box;margin:0;padding:0}
html,body{height:100%;overflow:hidden}
body{font-family:'Noto Sans SC',sans-serif;font-weight:300;
     background:var(--bg);color:var(--text);display:flex;flex-direction:column}

/* ── Top bar ── */
.topbar{
  display:flex;align-items:center;gap:14px;
  padding:0 20px;height:52px;
  border-bottom:1px solid var(--border);
  background:var(--surface);flex-shrink:0;
}
.logo{
  width:32px;height:32px;border:1.5px solid var(--gold);
  display:grid;place-items:center;
  font-family:'JetBrains Mono',monospace;font-size:10px;color:var(--gold);
  letter-spacing:.05em;flex-shrink:0
}
.topbar-title{font-family:'Noto Serif SC',serif;font-size:15px;font-weight:600;letter-spacing:.06em}
.topbar-sub{font-size:10px;color:var(--muted);letter-spacing:.12em;margin-top:1px}
.topbar-spacer{flex:1}
.topbar-file{
  font-family:'JetBrains Mono',monospace;font-size:10px;color:var(--muted);
  max-width:320px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;
}

/* ── Main layout ── */
.main{flex:1;display:flex;overflow:hidden}

/* ── Left sidebar ── */
.sidebar{
  width:280px;flex-shrink:0;
  border-right:1px solid var(--border);
  background:var(--surface);
  display:flex;flex-direction:column;overflow-y:auto;
}
.sidebar-section{padding:16px 20px;border-bottom:1px solid var(--border)}
.sec-title{
  font-family:'JetBrains Mono',monospace;font-size:9px;font-weight:500;
  color:var(--gold);letter-spacing:.2em;text-transform:uppercase;margin-bottom:12px;
}
.upload-zone{
  border:1px dashed var(--border);padding:20px 14px;text-align:center;
  cursor:pointer;transition:border-color .2s,background .2s;position:relative;
}
.upload-zone:hover,.upload-zone.drag{border-color:var(--gold);background:rgba(201,168,76,.05)}
.upload-zone input{position:absolute;inset:0;opacity:0;cursor:pointer}
.upload-icon{font-size:22px;margin-bottom:6px;opacity:.5}
.upload-hint{font-size:11px;color:var(--muted);line-height:1.5}
.upload-hint strong{color:var(--gold);font-weight:400}
.upload-fmt{
  font-family:'JetBrains Mono',monospace;font-size:9px;
  color:var(--muted);margin-top:4px;letter-spacing:.1em
}
.fname{margin-top:8px;font-size:10px;color:var(--green);
       font-family:'JetBrains Mono',monospace;word-break:break-all}

.field{margin-bottom:12px}
.field label{
  display:block;font-size:9px;color:var(--muted);letter-spacing:.15em;
  text-transform:uppercase;margin-bottom:4px;
  font-family:'JetBrains Mono',monospace;
}
.field input{
  width:100%;background:var(--card);border:1px solid var(--border);
  color:var(--text);font-family:'JetBrains Mono',monospace;font-size:12px;
  padding:8px 10px;outline:none;transition:border-color .2s;
}
.field input:focus{border-color:var(--gold)}
.field input::placeholder{color:var(--muted)}

.btn{
  width:100%;background:var(--gold);color:#0b0d12;
  border:none;padding:10px;cursor:pointer;
  font-family:'JetBrains Mono',monospace;font-size:10px;font-weight:500;
  letter-spacing:.2em;text-transform:uppercase;
  transition:background .15s;margin-top:2px;
}
.btn:hover{background:#dcba5c}
.btn:disabled{background:var(--gold2);cursor:not-allowed}
.btn-sm{
  background:transparent;border:1px solid var(--border);color:var(--muted);
  padding:6px 10px;font-size:9px;letter-spacing:.1em;cursor:pointer;
  transition:border-color .15s,color .15s;
}
.btn-sm:hover{border-color:var(--gold);color:var(--gold)}

.prog{display:none;margin-top:10px}
.prog.show{display:block}
.prog-bar{height:2px;background:var(--border)}
.prog-fill{height:100%;width:0;background:var(--gold);transition:width .3s;
           animation:pulse 1.4s ease-in-out infinite}
@keyframes pulse{0%,100%{opacity:1}50%{opacity:.35}}
.prog-txt{font-family:'JetBrains Mono',monospace;font-size:9px;color:var(--muted);
          margin-top:5px;letter-spacing:.08em}

/* pricing inputs */
.price-row{display:flex;gap:8px;margin-bottom:8px}
.price-row label{
  font-size:10px;color:var(--muted);flex:1;display:flex;flex-direction:column;gap:3px;
}
.price-row label span{font-size:9px;letter-spacing:.08em}
.price-row input{
  background:var(--card);border:1px solid var(--border);
  color:var(--gold);font-family:'JetBrains Mono',monospace;font-size:12px;
  padding:6px 8px;outline:none;width:100%;transition:border-color .15s
}
.price-row input:focus{border-color:var(--gold)}

/* ── Floor plan canvas ── */
.canvas-wrap{
  flex:1;background:var(--plan-bg);position:relative;overflow:hidden;
  display:flex;flex-direction:column;
}
.canvas-toolbar{
  display:flex;align-items:center;gap:8px;padding:8px 14px;
  border-bottom:1px solid var(--border);background:var(--surface);
  flex-shrink:0;
}
.canvas-toolbar span{font-size:10px;color:var(--muted);letter-spacing:.08em}
.canvas-toolbar .sep{width:1px;height:14px;background:var(--border)}
.zoom-hint{
  font-family:'JetBrains Mono',monospace;font-size:9px;color:var(--muted);
  margin-left:auto;letter-spacing:.05em
}

/* Background blueprint grid */
.canvas-wrap::before{
  content:'';position:absolute;inset:0;
  background-image:
    linear-gradient(rgba(74,144,217,.025) 1px,transparent 1px),
    linear-gradient(90deg,rgba(74,144,217,.025) 1px,transparent 1px);
  background-size:40px 40px;pointer-events:none;z-index:0;
}
#svgContainer{
  flex:1;overflow:hidden;cursor:grab;position:relative;z-index:1;
}
#svgContainer:active{cursor:grabbing}
#planSvg{
  width:100%;height:100%;
  user-select:none;touch-action:none;
}

/* Room polygon overlays */
.room-overlay{
  fill:rgba(74,144,217,.06);stroke:rgba(74,144,217,.2);
  stroke-width:80;cursor:pointer;
  transition:fill .15s,stroke .15s;
}
.room-overlay:hover{fill:rgba(201,168,76,.12);stroke:rgba(201,168,76,.5)}
.room-overlay.selected{fill:rgba(201,168,76,.18);stroke:var(--gold);stroke-width:120}

/* Wall lines */
.wall-line{stroke:#3a7fc4;stroke-width:80;stroke-linecap:round;opacity:.7}
.door-arc{fill:none;stroke:#5a6275;stroke-width:60;stroke-dasharray:300,150;opacity:.6}
.door-line{stroke:#4a6d8a;stroke-width:60;opacity:.5}

/* ── Right quote panel ── */
.quote-panel{
  width:300px;flex-shrink:0;
  border-left:1px solid var(--border);background:var(--surface);
  display:flex;flex-direction:column;
}
.quote-panel.empty .qp-body{
  flex:1;display:flex;flex-direction:column;
  align-items:center;justify-content:center;
  gap:10px;color:var(--muted);text-align:center;padding:20px;
}
.qp-header{
  padding:14px 18px;border-bottom:1px solid var(--border);
}
.qp-header .sec-title{margin-bottom:0}
.qp-body{flex:1;overflow-y:auto;padding:18px}
.qp-room-name{
  font-family:'Noto Serif SC',serif;font-size:18px;font-weight:400;
  margin-bottom:4px;letter-spacing:.03em;
}
.qp-room-layer{
  font-family:'JetBrains Mono',monospace;font-size:9px;color:var(--muted);
  letter-spacing:.1em;margin-bottom:16px;
}
.stat-grid{display:grid;grid-template-columns:1fr 1fr;gap:1px;margin-bottom:16px}
.stat-cell{
  background:var(--card);padding:12px;
}
.stat-label{
  font-family:'JetBrains Mono',monospace;font-size:8px;color:var(--muted);
  letter-spacing:.15em;text-transform:uppercase;margin-bottom:4px
}
.stat-val{
  font-family:'JetBrains Mono',monospace;font-size:16px;font-weight:500;color:var(--text)
}
.stat-val.gold{color:var(--gold)}
.stat-val.accent{color:var(--accent);font-size:20px}

.calc-section{margin-bottom:14px}
.calc-label{
  font-size:10px;color:var(--muted);letter-spacing:.08em;margin-bottom:6px
}
.calc-row{
  display:flex;align-items:center;justify-content:space-between;
  padding:8px 10px;background:var(--card);margin-bottom:1px;
}
.calc-row-label{font-size:11px;color:var(--text)}
.calc-row-val{
  font-family:'JetBrains Mono',monospace;font-size:11px;color:var(--gold)
}
.calc-row-val.accent{color:var(--accent)}
.calc-input-row{
  display:flex;align-items:center;justify-content:space-between;
  padding:6px 10px;background:var(--card);margin-bottom:1px;gap:8px;
}
.calc-input-row span{font-size:10px;color:var(--muted);white-space:nowrap}
.calc-input-row input{
  width:70px;background:transparent;border:none;
  border-bottom:1px solid var(--border);color:var(--text);
  font-family:'JetBrains Mono',monospace;font-size:12px;
  padding:2px 4px;text-align:right;outline:none;transition:border-color .15s
}
.calc-input-row input:focus{border-color:var(--gold)}

.divider{height:1px;background:var(--border);margin:14px 0}

.total-row{
  display:flex;align-items:center;justify-content:space-between;
  padding:12px;background:var(--card);border:1px solid var(--gold2);
  margin-bottom:10px;
}
.total-row-label{font-size:11px;color:var(--muted);letter-spacing:.05em}
.total-row-val{
  font-family:'Noto Serif SC',serif;font-size:22px;color:var(--gold);font-weight:300
}

.empty-icon{font-size:36px;opacity:.3}
.empty-txt{font-size:12px;letter-spacing:.05em}

/* ── Toast ── */
.toast{
  position:fixed;bottom:20px;left:50%;transform:translateX(-50%) translateY(60px);
  background:var(--card);border:1px solid var(--border);
  padding:10px 18px;font-family:'JetBrains Mono',monospace;font-size:10px;
  color:var(--text);letter-spacing:.05em;
  transition:transform .3s ease,opacity .3s;opacity:0;z-index:999;white-space:nowrap;
}
.toast.show{transform:translateX(-50%) translateY(0);opacity:1}
.toast.err{border-color:var(--red);color:var(--red)}
.toast.ok{border-color:var(--green);color:var(--green)}
</style>
</head>
<body>

<!-- Top bar -->
<div class="topbar">
  <div class="logo">CAD</div>
  <div>
    <div class="topbar-title">装修报价助手</div>
    <div class="topbar-sub">RENOVATION QUOTE ASSISTANT</div>
  </div>
  <div class="topbar-spacer"></div>
  <div class="topbar-file" id="topFile">— 未加载图纸 —</div>
</div>

<div class="main">

  <!-- Left sidebar -->
  <div class="sidebar">
    <div class="sidebar-section">
      <div class="sec-title">上传图纸</div>
      <div class="upload-zone" id="dz">
        <input type="file" id="fi" accept=".dwg,.dxf">
        <div class="upload-icon">📐</div>
        <div class="upload-hint"><strong>拖拽或点击上传</strong><br>DWG / DXF 文件</div>
        <div class="fname" id="fname"></div>
      </div>
      <div style="margin-top:10px">
        <div class="field">
          <label>或输入文件路径</label>
          <input id="pathInput" type="text" placeholder="/Users/.../平面图.dwg">
        </div>
      </div>
      <div class="prog" id="prog">
        <div class="prog-bar"><div class="prog-fill" id="pf"></div></div>
        <div class="prog-txt" id="pt">读取中...</div>
      </div>
      <button class="btn" id="analyzeBtn" onclick="doAnalyze()">▶ 分析图纸</button>
    </div>

    <div class="sidebar-section">
      <div class="sec-title">价格设置</div>
      <div class="price-row">
        <label><span>墙面 (元/㎡)</span>
          <input type="number" id="wallPrice" value="160" min="0" step="10" oninput="refreshQuote()">
        </label>
        <label><span>地面 (元/㎡)</span>
          <input type="number" id="floorPrice" value="280" min="0" step="10" oninput="refreshQuote()">
        </label>
      </div>
      <div class="price-row">
        <label><span>默认层高 (m)</span>
          <input type="number" id="defHeight" value="2.8" min="2" max="6" step="0.1" oninput="refreshQuote()">
        </label>
        <label><span>顶面 (元/㎡)</span>
          <input type="number" id="ceilPrice" value="120" min="0" step="10" oninput="refreshQuote()">
        </label>
      </div>
    </div>

    <div class="sidebar-section" style="flex:1">
      <div class="sec-title">使用说明</div>
      <div style="font-size:11px;color:var(--muted);line-height:1.8;letter-spacing:.02em">
        1. 上传 CAD 图纸<br>
        2. 等待图纸渲染完成<br>
        3. 点击图上任意房间<br>
        4. 右侧查看报价详情<br>
        <br>
        <span style="color:var(--gold)">滚轮</span> 缩放 · <span style="color:var(--gold)">拖拽</span> 平移
      </div>
    </div>
  </div>

  <!-- Floor plan canvas -->
  <div class="canvas-wrap">
    <div class="canvas-toolbar">
      <span id="roomCount">— 个区域</span>
      <div class="sep"></div>
      <button class="btn-sm" onclick="fitView()">适应窗口</button>
      <button class="btn-sm" onclick="zoom(1.25)">放大</button>
      <button class="btn-sm" onclick="zoom(0.8)">缩小</button>
      <span class="zoom-hint">鼠标滚轮缩放 · 拖拽平移</span>
    </div>
    <div id="svgContainer">
      <svg id="planSvg" xmlns="http://www.w3.org/2000/svg">
        <g id="planGroup">
          <g id="wallGroup"></g>
          <g id="roomGroup"></g>
          <g id="labelGroup"></g>
        </g>
      </svg>
      <!-- Empty state -->
      <div id="emptyState" style="
        position:absolute;inset:0;display:flex;flex-direction:column;
        align-items:center;justify-content:center;gap:12px;color:var(--muted);
        pointer-events:none;
      ">
        <div style="font-size:48px;opacity:.15">🏗</div>
        <div style="font-size:13px;letter-spacing:.06em">上传 CAD 图纸后在此显示户型图</div>
      </div>
    </div>
  </div>

  <!-- Quote panel -->
  <div class="quote-panel empty" id="quotePanel">
    <div class="qp-header">
      <div class="sec-title">报价详情</div>
    </div>
    <div class="qp-body">
      <div class="empty-icon">🏠</div>
      <div class="empty-txt">点击左侧图纸<br>上的任意空间</div>
    </div>
  </div>

</div><!-- /.main -->

<div class="toast" id="toast"></div>

<script>
let planData = null;
let selectedIdx = -1;
let uploadedFile = null;

// ── Pan/zoom state ──
let vb = {x:0,y:0,w:1,h:1};  // current viewBox
let dragging = false, dragStart = null, vbStart = null;

// ── Drag & drop ──
const dz = document.getElementById('dz');
const fi = document.getElementById('fi');
dz.addEventListener('dragover', e => { e.preventDefault(); dz.classList.add('drag'); });
dz.addEventListener('dragleave', () => dz.classList.remove('drag'));
dz.addEventListener('drop', e => {
  e.preventDefault(); dz.classList.remove('drag');
  if (e.dataTransfer.files[0]) setFile(e.dataTransfer.files[0]);
});
fi.addEventListener('change', () => { if (fi.files[0]) setFile(fi.files[0]); });
function setFile(f) {
  uploadedFile = f;
  document.getElementById('fname').textContent = '✓ ' + f.name;
  document.getElementById('pathInput').value = '';
}
document.getElementById('pathInput').addEventListener('keydown', e => {
  if (e.key === 'Enter') doAnalyze();
});

// ── Analyze ──
async function doAnalyze() {
  const btn = document.getElementById('analyzeBtn');
  const pg = document.getElementById('prog');
  const pf = document.getElementById('pf');
  const pt = document.getElementById('pt');
  btn.disabled = true; pg.classList.add('show');

  const setP = (pct, msg) => { pf.style.width = pct+'%'; pt.textContent = msg; };
  setP(20, '上传中...');
  try {
    let resp;
    const pathVal = document.getElementById('pathInput').value.trim();
    if (uploadedFile) {
      setP(40, '转换格式...');
      const fd = new FormData(); fd.append('file', uploadedFile);
      resp = await fetch('/analyze', { method:'POST', body:fd });
    } else if (pathVal) {
      setP(40, '读取路径...');
      resp = await fetch('/analyze_path', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({path: pathVal})
      });
    } else { toast('请上传文件或输入路径','err'); return; }

    setP(75, '解析几何...');
    const data = await resp.json();
    if (!resp.ok || data.error) throw new Error(data.error || '分析失败');
    setP(100, '渲染图纸...');
    await sleep(200);
    renderPlan(data);
    toast('图纸加载完成，找到 ' + data.rooms.length + ' 个可选区域', 'ok');
  } catch(e) {
    toast('错误: ' + e.message, 'err');
  } finally {
    btn.disabled = false;
    await sleep(500);
    pg.classList.remove('show'); pf.style.width = '0';
  }
}

// ── Render floor plan ──
function renderPlan(data) {
  planData = data;
  selectedIdx = -1;
  document.getElementById('emptyState').style.display = 'none';
  document.getElementById('topFile').textContent = data.file;
  document.getElementById('roomCount').textContent = data.rooms.length + ' 个区域';

  const b = data.bounds;
  vb = {x:b.xmin, y:b.ymin, w:b.xmax-b.xmin, h:b.ymax-b.ymin};

  const wg = document.getElementById('wallGroup');
  const rg = document.getElementById('roomGroup');
  const lg = document.getElementById('labelGroup');
  wg.innerHTML = ''; rg.innerHTML = ''; lg.innerHTML = '';

  // ── Draw walls ──
  const frag = document.createDocumentFragment();
  for (const l of data.lines) {
    const el = document.createElementNS('http://www.w3.org/2000/svg','line');
    el.setAttribute('x1',l.x1); el.setAttribute('y1',-l.y1);
    el.setAttribute('x2',l.x2); el.setAttribute('y2',-l.y2);
    el.setAttribute('class', l.t==='wall' ? 'wall-line' : 'door-line');
    frag.appendChild(el);
  }
  // Door arcs
  for (const a of data.arcs) {
    const path = arcPath(a.cx,-a.cy,a.r,a.sa,a.ea);
    const el = document.createElementNS('http://www.w3.org/2000/svg','path');
    el.setAttribute('d',path); el.setAttribute('class','door-arc');
    frag.appendChild(el);
  }
  wg.appendChild(frag);

  // ── Draw room overlays ──
  const frag2 = document.createDocumentFragment();
  const frag3 = document.createDocumentFragment();
  data.rooms.forEach((r,i) => {
    if (!r.pts || r.pts.length < 3) return;
    const pts = r.pts.map(p => p[0]+','+(-p[1])).join(' ');
    const poly = document.createElementNS('http://www.w3.org/2000/svg','polygon');
    poly.setAttribute('points', pts);
    poly.setAttribute('class', 'room-overlay');
    poly.setAttribute('data-idx', i);
    poly.addEventListener('click', () => selectRoom(i));
    frag2.appendChild(poly);

    // Label
    const txt = document.createElementNS('http://www.w3.org/2000/svg','text');
    txt.setAttribute('x', r.cx); txt.setAttribute('y', -r.cy);
    txt.setAttribute('text-anchor','middle'); txt.setAttribute('dominant-baseline','middle');
    txt.setAttribute('font-size', Math.max(200, vb.h * 0.018));
    txt.setAttribute('fill','rgba(74,144,217,.45)');
    txt.setAttribute('font-family','Noto Sans SC');
    txt.setAttribute('pointer-events','none');
    txt.textContent = r.name.length > 6 ? r.name.slice(0,6)+'…' : r.name;
    frag3.appendChild(txt);
  });
  rg.appendChild(frag2);
  lg.appendChild(frag3);

  fitView();
  resetQuotePanel();
}

function arcPath(cx,cy,r,sa,ea) {
  const toRad = Math.PI/180;
  const sx = cx + r*Math.cos(sa*toRad), sy = cy + r*Math.sin(sa*toRad);
  const ex = cx + r*Math.cos(ea*toRad), ey = cy + r*Math.sin(ea*toRad);
  let dAngle = ea-sa; if(dAngle<0) dAngle+=360;
  const large = dAngle>180 ? 1:0;
  return `M${sx},${sy} A${r},${r} 0 ${large},1 ${ex},${ey}`;
}

// ── Select room ──
function selectRoom(idx) {
  if (!planData) return;
  // Deselect old
  document.querySelectorAll('.room-overlay.selected')
    .forEach(el => el.classList.remove('selected'));
  selectedIdx = idx;
  const polys = document.querySelectorAll('.room-overlay');
  if (polys[idx]) polys[idx].classList.add('selected');
  showQuote(planData.rooms[idx]);
}

// ── Quote panel ──
function showQuote(r) {
  const wp = +document.getElementById('wallPrice').value || 160;
  const fp = +document.getElementById('floorPrice').value || 280;
  const cp = +document.getElementById('ceilPrice').value || 120;
  const h  = +document.getElementById('defHeight').value || 2.8;
  const perim = r.perimeter || Math.sqrt(r.area)*4;

  const wallGross = perim * h;
  const wallNet   = Math.max(0, wallGross - 1.89);  // default 1 door
  const wallCost  = wallNet * wp;
  const floorCost = r.area * fp;
  const ceilCost  = r.area * cp;
  const total     = wallCost + floorCost + ceilCost;

  const qp = document.getElementById('quotePanel');
  qp.classList.remove('empty');
  qp.querySelector('.qp-body').innerHTML = `
    <div class="qp-room-name">${r.name || '未标注区域'}</div>
    <div class="qp-room-layer">${r.layer}</div>

    <div class="stat-grid">
      <div class="stat-cell">
        <div class="stat-label">地面面积</div>
        <div class="stat-val gold">${r.area.toFixed(2)}<span style="font-size:11px;color:var(--muted)"> ㎡</span></div>
      </div>
      <div class="stat-cell">
        <div class="stat-label">墙体周长</div>
        <div class="stat-val">${perim.toFixed(2)}<span style="font-size:11px;color:var(--muted)"> m</span></div>
      </div>
      <div class="stat-cell">
        <div class="stat-label">墙面净面积</div>
        <div class="stat-val">${wallNet.toFixed(1)}<span style="font-size:11px;color:var(--muted)"> ㎡</span></div>
      </div>
      <div class="stat-cell">
        <div class="stat-label">层高</div>
        <div class="stat-val">${h.toFixed(1)}<span style="font-size:11px;color:var(--muted)"> m</span></div>
      </div>
    </div>

    <div class="calc-section">
      <div class="calc-label">报价明细</div>
      <div class="calc-row">
        <span class="calc-row-label">墙面（${wallNet.toFixed(1)}㎡ × ¥${wp}）</span>
        <span class="calc-row-val">¥${Math.round(wallCost).toLocaleString()}</span>
      </div>
      <div class="calc-row">
        <span class="calc-row-label">地面（${r.area.toFixed(1)}㎡ × ¥${fp}）</span>
        <span class="calc-row-val">¥${Math.round(floorCost).toLocaleString()}</span>
      </div>
      <div class="calc-row">
        <span class="calc-row-label">顶面（${r.area.toFixed(1)}㎡ × ¥${cp}）</span>
        <span class="calc-row-val">¥${Math.round(ceilCost).toLocaleString()}</span>
      </div>
    </div>

    <div class="calc-section">
      <div class="calc-label">调整参数</div>
      <div class="calc-input-row">
        <span>层高 (m)</span>
        <input type="number" id="adj_h" value="${h}" min="2" max="6" step="0.1" oninput="refreshQuote()">
      </div>
      <div class="calc-input-row">
        <span>门扣减 (扇)</span>
        <input type="number" id="adj_door" value="1" min="0" max="10" step="1" oninput="refreshQuote()">
      </div>
      <div class="calc-input-row">
        <span>窗扣减 (扇)</span>
        <input type="number" id="adj_win" value="0" min="0" max="10" step="1" oninput="refreshQuote()">
      </div>
    </div>

    <div class="total-row">
      <span class="total-row-label">合计报价</span>
      <span class="total-row-val" id="totalVal">¥${Math.round(total).toLocaleString()}</span>
    </div>

    <button class="btn-sm" style="width:100%;margin-top:4px" onclick="copyQuote()">
      复制报价文字
    </button>
  `;
}

function refreshQuote() {
  if (selectedIdx >= 0 && planData) {
    showQuote(planData.rooms[selectedIdx]);
  }
}

function resetQuotePanel() {
  const qp = document.getElementById('quotePanel');
  qp.classList.add('empty');
  qp.querySelector('.qp-body').innerHTML = `
    <div class="empty-icon">🏠</div>
    <div class="empty-txt">点击左侧图纸<br>上的任意空间</div>
  `;
}

function copyQuote() {
  if (selectedIdx < 0 || !planData) return;
  const r = planData.rooms[selectedIdx];
  const wp = +document.getElementById('wallPrice').value || 160;
  const fp = +document.getElementById('floorPrice').value || 280;
  const cp = +document.getElementById('ceilPrice').value || 120;
  const h  = +(document.getElementById('adj_h')?.value||document.getElementById('defHeight').value);
  const doors = +(document.getElementById('adj_door')?.value||1);
  const wins  = +(document.getElementById('adj_win')?.value||0);
  const perim = r.perimeter || Math.sqrt(r.area)*4;
  const wallNet = Math.max(0, perim*h - doors*1.89 - wins*1.5);
  const total = Math.round(wallNet*wp + r.area*fp + r.area*cp);
  const txt = `【装修报价】${r.name}\n地面：${r.area.toFixed(2)}㎡\n墙面：${wallNet.toFixed(1)}㎡\n顶面：${r.area.toFixed(1)}㎡\n合计：¥${total.toLocaleString()}元（包工包料）`;
  navigator.clipboard.writeText(txt).then(() => toast('已复制到剪贴板','ok'));
}

// ── Pan/zoom ──
const container = document.getElementById('svgContainer');
const svg = document.getElementById('planSvg');
const pg = document.getElementById('planGroup');

function applyVB() {
  svg.setAttribute('viewBox', `${vb.x} ${-vb.y-vb.h} ${vb.w} ${vb.h}`);
}

function fitView() {
  if (!planData) return;
  const b = planData.bounds;
  const cw = container.clientWidth, ch = container.clientHeight;
  const dw = b.xmax-b.xmin, dh = b.ymax-b.ymin;
  const s = Math.min(cw/dw, ch/dh) * 0.92;
  const fw = cw/s, fh = ch/s;
  const mx = (b.xmin+b.xmax)/2, my = (b.ymin+b.ymax)/2;
  vb = {x: mx-fw/2, y: my-fh/2, w: fw, h: fh};
  applyVB();
}
function zoom(factor) {
  const cx = vb.x + vb.w/2, cy = vb.y + vb.h/2;
  vb.w /= factor; vb.h /= factor;
  vb.x = cx - vb.w/2; vb.y = cy - vb.h/2;
  applyVB();
}

container.addEventListener('wheel', e => {
  e.preventDefault();
  const factor = e.deltaY < 0 ? 1.12 : 0.89;
  const rect = container.getBoundingClientRect();
  const mx = (e.clientX-rect.left)/rect.width;
  const my = (e.clientY-rect.top)/rect.height;
  const px = vb.x + mx*vb.w, py = vb.y + (1-my)*vb.h;  // point under cursor
  vb.w /= factor; vb.h /= factor;
  vb.x = px - mx*vb.w; vb.y = py - (1-my)*vb.h;
  applyVB();
}, {passive:false});

container.addEventListener('mousedown', e => {
  if (e.button !== 0) return;
  dragging = true; dragStart = {x:e.clientX,y:e.clientY};
  vbStart = {...vb};
});
window.addEventListener('mousemove', e => {
  if (!dragging) return;
  const rect = container.getBoundingClientRect();
  const dx = -(e.clientX-dragStart.x)/rect.width * vb.w;
  const dy =  (e.clientY-dragStart.y)/rect.height * vb.h;
  vb.x = vbStart.x + dx; vb.y = vbStart.y + dy;
  applyVB();
});
window.addEventListener('mouseup', () => { dragging = false; });

// ── Helpers ──
function toast(msg, type='') {
  const t = document.getElementById('toast');
  t.textContent = msg; t.className = 'toast show ' + type;
  setTimeout(() => t.className = 'toast', 3500);
}
function sleep(ms) { return new Promise(r => setTimeout(r,ms)); }

window.addEventListener('resize', () => { if(planData) fitView(); });
</script>
</body>
</html>"""


if __name__ == '__main__':
    print("=" * 50)
    print("  装修报价助手 v3")
    print("  http://localhost:5001")
    print("=" * 50)
    app.run(debug=False, port=5001, host='127.0.0.1')
