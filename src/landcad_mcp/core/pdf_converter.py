"""
PDF 地籍圖轉 DXF 轉換模組

使用 PyMuPDF (fitz) 提取 PDF 中的向量路徑（線段、曲線），
以及文字標註，並轉成 ezdxf DXF 格式。
"""
import os
import re
import math
import fitz
import ezdxf
from typing import List, Tuple, Dict, Optional


_PATTERN_LOT_NUMBER = re.compile(r'^[\d\-]+$|地號|段|小段|號')
_PATTERN_AREA = re.compile(r'm²|㎡|坪|公頃|ha')
_PATTERN_DIMENSION = re.compile(r'^\d+\.?\d*$')
_PATTERN_HEADER_FILTER = re.compile(
    r'地政事務所|地政局|縣政府|市政府|鄉公所|鎮公所|區公所|'
    r'地籍圖|複丈成果圖|土地登記|謄本|收件|核定|'
    r'比例尺|圖號|圖幅|製圖|繪製|列印|承辦|主任|'
    r'中華民國|年.*月.*日'
)


def validate_pdf(pdf_path: str) -> Dict:
    result = {
        "valid": False, "pages": 0, "has_vectors": False,
        "has_text": False, "file_size_mb": 0, "message": ""
    }
    if not os.path.exists(pdf_path):
        result["message"] = "檔案不存在"
        return result

    file_size = os.path.getsize(pdf_path)
    result["file_size_mb"] = round(file_size / (1024 * 1024), 2)

    if file_size > 100 * 1024 * 1024:
        result["message"] = "檔案過大（超過 100MB）"
        return result

    try:
        doc = fitz.open(pdf_path)
        result["pages"] = len(doc)
        if len(doc) == 0:
            result["message"] = "PDF 無頁面"
            doc.close()
            return result

        page = doc[0]
        drawings = page.get_drawings()
        result["has_vectors"] = len(drawings) > 0
        text = page.get_text("text")
        result["has_text"] = len(text.strip()) > 0

        if not result["has_vectors"] and not result["has_text"]:
            result["message"] = "PDF 不含向量圖形或文字（可能為純圖片掃描檔）"
            doc.close()
            return result

        result["valid"] = True
        result["message"] = "PDF 可處理"
        doc.close()
        return result
    except Exception as e:
        result["message"] = f"無法讀取 PDF：{str(e)}"
        return result


def pdf_to_dxf(pdf_path: str, dxf_path: str, options: Optional[Dict] = None) -> dict:
    if options is None:
        options = {}

    bezier_segments = options.get("bezier_segments", 16)
    min_line_length = options.get("min_line_length", 0.5)
    merge_tolerance = options.get("merge_tolerance", 0.1)
    classify_text = options.get("classify_text", True)
    layer_prefix = options.get("layer_prefix", "PDF")

    doc_pdf = fitz.open(pdf_path)
    doc_dxf = ezdxf.new("R2010")
    msp = doc_dxf.modelspace()

    doc_dxf.layers.add(f"{layer_prefix}_LINES", color=7)
    doc_dxf.layers.add(f"{layer_prefix}_BOUNDARY", color=1)
    doc_dxf.layers.add(f"{layer_prefix}_TEXT", color=3)
    doc_dxf.layers.add(f"{layer_prefix}_LOT_NUMBER", color=4)
    doc_dxf.layers.add(f"{layer_prefix}_AREA_LABEL", color=5)
    doc_dxf.layers.add(f"{layer_prefix}_DIMENSION", color=6)

    map_scale = _detect_map_scale(doc_pdf)

    stats = {
        "lines": 0, "polylines": 0, "texts": 0,
        "pages": len(doc_pdf), "duplicates_removed": 0,
        "short_lines_filtered": 0, "filtered_texts": 0,
        "lot_numbers": 0, "area_labels": 0, "dimension_labels": 0,
        "map_scale": map_scale,
        "area_scale_factor": _calc_area_scale_factor(map_scale),
    }

    all_segments = []

    for page_num in range(len(doc_pdf)):
        page = doc_pdf[page_num]
        page_rect = page.rect
        y_offset = page_num * (page_rect.height + 50)

        drawings = page.get_drawings()
        for path in drawings:
            items = path.get("items", [])
            if not items:
                continue

            is_closed = _is_closed_path(items, page_rect, y_offset)
            layer = f"{layer_prefix}_BOUNDARY" if is_closed else f"{layer_prefix}_LINES"

            points = []
            for item in items:
                kind = item[0]

                if kind == "l":
                    p1, p2 = item[1], item[2]
                    x1, y1 = _transform_point(p1, page_rect, y_offset)
                    x2, y2 = _transform_point(p2, page_rect, y_offset)

                    if not points or (
                        abs(points[-1][0] - x1) > 0.1
                        or abs(points[-1][1] - y1) > 0.1
                    ):
                        if len(points) >= 2:
                            _collect_segments(points, all_segments, layer)
                        points = [(x1, y1)]
                    points.append((x2, y2))

                elif kind == "c":
                    curve_pts = _bezier_to_points(
                        item[1], item[2], item[3], item[4],
                        page_rect, y_offset, segments=bezier_segments
                    )
                    if points and curve_pts:
                        if (
                            abs(points[-1][0] - curve_pts[0][0]) < 0.1
                            and abs(points[-1][1] - curve_pts[0][1]) < 0.1
                        ):
                            points.extend(curve_pts[1:])
                        else:
                            if len(points) >= 2:
                                _collect_segments(points, all_segments, layer)
                            points = list(curve_pts)
                    else:
                        points.extend(curve_pts)

                elif kind == "re":
                    rect = item[1]
                    corners = [
                        _transform_point(fitz.Point(rect.x0, rect.y0), page_rect, y_offset),
                        _transform_point(fitz.Point(rect.x1, rect.y0), page_rect, y_offset),
                        _transform_point(fitz.Point(rect.x1, rect.y1), page_rect, y_offset),
                        _transform_point(fitz.Point(rect.x0, rect.y1), page_rect, y_offset),
                    ]
                    if len(points) >= 2:
                        _collect_segments(points, all_segments, layer)
                    points = []
                    _collect_segments(
                        corners + [corners[0]], all_segments, f"{layer_prefix}_BOUNDARY"
                    )

            if len(points) >= 2:
                _collect_segments(points, all_segments, layer)

        text_blocks = page.get_text("dict", flags=fitz.TEXT_PRESERVE_WHITESPACE)
        for block in text_blocks.get("blocks", []):
            if block.get("type") != 0:
                continue
            for line_data in block.get("lines", []):
                for span in line_data.get("spans", []):
                    text = span.get("text", "").strip()
                    if not text:
                        continue

                    origin = span.get("origin", [0, 0])
                    font_size = span.get("size", 10)
                    rotation = _get_text_rotation(line_data)

                    x, y = _transform_point(
                        fitz.Point(origin[0], origin[1]),
                        page_rect, y_offset
                    )

                    height = max(font_size * 0.35, 1.0)

                    if classify_text:
                        text_layer = _classify_text(text, font_size)
                    else:
                        text_layer = "PDF_TEXT"

                    if text_layer is None:
                        stats["filtered_texts"] += 1
                        continue

                    if layer_prefix != "PDF":
                        text_layer = text_layer.replace("PDF_", f"{layer_prefix}_", 1)

                    if text_layer.endswith("_LOT_NUMBER"):
                        stats["lot_numbers"] += 1
                    elif text_layer.endswith("_AREA_LABEL"):
                        stats["area_labels"] += 1
                    elif text_layer.endswith("_DIMENSION"):
                        stats["dimension_labels"] += 1

                    attribs = {"layer": text_layer, "height": height, "insert": (x, y)}
                    if rotation != 0:
                        attribs["rotation"] = rotation

                    msp.add_text(text, dxfattribs=attribs)
                    stats["texts"] += 1

    unique_segments = _deduplicate_segments(all_segments, merge_tolerance)
    stats["duplicates_removed"] = len(all_segments) - len(unique_segments)

    polyline_groups = _group_into_polylines(unique_segments, merge_tolerance)

    for group_layer, points in polyline_groups:
        total_len = _polyline_length(points)
        if total_len < min_line_length:
            stats["short_lines_filtered"] += 1
            continue

        if len(points) == 2:
            msp.add_line(
                points[0], points[1],
                dxfattribs={"layer": group_layer}
            )
            stats["lines"] += 1
        elif len(points) > 2:
            closed = (
                abs(points[0][0] - points[-1][0]) < merge_tolerance
                and abs(points[0][1] - points[-1][1]) < merge_tolerance
            )
            msp.add_lwpolyline(
                points, close=closed,
                dxfattribs={"layer": group_layer}
            )
            stats["polylines"] += 1

    doc_dxf.saveas(dxf_path)
    doc_pdf.close()
    return stats


def _detect_map_scale(doc_pdf) -> Optional[int]:
    _SCALE_PATTERN = re.compile(r'1[/:](\d{3,5})')
    candidates = []
    for page_num in range(len(doc_pdf)):
        page = doc_pdf[page_num]
        text_data = page.get_text("dict")
        for block in text_data.get("blocks", []):
            if block.get("type") != 0:
                continue
            for line in block.get("lines", []):
                for span in line.get("spans", []):
                    text = span.get("text", "")
                    for m in _SCALE_PATTERN.finditer(text):
                        scale_val = int(m.group(1))
                        if 100 <= scale_val <= 50000:
                            candidates.append(scale_val)
    return max(candidates) if candidates else None


def _calc_area_scale_factor(map_scale: Optional[int]) -> Optional[float]:
    if not map_scale or map_scale <= 0:
        return None
    pts_per_m = (72 * 1000) / (25.4 * map_scale)
    return pts_per_m * pts_per_m


def _transform_point(pt, page_rect, y_offset: float) -> Tuple[float, float]:
    return (round(pt.x, 4), round(page_rect.height - pt.y + y_offset, 4))


def _bezier_to_points(p0, p1, p2, p3, page_rect, y_offset, segments=16):
    points = []
    for i in range(segments + 1):
        t = i / segments
        t2, t3 = t * t, t * t * t
        mt = 1 - t
        mt2, mt3 = mt * mt, mt * mt * mt
        x = mt3 * p0.x + 3 * mt2 * t * p1.x + 3 * mt * t2 * p2.x + t3 * p3.x
        y = mt3 * p0.y + 3 * mt2 * t * p1.y + 3 * mt * t2 * p2.y + t3 * p3.y
        points.append(_transform_point(fitz.Point(x, y), page_rect, y_offset))
    return points


def _is_closed_path(items, page_rect, y_offset):
    if not items:
        return False
    if len(items) == 1 and items[0][0] == "re":
        return True
    if len(items) < 2:
        return False

    first_item = items[0]
    if first_item[0] == "l":
        first_pt = _transform_point(first_item[1], page_rect, y_offset)
    elif first_item[0] == "c":
        first_pt = _transform_point(first_item[1], page_rect, y_offset)
    elif first_item[0] == "re":
        return True
    else:
        return False

    last_item = items[-1]
    if last_item[0] == "l":
        last_pt = _transform_point(last_item[2], page_rect, y_offset)
    elif last_item[0] == "c":
        last_pt = _transform_point(last_item[4], page_rect, y_offset)
    elif last_item[0] == "re":
        return True
    else:
        return False

    return math.hypot(first_pt[0] - last_pt[0], first_pt[1] - last_pt[1]) < 0.5


def _classify_text(text, font_size=0):
    if _PATTERN_HEADER_FILTER.search(text):
        return None
    if _PATTERN_AREA.search(text):
        return "PDF_AREA_LABEL"
    if re.search(r'地號|段|小段|號', text):
        return "PDF_LOT_NUMBER"
    if '-' in text and _PATTERN_LOT_NUMBER.search(text):
        return "PDF_LOT_NUMBER"
    if re.match(r'^\d+$', text):
        return "PDF_LOT_NUMBER"
    if re.match(r'^\d+\.\d+$', text) and len(text) <= 10:
        return "PDF_DIMENSION"
    if _PATTERN_LOT_NUMBER.search(text):
        return "PDF_LOT_NUMBER"
    return "PDF_TEXT"


def _get_text_rotation(line_data):
    dir_vec = line_data.get("dir", (1, 0))
    if isinstance(dir_vec, (list, tuple)) and len(dir_vec) == 2:
        dx, dy = dir_vec
        if abs(dx) < 0.001 and abs(dy) < 0.001:
            return 0
        angle = math.degrees(math.atan2(dy, dx))
        return -angle if abs(angle) > 0.5 else 0
    return 0


def _collect_segments(points, all_segments, layer):
    for i in range(len(points) - 1):
        x1, y1 = points[i]
        x2, y2 = points[i + 1]
        all_segments.append((x1, y1, x2, y2, layer))


def _deduplicate_segments(segments, tolerance):
    unique = []
    seen = set()
    for seg in segments:
        x1, y1, x2, y2, layer = seg
        if (x1, y1) > (x2, y2):
            key = (
                round(x2 / tolerance) * tolerance, round(y2 / tolerance) * tolerance,
                round(x1 / tolerance) * tolerance, round(y1 / tolerance) * tolerance,
            )
        else:
            key = (
                round(x1 / tolerance) * tolerance, round(y1 / tolerance) * tolerance,
                round(x2 / tolerance) * tolerance, round(y2 / tolerance) * tolerance,
            )
        rounded_key = (layer,) + tuple(round(v, 1) for v in key)
        if rounded_key not in seen:
            seen.add(rounded_key)
            unique.append(seg)
    return unique


def _group_into_polylines(segments, tolerance):
    if not segments:
        return []

    used = [False] * len(segments)
    groups = []

    for i, seg in enumerate(segments):
        if used[i]:
            continue
        x1, y1, x2, y2, layer = seg
        used[i] = True
        chain = [(x1, y1), (x2, y2)]

        changed = True
        while changed:
            changed = False
            tail = chain[-1]
            for j, s in enumerate(segments):
                if used[j]:
                    continue
                sx1, sy1, sx2, sy2, sl = s
                if sl != layer:
                    continue
                if abs(tail[0] - sx1) < tolerance and abs(tail[1] - sy1) < tolerance:
                    chain.append((sx2, sy2))
                    used[j] = True
                    changed = True
                    break
                elif abs(tail[0] - sx2) < tolerance and abs(tail[1] - sy2) < tolerance:
                    chain.append((sx1, sy1))
                    used[j] = True
                    changed = True
                    break

        changed = True
        while changed:
            changed = False
            head = chain[0]
            for j, s in enumerate(segments):
                if used[j]:
                    continue
                sx1, sy1, sx2, sy2, sl = s
                if sl != layer:
                    continue
                if abs(head[0] - sx2) < tolerance and abs(head[1] - sy2) < tolerance:
                    chain.insert(0, (sx1, sy1))
                    used[j] = True
                    changed = True
                    break
                elif abs(head[0] - sx1) < tolerance and abs(head[1] - sy1) < tolerance:
                    chain.insert(0, (sx2, sy2))
                    used[j] = True
                    changed = True
                    break

        groups.append((layer, chain))
    return groups


def _polyline_length(points):
    total = 0
    for i in range(len(points) - 1):
        dx = points[i + 1][0] - points[i][0]
        dy = points[i + 1][1] - points[i][1]
        total += math.hypot(dx, dy)
    return total
