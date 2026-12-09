import base64
import io
import os
from datetime import datetime

'''
reading image files for the Claude checks (Claude_Vision.py): JPEG and PNG photos only, the date a photo was
taken (EXIF), and a JPEG small enough to send.

Only JPEG/PNG: the iPhone shoots JPEG (Settings > Camera > Formats > Most Compatible).

The Claude API only takes JPEG / PNG / GIF / WebP, so everything is sent as a JPEG, rotated upright (EXIF
orientation) and shrunk to MAX_SIDE on its long edge -- about the size Claude reads images at anyway, so
nothing it would have seen is lost and the upload stays small.

Pillow is imported on first use (the tray already needs it).
'''

MAX_SIDE = 1568
JPEG_QUALITY = 90
EXIF_IFD = 0x8769
DATE_TIME_ORIGINAL = 36867
DATE_TIME_DIGITIZED = 36868
DATE_TIME = 306

EXTENSIONS = (".jpg", ".jpeg", ".png")
# for file pickers (the GUI's and the tracker's)
FILE_TYPES = [("Photos (JPEG, PNG)", " ".join("*" + ext for ext in EXTENSIONS))]


class PhotoError(Exception):
    """A readable reason the file can't be used."""


def open_image(path):
    from PIL import Image
    if not str(path).lower().endswith(EXTENSIONS):
        ext = os.path.splitext(str(path))[1] or "(no extension)"
        raise PhotoError(f"Only JPEG and PNG photos work, not {ext}. "
                         f"iPhone: Settings > Camera > Formats > Most Compatible makes it take JPEGs.")
    try:
        image = Image.open(path)
        image.load()
    except FileNotFoundError:
        raise PhotoError("That file doesn't exist anymore.") from None
    except Exception as e:
        raise PhotoError(f"Couldn't open it as an image ({type(e).__name__}).") from None
    return image


def date_taken(path):
    """The day the photo was taken from its EXIF data (DateTimeOriginal, else DateTimeDigitized, else DateTime),
    or None if it has none (screenshots, photos sent through apps that strip it)."""
    exif = open_image(path).getexif()
    sub = exif.get_ifd(EXIF_IFD)
    for value in (sub.get(DATE_TIME_ORIGINAL), sub.get(DATE_TIME_DIGITIZED), exif.get(DATE_TIME)):
        if isinstance(value, bytes):
            value = value.decode("ascii", "ignore")
        if isinstance(value, str):
            try:
                return datetime.strptime(value.strip()[:19], "%Y:%m:%d %H:%M:%S").date()
            except ValueError:
                continue
    return None


def jpeg_base64(path):
    """The image as base64 JPEG text, upright and at most MAX_SIDE pixels on its long edge."""
    from PIL import ImageOps
    image = ImageOps.exif_transpose(open_image(path))
    image = image.convert("RGB")
    image.thumbnail((MAX_SIDE, MAX_SIDE))
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=JPEG_QUALITY)
    return base64.standard_b64encode(buffer.getvalue()).decode("ascii")
