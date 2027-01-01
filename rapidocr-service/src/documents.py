"""Turns uploaded bytes into images and PDF pages. Nothing is written to disk."""

from collections.abc import Callable, Iterator
from contextlib import closing
from dataclasses import dataclass
from io import BytesIO
from threading import Lock

from PIL import Image, ImageOps
import pypdfium2 as pdfium

IMAGE_FORMATS = ("JPEG", "PNG", "WEBP")
# Below this many readable characters, a page is treated as a scan.
MIN_EMBEDDED_CHARS = 32
ROTATIONS = {
    90: Image.Transpose.ROTATE_270,  # Pillow counts counterclockwise.
    180: Image.Transpose.ROTATE_180,
    270: Image.Transpose.ROTATE_90,
}
# PDFium is not thread-safe, even across separate documents.
_pdfium = Lock()


class DocumentError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Page:
    index: int
    total: int
    text: str
    method: str  # "text" when embedded in the PDF, otherwise "ocr".


def is_pdf(data: bytes) -> bool:
    return b"%PDF-" in data[:1024]


def load_image(data: bytes, max_dimension: int, rotation: int = 0) -> Image.Image:
    """Decode an upright RGB image. Rotation is clockwise, applied after EXIF."""
    try:
        with Image.open(BytesIO(data), formats=IMAGE_FORMATS) as image:
            if getattr(image, "n_frames", 1) != 1:
                raise DocumentError(415, "unsupported_type", "Animated images are not supported.")
            if max(image.size) > max_dimension:
                raise DocumentError(
                    422,
                    "image_too_large",
                    f"The image exceeds {max_dimension} pixels on its longest side.",
                )
            upright = ImageOps.exif_transpose(image)
            if upright.has_transparency_data:
                # Put transparency on white, or dark text can land on black.
                rgba = upright.convert("RGBA")
                upright = Image.alpha_composite(Image.new("RGBA", rgba.size, "white"), rgba)
            upright = upright.convert("RGB")
    except Image.UnidentifiedImageError:
        raise DocumentError(
            415, "unsupported_type", "Unsupported file type. Send a JPEG, PNG or WebP image."
        ) from None
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise DocumentError(422, "invalid_image", "The image is damaged or too large.") from None
    return upright.transpose(ROTATIONS[rotation]) if rotation else upright


def read_pdf(
    data: bytes,
    ocr: Callable[[Image.Image], str],
    *,
    dpi: int,
    max_pages: int,
    max_dimension: int,
) -> Iterator[Page]:
    """Yield pages in order, using OCR only where there is no usable text."""
    try:
        with _pdfium:
            document = pdfium.PdfDocument(data)
    except pdfium.PdfiumError as error:
        if "password" in str(error).lower():
            raise DocumentError(
                422, "encrypted_pdf", "Password-protected PDFs are not supported."
            ) from None
        raise DocumentError(422, "invalid_pdf", "The PDF is damaged.") from None

    try:
        with _pdfium:
            total = len(document)
            document.init_forms()
        if total > max_pages:
            raise DocumentError(
                422, "too_many_pages", f"The PDF has {total} pages; the limit is {max_pages}."
            )
        for index in range(total):
            try:
                with _pdfium:
                    text, image = _read_page(document, index, dpi, max_dimension)
            except pdfium.PdfiumError:
                raise DocumentError(
                    422, "invalid_pdf", f"Page {index + 1} of the PDF is damaged."
                ) from None
            if image is None:
                yield Page(index, total, text, "text")
            else:
                # Keep a short embedded text if OCR finds nothing better.
                recognized = ocr(image)
                yield Page(index, total, recognized or text, "ocr" if recognized else "text")
    finally:
        with _pdfium:
            document.close()


def _read_page(document, index: int, dpi: int, max_dimension: int):
    with closing(document[index]) as page:
        with closing(page.get_textpage()) as textpage:
            text = textpage.get_text_bounded().replace("\r\n", "\n").strip()
        # Letters and digits only: fonts without a character map yield junk.
        if sum(character.isalnum() for character in text) >= MIN_EMBEDDED_CHARS:
            return text, None
        scale = min(dpi / 72, max_dimension / max(page.get_size()))
        with closing(page.render(scale=scale)) as bitmap:
            return text, bitmap.to_pil().convert("RGB").copy()
