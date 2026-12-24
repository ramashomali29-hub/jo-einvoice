"""Turns an uploaded invoice (PDF, PNG, JPG) into clean page images for the reader agent."""
import base64
import io

import pypdfium2
from PIL import Image, ImageOps

MAX_BYTES = 10 * 1024 * 1024
MAX_PIXELS = 50_000_000
MAX_PAGES = 3
LONG_SIDE = 2000


class FileError(ValueError):
    """The file cannot be used; the message is safe to show to the user."""


def page_images(data: bytes) -> list[bytes]:
    """Return each page as JPEG. The type is checked from the content, not from the file name."""
    if len(data) > MAX_BYTES:
        raise FileError("The file is larger than 10 MB.")
    if data.startswith(b"%PDF"):
        try:
            pdf = pypdfium2.PdfDocument(data)
        except pypdfium2.PdfiumError:
            raise FileError("The PDF is damaged or has a password.")
        try:
            if len(pdf) > MAX_PAGES:
                raise FileError(f"The PDF has {len(pdf)} pages; the limit is {MAX_PAGES}.")
            images = []
            for page in pdf:
                images.append(page.render(scale=min(200 / 72, LONG_SIDE / max(page.get_size()))).to_pil())
        finally:
            pdf.close()
    elif data.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff")):
        try:
            image = Image.open(io.BytesIO(data))
            if image.width * image.height > MAX_PIXELS:
                raise FileError("The image is too large.")
            images = [ImageOps.exif_transpose(image)]
        except (OSError, Image.DecompressionBombError):
            raise FileError("The image is damaged.")
    else:
        raise FileError("Only PDF, PNG and JPG files are accepted.")
    return [_jpeg(i) for i in images]


def _jpeg(image: Image.Image) -> bytes:
    """Re-encoding also drops hidden data such as the location a photo was taken."""
    image = image.convert("RGB")
    image.thumbnail((LONG_SIDE, LONG_SIDE))
    out = io.BytesIO()
    image.save(out, "JPEG", quality=90)
    return out.getvalue()


def image_blocks(images: list[bytes]) -> list[dict]:
    return [{"type": "image", "base64": base64.b64encode(i).decode(), "mime_type": "image/jpeg"} for i in images]
