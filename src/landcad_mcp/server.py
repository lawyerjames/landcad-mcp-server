"""
LandCAD MCP Server

提供三個工具：
1. pdf_to_dxf — 地籍圖 PDF 轉 DXF
2. parse_cadastral — DXF 提取地號多邊形
3. subdivide — 多邊形依比例/面積分割
"""
import json
import os
import tempfile
from mcp.server.fastmcp import FastMCP

from landcad_mcp.core.pdf_converter import (
    validate_pdf,
    pdf_to_dxf as _pdf_to_dxf,
)
from landcad_mcp.core.geometry import (
    parse_cadastral_dxf,
    subdivide_polygon,
)

mcp = FastMCP(
    "landcad",
    instructions="地籍圖處理與土地分割工具 — PDF→DXF 轉換、地號多邊形提取、比例面積分割",
)


@mcp.tool()
def pdf_to_dxf(
    pdf_path: str,
    dxf_path: str | None = None,
    layer_prefix: str = "PDF",
    classify_text: bool = True,
) -> str:
    """將地籍圖 PDF 轉換為 DXF 格式。

    從地政事務所網站下載的地籍圖 PDF，提取向量路徑（線段、曲線）和文字標註，
    轉成可編輯的 DXF 檔案。自動偵測比例尺並分類文字（地號、面積、邊長）。

    Args:
        pdf_path: 來源 PDF 檔案的絕對路徑
        dxf_path: 輸出 DXF 檔案路徑（預設為同目錄同檔名.dxf）
        layer_prefix: DXF 圖層前綴（預設 PDF）
        classify_text: 是否自動分類地籍文字（地號/面積/邊長）

    Returns:
        JSON 格式的轉換統計（線段數、文字數、比例尺等）
    """
    pdf_path = os.path.abspath(pdf_path)

    validation = validate_pdf(pdf_path)
    if not validation["valid"]:
        return json.dumps({"error": validation["message"]}, ensure_ascii=False)

    if dxf_path is None:
        base = os.path.splitext(pdf_path)[0]
        dxf_path = base + ".dxf"
    dxf_path = os.path.abspath(dxf_path)

    os.makedirs(os.path.dirname(dxf_path), exist_ok=True)

    options = {
        "layer_prefix": layer_prefix,
        "classify_text": classify_text,
    }

    stats = _pdf_to_dxf(pdf_path, dxf_path, options)
    stats["output_path"] = dxf_path

    return json.dumps(stats, ensure_ascii=False, default=str)


@mcp.tool()
def parse_cadastral(dxf_path: str) -> str:
    """從 DXF 檔案中提取地號多邊形。

    讀取 DXF 中的線段和文字，自動偵測封閉區域（polygonize），
    並將地號標籤匹配到包含該文字位置的多邊形。
    通常搭配 pdf_to_dxf 使用：先轉 PDF→DXF，再用此工具提取地號。

    Args:
        dxf_path: DXF 檔案的絕對路徑

    Returns:
        JSON 格式：lots（地號→多邊形）、all_regions（所有封閉區域）、stats（統計）
    """
    dxf_path = os.path.abspath(dxf_path)
    if not os.path.exists(dxf_path):
        return json.dumps({"error": f"檔案不存在：{dxf_path}"}, ensure_ascii=False)

    result = parse_cadastral_dxf(dxf_path)
    return json.dumps(result, ensure_ascii=False, default=str)


@mcp.tool()
def subdivide(
    coordinates: list[list[float]],
    mode: str = "equal",
    count: int = 2,
    areas: list[float] | None = None,
    ratios: list[float] | None = None,
    angle: float | None = None,
) -> str:
    """依比例或面積分割多邊形。

    支援三種模式：
    - equal: 等面積分割為 count 筆
    - by_area: 指定每筆面積（最後一筆為剩餘）
    - by_ratio: 依比例分割（如 [3, 2] = 3:2）

    使用二分搜尋找到精確的分割線位置，分割線方向可自動偵測或手動指定。

    Args:
        coordinates: 多邊形頂點座標 [[x1,y1], [x2,y2], ...]（至少3點）
        mode: 分割模式 "equal" | "by_area" | "by_ratio"
        count: 等分筆數（mode=equal 時使用，預設 2）
        areas: 面積列表（mode=by_area），單位與座標系一致
        ratios: 比例列表（mode=by_ratio），如 [3, 2, 1]
        angle: 分割線方向角度（度），None=自動偵測最短邊法線方向

    Returns:
        JSON 格式：lines（分割線）、regions（分割後各區）、angle（角度）、total_area（總面積）
    """
    if not coordinates or len(coordinates) < 3:
        return json.dumps({"error": "多邊形至少需要 3 個頂點"}, ensure_ascii=False)

    try:
        result = subdivide_polygon(
            coordinates=coordinates,
            mode=mode,
            count=count,
            areas=areas,
            ratios=ratios,
            angle=angle,
        )
        return json.dumps(result, ensure_ascii=False, default=str)
    except ValueError as e:
        return json.dumps({"error": str(e)}, ensure_ascii=False)


def main():
    mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
