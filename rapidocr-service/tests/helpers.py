from io import BytesIO
from pathlib import Path

from PIL import Image

DATA = Path(__file__).parent / "data"
KEY = "secret"
AUTH = {"Authorization": f"Bearer {KEY}"}


def image_bytes(size=(8, 4), format="PNG", **save) -> bytes:
    output = BytesIO()
    Image.new("RGB", size, "red").save(output, format, **save)
    return output.getvalue()


def make_pdf(*pages) -> bytes:
    """Build a PDF with one page per item: a string, an Image, or None for blank."""
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"", b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    kids = []
    for page in pages:
        resources, content = b"/Font << /F1 3 0 R >>", b""
        if isinstance(page, str):
            content = f"BT /F1 14 Tf 40 700 Td ({page}) Tj ET".encode()
        elif page is not None:
            jpeg = BytesIO()
            page.convert("RGB").save(jpeg, "JPEG", quality=95)
            objects.append(
                b"<< /Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceRGB "
                b"/BitsPerComponent 8 /Filter /DCTDecode /Length %d >>\nstream\n%s\nendstream"
                % (*page.size, len(jpeg.getvalue()), jpeg.getvalue())
            )
            resources = b"/XObject << /Im 4 0 R >>".replace(b"4", str(len(objects)).encode())
            width, height = 532, 532 * page.height // page.width
            content = b"q %d 0 0 %d 40 %d cm /Im Do Q" % (width, height, 750 - height)
        objects.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(content), content))
        objects.append(
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << %s >> /Contents %d 0 R >>"
            % (resources, len(objects))
        )
        kids.append(b"%d 0 R" % len(objects))
    objects[1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (b" ".join(kids), len(kids))

    output, offsets = bytearray(b"%PDF-1.4\n"), []
    for number, body in enumerate(objects, 1):
        offsets.append(len(output))
        output += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(output)
    output += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    output += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    output += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objects) + 1, xref)
    return bytes(output)
