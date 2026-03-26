# 装修报价助手

一个面向装修从业者的轻量工具：上传客户的 CAD 户型图（DWG/DXF），在浏览器中可视化平面图，点击房间区域，自动生成装修报价。

![截图示意](screenshot.png)

---

## 功能

- **直接读取 DWG / DXF**，无需手动转格式
- **交互式平面图**：缩放、平移，点击区域即可选中
- **一键报价**：根据选中区域的面积、周长，自动计算墙面、地面、顶面工程量与费用
- **复制报价**：格式化报价文本，可直接粘贴发给客户

---

## 环境要求

| 依赖 | 说明 |
|------|------|
| Python 3.8+ | |
| [ezdxf](https://github.com/mozman/ezdxf) | DXF 读写核心库 |
| Flask | Web 框架 |
| ODA File Converter *(可选)* | 读取 DWG 文件所需，[免费下载](https://www.opendesign.com/guestfiles/oda_file_converter) |
| LibreDWG *(可选)* | 开源 DWG 读取库，支持较旧格式 |

> **说明**：只读 DXF 文件时不需要 ODA 或 LibreDWG。

---

## 安装

```bash
# 1. 克隆项目
git clone https://github.com/your-username/cad-quote-tool.git
cd cad-quote-tool

# 2. 安装 Python 依赖
pip install ezdxf flask

# 3. 安装 ODA File Converter（用于读取 DWG）
# 前往 https://www.opendesign.com/guestfiles/oda_file_converter 下载 macOS 版本并安装
# 安装完成后默认路径为：/Applications/ODAFileConverter.app
```

---

## 启动

```bash
python3 app.py
```

浏览器打开 [http://localhost:5001](http://localhost:5001)

---

## 使用方式

1. **上传文件** 或 **输入文件路径**（支持拖拽）
2. 等待平面图加载渲染
3. **点击**平面图上的某个区域
4. 右侧面板填写层高、门窗数量、单价后查看报价
5. 点击**复制报价**，粘贴发给客户

---

## 文件结构

```
cad-quote-tool/
├── app.py          # 全部逻辑：Flask 后端 + 前端 HTML/CSS/JS
└── README.md
```

整个项目只有一个 Python 文件，便于部署和修改。

---

## DWG 支持说明

工具按以下顺序尝试读取 DWG：

1. **LibreDWG**（`dwg2dxf`）：开源，支持 AC1015–AC1027 格式
2. **ODA File Converter**：支持 AutoCAD 2018+（AC1032）等新格式

如遇无法读取的 DWG，优先安装 ODA File Converter。

---

## License

MIT
