"""
地籍幾何運算模組

- 從 DXF 提取地號多邊形（polygonize + 文字標籤匹配）
- 自動分割多邊形（等分 / 依面積 / 依比例）
- 平行線分割
"""
import math
import logging
from collections import Counter, defaultdict
from typing import List, Dict, Optional

import ezdxf
from shapely.geometry import (
    Polygon, LineString, Point, MultiPolygon, MultiPoint,
)
from shapely.ops import polygonize, unary_union, split, snap, nearest_points
from shapely import STRtree

logger = logging.getLogger(__name__)

M2_PER_PING = 3.305785


def parse_cadastral_dxf(dxf_path: str) -> Dict:
    """
    從 DXF 檔案中提取地號多邊形。

    1. 讀取所有 LINE / LWPOLYLINE 實體為線段
    2. 讀取 TEXT 實體中的地號標籤
    3. polygonize 偵測封閉區域
    4. 將地號文字匹配到包含它的多邊形

    Returns:
        {
            "lots": {地號: {"coordinates": [...], "area": m², ...}},
            "all_regions": [所有封閉區域],
            "unmatched_regions": [沒匹配到地號的區域],
            "stats": {lines, polylines, texts, regions, matched, unmatched}
        }
    """
    doc = ezdxf.readfile(dxf_path)
    msp = doc.modelspace()

    segments = []
    lot_labels = {}
    stats = {"lines": 0, "polylines": 0, "texts": 0}

    for e in msp:
        if e.dxftype() == 'LINE':
            s, end = e.dxf.start, e.dxf.end
            segments.append(LineString([(s.x, s.y), (end.x, end.y)]))
            stats["lines"] += 1

        elif e.dxftype() == 'LWPOLYLINE':
            pts = list(e.get_points(format='xy'))
            if len(pts) >= 2:
                if e.closed and len(pts) >= 3:
                    pts = pts + [pts[0]]
                segments.append(LineString(pts))
                stats["polylines"] += 1

        elif e.dxftype() == 'TEXT':
            text = e.dxf.text.strip()
            layer = e.dxf.layer
            pos = (e.dxf.insert.x, e.dxf.insert.y)
            stats["texts"] += 1

            is_lot = (
                layer.endswith("_LOT_NUMBER")
                or bool(_is_lot_number(text))
            )
            if is_lot:
                lot_labels[text] = pos

    if not segments:
        return {
            "lots": {}, "all_regions": [], "unmatched_regions": [],
            "stats": {**stats, "regions": 0, "matched": 0, "unmatched": 0}
        }

    merged = unary_union(segments)
    merged = snap(merged, merged, 0.1)
    merged = unary_union(merged)

    polys = list(polygonize(merged))

    lots = {}
    matched_indices = set()

    for lot_id, (lx, ly) in lot_labels.items():
        pt = Point(lx, ly)
        for idx, poly in enumerate(polys):
            if poly.contains(pt):
                coords = list(poly.exterior.coords)
                area = poly.area
                centroid = poly.representative_point()
                lots[lot_id] = {
                    "coordinates": [[round(c[0], 4), round(c[1], 4)] for c in coords],
                    "area": round(area, 4),
                    "area_ping": round(area / M2_PER_PING, 4),
                    "perimeter": round(poly.length, 4),
                    "centroid": [round(centroid.x, 4), round(centroid.y, 4)],
                }
                matched_indices.add(idx)
                break

    all_regions = []
    unmatched_regions = []
    for idx, poly in enumerate(polys):
        if poly.area < 0.001:
            continue
        coords = list(poly.exterior.coords)
        centroid = poly.representative_point()
        region = {
            "id": idx,
            "coordinates": [[round(c[0], 4), round(c[1], 4)] for c in coords],
            "area": round(poly.area, 4),
            "area_ping": round(poly.area / M2_PER_PING, 4),
            "perimeter": round(poly.length, 4),
            "centroid": [round(centroid.x, 4), round(centroid.y, 4)],
        }
        all_regions.append(region)
        if idx not in matched_indices:
            unmatched_regions.append(region)

    stats.update({
        "regions": len(all_regions),
        "matched": len(lots),
        "unmatched": len(unmatched_regions),
    })

    return {
        "lots": lots,
        "all_regions": all_regions,
        "unmatched_regions": unmatched_regions,
        "stats": stats,
    }


def _is_lot_number(text: str) -> bool:
    import re
    if re.match(r'^\d+$', text):
        return True
    if re.match(r'^\d+-\d+$', text):
        return True
    return False


def subdivide_polygon(
    coordinates: List[List[float]],
    mode: str = "equal",
    count: int = 2,
    areas: List[float] = None,
    ratios: List[float] = None,
    angle: float = None,
) -> Dict:
    """
    分割多邊形。

    Parameters:
        coordinates: 多邊形頂點 [[x1,y1], ...]
        mode: "equal" | "by_area" | "by_ratio"
        count: 等分筆數 (mode=equal)
        areas: 指定面積列表 (mode=by_area)
        ratios: 比例列表 (mode=by_ratio)，如 [3, 2] 表示 3:2 分割
        angle: 分割線方向角度（度），None=自動偵測

    Returns:
        {"lines": [...], "regions": [...], "angle": float, "total_area": float}
    """
    polygon = Polygon(coordinates)
    if not polygon.is_valid:
        polygon = polygon.buffer(0)

    total_area = polygon.area
    if total_area < 0.001:
        raise ValueError("多邊形面積太小，無法分割")

    if angle is None:
        angle = _find_best_split_angle(polygon)

    if mode == "equal":
        if count < 2:
            raise ValueError("等分割筆數至少需要 2")
        target_areas = [total_area / count] * count

    elif mode == "by_area":
        if not areas or len(areas) < 1:
            raise ValueError("請至少指定 1 筆面積")
        specified_sum = sum(areas)
        if specified_sum >= total_area:
            raise ValueError(
                f"指定面積總和 ({specified_sum:.2f}) "
                f"已超過多邊形總面積 ({total_area:.2f})"
            )
        target_areas = list(areas) + [total_area - specified_sum]

    elif mode == "by_ratio":
        if not ratios or len(ratios) < 2:
            raise ValueError("比例列表至少需要 2 個值")
        ratio_sum = sum(ratios)
        target_areas = [total_area * r / ratio_sum for r in ratios]

    else:
        raise ValueError(f"不支援的分割模式：{mode}")

    angle_rad = math.radians(angle)
    sweep_dx = math.cos(angle_rad)
    sweep_dy = math.sin(angle_rad)
    line_dx = -sweep_dy
    line_dy = sweep_dx

    split_lines = []
    remaining_polygon = polygon
    result_regions = []

    for i in range(len(target_areas) - 1):
        target = target_areas[i]

        rem_coords = list(remaining_polygon.exterior.coords)
        rem_proj = [pt[0] * sweep_dx + pt[1] * sweep_dy for pt in rem_coords]
        lo = min(rem_proj)
        hi = max(rem_proj)

        found = False
        for _ in range(64):
            mid = (lo + hi) / 2.0
            cut_line = _make_cut_line(
                mid, sweep_dx, sweep_dy, line_dx, line_dy, remaining_polygon
            )
            try:
                parts = split(remaining_polygon, cut_line)
            except Exception:
                lo = mid
                continue

            if len(parts.geoms) < 2:
                lo = mid
                continue

            front_polys = []
            back_polys = []
            for geom in parts.geoms:
                if not isinstance(geom, Polygon) or geom.area < 0.0001:
                    continue
                c = geom.centroid
                p = c.x * sweep_dx + c.y * sweep_dy
                if p < mid:
                    front_polys.append(geom)
                else:
                    back_polys.append(geom)

            if not front_polys or not back_polys:
                lo = mid
                continue

            front_part = front_polys[0] if len(front_polys) == 1 else unary_union(front_polys)
            back_part = back_polys[0] if len(back_polys) == 1 else unary_union(back_polys)
            if isinstance(front_part, MultiPolygon):
                front_part = max(front_part.geoms, key=lambda g: g.area)
            if isinstance(back_part, MultiPolygon):
                back_part = max(back_part.geoms, key=lambda g: g.area)

            front_area = front_part.area
            if abs(front_area - target) < 0.001:
                found = True
                split_lines.append(cut_line)
                result_regions.append(front_part)
                remaining_polygon = back_part
                break
            elif front_area < target:
                lo = mid
            else:
                hi = mid

        if not found:
            mid = (lo + hi) / 2.0
            cut_line = _make_cut_line(
                mid, sweep_dx, sweep_dy, line_dx, line_dy, remaining_polygon
            )
            try:
                parts = split(remaining_polygon, cut_line)
                polys_list = [g for g in parts.geoms
                              if isinstance(g, Polygon) and g.area > 0.0001]
                if len(polys_list) >= 2:
                    f_polys = [g for g in polys_list
                               if g.centroid.x * sweep_dx + g.centroid.y * sweep_dy < mid]
                    b_polys = [g for g in polys_list
                               if g.centroid.x * sweep_dx + g.centroid.y * sweep_dy >= mid]
                    if f_polys and b_polys:
                        fp = f_polys[0] if len(f_polys) == 1 else unary_union(f_polys)
                        bp = b_polys[0] if len(b_polys) == 1 else unary_union(b_polys)
                        if isinstance(fp, MultiPolygon):
                            fp = max(fp.geoms, key=lambda g: g.area)
                        if isinstance(bp, MultiPolygon):
                            bp = max(bp.geoms, key=lambda g: g.area)
                        split_lines.append(cut_line)
                        result_regions.append(fp)
                        remaining_polygon = bp
            except Exception:
                pass

    result_regions.append(remaining_polygon)

    lines_output = []
    for sl in split_lines:
        intersection = sl.intersection(polygon)
        if intersection.is_empty:
            continue
        if intersection.geom_type == "LineString":
            cs = list(intersection.coords)
            lines_output.append({
                "start": [round(cs[0][0], 4), round(cs[0][1], 4)],
                "end": [round(cs[-1][0], 4), round(cs[-1][1], 4)],
            })
        elif intersection.geom_type == "MultiLineString":
            for line_geom in intersection.geoms:
                cs = list(line_geom.coords)
                lines_output.append({
                    "start": [round(cs[0][0], 4), round(cs[0][1], 4)],
                    "end": [round(cs[-1][0], 4), round(cs[-1][1], 4)],
                })

    regions_output = []
    for i, reg in enumerate(result_regions):
        if not isinstance(reg, Polygon):
            continue
        if reg.area < 0.0001:
            continue
        coords = list(reg.exterior.coords)
        centroid = reg.representative_point()
        regions_output.append({
            "id": i,
            "coordinates": [[round(c[0], 4), round(c[1], 4)] for c in coords],
            "area": round(reg.area, 4),
            "area_ping": round(reg.area / M2_PER_PING, 4),
            "area_hectare": round(reg.area / 10000, 6),
            "perimeter": round(reg.length, 4),
            "centroid": [round(centroid.x, 4), round(centroid.y, 4)],
        })

    return {
        "lines": lines_output,
        "regions": regions_output,
        "angle": round(angle, 2),
        "total_area": round(total_area, 4),
    }


def _find_best_split_angle(polygon: Polygon) -> float:
    coords = list(polygon.exterior.coords)
    min_length = float("inf")
    best_angle = 0.0
    for i in range(len(coords) - 1):
        dx = coords[i + 1][0] - coords[i][0]
        dy = coords[i + 1][1] - coords[i][1]
        length = math.sqrt(dx * dx + dy * dy)
        if length < min_length and length > 0.001:
            min_length = length
            best_angle = math.degrees(math.atan2(dy, dx)) + 90.0
    return best_angle % 360.0


def _make_cut_line(t, sweep_dx, sweep_dy, line_dx, line_dy, polygon):
    centroid = polygon.centroid
    cx, cy = centroid.x, centroid.y
    centroid_proj = cx * sweep_dx + cy * sweep_dy
    delta = t - centroid_proj

    px = cx + delta * sweep_dx
    py = cy + delta * sweep_dy

    bounds = polygon.bounds
    diag = math.sqrt(
        (bounds[2] - bounds[0]) ** 2 + (bounds[3] - bounds[1]) ** 2
    )
    extend = diag * 2.0

    start = [px - line_dx * extend, py - line_dy * extend]
    end = [px + line_dx * extend, py + line_dy * extend]
    return LineString([start, end])
