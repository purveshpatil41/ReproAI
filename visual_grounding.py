from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

from schemas import UIElement


def _load_font(size: int = 14) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    """Load a readable font with a safe fallback."""
    for font_name in ("arial.ttf", "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(font_name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def annotate_screenshot(
    raw_path: str | Path,
    elements: list[UIElement],
    output_path: str | Path,
) -> Path:
    """Overlay Set-of-Mark bounding boxes and numbered badges onto a screenshot."""
    raw_path = Path(raw_path)
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with Image.open(raw_path).convert("RGB") as img:
        draw = ImageDraw.Draw(img)
        font = _load_font(14)

        for elem in elements:
            x1 = elem.bbox.x
            y1 = elem.bbox.y
            x2 = x1 + elem.bbox.width
            y2 = y1 + elem.bbox.height

            # Draw bounding box around the interactive element
            draw.rectangle([x1, y1, x2, y2], outline="#EF4444", width=2)

            # Draw numbered badge at the top-left corner (clamped inside image)
            label = str(elem.element_id)
            text_bbox = draw.textbbox((0, 0), label, font=font)
            tw = text_bbox[2] - text_bbox[0]
            th = text_bbox[3] - text_bbox[1]
            pad_x, pad_y = 5, 2

            badge_w = tw + pad_x * 2
            badge_h = th + pad_y * 2
            badge_x = max(0.0, min(x1, img.width - badge_w))
            badge_y = max(0.0, y1 - badge_h) if y1 >= badge_h else y1

            draw.rectangle(
                [badge_x, badge_y, badge_x + badge_w, badge_y + badge_h],
                fill="#EF4444",
            )
            draw.text(
                (badge_x + pad_x, badge_y + pad_y),
                label,
                fill="#FFFFFF",
                font=font,
            )

        img.save(output_path)

    return output_path
