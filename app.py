#!/usr/bin/env python3
"""
装修报价助手 v4 — 高清底图 + 手绘描边方案
运行: python3 app.py  →  http://localhost:5001
"""
import os, math, tempfile, shutil
from pathlib import Path
from flask import Flask, request, jsonify, render_template_string

app = Flask(__name__)
app.config['MAX_CONTENT_LENGTH'] = 200 * 1024 * 1024
ODA = "/Applications/ODAFileConverter.app/Contents/MacOS/ODAFileConverter"


# ─── CAD loading ───────────────────────────────────────────────────
def load_doc(file_path):
    import ezdxf
    ext = Path(file_path).suffix.lower()
    if ext == '.dxf':
        return ezdxf.readfile(file_path)
    dxf2 = shutil.which("dwg2dxf")
    if dxf2:
        import subprocess
        d = tempfile.mkdtemp()
        subprocess.run([dxf2, file_path, "-o", d + "/"], capture_output=True, timeout=60)
        out = Path(d) / (Path(file_path).stem + ".dxf")
        if out.exists():
            return ezdxf.readfile(str(out))
    if os.path.isfile(ODA):
        import ezdxf
        from ezdxf.addons import odafc
        ezdxf.options.set("odafc-addon", "unix_exec_path", ODA)
        return odafc.readfile(file_path)
    raise RuntimeError("无法读取 DWG，请安装 LibreDWG 或 ODA File Converter")


# ─── ACI color table ───────────────────────────────────────────────
_ACI = {
    1:'#e05555', 2:'#ddcc44', 3:'#55bb55', 4:'#44bbbb',
    5:'#5588dd', 6:'#dd55dd', 7:'#cccccc', 8:'#888888', 9:'#aaaaaa',
}
def _aci(n):
    return _ACI.get(n, '#4a8fd4')


# ─── Full geometry extraction ──────────────────────────────────────
def extract_geometry(doc):
    """Extract all visible geometry → SVG-ready elements + snap points + bounds."""
    elements = []   # {t, ...} dicts for each element
    snap_pts = []   # [[x,y], ...] in DXF world coords
    xs, ys = [], []

    def color_of(e):
        try:
            c = e.dxf.color
            if c == 256:
                layer = doc.layers.get(e.dxf.layer)
                if layer: c = layer.dxf.color
            return _aci(c) if 1 <= c <= 9 else '#4a8fd4'
        except:
            return '#4a8fd4'

    def add_world(x, y):
        xs.append(x); ys.append(y)
        snap_pts.append([round(x, 1), round(y, 1)])

    def visit(blk, tx=0.0, ty=0.0, rot=0.0, sx=1.0, sy=1.0):
        cos_r = math.cos(math.radians(rot))
        sin_r = math.sin(math.radians(rot))

        def tr(x, y):
            lx, ly = x * sx, y * sy
            return lx * cos_r - ly * sin_r + tx, lx * sin_r + ly * cos_r + ty

        for e in blk:
            try:
                et = e.dxftype()
                c = color_of(e)

                if et == 'LINE':
                    x1, y1 = tr(e.dxf.start.x, e.dxf.start.y)
                    x2, y2 = tr(e.dxf.end.x, e.dxf.end.y)
                    elements.append({'t':'l',
                        'x1':round(x1,1),'y1':round(y1,1),
                        'x2':round(x2,1),'y2':round(y2,1),'c':c})
                    add_world(x1, y1); add_world(x2, y2)

                elif et == 'LWPOLYLINE':
                    pts = [tr(p[0], p[1]) for p in e.get_points()]
                    if not pts: continue
                    elements.append({'t':'poly',
                        'pts':[[round(p[0],1), round(p[1],1)] for p in pts],
                        'closed': e.closed, 'c':c})
                    for p in pts: add_world(p[0], p[1])

                elif et == 'POLYLINE':
                    verts = list(e.vertices)
                    pts = [tr(v.dxf.location.x, v.dxf.location.y) for v in verts]
                    if not pts: continue
                    closed = bool(e.dxf.flags & 1)
                    elements.append({'t':'poly',
                        'pts':[[round(p[0],1), round(p[1],1)] for p in pts],
                        'closed': closed, 'c':c})
                    for p in pts: add_world(p[0], p[1])

                elif et == 'ARC':
                    ccx, ccy = tr(e.dxf.center.x, e.dxf.center.y)
                    r = e.dxf.radius * max(abs(sx), abs(sy))
                    sa = e.dxf.start_angle + rot
                    ea = e.dxf.end_angle + rot
                    elements.append({'t':'arc',
                        'cx':round(ccx,1),'cy':round(ccy,1),
                        'r':round(r,1),'sa':sa,'ea':ea,'c':c})
                    xs.extend([ccx-r, ccx+r]); ys.extend([ccy-r, ccy+r])

                elif et == 'CIRCLE':
                    ccx, ccy = tr(e.dxf.center.x, e.dxf.center.y)
                    r = e.dxf.radius
                    elements.append({'t':'circle',
                        'cx':round(ccx,1),'cy':round(ccy,1),'r':round(r,1),'c':c})
                    xs.extend([ccx-r, ccx+r]); ys.extend([ccy-r, ccy+r])

                elif et == 'INSERT':
                    ix, iy = tr(e.dxf.insert.x, e.dxf.insert.y)
                    ir   = rot + getattr(e.dxf, 'rotation', 0)
                    isx  = sx  * getattr(e.dxf, 'xscale', 1)
                    isy  = sy  * getattr(e.dxf, 'yscale', 1)
                    try:
                        visit(doc.blocks[e.dxf.name], ix, iy, ir, isx, isy)
                    except:
                        pass

            except:
                pass

    visit(doc.modelspace())

    if not xs:
        return None

    pw = max((max(xs) - min(xs)) * 0.04, 500)
    ph = max((max(ys) - min(ys)) * 0.04, 500)
    bounds = {
        'xmin': min(xs) - pw, 'xmax': max(xs) + pw,
        'ymin': min(ys) - ph, 'ymax': max(ys) + ph,
    }

    # Deduplicate snap points (bucket by 10 world units)
    seen_snap = set()
    deduped = []
    for p in snap_pts:
        k = (round(p[0] / 10) * 10, round(p[1] / 10) * 10)
        if k not in seen_snap:
            seen_snap.add(k)
            deduped.append(p)

    return {'elements': elements, 'snap_pts': deduped, 'bounds': bounds}


# ─── Flask routes ──────────────────────────────────────────────────
@app.route('/')
def index():
    return render_template_string(HTML)

def _do_analyze(file_path, fname):
    doc = load_doc(file_path)
    data = extract_geometry(doc)
    if not data:
        return jsonify({'error': '图纸中未找到几何数据'}), 400
    data['file'] = fname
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


# ─── HTML ──────────────────────────────────────────────────────────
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
  --draw:#c9a84c; --plan-bg:#0d1520;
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
  width:268px;flex-shrink:0;
  border-right:1px solid var(--border);
  background:var(--surface);
  display:flex;flex-direction:column;overflow-y:auto;
}
.sidebar-section{padding:14px 18px;border-bottom:1px solid var(--border)}
.sec-title{
  font-family:'JetBrains Mono',monospace;font-size:9px;font-weight:500;
  color:var(--gold);letter-spacing:.2em;text-transform:uppercase;margin-bottom:10px;
}
.upload-zone{
  border:1px dashed var(--border);padding:16px 12px;text-align:center;
  cursor:pointer;transition:border-color .2s,background .2s;position:relative;
}
.upload-zone:hover,.upload-zone.drag{border-color:var(--gold);background:rgba(201,168,76,.05)}
.upload-zone input{position:absolute;inset:0;opacity:0;cursor:pointer}
.upload-icon{font-size:20px;margin-bottom:5px;opacity:.5}
.upload-hint{font-size:11px;color:var(--muted);line-height:1.5}
.upload-hint strong{color:var(--gold);font-weight:400}
.fname{margin-top:6px;font-size:10px;color:var(--green);
       font-family:'JetBrains Mono',monospace;word-break:break-all}

.field{margin-bottom:10px}
.field label{
  display:block;font-size:9px;color:var(--muted);letter-spacing:.15em;
  text-transform:uppercase;margin-bottom:4px;
  font-family:'JetBrains Mono',monospace;
}
.field input{
  width:100%;background:var(--card);border:1px solid var(--border);
  color:var(--text);font-family:'JetBrains Mono',monospace;font-size:12px;
  padding:7px 9px;outline:none;transition:border-color .2s;
}
.field input:focus{border-color:var(--gold)}
.field input::placeholder{color:var(--muted)}

.btn{
  width:100%;background:var(--gold);color:#0b0d12;
  border:none;padding:9px;cursor:pointer;
  font-family:'JetBrains Mono',monospace;font-size:10px;font-weight:500;
  letter-spacing:.2em;text-transform:uppercase;
  transition:background .15s;margin-top:2px;
}
.btn:hover{background:#dcba5c}
.btn:disabled{background:var(--gold2);cursor:not-allowed}
.btn-outline{
  width:100%;background:transparent;border:1px solid var(--gold);color:var(--gold);
  padding:9px;cursor:pointer;
  font-family:'JetBrains Mono',monospace;font-size:10px;font-weight:500;
  letter-spacing:.15em;text-transform:uppercase;
  transition:background .15s,color .15s;
}
.btn-outline:hover{background:rgba(201,168,76,.12)}
.btn-outline.active{background:var(--gold);color:#0b0d12}
.btn-sm{
  background:transparent;border:1px solid var(--border);color:var(--muted);
  padding:5px 10px;font-size:9px;letter-spacing:.1em;cursor:pointer;
  transition:border-color .15s,color .15s;font-family:'JetBrains Mono',monospace;
}
.btn-sm:hover{border-color:var(--gold);color:var(--gold)}
.btn-sm.danger:hover{border-color:var(--red);color:var(--red)}

.prog{display:none;margin-top:8px}
.prog.show{display:block}
.prog-bar{height:2px;background:var(--border)}
.prog-fill{height:100%;width:0;background:var(--gold);transition:width .3s;
           animation:pulse 1.4s ease-in-out infinite}
@keyframes pulse{0%,100%{opacity:1}50%{opacity:.35}}
.prog-txt{font-family:'JetBrains Mono',monospace;font-size:9px;color:var(--muted);
          margin-top:4px;letter-spacing:.08em}

/* draw controls */
.draw-status{
  display:flex;align-items:center;gap:6px;
  padding:6px 10px;background:var(--card);margin-bottom:8px;
  font-size:10px;color:var(--muted);
}
.draw-dot{width:7px;height:7px;border-radius:50%;background:var(--muted);flex-shrink:0}
.draw-dot.active{background:var(--gold);box-shadow:0 0 6px var(--gold)}
.draw-btns{display:flex;gap:6px;margin-bottom:8px}
.draw-btns .btn-sm{flex:1;text-align:center}

/* saved areas list */
.area-item{
  padding:8px 10px;background:var(--card);border:1px solid transparent;
  margin-bottom:4px;cursor:pointer;transition:border-color .15s;
}
.area-item:hover{border-color:var(--border)}
.area-item.selected{border-color:var(--gold)}
.area-item-name{font-size:11px;color:var(--text);margin-bottom:2px}
.area-item-meta{font-family:'JetBrains Mono',monospace;font-size:9px;color:var(--muted)}

/* pricing inputs */
.price-row{display:flex;gap:8px;margin-bottom:7px}
.price-row label{
  font-size:10px;color:var(--muted);flex:1;display:flex;flex-direction:column;gap:3px;
}
.price-row label span{font-size:9px;letter-spacing:.08em}
.price-row input{
  background:var(--card);border:1px solid var(--border);
  color:var(--gold);font-family:'JetBrains Mono',monospace;font-size:12px;
  padding:5px 7px;outline:none;width:100%;transition:border-color .15s
}
.price-row input:focus{border-color:var(--gold)}

/* ── Floor plan canvas ── */
.canvas-wrap{
  flex:1;background:var(--plan-bg);position:relative;overflow:hidden;
  display:flex;flex-direction:column;
}
.canvas-toolbar{
  display:flex;align-items:center;gap:8px;padding:7px 14px;
  border-bottom:1px solid var(--border);background:var(--surface);
  flex-shrink:0;flex-wrap:wrap;
}
.canvas-toolbar .sep{width:1px;height:14px;background:var(--border)}
.ct-info{font-size:10px;color:var(--muted);letter-spacing:.05em}
.zoom-hint{
  font-family:'JetBrains Mono',monospace;font-size:9px;color:var(--muted);
  margin-left:auto;letter-spacing:.05em
}

/* draw mode banner */
.draw-banner{
  display:none;padding:7px 14px;
  background:rgba(201,168,76,.12);border-bottom:1px solid var(--gold2);
  font-size:11px;color:var(--gold);letter-spacing:.04em;flex-shrink:0;
  display:flex;align-items:center;gap:10px;
}
.draw-banner.hidden{display:none!important}
.banner-pts{
  font-family:'JetBrains Mono',monospace;font-size:10px;
  color:var(--muted);margin-left:auto;
}

/* Blueprint grid */
.canvas-wrap::before{
  content:'';position:absolute;inset:0;
  background-image:
    linear-gradient(rgba(74,144,217,.02) 1px,transparent 1px),
    linear-gradient(90deg,rgba(74,144,217,.02) 1px,transparent 1px);
  background-size:40px 40px;pointer-events:none;z-index:0;
}
#svgContainer{
  flex:1;overflow:hidden;position:relative;z-index:1;
}
#svgContainer.draw-mode{cursor:crosshair}
#svgContainer:not(.draw-mode){cursor:grab}
#svgContainer:not(.draw-mode):active{cursor:grabbing}
#planSvg{width:100%;height:100%;user-select:none;touch-action:none}

/* SVG element styles — applied via JS className */
.geom-line{stroke-linecap:round;stroke-linejoin:round;fill:none;opacity:.85}
.geom-path{fill:none;stroke-linecap:round;stroke-linejoin:round;opacity:.85}

/* Drawing overlay */
.draw-fill{fill:rgba(201,168,76,.12);stroke:none;pointer-events:none}
.draw-stroke{fill:none;stroke:var(--gold);stroke-width:2;
             stroke-linejoin:round;pointer-events:none;
             vector-effect:non-scaling-stroke}
.draw-rubber{fill:none;stroke:var(--gold);stroke-width:1.5;stroke-dasharray:6,4;
             opacity:.7;pointer-events:none;vector-effect:non-scaling-stroke}
.draw-vertex{fill:#0d1520;stroke:var(--gold);stroke-width:1.5;
             pointer-events:none;vector-effect:non-scaling-stroke}
.draw-vertex-first{fill:var(--gold);stroke:var(--gold);pointer-events:none;
                   vector-effect:non-scaling-stroke}
.snap-circle{fill:none;stroke:var(--accent);stroke-width:1.5;
             pointer-events:none;vector-effect:non-scaling-stroke}

/* Saved areas */
.saved-poly{
  fill:rgba(74,144,217,.08);stroke:rgba(74,144,217,.3);
  stroke-linejoin:round;cursor:pointer;
  stroke-width:2;vector-effect:non-scaling-stroke;
  transition:fill .15s,stroke .15s;
}
.saved-poly:hover{fill:rgba(74,144,217,.15);stroke:rgba(74,144,217,.5)}
.saved-poly.selected-area{fill:rgba(201,168,76,.15);stroke:var(--gold)}

/* ── Right quote panel ── */
.quote-panel{
  width:292px;flex-shrink:0;
  border-left:1px solid var(--border);background:var(--surface);
  display:flex;flex-direction:column;
}
.qp-header{padding:14px 16px;border-bottom:1px solid var(--border);flex-shrink:0}
.qp-body{flex:1;overflow-y:auto;padding:16px}
.qp-empty{
  flex:1;display:flex;flex-direction:column;
  align-items:center;justify-content:center;
  gap:10px;color:var(--muted);text-align:center;padding:20px;
}
.empty-icon{font-size:36px;opacity:.25}
.empty-txt{font-size:12px;letter-spacing:.04em;line-height:1.7}
.qp-room-name{
  font-family:'Noto Serif SC',serif;font-size:17px;font-weight:400;
  margin-bottom:4px;letter-spacing:.03em;display:flex;align-items:center;gap:8px;
}
.name-edit{
  background:transparent;border:none;border-bottom:1px solid var(--border);
  color:var(--text);font-family:'Noto Serif SC',serif;font-size:17px;
  outline:none;width:100%;padding:2px 0;
}
.name-edit:focus{border-color:var(--gold)}
.stat-grid{display:grid;grid-template-columns:1fr 1fr;gap:1px;margin-bottom:14px}
.stat-cell{background:var(--card);padding:10px}
.stat-label{font-family:'JetBrains Mono',monospace;font-size:8px;color:var(--muted);
            letter-spacing:.15em;text-transform:uppercase;margin-bottom:3px}
.stat-val{font-family:'JetBrains Mono',monospace;font-size:15px;font-weight:500;color:var(--text)}
.stat-val.gold{color:var(--gold)}

.calc-section{margin-bottom:12px}
.calc-label{font-size:10px;color:var(--muted);letter-spacing:.06em;margin-bottom:5px}
.calc-row{
  display:flex;align-items:center;justify-content:space-between;
  padding:7px 9px;background:var(--card);margin-bottom:1px;
}
.calc-row-label{font-size:10px;color:var(--text)}
.calc-row-val{font-family:'JetBrains Mono',monospace;font-size:10px;color:var(--gold)}
.calc-input-row{
  display:flex;align-items:center;justify-content:space-between;
  padding:5px 9px;background:var(--card);margin-bottom:1px;gap:8px;
}
.calc-input-row span{font-size:10px;color:var(--muted);white-space:nowrap}
.calc-input-row input{
  width:64px;background:transparent;border:none;
  border-bottom:1px solid var(--border);color:var(--text);
  font-family:'JetBrains Mono',monospace;font-size:11px;
  padding:2px 4px;text-align:right;outline:none;transition:border-color .15s
}
.calc-input-row input:focus{border-color:var(--gold)}

.divider{height:1px;background:var(--border);margin:12px 0}
.total-row{
  display:flex;align-items:center;justify-content:space-between;
  padding:11px 12px;background:var(--card);border:1px solid var(--gold2);
  margin-bottom:10px;
}
.total-row-label{font-size:11px;color:var(--muted);letter-spacing:.04em}
.total-row-val{font-family:'Noto Serif SC',serif;font-size:20px;color:var(--gold);font-weight:300}

/* ── Toast ── */
.toast{
  position:fixed;bottom:20px;left:50%;transform:translateX(-50%) translateY(60px);
  background:var(--card);border:1px solid var(--border);
  padding:9px 16px;font-family:'JetBrains Mono',monospace;font-size:10px;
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
    <div class="topbar-sub">RENOVATION QUOTE ASSISTANT · v4</div>
  </div>
  <div class="topbar-spacer"></div>
  <div class="topbar-file" id="topFile">— 未加载图纸 —</div>
</div>

<div class="main">

<!-- Left sidebar -->
<div class="sidebar">

  <!-- Upload -->
  <div class="sidebar-section">
    <div class="sec-title">上传图纸</div>
    <div class="upload-zone" id="dz">
      <input type="file" id="fi" accept=".dwg,.dxf">
      <div class="upload-icon">📐</div>
      <div class="upload-hint"><strong>拖拽或点击上传</strong><br>DWG / DXF</div>
      <div class="fname" id="fname"></div>
    </div>
    <div style="margin-top:8px">
      <div class="field">
        <label>或输入文件路径</label>
        <input id="pathInput" type="text" placeholder="/Users/.../平面图.dxf">
      </div>
    </div>
    <div class="prog" id="prog">
      <div class="prog-bar"><div class="prog-fill" id="pf"></div></div>
      <div class="prog-txt" id="pt">读取中...</div>
    </div>
    <button class="btn" id="analyzeBtn" onclick="doAnalyze()">▶ 分析图纸</button>
  </div>

  <!-- Draw controls -->
  <div class="sidebar-section">
    <div class="sec-title">描边工具</div>
    <div class="draw-status" id="drawStatus">
      <div class="draw-dot" id="drawDot"></div>
      <span id="drawStatusText">待机 — 请先加载图纸</span>
    </div>
    <button class="btn-outline" id="drawBtn" onclick="toggleDrawMode()" disabled>
      ✏ 开始描边
    </button>
    <div class="draw-btns" style="margin-top:6px">
      <button class="btn-sm" id="undoBtn" onclick="undoVertex()" disabled>← 撤销点</button>
      <button class="btn-sm danger" id="clearDrawBtn" onclick="clearDraw()" disabled>✕ 清除</button>
    </div>
    <div id="saveAreaRow" style="display:none;margin-top:4px">
      <input id="areaNameInput" class="field input" type="text" placeholder="区域名称（如：主卧）"
             style="width:100%;background:var(--card);border:1px solid var(--border);
                    color:var(--text);font-family:'Noto Sans SC',sans-serif;font-size:12px;
                    padding:7px 9px;outline:none;margin-bottom:6px"
             onkeydown="if(event.key==='Enter')saveArea()">
      <button class="btn" onclick="saveArea()">✓ 保存此区域</button>
    </div>
  </div>

  <!-- Saved areas -->
  <div class="sidebar-section" id="savedSection" style="display:none">
    <div class="sec-title" style="margin-bottom:6px">已保存区域</div>
    <div id="areaList"></div>
  </div>

  <!-- Prices -->
  <div class="sidebar-section">
    <div class="sec-title">单价设置</div>
    <div class="price-row">
      <label><span>墙面 (元/㎡)</span>
        <input type="number" id="wallPrice" value="160" min="0" step="10" oninput="refreshQuote()">
      </label>
      <label><span>地面 (元/㎡)</span>
        <input type="number" id="floorPrice" value="280" min="0" step="10" oninput="refreshQuote()">
      </label>
    </div>
    <div class="price-row">
      <label><span>层高 (m)</span>
        <input type="number" id="defHeight" value="2.8" min="2" max="6" step="0.1" oninput="refreshQuote()">
      </label>
      <label><span>顶面 (元/㎡)</span>
        <input type="number" id="ceilPrice" value="120" min="0" step="10" oninput="refreshQuote()">
      </label>
    </div>
  </div>

  <!-- Guide -->
  <div class="sidebar-section" style="flex:1">
    <div class="sec-title">使用说明</div>
    <div style="font-size:11px;color:var(--muted);line-height:1.9;letter-spacing:.02em">
      1. 上传 CAD 图纸<br>
      2. 点击 <span style="color:var(--gold)">开始描边</span><br>
      3. 依次点击房间各顶角<br>
      4. <span style="color:var(--gold)">双击</span> 或点击起点闭合<br>
      5. 保存区域，查看报价<br>
      <br>
      <span style="color:var(--gold)">滚轮</span> 缩放 · <span style="color:var(--gold)">拖拽</span> 平移<br>
      <span style="color:var(--gold)">橙圈</span> = 捕捉到端点
    </div>
  </div>
</div>

<!-- Floor plan canvas -->
<div class="canvas-wrap">
  <div class="canvas-toolbar">
    <span class="ct-info" id="elemCount">— 未加载 —</span>
    <div class="sep"></div>
    <button class="btn-sm" onclick="fitView()">适应窗口</button>
    <button class="btn-sm" onclick="zoomBy(1.25)">＋</button>
    <button class="btn-sm" onclick="zoomBy(0.8)">－</button>
    <span class="zoom-hint">滚轮缩放 · 非描边模式下拖拽平移</span>
  </div>
  <div class="draw-banner hidden" id="drawBanner">
    <span>✏ 描边模式</span>
    <span style="color:var(--muted);font-size:10px">点击添加顶点 · 双击或点击起点闭合</span>
    <span class="banner-pts" id="bannerPts">0 个顶点</span>
  </div>
  <div id="svgContainer">
    <svg id="planSvg" xmlns="http://www.w3.org/2000/svg">
      <defs>
        <filter id="glow">
          <feGaussianBlur stdDeviation="2" result="blur"/>
          <feMerge><feMergeNode in="blur"/><feMergeNode in="SourceGraphic"/></feMerge>
        </filter>
      </defs>
      <g id="planGroup">
        <g id="geomGroup"></g>
        <g id="savedGroup"></g>
        <g id="drawGroup">
          <polygon id="drawFill" class="draw-fill" points=""/>
          <polyline id="drawStroke" class="draw-stroke" points=""/>
          <line id="rubberLine" class="draw-rubber"
                x1="0" y1="0" x2="0" y2="0" style="display:none"/>
          <circle id="snapCircle" class="snap-circle" r="12" cx="0" cy="0" style="display:none"/>
          <g id="vertexDots"></g>
        </g>
      </g>
    </svg>
    <!-- Empty state -->
    <div id="emptyState" style="
      position:absolute;inset:0;display:flex;flex-direction:column;
      align-items:center;justify-content:center;gap:12px;color:var(--muted);
      pointer-events:none;
    ">
      <div style="font-size:52px;opacity:.1">🏗</div>
      <div style="font-size:12px;letter-spacing:.08em">上传 CAD 图纸后在此显示</div>
    </div>
  </div>
</div>

<!-- Quote panel -->
<div class="quote-panel" id="quotePanel">
  <div class="qp-header"><div class="sec-title">报价详情</div></div>
  <div class="qp-empty" id="qpEmpty">
    <div class="empty-icon">✏</div>
    <div class="empty-txt">使用描边工具<br>圈定房间区域<br>即可查看报价</div>
  </div>
  <div id="qpContent" style="display:none;padding:16px;overflow-y:auto;flex:1"></div>
</div>

</div><!-- /.main -->
<div class="toast" id="toast"></div>

<script>
// ═══════════════════════════════════════════════════════════
// State
// ═══════════════════════════════════════════════════════════
let planData   = null;
let drawMode   = false;
let drawClosed = false;           // polygon has been closed
let currentPoly = [];             // [{x,y}] in DXF world coords (mm)
let snapPt     = null;            // {x,y} in DXF world coords
let savedAreas = [];              // [{pts,areaSqM,perimM,name}]
let selectedSave = -1;

// ViewBox in DXF world coords
let vb = {x:0, y:0, w:1, h:1};
let panning = false, panStart = null, vbStart = null;

// ═══════════════════════════════════════════════════════════
// DOM refs
// ═══════════════════════════════════════════════════════════
const container    = document.getElementById('svgContainer');
const svg          = document.getElementById('planSvg');
const geomGroup    = document.getElementById('geomGroup');
const savedGroup   = document.getElementById('savedGroup');
const drawFill     = document.getElementById('drawFill');
const drawStroke   = document.getElementById('drawStroke');
const rubberLine   = document.getElementById('rubberLine');
const snapCircle   = document.getElementById('snapCircle');
const vertexDots   = document.getElementById('vertexDots');
const drawBanner   = document.getElementById('drawBanner');
const bannerPts    = document.getElementById('bannerPts');

// ═══════════════════════════════════════════════════════════
// Coordinate helpers
// ═══════════════════════════════════════════════════════════
function applyVB() {
  svg.setAttribute('viewBox', `${vb.x} ${-vb.y-vb.h} ${vb.w} ${vb.h}`);
}

function clientToWorld(cx, cy) {
  const rect = container.getBoundingClientRect();
  const svgX = vb.x + (cx - rect.left) / rect.width  * vb.w;
  const svgY = (-vb.y - vb.h) + (cy - rect.top) / rect.height * vb.h;
  return {x: svgX, y: -svgY};  // SVG y → DXF y (flip)
}

// World (DXF mm) → SVG coordinate attributes
function w2s(wx, wy) { return {x: wx, y: -wy}; }

// ═══════════════════════════════════════════════════════════
// Snap
// ═══════════════════════════════════════════════════════════
function findSnap(wx, wy) {
  if (!planData || !planData.snap_pts || !planData.snap_pts.length) return null;
  const rect = container.getBoundingClientRect();
  const unitsPerPx = vb.w / rect.width;
  const thresh2 = (18 * unitsPerPx) ** 2;
  let best = null, bd2 = thresh2;
  for (const p of planData.snap_pts) {
    const dx = p[0] - wx, dy = p[1] - wy;
    const d2 = dx*dx + dy*dy;
    if (d2 < bd2) { bd2 = d2; best = {x: p[0], y: p[1]}; }
  }
  return best;
}

// ═══════════════════════════════════════════════════════════
// Upload / Analyze
// ═══════════════════════════════════════════════════════════
const dz = document.getElementById('dz');
const fi = document.getElementById('fi');
let uploadedFile = null;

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

async function doAnalyze() {
  const btn = document.getElementById('analyzeBtn');
  const pg  = document.getElementById('prog');
  const pf  = document.getElementById('pf');
  const pt  = document.getElementById('pt');
  btn.disabled = true; pg.classList.add('show');

  const setP = (p, m) => { pf.style.width = p + '%'; pt.textContent = m; };
  setP(20, '上传中...');
  try {
    let resp;
    const pathVal = document.getElementById('pathInput').value.trim();
    if (uploadedFile) {
      setP(40, '转换格式...');
      const fd = new FormData(); fd.append('file', uploadedFile);
      resp = await fetch('/analyze', {method:'POST', body:fd});
    } else if (pathVal) {
      setP(40, '读取路径...');
      resp = await fetch('/analyze_path', {
        method:'POST', headers:{'Content-Type':'application/json'},
        body: JSON.stringify({path: pathVal})
      });
    } else { toast('请上传文件或输入路径', 'err'); return; }

    setP(75, '解析几何...');
    const data = await resp.json();
    if (!resp.ok || data.error) throw new Error(data.error || '分析失败');
    setP(100, '渲染图纸...');
    await sleep(150);
    renderPlan(data);
    toast('图纸加载完成，共 ' + data.elements.length + ' 个几何元素', 'ok');
  } catch(e) {
    toast('错误: ' + e.message, 'err');
  } finally {
    btn.disabled = false;
    await sleep(400); pg.classList.remove('show'); pf.style.width = '0';
  }
}

// ═══════════════════════════════════════════════════════════
// Render floor plan from JSON elements
// ═══════════════════════════════════════════════════════════
function renderPlan(data) {
  planData   = data;
  savedAreas = [];
  selectedSave = -1;
  drawMode   = false;
  drawClosed = false;
  currentPoly = [];
  updateDrawOverlay();

  document.getElementById('emptyState').style.display = 'none';
  document.getElementById('topFile').textContent = data.file;
  document.getElementById('elemCount').textContent = data.elements.length + ' 个元素';

  const b = data.bounds;
  vb = {x: b.xmin, y: b.ymin, w: b.xmax - b.xmin, h: b.ymax - b.ymin};

  geomGroup.innerHTML = '';
  savedGroup.innerHTML = '';
  vertexDots.innerHTML = '';

  const DEG = Math.PI / 180;
  const frag = document.createDocumentFragment();

  // default stroke width: 0.2% of the smaller dimension
  const baseW = Math.min(vb.w, vb.h) * 0.002;

  for (const el of data.elements) {
    let node;
    if (el.t === 'l') {
      node = document.createElementNS('http://www.w3.org/2000/svg', 'line');
      node.setAttribute('x1', el.x1); node.setAttribute('y1', -el.y1);
      node.setAttribute('x2', el.x2); node.setAttribute('y2', -el.y2);
      node.setAttribute('stroke', el.c);
      node.setAttribute('stroke-width', baseW);
      node.setAttribute('class', 'geom-line');

    } else if (el.t === 'poly') {
      const pts = el.pts.map(p => p[0] + ',' + (-p[1])).join(' ');
      node = document.createElementNS('http://www.w3.org/2000/svg',
             el.closed ? 'polygon' : 'polyline');
      node.setAttribute('points', pts);
      node.setAttribute('stroke', el.c);
      node.setAttribute('stroke-width', baseW);
      node.setAttribute('class', 'geom-path');

    } else if (el.t === 'arc') {
      // DXF arc: CCW from sa to ea (Y-up)
      // In SVG (Y-down): same start/end x, negate y; sweep=0 (CCW)
      const sa = el.sa * DEG, ea = el.ea * DEG;
      const sx = el.cx + el.r * Math.cos(sa);
      const sy = -el.cy - el.r * Math.sin(sa);
      const ex = el.cx + el.r * Math.cos(ea);
      const ey = -el.cy - el.r * Math.sin(ea);
      let dAngle = el.ea - el.sa;
      if (dAngle < 0) dAngle += 360;
      const large = dAngle > 180 ? 1 : 0;
      node = document.createElementNS('http://www.w3.org/2000/svg', 'path');
      node.setAttribute('d', `M${sx},${sy} A${el.r},${el.r} 0 ${large},0 ${ex},${ey}`);
      node.setAttribute('stroke', el.c);
      node.setAttribute('stroke-width', baseW);
      node.setAttribute('class', 'geom-path');

    } else if (el.t === 'circle') {
      node = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
      node.setAttribute('cx', el.cx); node.setAttribute('cy', -el.cy);
      node.setAttribute('r', el.r);
      node.setAttribute('stroke', el.c);
      node.setAttribute('stroke-width', baseW);
      node.setAttribute('class', 'geom-path');
    }
    if (node) frag.appendChild(node);
  }
  geomGroup.appendChild(frag);
  fitView();
  resetQuotePanel();
  updateDrawUI();
}

// ═══════════════════════════════════════════════════════════
// Drawing tool
// ═══════════════════════════════════════════════════════════
function toggleDrawMode() {
  if (!planData) return;
  if (drawMode) {
    exitDrawMode();
  } else {
    enterDrawMode();
  }
}

function enterDrawMode() {
  if (!planData) return;
  drawMode = true;
  drawClosed = false;
  currentPoly = [];
  vertexDots.innerHTML = '';
  updateDrawOverlay();
  updateDrawUI();
  container.classList.add('draw-mode');
  drawBanner.classList.remove('hidden');
  document.getElementById('drawBtn').classList.add('active');
  document.getElementById('drawBtn').textContent = '✕ 退出描边';
}

function exitDrawMode() {
  drawMode = false;
  drawClosed = false;
  currentPoly = [];
  updateDrawOverlay();
  updateDrawUI();
  container.classList.remove('draw-mode');
  drawBanner.classList.add('hidden');
  rubberLine.style.display = 'none';
  snapCircle.style.display = 'none';
  const btn = document.getElementById('drawBtn');
  btn.classList.remove('active');
  btn.textContent = '✏ 开始描边';
  document.getElementById('saveAreaRow').style.display = 'none';
}

function addVertex(world) {
  if (!drawMode || drawClosed) return;
  // Check if closing: click near first vertex with >= 3 points
  if (currentPoly.length >= 3) {
    const first = currentPoly[0];
    const rect = container.getBoundingClientRect();
    const pxPerUnit = rect.width / vb.w;
    const dx = (world.x - first.x) * pxPerUnit;
    const dy = (world.y - first.y) * pxPerUnit;
    if (Math.hypot(dx, dy) < 20) {
      closePolygon();
      return;
    }
  }
  currentPoly.push({x: world.x, y: world.y});
  addVertexDot(world, currentPoly.length === 1);
  updateDrawOverlay();
  updateDrawUI();
}

function addVertexDot(world, isFirst) {
  const s = w2s(world.x, world.y);
  const r = Math.min(vb.w, vb.h) * 0.004;
  const c = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
  c.setAttribute('cx', s.x); c.setAttribute('cy', s.y);
  c.setAttribute('r', r);
  c.setAttribute('class', isFirst ? 'draw-vertex-first' : 'draw-vertex');
  vertexDots.appendChild(c);
}

function undoVertex() {
  if (!drawMode || drawClosed) return;
  if (!currentPoly.length) return;
  currentPoly.pop();
  // Remove last vertex dot
  if (vertexDots.lastChild) vertexDots.removeChild(vertexDots.lastChild);
  // Re-color first dot if we still have vertices
  if (currentPoly.length === 0) vertexDots.innerHTML = '';
  updateDrawOverlay();
  updateDrawUI();
}

function clearDraw() {
  currentPoly = [];
  drawClosed = false;
  vertexDots.innerHTML = '';
  updateDrawOverlay();
  if (drawMode) {
    document.getElementById('saveAreaRow').style.display = 'none';
    updateDrawUI();
  }
}

function closePolygon() {
  if (currentPoly.length < 3) { toast('至少需要 3 个顶点', 'err'); return; }
  drawClosed = true;
  rubberLine.style.display = 'none';
  snapCircle.style.display = 'none';
  updateDrawOverlay();

  const areaMm2  = shoelace(currentPoly);
  const perimMm  = perimeter(currentPoly);
  const areaSqM  = areaMm2 * 1e-6;
  const perimM   = perimMm * 1e-3;

  document.getElementById('saveAreaRow').style.display = 'block';
  document.getElementById('areaNameInput').value = '区域 ' + (savedAreas.length + 1);
  document.getElementById('areaNameInput').focus();
  updateDrawUI();
  showQuote({pts: currentPoly, areaSqM, perimM, name: '区域 ' + (savedAreas.length + 1)});
}

function saveArea() {
  if (!drawClosed || currentPoly.length < 3) return;
  const name = document.getElementById('areaNameInput').value.trim() || ('区域 ' + (savedAreas.length + 1));
  const areaSqM = shoelace(currentPoly) * 1e-6;
  const perimM  = perimeter(currentPoly) * 1e-3;
  savedAreas.push({pts: [...currentPoly], areaSqM, perimM, name});

  // Draw saved polygon in savedGroup
  renderSavedPoly(savedAreas.length - 1);
  updateSavedList();
  selectSaved(savedAreas.length - 1);

  document.getElementById('savedSection').style.display = 'block';
  toast('已保存: ' + name, 'ok');
  clearDraw();
  document.getElementById('saveAreaRow').style.display = 'none';
  exitDrawMode();
}

function renderSavedPoly(idx) {
  const area = savedAreas[idx];
  const pts = area.pts.map(p => w2s(p.x, p.y).x + ',' + w2s(p.x, p.y).y).join(' ');
  const poly = document.createElementNS('http://www.w3.org/2000/svg', 'polygon');
  poly.setAttribute('points', pts);
  poly.setAttribute('class', 'saved-poly');
  poly.setAttribute('data-idx', idx);
  poly.addEventListener('click', () => selectSaved(idx));
  savedGroup.appendChild(poly);
}

function selectSaved(idx) {
  selectedSave = idx;
  document.querySelectorAll('.saved-poly').forEach((el, i) => {
    el.classList.toggle('selected-area', i === idx);
  });
  document.querySelectorAll('.area-item').forEach((el, i) => {
    el.classList.toggle('selected', i === idx);
  });
  showQuote(savedAreas[idx]);
}

function updateSavedList() {
  const list = document.getElementById('areaList');
  list.innerHTML = '';
  savedAreas.forEach((a, i) => {
    const div = document.createElement('div');
    div.className = 'area-item' + (i === selectedSave ? ' selected' : '');
    div.innerHTML = `
      <div class="area-item-name">${a.name}</div>
      <div class="area-item-meta">${a.areaSqM.toFixed(2)} ㎡ · 周长 ${a.perimM.toFixed(2)} m</div>`;
    div.addEventListener('click', () => selectSaved(i));
    list.appendChild(div);
  });
}

// ═══════════════════════════════════════════════════════════
// Update draw overlay SVG elements
// ═══════════════════════════════════════════════════════════
function updateDrawOverlay() {
  if (!currentPoly.length) {
    drawFill.setAttribute('points', '');
    drawStroke.setAttribute('points', '');
    return;
  }
  const ptStr = currentPoly.map(p => {
    const s = w2s(p.x, p.y); return s.x + ',' + s.y;
  }).join(' ');
  drawFill.setAttribute('points', ptStr);
  drawStroke.setAttribute('points', ptStr);
  // Update stroke-width based on view scale (vector-effect handles this now)
}

// ═══════════════════════════════════════════════════════════
// Update UI state (buttons, status text)
// ═══════════════════════════════════════════════════════════
function updateDrawUI() {
  const hasPlan  = !!planData;
  const hasVerts = currentPoly.length > 0;
  const btn = document.getElementById('drawBtn');
  const undoBtn = document.getElementById('undoBtn');
  const clearBtn = document.getElementById('clearDrawBtn');
  const statusText = document.getElementById('drawStatusText');
  const dot = document.getElementById('drawDot');

  btn.disabled = !hasPlan;

  if (!hasPlan) {
    statusText.textContent = '待机 — 请先加载图纸';
    dot.classList.remove('active');
  } else if (!drawMode) {
    statusText.textContent = '待机 — 点击"开始描边"';
    dot.classList.remove('active');
    undoBtn.disabled = true;
    clearBtn.disabled = true;
  } else if (drawClosed) {
    statusText.textContent = '✓ 多边形已闭合 — 请保存或清除';
    dot.classList.add('active');
    undoBtn.disabled = true;
    clearBtn.disabled = false;
  } else {
    statusText.textContent = '描边中 (' + currentPoly.length + ' 个顶点)';
    dot.classList.add('active');
    undoBtn.disabled = !hasVerts;
    clearBtn.disabled = !hasVerts;
  }
  bannerPts.textContent = currentPoly.length + ' 个顶点';
}

// ═══════════════════════════════════════════════════════════
// Quote panel
// ═══════════════════════════════════════════════════════════
let _quoteArea = null;

function showQuote(area) {
  _quoteArea = area;
  document.getElementById('qpEmpty').style.display = 'none';
  document.getElementById('qpContent').style.display = 'block';
  _renderQuote();
}

function _renderQuote() {
  if (!_quoteArea) return;
  const a    = _quoteArea;
  const wp   = +document.getElementById('wallPrice').value  || 160;
  const fp   = +document.getElementById('floorPrice').value || 280;
  const cp   = +document.getElementById('ceilPrice').value  || 120;
  const h    = +document.getElementById('defHeight').value  || 2.8;

  const doors = 1, wins = 0;  // defaults; user adjusts below
  const wallGross = a.perimM * h;
  const wallNet   = Math.max(0, wallGross - doors * 1.89 - wins * 1.5);
  const wallCost  = wallNet  * wp;
  const floorCost = a.areaSqM * fp;
  const ceilCost  = a.areaSqM * cp;
  const total     = wallCost + floorCost + ceilCost;

  document.getElementById('qpContent').innerHTML = `
    <div class="qp-room-name">
      <input class="name-edit" value="${a.name}" id="roomNameEdit"
             onchange="updateAreaName(this.value)">
    </div>
    <div style="font-size:9px;color:var(--muted);letter-spacing:.1em;margin-bottom:14px;
         font-family:'JetBrains Mono',monospace">手绘区域</div>

    <div class="stat-grid">
      <div class="stat-cell">
        <div class="stat-label">地面面积</div>
        <div class="stat-val gold">${a.areaSqM.toFixed(2)}<span style="font-size:10px;color:var(--muted)"> ㎡</span></div>
      </div>
      <div class="stat-cell">
        <div class="stat-label">墙体周长</div>
        <div class="stat-val">${a.perimM.toFixed(2)}<span style="font-size:10px;color:var(--muted)"> m</span></div>
      </div>
      <div class="stat-cell">
        <div class="stat-label">墙面净面积</div>
        <div class="stat-val">${wallNet.toFixed(1)}<span style="font-size:10px;color:var(--muted)"> ㎡</span></div>
      </div>
      <div class="stat-cell">
        <div class="stat-label">层高</div>
        <div class="stat-val">${h.toFixed(1)}<span style="font-size:10px;color:var(--muted)"> m</span></div>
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
        <input type="number" id="adj_door" value="${doors}" min="0" max="10" step="1" oninput="refreshQuote()">
      </div>
      <div class="calc-input-row">
        <span>窗扣减 (扇)</span>
        <input type="number" id="adj_win" value="${wins}" min="0" max="10" step="1" oninput="refreshQuote()">
      </div>
    </div>

    <div class="calc-section">
      <div class="calc-label">报价明细</div>
      <div class="calc-row">
        <span class="calc-row-label">墙面 ${wallNet.toFixed(1)}㎡ × ¥${wp}</span>
        <span class="calc-row-val">¥${Math.round(wallCost).toLocaleString()}</span>
      </div>
      <div class="calc-row">
        <span class="calc-row-label">地面 ${a.areaSqM.toFixed(1)}㎡ × ¥${fp}</span>
        <span class="calc-row-val">¥${Math.round(floorCost).toLocaleString()}</span>
      </div>
      <div class="calc-row">
        <span class="calc-row-label">顶面 ${a.areaSqM.toFixed(1)}㎡ × ¥${cp}</span>
        <span class="calc-row-val">¥${Math.round(ceilCost).toLocaleString()}</span>
      </div>
    </div>

    <div class="total-row">
      <span class="total-row-label">合计报价</span>
      <span class="total-row-val" id="totalVal">¥${Math.round(total).toLocaleString()}</span>
    </div>
    <button class="btn-sm" style="width:100%;margin-top:4px" onclick="copyQuote()">复制报价文字</button>
  `;
}

function refreshQuote() {
  if (!_quoteArea) return;
  const h     = +(document.getElementById('adj_h')?.value    || document.getElementById('defHeight').value);
  const doors = +(document.getElementById('adj_door')?.value || 1);
  const wins  = +(document.getElementById('adj_win')?.value  || 0);
  const wp    = +document.getElementById('wallPrice').value  || 160;
  const fp    = +document.getElementById('floorPrice').value || 280;
  const cp    = +document.getElementById('ceilPrice').value  || 120;
  const wallNet   = Math.max(0, _quoteArea.perimM * h - doors * 1.89 - wins * 1.5);
  const total     = Math.round(wallNet * wp + _quoteArea.areaSqM * fp + _quoteArea.areaSqM * cp);
  const el = document.getElementById('totalVal');
  if (el) el.textContent = '¥' + total.toLocaleString();
}

function updateAreaName(name) {
  if (_quoteArea) _quoteArea.name = name;
  if (selectedSave >= 0 && savedAreas[selectedSave]) {
    savedAreas[selectedSave].name = name;
    updateSavedList();
  }
}

function resetQuotePanel() {
  _quoteArea = null;
  selectedSave = -1;
  document.getElementById('qpEmpty').style.display = 'flex';
  document.getElementById('qpContent').style.display = 'none';
}

function copyQuote() {
  if (!_quoteArea) return;
  const h     = +(document.getElementById('adj_h')?.value    || document.getElementById('defHeight').value);
  const doors = +(document.getElementById('adj_door')?.value || 1);
  const wins  = +(document.getElementById('adj_win')?.value  || 0);
  const wp    = +document.getElementById('wallPrice').value  || 160;
  const fp    = +document.getElementById('floorPrice').value || 280;
  const cp    = +document.getElementById('ceilPrice').value  || 120;
  const wallNet = Math.max(0, _quoteArea.perimM * h - doors * 1.89 - wins * 1.5);
  const total   = Math.round(wallNet * wp + _quoteArea.areaSqM * fp + _quoteArea.areaSqM * cp);
  const txt = `【装修报价】${_quoteArea.name}\n地面：${_quoteArea.areaSqM.toFixed(2)}㎡\n墙面：${wallNet.toFixed(1)}㎡\n顶面：${_quoteArea.areaSqM.toFixed(1)}㎡\n合计：¥${total.toLocaleString()}元（包工包料）`;
  navigator.clipboard.writeText(txt).then(() => toast('已复制到剪贴板', 'ok'));
}

// ═══════════════════════════════════════════════════════════
// Geometry calculations (DXF world mm coords)
// ═══════════════════════════════════════════════════════════
function shoelace(pts) {
  const n = pts.length;
  let a = 0;
  for (let i = 0; i < n; i++) {
    const j = (i + 1) % n;
    a += pts[i].x * pts[j].y - pts[j].x * pts[i].y;
  }
  return Math.abs(a) / 2;   // mm²
}
function perimeter(pts) {
  let p = 0;
  for (let i = 0; i < pts.length; i++) {
    const j = (i + 1) % pts.length;
    p += Math.hypot(pts[j].x - pts[i].x, pts[j].y - pts[i].y);
  }
  return p;  // mm
}

// ═══════════════════════════════════════════════════════════
// Pan / Zoom
// ═══════════════════════════════════════════════════════════
function fitView() {
  if (!planData) return;
  const b  = planData.bounds;
  const cw = container.clientWidth, ch = container.clientHeight;
  const dw = b.xmax - b.xmin, dh = b.ymax - b.ymin;
  const s  = Math.min(cw / dw, ch / dh) * 0.92;
  const fw = cw / s, fh = ch / s;
  const mx = (b.xmin + b.xmax) / 2, my = (b.ymin + b.ymax) / 2;
  vb = {x: mx - fw/2, y: my - fh/2, w: fw, h: fh};
  applyVB();
}
function zoomBy(factor) {
  const cx = vb.x + vb.w/2, cy = vb.y + vb.h/2;
  vb.w /= factor; vb.h /= factor;
  vb.x = cx - vb.w/2; vb.y = cy - vb.h/2;
  applyVB();
}

container.addEventListener('wheel', e => {
  e.preventDefault();
  const factor = e.deltaY < 0 ? 1.12 : 0.89;
  const rect = container.getBoundingClientRect();
  const mx = (e.clientX - rect.left) / rect.width;
  const my = (e.clientY - rect.top)  / rect.height;
  const px = vb.x + mx * vb.w;
  const py = vb.y + (1 - my) * vb.h;
  vb.w /= factor; vb.h /= factor;
  vb.x = px - mx * vb.w; vb.y = py - (1 - my) * vb.h;
  applyVB();
}, {passive: false});

container.addEventListener('mousedown', e => {
  if (drawMode) return;
  if (e.button !== 0) return;
  panning = true;
  panStart = {x: e.clientX, y: e.clientY};
  vbStart  = {...vb};
});
window.addEventListener('mousemove', e => {
  if (panning && !drawMode) {
    const rect = container.getBoundingClientRect();
    const dx = -(e.clientX - panStart.x) / rect.width  * vb.w;
    const dy =  (e.clientY - panStart.y) / rect.height * vb.h;
    vb.x = vbStart.x + dx; vb.y = vbStart.y + dy;
    applyVB();
  }
  if (drawMode && !drawClosed && planData) {
    const world = clientToWorld(e.clientX, e.clientY);
    snapPt = findSnap(world.x, world.y);
    const target = snapPt || world;
    const s = w2s(target.x, target.y);

    // Update snap indicator
    if (snapPt) {
      snapCircle.setAttribute('cx', s.x);
      snapCircle.setAttribute('cy', s.y);
      const r = Math.min(vb.w, vb.h) * 0.005;
      snapCircle.setAttribute('r', r);
      snapCircle.style.display = 'block';
    } else {
      snapCircle.style.display = 'none';
    }

    // Update rubber-band line
    if (currentPoly.length > 0) {
      const last = w2s(currentPoly[currentPoly.length-1].x, currentPoly[currentPoly.length-1].y);
      rubberLine.setAttribute('x1', last.x); rubberLine.setAttribute('y1', last.y);
      rubberLine.setAttribute('x2', s.x);    rubberLine.setAttribute('y2', s.y);
      rubberLine.style.display = 'block';
    }
  }
});
window.addEventListener('mouseup', () => { panning = false; });

// Click: add vertex (draw mode)
container.addEventListener('click', e => {
  if (!drawMode || !planData || drawClosed) return;
  e.stopPropagation();
  const world = clientToWorld(e.clientX, e.clientY);
  const target = snapPt || world;
  addVertex(target);
});

// Double-click: close polygon (draw mode)
container.addEventListener('dblclick', e => {
  if (!drawMode || drawClosed) return;
  e.stopPropagation();
  // Remove the extra vertex added by the second click
  if (currentPoly.length > 3) {
    currentPoly.pop();
    if (vertexDots.lastChild) vertexDots.removeChild(vertexDots.lastChild);
    updateDrawOverlay();
  }
  if (currentPoly.length >= 3) closePolygon();
});

// ═══════════════════════════════════════════════════════════
// Helpers
// ═══════════════════════════════════════════════════════════
function toast(msg, type = '') {
  const t = document.getElementById('toast');
  t.textContent = msg; t.className = 'toast show ' + type;
  setTimeout(() => t.className = 'toast', 3500);
}
function sleep(ms) { return new Promise(r => setTimeout(r, ms)); }
window.addEventListener('resize', () => { if (planData) fitView(); });
</script>
</body>
</html>"""


if __name__ == '__main__':
    print("=" * 50)
    print("  装修报价助手 v4")
    print("  http://localhost:5001")
    print("=" * 50)
    app.run(debug=False, port=5001, host='127.0.0.1')
