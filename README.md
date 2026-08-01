# LandCAD MCP Server

地籍圖處理與土地分割 MCP Server，讓 Claude Code 可以透過自然語言指令完成：

1. **pdf_to_dxf** — 地籍圖 PDF → DXF 轉換
2. **parse_cadastral** — DXF → 地號多邊形提取
3. **subdivide** — 多邊形依比例/面積分割

## 安裝

直接從 GitHub 安裝套件（推薦）：

```bash
pip install git+https://github.com/lawyerjames/landcad-mcp-server.git
```

或先 clone 再以開發模式安裝：

```bash
git clone https://github.com/lawyerjames/landcad-mcp-server.git
cd landcad-mcp-server
pip install -e .
```

## 註冊到 Claude Code

安裝完成後，用 `claude mcp add` 把套件註冊給 Claude Code。
`-- python -m landcad_mcp` 就是直接引用已安裝的 `landcad_mcp` 套件。

```bash
# 只在目前專案可用（預設 local scope）
claude mcp add landcad -- python -m landcad_mcp

# 所有專案都可用（user scope，建議）
claude mcp add landcad -s user -- python -m landcad_mcp
```

確認是否註冊成功：

```bash
claude mcp list
```

註冊後請**重新開啟 Claude Code**（MCP Server 於啟動時載入），即可用自然語言呼叫工具。

### 或用 .mcp.json 引用（隨專案分享）

若希望團隊成員 clone 專案後就能自動取得此 MCP Server，
在專案根目錄放一個 `.mcp.json`，直接引用已安裝的套件：

```json
{
  "mcpServers": {
    "landcad": {
      "command": "python",
      "args": ["-m", "landcad_mcp"]
    }
  }
}
```

Claude Code 開啟該專案時會偵測到此檔並提示啟用。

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
