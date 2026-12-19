"""
ImageSense - High-Accuracy Optical Character Recognition & Table Extraction Engine
Provides robust image preprocessing, deskewing, neural OCR (Tesseract 5+),
spatial coordinate-based table reconstruction, multi-page PDF processing,
concurrent batch processing, and multi-format export (Excel, CSV, Word, JSON, ZIP).
"""

import os
import re
import csv
import json
import shutil
import zipfile
from datetime import datetime
from typing import List, Dict, Tuple, Optional, Any, Union
from concurrent.futures import ThreadPoolExecutor, as_completed

import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageOps

# Local SMME Schema Templates, Audit Engine, and Security Utilities
from imagesense.accounting import audit_engine, schema_templates
from imagesense.infra import security_utils

# Enforce decompression bomb limit on Pillow
Image.MAX_IMAGE_PIXELS = security_utils.MAX_IMAGE_PIXELS

# OpenCV for image enhancement and deskewing
try:
    import cv2
    CV2_AVAILABLE = True
except ImportError:
    CV2_AVAILABLE = False

# Pytesseract OCR engine
try:
    import pytesseract
    from pytesseract import Output
    PYTESSERACT_AVAILABLE = True
except ImportError:
    PYTESSERACT_AVAILABLE = False

# PDF to image renderer
try:
    from pdf2image import convert_from_path
    PDF2IMAGE_AVAILABLE = True
except ImportError:
    PDF2IMAGE_AVAILABLE = False

# Excel workbook generation
try:
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
    from openpyxl.utils import get_column_letter
    OPENPYXL_AVAILABLE = True
except ImportError:
    OPENPYXL_AVAILABLE = False

# Microsoft Word document generation
try:
    import docx
    from docx.shared import Inches, Pt, RGBColor
    DOCX_AVAILABLE = True
except ImportError:
    DOCX_AVAILABLE = False


# ---------------------------------------------------------------------------
# Tesseract Auto-Discovery & Configuration
# ---------------------------------------------------------------------------

def locate_tesseract() -> Tuple[Optional[str], Optional[str]]:
    """
    Auto-discovers the Tesseract executable and tessdata directory across
    local project directory, virtualenv, user local, and system paths.
    """
    base_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

    bin_candidates = [
        os.path.join(base_dir, "bin", "tesseract"),
        os.path.join(base_dir, "venv", "bin", "tesseract"),
        os.path.expanduser("~/.local/usr/bin/tesseract"),
        os.path.expanduser("~/.local/bin/tesseract"),
        "/usr/bin/tesseract",
        "/usr/local/bin/tesseract",
        r"C:\Program Files\Tesseract-OCR\tesseract.exe",
        r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
    ]

    tess_cmd = None
    system_tess = shutil.which("tesseract")
    if system_tess and os.path.isfile(system_tess) and os.access(system_tess, os.X_OK):
        tess_cmd = system_tess

    if not tess_cmd:
        for candidate in bin_candidates:
            if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
                tess_cmd = candidate
                break

    tessdata_candidates = [
        os.path.join(base_dir, "bin", "tessdata"),
        os.environ.get("TESSDATA_PREFIX", ""),
        os.path.expanduser("~/.local/usr/share/tesseract-ocr/5/tessdata"),
        os.path.expanduser("~/.local/usr/share/tesseract-ocr/4.00/tessdata"),
        "/usr/share/tesseract-ocr/5/tessdata",
        "/usr/share/tesseract-ocr/4.00/tessdata",
        "/usr/local/share/tessdata",
        r"C:\Program Files\Tesseract-OCR\tessdata",
    ]

    tessdata_dir = None
    for candidate in tessdata_candidates:
        if candidate and os.path.isdir(candidate):
            # Check if there are .traineddata files inside
            try:
                if any(f.endswith(".traineddata") for f in os.listdir(candidate)):
                    tessdata_dir = candidate
                    break
            except Exception:
                continue

    if tess_cmd and PYTESSERACT_AVAILABLE:
        pytesseract.pytesseract.tesseract_cmd = tess_cmd

    if tessdata_dir:
        os.environ["TESSDATA_PREFIX"] = tessdata_dir

    return tess_cmd, tessdata_dir


# Initialize tesseract locations
TESSERACT_CMD, TESSDATA_DIR = locate_tesseract()


# ---------------------------------------------------------------------------
# Image Preprocessing & Deskewing
# ---------------------------------------------------------------------------

def compute_skew_angle(cv_img: np.ndarray) -> float:
    """
    Computes precise document skew angle in degrees using text contour analysis.
    """
    if not CV2_AVAILABLE or cv_img is None:
        return 0.0

    if len(cv_img.shape) == 3:
        gray = cv2.cvtColor(cv_img, cv2.COLOR_BGR2GRAY)
    else:
        gray = cv_img

    # Otsu inverse thresholding to isolate dark text on light background
    _, thresh = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)

    # Dilate horizontally to merge letters into text lines
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (25, 3))
    dilated = cv2.dilate(thresh, kernel, iterations=1)

    contours, _ = cv2.findContours(dilated, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    angles = []

    for c in contours:
        area = cv2.contourArea(c)
        if area > 300:
            rect = cv2.minAreaRect(c)
            width, height = rect[1]
            if width > 0 and height > 0:
                aspect = max(width, height) / min(width, height)
                if aspect > 2.0:
                    angle = rect[2]
                    if angle < -45:
                        angle = 90 + angle
                    if abs(angle) <= 45:
                        angles.append(float(angle))

    if angles:
        median_angle = float(np.median(angles))
        return median_angle
    return 0.0


def order_points(pts: np.ndarray) -> np.ndarray:
    """Orders 4 points as: top-left, top-right, bottom-right, bottom-left."""
    rect = np.zeros((4, 2), dtype="float32")
    s = pts.sum(axis=1)
    rect[0] = pts[np.argmin(s)]
    rect[2] = pts[np.argmax(s)]
    diff = np.diff(pts, axis=1)
    rect[1] = pts[np.argmin(diff)]
    rect[3] = pts[np.argmax(diff)]
    return rect


def four_point_transform(image: np.ndarray, pts: np.ndarray) -> np.ndarray:
    """Applies four-point perspective warp to extract a flat rectangle."""
    rect = order_points(pts)
    (tl, tr, br, bl) = rect
    width_a = np.sqrt(((br[0] - bl[0]) ** 2) + ((br[1] - bl[1]) ** 2))
    width_b = np.sqrt(((tr[0] - tl[0]) ** 2) + ((tr[1] - tl[1]) ** 2))
    max_w = max(int(width_a), int(width_b))

    height_a = np.sqrt(((tr[0] - br[0]) ** 2) + ((tr[1] - br[1]) ** 2))
    height_b = np.sqrt(((tl[0] - bl[0]) ** 2) + ((tl[1] - bl[1]) ** 2))
    max_h = max(int(height_a), int(height_b))

    if max_w < 50 or max_h < 50:
        return image

    dst = np.array([
        [0, 0],
        [max_w - 1, 0],
        [max_w - 1, max_h - 1],
        [0, max_h - 1]
    ], dtype="float32")

    M = cv2.getPerspectiveTransform(rect, dst)
    warped = cv2.warpPerspective(image, M, (max_w, max_h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    return warped


def correct_perspective(
    cv_img: np.ndarray, min_area_ratio: float = 0.20, max_area_ratio: float = 0.98
) -> Tuple[np.ndarray, bool]:
    """
    Automatic document quad detection & perspective flattening.
    Straightens angled mobile phone photos (e.g. receipts/invoices taken at an angle).
    """
    if not CV2_AVAILABLE or cv_img is None:
        return cv_img, False

    h, w = cv_img.shape[:2]
    img_area = float(h * w)

    # Scale down for fast and reliable edge detection
    target_h = 800.0
    scale = target_h / float(h) if h > target_h else 1.0
    if scale != 1.0:
        small = cv2.resize(cv_img, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
    else:
        small = cv_img.copy()

    gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY) if len(small.shape) == 3 else small
    blurred = cv2.GaussianBlur(gray, (5, 5), 0)
    edged = cv2.Canny(blurred, 50, 200)

    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3))
    dilated = cv2.dilate(edged, kernel, iterations=1)

    contours, _ = cv2.findContours(dilated, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    contours = sorted(contours, key=cv2.contourArea, reverse=True)[:5]

    for c in contours:
        peri = cv2.arcLength(c, True)
        approx = cv2.approxPolyDP(c, 0.02 * peri, True)

        if len(approx) == 4 and cv2.isContourConvex(approx):
            contour_area = cv2.contourArea(approx) / (scale * scale)
            area_ratio = contour_area / img_area

            if min_area_ratio <= area_ratio <= max_area_ratio:
                pts = approx.reshape(4, 2) / scale
                warped = four_point_transform(cv_img, pts)
                return warped, True

    return cv_img, False


def remove_shadows_and_uneven_light(cv_img: np.ndarray) -> np.ndarray:
    """
    Normalizes uneven illumination and harsh smartphone shadows
    using morphological background estimation and division.
    """
    if not CV2_AVAILABLE or cv_img is None:
        return cv_img

    if len(cv_img.shape) == 3:
        gray = cv2.cvtColor(cv_img, cv2.COLOR_BGR2GRAY)
    else:
        gray = cv_img.copy()

    # Estimate background illumination with morphological dilation + median blur
    dilated = cv2.dilate(gray, np.ones((7, 7), np.uint8))
    bg = cv2.medianBlur(dilated, 21)
    diff = 255 - cv2.absdiff(gray, bg)
    norm = cv2.normalize(diff, None, alpha=0, beta=255, norm_type=cv2.NORM_MINMAX, dtype=cv2.CV_8UC1)
    return norm


def deskew_image(cv_img: np.ndarray, max_angle: float = 10.0) -> Tuple[np.ndarray, float]:
    """
    Rotates image to compensate for skew while filling borders with document background.
    """
    if not CV2_AVAILABLE or cv_img is None:
        return cv_img, 0.0

    angle = compute_skew_angle(cv_img)
    if abs(angle) < 0.3 or abs(angle) > max_angle:
        return cv_img, 0.0

    h, w = cv_img.shape[:2]
    center = (w // 2, h // 2)
    M = cv2.getRotationMatrix2D(center, angle, 1.0)
    border_mode = cv2.BORDER_CONSTANT
    border_value = (255, 255, 255) if len(cv_img.shape) == 3 else 255
    rotated = cv2.warpAffine(cv_img, M, (w, h), flags=cv2.INTER_CUBIC, borderMode=border_mode, borderValue=border_value)
    return rotated, angle


def load_image_normalized(image_input: Union[str, Image.Image, np.ndarray, bytes]) -> Image.Image:
    """
    Loads any image safely, respects EXIF orientation, and converts to RGB.
    Supports PNG, JPG, JPEG, WEBP, TIFF, BMP, GIF, etc.
    """
    if isinstance(image_input, str):
        if not os.path.exists(image_input):
            raise FileNotFoundError(f"Image file not found: {image_input}")
        pil_img = Image.open(image_input)
    elif isinstance(image_input, Image.Image):
        pil_img = image_input
    elif isinstance(image_input, np.ndarray):
        if len(image_input.shape) == 2:
            pil_img = Image.fromarray(image_input).convert("RGB")
        elif image_input.shape[2] == 4:
            pil_img = Image.fromarray(cv2.cvtColor(image_input, cv2.COLOR_BGRA2RGBA) if CV2_AVAILABLE else image_input).convert("RGB")
        else:
            pil_img = Image.fromarray(cv2.cvtColor(image_input, cv2.COLOR_BGR2RGB) if CV2_AVAILABLE else image_input)
    elif isinstance(image_input, bytes):
        import io
        pil_img = Image.open(io.BytesIO(image_input))
    else:
        raise ValueError(f"Unsupported image input type: {type(image_input)}")

    # Fix EXIF orientation (e.g. photos taken vertically with phone)
    try:
        pil_img = ImageOps.exif_transpose(pil_img)
    except Exception:
        pass

    # Handle transparency / alpha channels cleanly onto white canvas
    if pil_img.mode in ("RGBA", "LA") or (pil_img.mode == "P" and "transparency" in pil_img.info):
        alpha_img = pil_img.convert("RGBA")
        background = Image.new("RGBA", alpha_img.size, (255, 255, 255, 255))
        alpha_composite = Image.alpha_composite(background, alpha_img)
        pil_img = alpha_composite.convert("RGB")
    else:
        pil_img = pil_img.convert("RGB")

    return pil_img


def preprocess_image(
    image_input: Union[str, Image.Image, np.ndarray],
    preset: str = "document",
    deskew: bool = True,
    perspective_correct: bool = True,
    remove_shadows: bool = True,
    target_dpi_width: int = 2400
) -> Tuple[np.ndarray, Dict[str, Any]]:
    """
    Comprehensive image preprocessing pipeline:
    - Automatic perspective correction (flattens angled mobile camera shots)
    - Normalizes resolution (~300 DPI equivalent for optimal Tesseract character recognition)
    - Corrects rotational tilt and skew
    - Shadow removal & background illumination flattening
    - Contrast enhancement (CLAHE adaptive histogram equalization)
    - Applies intelligent binarization (Otsu, Adaptive Gaussian, or Soft Thresholding)
    """
    pil_img = load_image_normalized(image_input)
    w, h = pil_img.size

    info = {
        "preset": preset,
        "original_size": (w, h),
        "processed_size": (w, h),
        "scale_factor": 1.0,
        "skew_angle": 0.0,
        "inverted": False,
        "perspective_corrected": False,
        "shadows_removed": False
    }

    if not CV2_AVAILABLE:
        # Fallback to PIL grayscale & contrast
        gray_pil = ImageOps.grayscale(pil_img)
        return np.array(gray_pil), info

    # Convert PIL to OpenCV BGR
    cv_img = cv2.cvtColor(np.array(pil_img), cv2.COLOR_RGB2BGR)

    # 1. Perspective correction (for angled mobile camera shots)
    if perspective_correct and preset != "raw":
        cv_img, warped = correct_perspective(cv_img)
        info["perspective_corrected"] = warped

    # 2. Resolution normalization: optimal OCR width is ~2000-2600 px
    h_curr, w_curr = cv_img.shape[:2]
    scale = 1.0
    if w_curr < 1400:
        scale = min(target_dpi_width / float(w_curr), 3.0)
    elif w_curr > 3600:
        scale = target_dpi_width / float(w_curr)

    if abs(scale - 1.0) > 0.05:
        new_w = int(round(w_curr * scale))
        new_h = int(round(h_curr * scale))
        cv_img = cv2.resize(cv_img, (new_w, new_h), interpolation=cv2.INTER_CUBIC)
        info["scale_factor"] = scale
        info["processed_size"] = (new_w, new_h)

    # 3. Deskewing
    if deskew:
        cv_img, angle = deskew_image(cv_img)
        info["skew_angle"] = angle

    # Preset: 'raw' bypasses filtering
    if preset == "raw":
        return cv_img, info

    # 4. Shadow removal & illumination normalization
    if remove_shadows:
        gray = remove_shadows_and_uneven_light(cv_img)
        info["shadows_removed"] = True
    else:
        gray = cv2.cvtColor(cv_img, cv2.COLOR_BGR2GRAY)

    # Auto-detect dark background (e.g., photo of terminal, dark mode scan)
    mean_val = np.mean(gray)
    if mean_val < 100:  # Dark image
        gray = cv2.bitwise_not(gray)
        info["inverted"] = True

    # Contrast enhancement with CLAHE
    clahe = cv2.createCLAHE(clipLimit=2.2, tileGridSize=(8, 8))
    contrast_enhanced = clahe.apply(gray)

    # Denoise with bilateral filter to preserve sharp text edges
    denoised = cv2.bilateralFilter(contrast_enhanced, d=5, sigmaColor=50, sigmaSpace=50)

    # Binarization based on preset
    preset_lower = (preset or "document").lower()
    if preset_lower == "receipt":
        # Adaptive Gaussian thresholding for thermal receipts with uneven illumination
        processed = cv2.adaptiveThreshold(
            denoised, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 15
        )
    elif preset_lower in ("invoice", "table"):
        # Otsu thresholding with slight blur to reinforce cell grid borders
        blur = cv2.GaussianBlur(denoised, (3, 3), 0)
        _, processed = cv2.threshold(blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    elif preset_lower == "clean_document":
        # Direct Otsu
        _, processed = cv2.threshold(denoised, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    else:  # "document" or "auto"
        # Soft blend of Otsu and CLAHE for balanced reading
        _, otsu = cv2.threshold(denoised, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        processed = cv2.addWeighted(denoised, 0.4, otsu, 0.6, 0)

    return processed, info


# ---------------------------------------------------------------------------
# OCR Token Cleanup & Smart Table Reconstruction
# ---------------------------------------------------------------------------

def clean_ocr_token(text: str) -> str:
    """
    Cleans individual OCR token artifacts and common character confusions in numbers.
    """
    if not text:
        return ""
    t = text.strip()
    # Strip stray quote or pipe artifacts at ends
    t = re.sub(r'^[|`\'"]+|[|`\'"]+$', '', t)

    # If token looks like a currency or number, fix common OCR confusions (e.g. letter O for zero)
    if re.search(r'[\d$€£]', t):
        t = re.sub(r'(\d)[oO](\d)', r'\g<1>0\g<2>', t)
        t = re.sub(r'(\d)\.[oO](\d)', r'\g<1>.0\g<2>', t)
        t = re.sub(r'(\d)\.[oO]{2}', r'\g<1>.00', t)
        t = re.sub(r'(\d)[oO]$', r'\g<1>0', t)
        t = re.sub(r'^[oO]\.(\d+)', r'0.\g<1>', t)

    return t.strip()


def detect_table_cells_opencv(thresh_img: np.ndarray, min_cells: int = 4) -> Tuple[List[Dict[str, Any]], bool]:
    """
    Detects table grid cells using OpenCV morphological kernel operations.
    Extracts horizontal and vertical lines, computes intersections, and finds cell bounding boxes.
    Returns (list_of_cells_with_bbox_and_row_col, has_grid_table).
    """
    if not CV2_AVAILABLE or thresh_img is None:
        return [], False

    h, w = thresh_img.shape[:2]
    scale_w = max(15, w // 35)
    scale_h = max(15, h // 35)

    h_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (scale_w, 1))
    v_kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (1, scale_h))

    if np.mean(thresh_img) > 127:
        inv = cv2.bitwise_not(thresh_img)
    else:
        inv = thresh_img

    h_lines = cv2.morphologyEx(inv, cv2.MORPH_OPEN, h_kernel, iterations=2)
    v_lines = cv2.morphologyEx(inv, cv2.MORPH_OPEN, v_kernel, iterations=2)

    # Check line presence
    if cv2.countNonZero(h_lines) < w * 1.5 or cv2.countNonZero(v_lines) < h:
        return [], False

    grid_mask = cv2.add(h_lines, v_lines)
    contours, _ = cv2.findContours(grid_mask, cv2.RETR_TREE, cv2.CHAIN_APPROX_SIMPLE)

    boxes = []
    for c in contours:
        x, y, bw, bh = cv2.boundingRect(c)
        if 40 < bw < w * 0.6 and 14 < bh < h * 0.4:
            boxes.append((x, y, bw, bh))

    if len(boxes) < min_cells:
        return [], False

    boxes.sort(key=lambda b: (b[1], b[0]))
    rows: List[List[Tuple[int, int, int, int]]] = []
    for box in boxes:
        placed = False
        bx, by, bw, bh = box
        b_mid_y = by + bh / 2.0
        for row in rows:
            r_top = min(b[1] for b in row)
            r_bot = max(b[1] + b[3] for b in row)
            if (r_top - 8) <= b_mid_y <= (r_bot + 8):
                row.append(box)
                placed = True
                break
        if not placed:
            rows.append([box])

    for row in rows:
        row.sort(key=lambda b: b[0])

    grid_cells: List[Dict[str, Any]] = []
    for r_idx, row in enumerate(rows):
        for c_idx, (x, y, bw, bh) in enumerate(row):
            grid_cells.append({
                "row": r_idx,
                "col": c_idx,
                "bbox": (x, y, bw, bh)
            })

    return grid_cells, True


def extract_table_cells_via_whitespace_projection(
    thresh_img: np.ndarray,
    min_cols: int = 2,
    min_rows: int = 2,
    gutter_min_width: int = 12
) -> Tuple[List[Dict[str, Any]], bool]:
    """
    Recovers borderless table cell structures using Horizontal and Vertical
    Whitespace Histogram Projection profiles (projection profile analysis).

    1. Vertical Projection Profile:
       Sums pixel intensities vertically to detect vertical whitespace valleys (gutters)
       separating borderless printed columns.
       
    2. Horizontal Projection Profile:
       Sums pixel intensities horizontally to detect horizontal whitespace valleys
       separating printed table rows.
       
    3. Grid Reconstruction:
       Computes the Cartesian product of detected row bands and column bands,
       yielding pseudo-grid bounding boxes for borderless documents without relying on borders.

    Returns (grid_cells, has_projection_grid).
    """
    if thresh_img is None or not CV2_AVAILABLE:
        return [], False

    h, w = thresh_img.shape[:2]
    if h < 50 or w < 50:
        return [], False

    # Ensure foreground (text/lines) = 255, background (whitespace) = 0
    if np.mean(thresh_img) > 127:
        inv = cv2.bitwise_not(thresh_img)
    else:
        inv = thresh_img

    # 1. Vertical Projection (Column Gutter Discovery)
    v_proj = np.sum(inv > 0, axis=0)  # shape (w,)
    v_thresh = max(1, int(h * 0.015))  # threshold below which column is considered whitespace gutter

    col_bands: List[Tuple[int, int]] = []
    in_col = False
    c_start = 0

    for x in range(w):
        is_text = v_proj[x] > v_thresh
        if is_text and not in_col:
            in_col = True
            c_start = x
        elif not is_text and in_col:
            gap = 0
            for k in range(x, min(w, x + gutter_min_width)):
                if v_proj[k] <= v_thresh:
                    gap += 1
                else:
                    break
            if gap >= gutter_min_width or x == w - 1:
                in_col = False
                c_end = x
                if (c_end - c_start) >= 20:
                    col_bands.append((c_start, c_end))

    if in_col and (w - c_start) >= 20:
        col_bands.append((c_start, w))

    if len(col_bands) < min_cols:
        return [], False

    # 2. Horizontal Projection (Row Boundary Discovery)
    h_proj = np.sum(inv > 0, axis=1)  # shape (h,)
    h_thresh = max(1, int(w * 0.01))

    row_bands: List[Tuple[int, int]] = []
    in_row = False
    r_start = 0

    for y in range(h):
        is_text = h_proj[y] > h_thresh
        if is_text and not in_row:
            in_row = True
            r_start = y
        elif not is_text and in_row:
            in_row = False
            r_end = y
            if (r_end - r_start) >= 8:
                row_bands.append((r_start, r_end))

    if in_row and (h - r_start) >= 8:
        row_bands.append((r_start, h))

    if len(row_bands) < min_rows:
        return [], False

    # 3. Construct pseudo-grid cells from intersection of row and col bands
    grid_cells: List[Dict[str, Any]] = []
    for r_idx, (r_top, r_bot) in enumerate(row_bands):
        for c_idx, (c_left, c_right) in enumerate(col_bands):
            bw = c_right - c_left
            bh = r_bot - r_top
            grid_cells.append({
                "row": r_idx,
                "col": c_idx,
                "bbox": (c_left, r_top, bw, bh)
            })

    return grid_cells, True


def map_words_to_grid_cells(
    words: List[Dict[str, Any]], grid_cells: List[Dict[str, Any]]
) -> Tuple[List[List[str]], Dict[Tuple[int, int], float]]:
    """
    Maps OCR words into their detected cell bounding boxes.
    Returns (table_data, cell_confidences).
    """
    if not grid_cells:
        return [], {}

    max_row = max(c["row"] for c in grid_cells)
    max_col = max(c["col"] for c in grid_cells)

    grid_matrix = [["" for _ in range(max_col + 1)] for _ in range(max_row + 1)]
    cell_words: Dict[Tuple[int, int], List[Dict[str, Any]]] = {}
    cell_confidences: Dict[Tuple[int, int], float] = {}

    for w in words:
        if not w.get("text", "").strip():
            continue
        wx = w["left"] + w["width"] / 2.0
        wy = w["top"] + w["height"] / 2.0

        for c in grid_cells:
            cx, cy, cw, ch = c["bbox"]
            if cx <= wx <= cx + cw and cy <= wy <= cy + ch:
                cell_words.setdefault((c["row"], c["col"]), []).append(w)
                break

    for r in range(max_row + 1):
        for c in range(max_col + 1):
            wlist = cell_words.get((r, c), [])
            if wlist:
                wlist.sort(key=lambda x: x["left"])
                clean_tokens = [clean_ocr_token(item["text"]) for item in wlist if clean_ocr_token(item["text"])]
                grid_matrix[r][c] = " ".join(clean_tokens)
                c_confs = [item["conf"] for item in wlist if item.get("conf", 0) >= 0]
                cell_confidences[(r, c)] = round(sum(c_confs) / max(len(c_confs), 1), 1) if c_confs else 100.0
            else:
                grid_matrix[r][c] = ""
                cell_confidences[(r, c)] = 100.0

    filtered_matrix = [row for row in grid_matrix if any(cell.strip() for cell in row)]
    return filtered_matrix, cell_confidences


def reconstruct_table_from_words(
    words: List[Dict[str, Any]], raw_text: str = ""
) -> Tuple[List[List[str]], Dict[Tuple[int, int], float]]:
    """
    Reconstructs structured rows and columns from word bounding boxes
    using vertical row clustering and horizontal column gutter analysis.
    Also returns cell-level confidence scores map: (row_idx, col_idx) -> float.
    """
    cell_confidences: Dict[Tuple[int, int], float] = {}

    if not words:
        return parse_text_fallback(raw_text), {}

    valid_words = [w for w in words if w.get("text", "").strip() and w["width"] < 600]
    if not valid_words:
        return parse_text_fallback(raw_text), {}

    heights = [w["height"] for w in valid_words if w["height"] > 6]
    med_h = float(np.median(heights)) if heights else 20.0

    # 1. Cluster words into rows based on vertical baseline overlap
    sorted_words = sorted(valid_words, key=lambda w: (w["top"], w["left"]))

    lines: List[List[Dict[str, Any]]] = []
    for w in sorted_words:
        placed = False
        w_top = w["top"]
        w_bot = w["top"] + w["height"]
        w_mid = (w_top + w_bot) / 2.0

        for line in lines:
            l_med_top = float(np.median([item["top"] for item in line]))
            l_med_bot = float(np.median([item["top"] + item["height"] for item in line]))
            l_height = max(8.0, l_med_bot - l_med_top)

            overlap = min(w_bot, l_med_bot) - max(w_top, l_med_top)
            if overlap >= 0.35 * min(w["height"], l_height) or abs(w_mid - (l_med_top + l_med_bot) / 2.0) <= max(6.0, med_h * 0.4):
                line.append(w)
                placed = True
                break

        if not placed:
            lines.append([w])

    for line in lines:
        line.sort(key=lambda item: item["left"])

    # 2. Estimate column gutter threshold
    gaps: List[float] = []
    for line in lines:
        for i in range(len(line) - 1):
            gap = line[i + 1]["left"] - (line[i]["left"] + line[i]["width"])
            if gap > 0:
                gaps.append(float(gap))

    if gaps:
        median_gap = float(np.median(gaps))
        gutter_threshold = max(24.0, min(median_gap * 2.5, 45.0))
    else:
        gutter_threshold = 28.0

    # 3. Segment rows into cells based on column gutters
    segmented_rows: List[List[str]] = []
    valid_lines: List[List[Dict[str, Any]]] = []
    for line in lines:
        text_content = " ".join(clean_ocr_token(w["text"]) for w in line).strip()
        if not text_content:
            continue
        # Filter out stray noise lines (e.g. solitary punctuation symbols or faint speckles)
        if len(text_content) <= 3 and not any(ch.isalnum() for ch in text_content):
            continue
        if len(line) <= 2 and all(len(clean_ocr_token(w["text"])) <= 1 and w.get("conf", 100) < 70 for w in line):
            continue
        valid_lines.append(line)

    for r_idx, line in enumerate(valid_lines):
        row_cells: List[str] = []
        current_cell_tokens: List[str] = []
        current_cell_confs: List[float] = []
        col_ptr = 0

        for i in range(len(line)):
            w_curr = line[i]
            token = clean_ocr_token(w_curr["text"])
            if token:
                current_cell_tokens.append(token)
                if w_curr.get("conf", -1) >= 0:
                    current_cell_confs.append(float(w_curr["conf"]))

            if i < len(line) - 1:
                w_next = line[i + 1]
                gap = w_next["left"] - (w_curr["left"] + w_curr["width"])
                if gap >= gutter_threshold:
                    if current_cell_tokens:
                        row_cells.append(" ".join(current_cell_tokens))
                        avg_c = round(sum(current_cell_confs) / max(len(current_cell_confs), 1), 1) if current_cell_confs else 100.0
                        cell_confidences[(r_idx, col_ptr)] = avg_c
                        col_ptr += 1
                        current_cell_tokens = []
                        current_cell_confs = []
            else:
                if current_cell_tokens:
                    row_cells.append(" ".join(current_cell_tokens))
                    avg_c = round(sum(current_cell_confs) / max(len(current_cell_confs), 1), 1) if current_cell_confs else 100.0
                    cell_confidences[(r_idx, col_ptr)] = avg_c
                    col_ptr += 1
                    current_cell_tokens = []
                    current_cell_confs = []

        if row_cells:
            segmented_rows.append(row_cells)

    if not segmented_rows:
        return parse_text_fallback(raw_text), {}

    # 4. Normalize column count across all rows
    max_cols = max(len(r) for r in segmented_rows)
    for r_idx, r in enumerate(segmented_rows):
        while len(r) < max_cols:
            r.append("")
            cell_confidences[(r_idx, len(r) - 1)] = 100.0

    return segmented_rows, cell_confidences


def parse_text_fallback(text: str) -> List[List[str]]:
    """
    Intelligent fallback parser using common document delimiters:
    tabs, pipes, commas, semicolons, or 2+ consecutive spaces.
    """
    lines = [line.strip() for line in (text or "").strip().split("\n") if line.strip()]
    if not lines:
        return [["No text detected in document"]]

    table_data: List[List[str]] = []
    for line in lines:
        if "\t" in line:
            row = [clean_ocr_token(c) for c in line.split("\t")]
        elif "|" in line:
            row = [clean_ocr_token(c) for c in line.split("|") if c.strip()]
        elif "," in line and line.count(",") >= 2:
            row = [clean_ocr_token(c) for c in line.split(",")]
        elif ";" in line and line.count(";") >= 2:
            row = [clean_ocr_token(c) for c in line.split(";")]
        else:
            cells = re.split(r"\s{2,}", line)
            row = [clean_ocr_token(c) for c in cells if c.strip()]

        if row:
            table_data.append(row)

    if not table_data:
        return [["No text detected"]]

    max_cols = max(len(r) for r in table_data)
    for r in table_data:
        while len(r) < max_cols:
            r.append("")

    return table_data


# ---------------------------------------------------------------------------
# High-Accuracy Core OCR Pipeline
# ---------------------------------------------------------------------------

def perform_high_accuracy_ocr(
    file_path_or_image: Union[str, Image.Image, np.ndarray],
    preset: str = "document",
    deskew: bool = True,
    perspective_correct: bool = True,
    remove_shadows: bool = True,
    psm: int = 6,
    lang: str = "eng",
    pdf_page: int = 1,
    schema_id: Optional[str] = None
) -> Dict[str, Any]:
    """
    Executes full high-accuracy OCR pipeline:
    1. Preprocessing (perspective correction, shadow removal, deskew, CLAHE, denoising, adaptive binarization)
    2. Neural LSTM Tesseract OCR with coordinate and confidence extraction
    3. Spatial table reconstruction (Morphological Grid Detection or Fallback Gutter Clustering)
    4. SMME Schema Classification & Automated Mathematical Integrity Auditing
    5. Annotated preview generation with color-coded bounding boxes
    """
    global TESSERACT_CMD, TESSDATA_DIR
    if not TESSERACT_CMD:
        TESSERACT_CMD, TESSDATA_DIR = locate_tesseract()

    source_filename = "document"
    is_pdf = False

    if isinstance(file_path_or_image, str):
        source_filename = os.path.basename(file_path_or_image)
        is_pdf = source_filename.lower().endswith(".pdf")

    # Render PDF page if input is a PDF
    if is_pdf:
        if not PDF2IMAGE_AVAILABLE:
            raise RuntimeError("pdf2image/poppler is required to process PDF documents.")
        try:
            pages = convert_from_path(
                file_path_or_image,
                first_page=pdf_page,
                last_page=pdf_page,
                dpi=security_utils.PDF_RENDER_DPI
            )
            if not pages:
                raise ValueError(f"Could not load page {pdf_page} from PDF: {source_filename}")
            image_to_process = pages[0]
        except Exception as e:
            raise RuntimeError(f"Error rendering PDF page {pdf_page}: {e}")
    else:
        image_to_process = file_path_or_image

    # 1. Preprocess image with perspective correction and shadow removal
    preprocessed_cv, prep_info = preprocess_image(
        image_to_process,
        preset=preset,
        deskew=deskew,
        perspective_correct=perspective_correct,
        remove_shadows=remove_shadows
    )
    if len(preprocessed_cv.shape) == 2:
        preprocessed_pil = Image.fromarray(preprocessed_cv)
    else:
        preprocessed_pil = Image.fromarray(cv2.cvtColor(preprocessed_cv, cv2.COLOR_BGR2RGB) if CV2_AVAILABLE else preprocessed_cv)

    # 2. Configure Tesseract flags
    tess_config_parts = [f"--psm {psm}", "--oem 1"]
    if TESSDATA_DIR:
        tess_config_parts.append(f'--tessdata-dir "{TESSDATA_DIR}"')
    tess_config = " ".join(tess_config_parts)

    raw_text = ""
    words_data: List[Dict[str, Any]] = []
    confs: List[float] = []

    if PYTESSERACT_AVAILABLE:
        try:
            # Extract detailed word-level bounding boxes and confidences
            data = pytesseract.image_to_data(
                preprocessed_pil, lang=lang, config=tess_config, output_type=Output.DICT
            )
            n_boxes = len(data["text"])
            for i in range(n_boxes):
                word_text = data["text"][i].strip()
                if not word_text:
                    continue
                try:
                    conf_val = float(data["conf"][i])
                except (ValueError, TypeError):
                    conf_val = -1.0

                if conf_val >= 0:
                    confs.append(conf_val)

                words_data.append({
                    "text": word_text,
                    "left": int(data["left"][i]),
                    "top": int(data["top"][i]),
                    "width": int(data["width"][i]),
                    "height": int(data["height"][i]),
                    "conf": conf_val,
                    "line_num": int(data["line_num"][i]),
                    "block_num": int(data["block_num"][i])
                })

            raw_text = pytesseract.image_to_string(preprocessed_pil, lang=lang, config=tess_config)
        except Exception as e:
            print(f"Pytesseract error during extraction: {e}")
            raw_text = f"[OCR Extraction Error: {e}]"
    else:
        raw_text = "[Tesseract binary not available. Please install tesseract-ocr.]"

    # Compute overall confidence
    avg_confidence = round(float(sum(confs) / max(len(confs), 1)), 1) if confs else 0.0

    # 3. Spatial Table Reconstruction (Morphological Grid -> Whitespace Projection -> Gutter Clustering)
    grid_cells, has_grid = detect_table_cells_opencv(preprocessed_cv)
    cell_confidences: Dict[Tuple[int, int], float] = {}

    if has_grid and len(grid_cells) >= 4:
        table_data, cell_confidences = map_words_to_grid_cells(words_data, grid_cells)
        extraction_method = "morphological_grid"
    else:
        # Borderless fallback 1: Whitespace Histogram Projection Profile Analysis
        ws_cells, has_ws_grid = extract_table_cells_via_whitespace_projection(preprocessed_cv)
        if has_ws_grid and len(ws_cells) >= 4:
            table_data, cell_confidences = map_words_to_grid_cells(words_data, ws_cells)
            extraction_method = "whitespace_projection_grid"
        else:
            # Borderless fallback 2: Word-coordinate gutter and median baseline clustering
            table_data, cell_confidences = reconstruct_table_from_words(words_data, raw_text=raw_text)
            extraction_method = "spatial_gutter_clustering"

    # 4. Schema Identification & Business Classification
    if not schema_id or schema_id == "auto":
        detected_schema = schema_templates.detect_schema(table_data)
    else:
        detected_schema = schema_id

    # 5. Automated Mathematical & Business Audit
    audit_results = audit_engine.audit_document_table(
        table_data,
        schema_id=detected_schema,
        cell_confidences=cell_confidences,
        raw_text=raw_text
    )

    # 6. Generate annotated bounding box overlay preview
    overlay_pil = preprocessed_pil.convert("RGB")
    draw = ImageDraw.Draw(overlay_pil)

    for w in words_data:
        box = (w["left"], w["top"], w["left"] + w["width"], w["top"] + w["height"])
        c = w.get("conf", 0)
        if c >= 80:
            outline_color = (16, 185, 129)   # Emerald Green
        elif c >= 60:
            outline_color = (245, 158, 11)   # Amber Yellow
        else:
            outline_color = (239, 68, 68)    # Coral Red

        draw.rectangle(box, outline=outline_color, width=2)

    return {
        "filename": source_filename,
        "is_pdf": is_pdf,
        "pdf_page": pdf_page,
        "raw_text": raw_text,
        "words": words_data,
        "table_data": table_data,
        "confidence": avg_confidence,
        "word_count": len(words_data),
        "row_count": len(table_data),
        "col_count": len(table_data[0]) if table_data else 0,
        "prep_info": prep_info,
        "preprocessed_image": preprocessed_pil,
        "overlay_image": overlay_pil,
        "schema_id": detected_schema,
        "schema_name": schema_templates.SCHEMAS.get(detected_schema, {}).get("name", "Generic Table"),
        "audit": audit_results,
        "cell_confidences": {f"{r}_{c}": conf for (r, c), conf in cell_confidences.items()},
        "extraction_method": extraction_method
    }


# ---------------------------------------------------------------------------
# Multi-Page Document & Batch Processing
# ---------------------------------------------------------------------------

def process_document_all_pages(
    file_path: str,
    preset: str = "document",
    deskew: bool = True,
    perspective_correct: bool = True,
    remove_shadows: bool = True,
    psm: int = 6,
    lang: str = "eng",
    max_pages: Optional[int] = None,
    schema_id: Optional[str] = None
) -> List[Dict[str, Any]]:
    """
    Processes all pages of an image or PDF document.
    """
    is_pdf = file_path.lower().endswith(".pdf")
    if not is_pdf:
        # Single image
        res = perform_high_accuracy_ocr(
            file_path,
            preset=preset,
            deskew=deskew,
            perspective_correct=perspective_correct,
            remove_shadows=remove_shadows,
            psm=psm,
            lang=lang,
            schema_id=schema_id
        )
        return [res]

    # PDF processing
    if not PDF2IMAGE_AVAILABLE:
        raise RuntimeError("pdf2image/poppler is required to process PDF documents.")

    # Determine total page count via pypdf or pdfinfo_from_path
    total_pages = 1
    try:
        import pypdf
        reader = pypdf.PdfReader(file_path)
        total_pages = max(1, len(reader.pages))
    except Exception:
        try:
            from pdf2image import pdfinfo_from_path
            info = pdfinfo_from_path(file_path)
            total_pages = max(1, int(info.get("Pages", 1)))
        except Exception:
            total_pages = 1

    effective_max = min(max_pages, security_utils.MAX_PDF_PAGES) if (max_pages and max_pages > 0) else security_utils.MAX_PDF_PAGES
    total_pages = min(total_pages, effective_max)

    results = []
    for page_num in range(1, total_pages + 1):
        try:
            res = perform_high_accuracy_ocr(
                file_path,
                preset=preset,
                deskew=deskew,
                perspective_correct=perspective_correct,
                remove_shadows=remove_shadows,
                psm=psm,
                lang=lang,
                pdf_page=page_num,
                schema_id=schema_id
            )
            results.append(res)
        except Exception as e:
            results.append({
                "filename": os.path.basename(file_path),
                "is_pdf": True,
                "pdf_page": page_num,
                "raw_text": f"Error on page {page_num}: {e}",
                "words": [],
                "table_data": [[f"Error on page {page_num}"]],
                "confidence": 0.0,
                "word_count": 0,
                "row_count": 1,
                "col_count": 1,
                "prep_info": {},
                "preprocessed_image": None,
                "overlay_image": None,
                "schema_id": "generic",
                "schema_name": "Generic Table",
                "audit": {},
                "cell_confidences": {},
                "extraction_method": "error"
            })

    return results


def batch_process_files(
    file_paths: List[str],
    preset: str = "document",
    deskew: bool = True,
    perspective_correct: bool = True,
    remove_shadows: bool = True,
    psm: int = 6,
    lang: str = "eng",
    max_workers: int = 4,
    progress_callback: Optional[Any] = None,
    schema_id: Optional[str] = None
) -> Dict[str, Any]:
    """
    Processes a large batch of image and PDF files concurrently.
    Returns aggregated results with per-file details, timing, and error handling.
    """
    start_time = datetime.now()
    results_by_file: Dict[str, List[Dict[str, Any]]] = {}
    results_list: List[Optional[Tuple[str, List[Dict[str, Any]]]]] = [None] * len(file_paths)
    errors: List[Dict[str, str]] = []
    completed_count = 0
    total_files = len(file_paths)

    def _worker(idx: int, path: str):
        try:
            return idx, path, process_document_all_pages(
                path,
                preset=preset,
                deskew=deskew,
                perspective_correct=perspective_correct,
                remove_shadows=remove_shadows,
                psm=psm,
                lang=lang,
                schema_id=schema_id
            ), None
        except Exception as exc:
            return idx, path, None, str(exc)

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        future_map = {executor.submit(_worker, i, path): (i, path) for i, path in enumerate(file_paths)}
        for future in as_completed(future_map):
            completed_count += 1
            idx, path, res_list, err = future.result()
            if err:
                errors.append({"file": os.path.basename(path), "error": err})
            else:
                results_list[idx] = (path, res_list)
                results_by_file[path] = res_list

            if progress_callback:
                progress_callback(completed_count, total_files, os.path.basename(path))

    valid_items = [item for item in results_list if item is not None]
    all_pages = [page for _, pages in valid_items for page in pages]
    confs = [p["confidence"] for p in all_pages if p.get("confidence", 0) > 0]
    avg_conf = round(sum(confs) / max(len(confs), 1), 1) if confs else 0.0
    elapsed_seconds = (datetime.now() - start_time).total_seconds()

    return {
        "total_files": total_files,
        "processed_files": len(valid_items),
        "total_pages": len(all_pages),
        "average_confidence": avg_conf,
        "elapsed_seconds": round(elapsed_seconds, 2),
        "items": valid_items,
        "results": results_by_file,
        "errors": errors
    }


# ---------------------------------------------------------------------------
# Multi-Format Export Functions
# ---------------------------------------------------------------------------

def export_to_excel(
    table_data: List[List[str]],
    output_path: str,
    title: str = "Extracted Data",
    provenance: Optional[List[Dict[str, Any]]] = None
) -> str:
    """
    Exports structured table data into a professionally styled Excel workbook.
    Features:
    - Slate header with white bold typography
    - Subtle zebra striping for rows
    - Clean border styling
    - Auto-column width fitting with padding
    - Numeric cell type detection (currency, float, integer)
    """
    if not OPENPYXL_AVAILABLE:
        # Fallback to CSV
        csv_path = output_path.replace(".xlsx", ".csv")
        export_to_csv(table_data, csv_path)
        return csv_path

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = title[:31]  # Excel tab name max 31 chars

    # Styling components
    header_font = Font(name="Segoe UI", size=11, bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="1F2937", end_color="1F2937", fill_type="solid")
    regular_font = Font(name="Segoe UI", size=10, color="111827")
    zebra_fill = PatternFill(start_color="F9FAFB", end_color="F9FAFB", fill_type="solid")

    center_align = Alignment(horizontal="center", vertical="center")
    left_align = Alignment(horizontal="left", vertical="center")
    right_align = Alignment(horizontal="right", vertical="center")

    thin_border = Border(
        left=Side(style="thin", color="E5E7EB"),
        right=Side(style="thin", color="E5E7EB"),
        top=Side(style="thin", color="E5E7EB"),
        bottom=Side(style="thin", color="E5E7EB"),
    )

    for row_idx, row in enumerate(table_data, start=1):
        for col_idx, cell_value in enumerate(row, start=1):
            val_str = str(cell_value).strip() if cell_value is not None else ""
            cell_val: Any = val_str
            alignment = left_align

            # Detect and convert numeric/currency values for Excel formulas
            if row_idx > 1 and val_str:
                clean_num = re.sub(r"^[^\d\-]+", "", val_str).replace(",", "")
                if re.match(r"^-?\d+(\.\d+)?$", clean_num):
                    try:
                        cell_val = float(clean_num) if "." in clean_num else int(clean_num)
                        alignment = right_align
                    except ValueError:
                        cell_val = security_utils.sanitize_spreadsheet_cell(val_str)
                else:
                    cell_val = security_utils.sanitize_spreadsheet_cell(val_str)
            else:
                cell_val = security_utils.sanitize_spreadsheet_cell(val_str)

            cell = ws.cell(row=row_idx, column=col_idx, value=cell_val)
            cell.border = thin_border

            if row_idx == 1:
                cell.font = header_font
                cell.fill = header_fill
                cell.alignment = center_align
                ws.row_dimensions[row_idx].height = 28
            else:
                cell.font = regular_font
                cell.alignment = alignment
                ws.row_dimensions[row_idx].height = 20
                if row_idx % 2 == 0:
                    cell.fill = zebra_fill

    # Auto-adjust column widths with safety padding
    for col in ws.columns:
        max_len = 0
        col_letter = get_column_letter(col[0].column)
        for cell in col:
            v = str(cell.value or "")
            if len(v) > max_len:
                max_len = len(v)
        ws.column_dimensions[col_letter].width = max(max_len + 4, 12)

    # Optional Audit Trail worksheet for cell-level provenance
    if provenance:
        ws_audit = wb.create_sheet(title="Audit Trail")
        audit_headers = ["Row", "Col", "Value", "Source", "Updated At", "Actor"]
        for c_idx, h in enumerate(audit_headers, start=1):
            c = ws_audit.cell(row=1, column=c_idx, value=h)
            c.font = header_font
            c.fill = header_fill
            c.alignment = center_align
        for r_idx, entry in enumerate(provenance, start=2):
            vals = [
                entry.get("row", ""),
                entry.get("col", ""),
                security_utils.sanitize_spreadsheet_cell(entry.get("value", "")),
                entry.get("source", ""),
                entry.get("updated_at", ""),
                entry.get("actor", ""),
            ]
            for c_idx, v in enumerate(vals, start=1):
                ws_audit.cell(row=r_idx, column=c_idx, value=v).font = regular_font

    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    wb.save(output_path)
    return output_path


def export_batch_to_excel(batch_result: Dict[str, Any], output_path: str, title: str = "Batch OCR Summary") -> str:
    """
    Creates a single consolidated master Excel workbook with:
    - Sheet 1: Summary Index (Document Name, Status, Accuracy %, Rows, Cols, Page count)
    - Sheet 2..N: One sheet per processed document/page.
    """
    if not OPENPYXL_AVAILABLE:
        return output_path

    wb = openpyxl.Workbook()
    ws_summary = wb.active
    ws_summary.title = "Summary Index"

    # Header styling
    header_font = Font(name="Segoe UI", size=11, bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="1F2937", end_color="1F2937", fill_type="solid")
    regular_font = Font(name="Segoe UI", size=10, color="111827")
    thin_border = Border(
        left=Side(style="thin", color="E5E7EB"),
        right=Side(style="thin", color="E5E7EB"),
        top=Side(style="thin", color="E5E7EB"),
        bottom=Side(style="thin", color="E5E7EB")
    )
    center_align = Alignment(horizontal="center", vertical="center")
    left_align = Alignment(horizontal="left", vertical="center")

    summary_headers = ["No.", "File Name", "Page", "Status", "Accuracy (%)", "Rows", "Columns", "Word Count"]
    for col_idx, h in enumerate(summary_headers, start=1):
        c = ws_summary.cell(row=1, column=col_idx, value=h)
        c.font = header_font
        c.fill = header_fill
        c.alignment = center_align
        c.border = thin_border
    ws_summary.row_dimensions[1].height = 28

    row_ptr = 2
    used_sheet_names = set(["Summary Index"])
    file_idx = 1

    items_to_process = batch_result.get("items")
    if not items_to_process:
        items_to_process = list(batch_result.get("results", {}).items())

    for filepath, pages in items_to_process:
        base_name = os.path.basename(filepath)
        for page_data in pages:
            page_num = page_data.get("pdf_page", 1)
            conf = page_data.get("confidence", 0.0)
            rows = page_data.get("row_count", 0)
            cols = page_data.get("col_count", 0)
            words = page_data.get("word_count", 0)
            status = "Success" if rows > 0 else "No Data"

            row_vals = [file_idx, base_name, page_num, status, f"{conf:.1f}%", rows, cols, words]
            for col_idx, val in enumerate(row_vals, start=1):
                c = ws_summary.cell(row=row_ptr, column=col_idx, value=val)
                c.font = regular_font
                c.alignment = center_align if col_idx not in (2,) else left_align
                c.border = thin_border
            ws_summary.row_dimensions[row_ptr].height = 20
            row_ptr += 1

            # Create individual tab for this document/page
            clean_name = re.sub(r'[\\/*?:\[\]]', '', base_name)[:20]
            sheet_title = f"{clean_name}_p{page_num}" if len(pages) > 1 else clean_name
            s_name = sheet_title[:30]
            counter = 1
            while s_name in used_sheet_names:
                s_name = f"{sheet_title[:25]}_{counter}"
                counter += 1
            used_sheet_names.add(s_name)

            ws_doc = wb.create_sheet(title=s_name)
            table_data = page_data.get("table_data", [])
            for r_idx, r in enumerate(table_data, start=1):
                for c_idx, cell_value in enumerate(r, start=1):
                    cell = ws_doc.cell(
                        row=r_idx,
                        column=c_idx,
                        value=security_utils.sanitize_spreadsheet_cell(cell_value)
                    )
                    cell.border = thin_border
                    if r_idx == 1:
                        cell.font = header_font
                        cell.fill = header_fill
                        cell.alignment = center_align
                    else:
                        cell.font = regular_font
                        cell.alignment = left_align
            # Column auto-width
            for col in ws_doc.columns:
                max_l = max(len(str(c.value or "")) for c in col)
                col_letter = get_column_letter(col[0].column)
                ws_doc.column_dimensions[col_letter].width = max(max_l + 4, 12)

        file_idx += 1

    # Adjust summary index column widths
    for col in ws_summary.columns:
        max_l = max(len(str(c.value or "")) for c in col)
        col_letter = get_column_letter(col[0].column)
        ws_summary.column_dimensions[col_letter].width = max(max_l + 4, 12)

    # Optional Audit Trail worksheet for cell-level provenance
    if provenance:
        ws_audit = wb.create_sheet(title="Audit Trail")
        audit_headers = ["Row", "Col", "Value", "Source", "Updated At", "Actor"]
        for c_idx, h in enumerate(audit_headers, start=1):
            c = ws_audit.cell(row=1, column=c_idx, value=h)
            c.font = header_font
            c.fill = header_fill
            c.alignment = center_align
        for r_idx, entry in enumerate(provenance, start=2):
            vals = [
                entry.get("row", ""),
                entry.get("col", ""),
                security_utils.sanitize_spreadsheet_cell(entry.get("value", "")),
                entry.get("source", ""),
                entry.get("updated_at", ""),
                entry.get("actor", ""),
            ]
            for c_idx, v in enumerate(vals, start=1):
                ws_audit.cell(row=r_idx, column=c_idx, value=v).font = regular_font

    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    wb.save(output_path)
    return output_path


def export_batch_to_zip(batch_result: Dict[str, Any], zip_output_path: str, temp_dir: Optional[str] = None) -> str:
    """
    Creates a ZIP archive containing individual Excel workbooks and CSV files
    for all documents processed in a batch.
    """
    os.makedirs(os.path.dirname(os.path.abspath(zip_output_path)), exist_ok=True)
    base_temp = temp_dir or os.path.dirname(os.path.abspath(zip_output_path))
    staging_dir = os.path.join(base_temp, f"batch_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}")
    os.makedirs(staging_dir, exist_ok=True)

    try:
        items_to_process = batch_result.get("items")
        if not items_to_process:
            items_to_process = list(batch_result.get("results", {}).items())

        for filepath, pages in items_to_process:
            base_name = os.path.splitext(os.path.basename(filepath))[0]
            for p_idx, page_data in enumerate(pages, start=1):
                suffix = f"_p{p_idx}" if len(pages) > 1 else ""
                table_data = page_data.get("table_data", [])

                excel_name = f"{base_name}{suffix}.xlsx"
                excel_target = os.path.join(staging_dir, excel_name)
                export_to_excel(table_data, excel_target, title=f"Page {p_idx}")

                csv_name = f"{base_name}{suffix}.csv"
                csv_target = os.path.join(staging_dir, csv_name)
                export_to_csv(table_data, csv_target)

        # Build zip
        with zipfile.ZipFile(zip_output_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for root, _, files in os.walk(staging_dir):
                for f in files:
                    file_path = os.path.join(root, f)
                    arcname = os.path.relpath(file_path, staging_dir)
                    zf.write(file_path, arcname)

    finally:
        # Clean up staging directory
        shutil.rmtree(staging_dir, ignore_errors=True)

    return zip_output_path


def export_to_csv(table_data: List[List[str]], output_path: str) -> str:
    """Exports table data to UTF-8 encoded CSV with formula-injection protection."""
    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    with open(output_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        for row in table_data:
            writer.writerow([security_utils.sanitize_spreadsheet_cell(cell) for cell in row])
    return output_path


def export_to_docx(table_data: List[List[str]], raw_text: str, output_path: str, title: str = "ImageSense OCR Extraction") -> str:
    """Exports extracted table and raw OCR text into Microsoft Word (.docx)."""
    if not DOCX_AVAILABLE:
        raise RuntimeError("python-docx is not installed.")

    doc = docx.Document()
    h1 = doc.add_heading(title, level=0)
    h1.style.font.name = "Segoe UI"

    doc.add_paragraph(f"Extracted on: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    doc.add_paragraph(f"Rows: {len(table_data)} | Columns: {len(table_data[0]) if table_data else 0}")

    doc.add_heading("Extracted Table Data", level=1)
    if table_data:
        table = doc.add_table(rows=len(table_data), cols=len(table_data[0]))
        table.style = "Table Grid"
        for r_idx, row in enumerate(table_data):
            for c_idx, cell_value in enumerate(row):
                cell = table.cell(r_idx, c_idx)
                cell.text = str(cell_value)
                if r_idx == 0:
                    for paragraph in cell.paragraphs:
                        for run in paragraph.runs:
                            run.bold = True

    doc.add_heading("Raw Recognized Text", level=1)
    doc.add_paragraph(raw_text)

    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    doc.save(output_path)
    return output_path


def export_to_json(
    table_data: List[List[str]],
    raw_text: str,
    confidence: float,
    output_path: str,
    provenance: Optional[List[Dict[str, Any]]] = None
) -> str:
    """Exports OCR results to structured JSON."""
    os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
    payload = {
        "confidence": confidence,
        "row_count": len(table_data),
        "col_count": len(table_data[0]) if table_data else 0,
        "headers": table_data[0] if table_data else [],
        "rows": table_data[1:] if len(table_data) > 1 else [],
        "full_table": table_data,
        "raw_text": raw_text,
        "provenance": provenance or []
    }
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
    return output_path


def export_to_sage_pastel(
    table_data: List[List[str]],
    output_path: str,
    doc_type: str = "Tax Invoice",
    mapping_config: Optional[Any] = None
) -> str:
    """Exports table data to Sage Pastel / Sage Business Cloud CSV format."""
    return schema_templates.export_to_sage_pastel_csv(
        table_data, output_path, doc_type=doc_type, mapping_config=mapping_config
    )


def export_to_xero(
    table_data: List[List[str]],
    output_path: str,
    contact_name: Optional[str] = None,
    invoice_number: Optional[str] = None,
    invoice_date: str = "",
    mapping_config: Optional[Any] = None
) -> str:
    """Exports table data to Xero Bill / Invoice Import CSV format."""
    return schema_templates.export_to_xero_csv(
        table_data, output_path, contact_name=contact_name, invoice_number=invoice_number,
        invoice_date=invoice_date, mapping_config=mapping_config
    )


def export_to_quickbooks(
    table_data: List[List[str]],
    output_path: str,
    vendor_name: Optional[str] = None,
    invoice_no: Optional[str] = None,
    invoice_date: str = "",
    mapping_config: Optional[Any] = None
) -> str:
    """Exports table data to QuickBooks Online Bill Import CSV format."""
    return schema_templates.export_to_quickbooks_csv(
        table_data, output_path, vendor_name=vendor_name, invoice_no=invoice_no,
        invoice_date=invoice_date, mapping_config=mapping_config
    )

