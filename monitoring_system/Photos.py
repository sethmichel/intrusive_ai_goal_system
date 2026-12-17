import base64
import hashlib
import io
import os
from datetime import datetime

'''
reading image files for the Claude checks (Claude_Vision.py): which files are accepted, when a photo was taken
(EXIF), its fingerprint, and a JPEG small enough to send.

  - open_image: JPEG or PNG (long-term goal 1's proof images can be screenshots).
  - open_jpeg: JPEG only (photo checks, Photo_Checks.py). iPhones take HEIC unless Settings > Camera > Formats is
    set to Most Compatible; HEIC is refused (the converter library is blocked by Windows' Smart App Control).
    Some iPhone photos are really MPO files (several JPEGs in one, e.g. a depth or HDR gain map) with a .jpg name:
    those are fine; Pillow opens the main picture, and only that is sent.
  - datetime_taken / date_taken: from EXIF (DateTimeOriginal, else DateTimeDigitized, else DateTime), read as
    this PC's local time (time zone offsets are ignored). Screenshots, edited photos and copies saved from
    messaging apps usually have none.
  - file_hash: SHA-256 of the file's bytes, so the same file can't be sent twice.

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
JPEG_EXTENSIONS = (".jpg", ".jpeg")
JPEG_FORMATS = ("JPEG", "MPO")  # MPO: an iPhone photo with extra pictures inside, still a .jpg
IPHONE_HINT = ("On an iPhone: Settings > Camera > Formats > Most Compatible makes it take JPEGs "
               "(HEIC photos can't be used).")
# for file pickers (the GUI's and the tracker's)
FILE_TYPES = [("Photos (JPEG, PNG)", " ".join("*" + ext for ext in EXTENSIONS))]
JPEG_FILE_TYPES = [("JPEG photos", " ".join("*" + ext for ext in JPEG_EXTENSIONS))]


class PhotoError(Exception):
    """A readable reason the file can't be used."""


def _open(path):
    from PIL import Image
    try:
        image = Image.open(path)
        image.load()
    except FileNotFoundError:
        raise PhotoError("That file doesn't exist anymore.") from None
    except Exception as e:
        raise PhotoError(f"Couldn't open it as an image ({type(e).__name__}).") from None
    return image


def open_image(path):
    """A JPEG or PNG image. Raises PhotoError."""
    if not str(path).lower().endswith(EXTENSIONS):
        ext = os.path.splitext(str(path))[1] or "(no extension)"
        raise PhotoError(f"Only JPEG and PNG photos work, not {ext}. {IPHONE_HINT}")
    return _open(path)


def open_jpeg(path):
    """A JPEG photo (MPO included). Raises PhotoError for anything else."""
    if not str(path).lower().endswith(JPEG_EXTENSIONS):
        ext = os.path.splitext(str(path))[1] or "(no extension)"
        raise PhotoError(f"Only JPEG photos (.jpg) work, not {ext}. {IPHONE_HINT}")
    image = _open(path)
    if image.format not in JPEG_FORMATS:
        raise PhotoError(f"This file is named .jpg but is really a {image.format or 'different'} image. Only real "
                         f"JPEG photos work. {IPHONE_HINT}")
    return image


def datetime_taken(path, image=None):
    """When the photo was taken, from its EXIF data, or None if it has none."""
    exif = (image if image is not None else open_image(path)).getexif()
    sub = exif.get_ifd(EXIF_IFD)
    for value in (sub.get(DATE_TIME_ORIGINAL), sub.get(DATE_TIME_DIGITIZED), exif.get(DATE_TIME)):
        if isinstance(value, bytes):
            value = value.decode("ascii", "ignore")
        if isinstance(value, str):
            try:
                return datetime.strptime(value.strip()[:19], "%Y:%m:%d %H:%M:%S")
            except ValueError:
                continue
    return None


def date_taken(path):
    """The day the photo was taken (EXIF), or None."""
    taken = datetime_taken(path)
    return taken.date() if taken else None


def file_hash(path):
    """SHA-256 of the file's bytes (hex). Raises PhotoError if it can't be read."""
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                digest.update(block)
    except OSError as e:
        raise PhotoError(f"Couldn't read the file ({type(e).__name__}).") from None
    return digest.hexdigest()


def jpeg_base64(path):
    """The image as base64 JPEG text, upright and at most MAX_SIDE pixels on its long edge."""
    from PIL import ImageOps
    image = ImageOps.exif_transpose(open_image(path))
    image = image.convert("RGB")
    image.thumbnail((MAX_SIDE, MAX_SIDE))
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=JPEG_QUALITY)
    return base64.standard_b64encode(buffer.getvalue()).decode("ascii")
