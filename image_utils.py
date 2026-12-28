import io
from typing import Optional, Tuple
from PIL import Image, ImageDraw, ImageFilter, ImageOps, ImageFont


def _sample_edge_color(img: Image.Image) -> Tuple[int, int, int]:
    """Sample median/average RGB color along the outer corners so padding blends seamlessly."""
    w, h = img.size
    pts = [
        (0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1),
        (w // 2, 0), (w // 2, h - 1), (0, h // 2), (w - 1, h // 2),
    ]
    samples = []
    for x, y in pts:
        try:
            px = img.getpixel((max(0, min(w - 1, x)), max(0, min(h - 1, y))))
            if isinstance(px, tuple) and len(px) >= 3:
                samples.append((int(px[0]), int(px[1]), int(px[2])))
        except Exception:
            pass
    if not samples:
        return (255, 255, 255)
    r = sorted(p[0] for p in samples)[len(samples) // 2]
    g = sorted(p[1] for p in samples)[len(samples) // 2]
    b = sorted(p[2] for p in samples)[len(samples) // 2]
    return (r, g, b)


def prepare_user_image(image_bytes: bytes, target_ratio: str = "16:9", max_side_limit: int = 1600) -> bytes:
    """
    Prepare user-provided reference image WITHOUT cropping any part of it.
    - Composites transparent PNGs onto a clean white background.
    - Pads extreme aspect ratios (< 2:5 or > 5:2) onto a seamless edge-matched canvas
      so video/image models never reject tall/wide character references.
    - Ensures dimensions are within [320, max_side_limit] and optimizes JPEG size.
    """
    MIN_ASPECT = 0.42  # safely above 2:5 (0.40)
    MAX_ASPECT = 2.38  # safely below 5:2 (2.50)

    img = Image.open(io.BytesIO(image_bytes))
    orig_fmt = (img.format or "").upper()
    exif_orient = 1
    try:
        exif = img.getexif()
        if exif:
            exif_orient = int(exif.get(274, 1) or 1)
    except Exception:
        exif_orient = 1

    w, h = img.size
    aspect = (w / float(h)) if h > 0 else 1.0
    # Zero-copy fast path: already clean RGB JPEG within safe aspect ratio, bounds & size
    if (
        orig_fmt == "JPEG"
        and img.mode == "RGB"
        and exif_orient == 1
        and MIN_ASPECT <= aspect <= MAX_ASPECT
        and min(w, h) >= 320
        and max(w, h) <= max_side_limit
        and len(image_bytes) <= 450_000
    ):
        return image_bytes

    if exif_orient != 1:
        img = ImageOps.exif_transpose(img)

    # Composite transparent PNGs onto a white background instead of turning alpha black
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.split()[3])
        img = bg
    elif img.mode != "RGB":
        img = img.convert("RGB")

    # Pad extreme tall/wide images into [MIN_ASPECT, MAX_ASPECT] without cropping any content
    w, h = img.size
    if w > 0 and h > 0:
        cur_aspect = w / float(h)
        if cur_aspect < MIN_ASPECT:
            new_w = int(round(h * MIN_ASPECT))
            pad_col = _sample_edge_color(img)
            canvas = Image.new("RGB", (new_w, h), pad_col)
            canvas.paste(img, ((new_w - w) // 2, 0))
            img = canvas
        elif cur_aspect > MAX_ASPECT:
            new_h = int(round(w / MAX_ASPECT))
            pad_col = _sample_edge_color(img)
            canvas = Image.new("RGB", (w, new_h), pad_col)
            canvas.paste(img, (0, (new_h - h) // 2))
            img = canvas

    w, h = img.size
    # Ensure minimum dimension >= 320px while keeping aspect ratio
    min_side = min(w, h)
    if min_side < 320 and min_side > 0:
        scale = 320.0 / min_side
        w = int(round(w * scale))
        h = int(round(h * scale))
        img = img.resize((w, h), Image.Resampling.LANCZOS)

    # Cap maximum dimension for crisp, fast-uploading references
    max_side = max(w, h)
    if max_side > max_side_limit:
        scale = float(max_side_limit) / max_side
        w = int(round(w * scale))
        h = int(round(h * scale))
        img = img.resize((w, h), Image.Resampling.LANCZOS)

    out_buf = io.BytesIO()
    img.save(out_buf, format="JPEG", quality=86, optimize=True)
    return out_buf.getvalue()


def generate_text_seed_image(ratio: str = "16:9") -> bytes:
    """
    Generate an aesthetic background image to seed Text-to-Video
    when the user has not uploaded a photo.
    """
    dimensions = {
        "16:9": (1280, 720),
        "9:16": (720, 1280),
        "1:1": (960, 960)
    }
    width, height = dimensions.get(ratio, (1280, 720))

    # Create smooth dark modern gradient
    img = Image.new("RGB", (width, height), color=(20, 24, 33))

    # Soft ambient glows
    glow1 = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    glow_draw = ImageDraw.Draw(glow1)

    cx1, cy1 = int(width * 0.3), int(height * 0.4)
    r1 = int(min(width, height) * 0.45)
    glow_draw.ellipse([cx1 - r1, cy1 - r1, cx1 + r1, cy1 + r1], fill=(45, 75, 115, 130))

    cx2, cy2 = int(width * 0.7), int(height * 0.6)
    r2 = int(min(width, height) * 0.5)
    glow_draw.ellipse([cx2 - r2, cy2 - r2, cx2 + r2, cy2 + r2], fill=(60, 40, 90, 110))

    glow1 = glow1.filter(ImageFilter.GaussianBlur(radius=80))
    img.paste(glow1, (0, 0), glow1)

    out_buf = io.BytesIO()
    img.save(out_buf, format="JPEG", quality=95)
    return out_buf.getvalue()


def _draw_grid_lines(
    target_img: Image.Image,
    rows: int = 3,
    cols: int = 3,
    thickness: Optional[int] = None,
    thickness_mode: str = "thick",
    color: str = "contrast",
    show_border: bool = True,
    show_labels: bool = False,
    label_bg: Tuple[int, ...] = (0, 0, 0),
    label_fg: Tuple[int, ...] = (255, 255, 255),
) -> Image.Image:
    w, h = target_img.size
    rows = max(1, min(rows, 50))
    cols = max(1, min(cols, 50))
    min_dim = min(w, h)

    min_cell = min(w / cols, h / rows)
    if thickness and thickness > 0:
        actual_thickness = max(2, min(thickness, int(min_dim * 0.15)))
    else:
        mode_multipliers = {
            "thin": 0.0035,
            "medium": 0.007,
            "thick": 0.012,
            "heavy": 0.019,
        }
        mode_key = thickness_mode.lower()
        mult = mode_multipliers.get(mode_key, 0.012)
        min_px = 2 if mode_key == "thin" else 4 if mode_key == "medium" else 6
        actual_thickness = max(min_px, int(round(min_dim * mult)))
        max_for_cell = max(2, int(min_cell * 0.18))
        if actual_thickness > max_for_cell:
            actual_thickness = max_for_cell

    color_map = {
        "contrast": ((255, 255, 255), (0, 0, 0)),
        "white": ((255, 255, 255), (0, 0, 0)),
        "black": ((0, 0, 0), (255, 255, 255)),
        "red": ((255, 40, 40), (0, 0, 0)),
        "green": ((0, 255, 80), (0, 0, 0)),
        "yellow": ((255, 225, 0), (0, 0, 0)),
        "cyan": ((0, 230, 255), (0, 0, 0)),
    }
    fg_col, bg_col = color_map.get(color.lower(), color_map["contrast"])
    is_rgba = target_img.mode == "RGBA"
    if is_rgba:
        fg_col = (*fg_col, 255)
        bg_col = (*bg_col, 255)

    outline_extra = max(1, int(round(actual_thickness * 0.35)))
    total_thickness = actual_thickness + outline_extra * 2 if bg_col else actual_thickness

    draw = ImageDraw.Draw(target_img)

    v_xs = [int(round(w * i / cols)) for i in range(1, cols)]
    h_ys = [int(round(h * j / rows)) for j in range(1, rows)]

    if bg_col:
        if show_border:
            draw.rectangle([0, 0, w - 1, h - 1], outline=bg_col, width=total_thickness)
        for x in v_xs:
            draw.line([(x, 0), (x, h)], fill=bg_col, width=total_thickness)
        for y in h_ys:
            draw.line([(0, y), (w, y)], fill=bg_col, width=total_thickness)

    if show_border:
        draw.rectangle([0, 0, w - 1, h - 1], outline=fg_col, width=actual_thickness)
    for x in v_xs:
        draw.line([(x, 0), (x, h)], fill=fg_col, width=actual_thickness)
    for y in h_ys:
        draw.line([(0, y), (w, y)], fill=fg_col, width=actual_thickness)

    if show_labels and min_dim >= 200:
        cell_w = w / cols
        cell_h = h / rows
        font_size = max(10, min(28, int(min(cell_w, cell_h) * 0.24)))
        try:
            font = ImageFont.load_default(size=font_size)
        except TypeError:
            font = ImageFont.load_default()
        for r in range(rows):
            for c in range(cols):
                label = f"{chr(65 + c)}{r + 1}"
                offset = max(3, min(8, int(min(cell_w, cell_h) * 0.08)))
                lx = int(c * cell_w + actual_thickness + offset)
                ly = int(r * cell_h + actual_thickness + offset)
                tb = draw.textbbox((lx, ly), label, font=font)
                pad = 2
                draw.rectangle([tb[0] - pad, tb[1] - pad, tb[2] + pad, tb[3] + pad], fill=label_bg)
                draw.text((lx, ly), label, fill=label_fg, font=font)
    return target_img


def render_grid_overlay_png(
    width: int,
    height: int,
    rows: int = 3,
    cols: int = 3,
    thickness: Optional[int] = None,
    thickness_mode: str = "thick",
    color: str = "contrast",
    show_border: bool = True,
    show_labels: bool = False,
) -> bytes:
    """Render a transparent RGBA PNG grid overlay of exact (width, height) for video compositing."""
    canvas = Image.new("RGBA", (max(2, int(width)), max(2, int(height))), (0, 0, 0, 0))
    _draw_grid_lines(
        canvas,
        rows=rows,
        cols=cols,
        thickness=thickness,
        thickness_mode=thickness_mode,
        color=color,
        show_border=show_border,
        show_labels=show_labels,
        label_bg=(0, 0, 0, 220),
        label_fg=(255, 255, 255, 255),
    )
    out = io.BytesIO()
    canvas.save(out, format="PNG")
    return out.getvalue()


def overlay_grid(
    image_bytes: bytes,
    rows: int = 3,
    cols: int = 3,
    thickness: Optional[int] = None,
    thickness_mode: str = "thick",
    color: str = "contrast",
    show_border: bool = True,
    show_labels: bool = False,
) -> bytes:
    """
    Overlays a prominent, thick grid onto an image.
    Supports customizable rows x cols (e.g. 3x3, 4x4, 2x2, 5x5, 8x8), line thickness,
    and colors (contrast, white, black, red, green, yellow, cyan).
    Default 'contrast' draws a high-visibility dual-tone line (white core with black outline)
    guaranteed to be clearly visible against any dark, bright, or textured background.
    """
    img = Image.open(io.BytesIO(image_bytes))
    img = ImageOps.exif_transpose(img)

    # Composite transparent PNGs onto a clean white background
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        bg = Image.new("RGB", rgba.size, (255, 255, 255))
        bg.paste(rgba, mask=rgba.split()[3])
        img = bg
    elif img.mode != "RGB":
        img = img.convert("RGB")

    _draw_grid_lines(
        img,
        rows=rows,
        cols=cols,
        thickness=thickness,
        thickness_mode=thickness_mode,
        color=color,
        show_border=show_border,
        show_labels=show_labels,
    )

    out_buf = io.BytesIO()
    img.save(out_buf, format="JPEG", quality=95)
    return out_buf.getvalue()
