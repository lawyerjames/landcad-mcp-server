# LandCAD MCP Server

地籍圖處理與土地分割 MCP Server，讓 Claude Code 可以透過自然語言指令完成：

1. **pdf_to_dxf** — 地籍圖 PDF → DXF 轉換
2. **parse_cadastral** — DXF → 地號多邊形提取
3. **subdivide** — 多邊形依比例/面積分割

## 安裝

```bash
cd landcad-mcp-server
pip install -e .
```

## 註冊到 Claude Code

```bash
claude mcp add landcad -- python -m landcad_mcp
```

## 工具說明

### pdf_to_dxf
從網路下載的地籍圖 PDF，提取向量路徑和文字標註，轉成 DXF。
自動偵測比例尺，分類文字為地號、面積、邊長。

### parse_cadastral
讀取 DXF 中的線段，用 polygonize 偵測封閉區域，
將地號文字標籤匹配到對應的多邊形。

### subdivide
將多邊形依等分、指定面積、或比例分割。
使用二分搜尋精確定位分割線。

## 依賴

- Python >= 3.10
- mcp >= 1.0.0
- ezdxf >= 1.0.0
- Shapely >= 2.0.0
- PyMuPDF >= 1.23.0
- numpy >= 1.24.0

## 典型工作流程

```
使用者：幫我把這個地籍圖 PDF 轉成 DXF
Claude：（呼叫 pdf_to_dxf）

使用者：提取地號多邊形
Claude：（呼叫 parse_cadastral）

使用者：把 292 地號依 3:2 分割
Claude：（呼叫 subdivide，mode=by_ratio, ratios=[3,2]）
```
