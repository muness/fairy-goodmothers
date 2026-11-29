"""Photo metadata and resizing without third-party requirements.

- Reads EXIF DateTimeOriginal / OffsetTimeOriginal / Orientation from JPEG bytes.
- Shrinks and crops photos for Claude to view. Uses Pillow when it is installed,
  otherwise macOS's built-in `sips`, otherwise ImageMagick. Small upright JPEGs
  pass through unchanged when none is available.
"""
import os
import re
import shutil
import struct
import subprocess
import tempfile
from datetime import datetime, timedelta, timezone

PASSTHROUGH_LIMIT = 900_000  # bytes; larger images must be shrunk before sending to Claude

# Named zoom regions, as fractions (left, top, right, bottom) of the upright photo.
REGIONS = {
    "top-left": (0, 0, 0.5, 0.5), "top": (0.25, 0, 0.75, 0.5), "top-right": (0.5, 0, 1, 0.5),
    "left": (0, 0.25, 0.5, 0.75), "center": (0.25, 0.25, 0.75, 0.75), "right": (0.5, 0.25, 1, 0.75),
    "bottom-left": (0, 0.5, 0.5, 1), "bottom": (0.25, 0.5, 0.75, 1), "bottom-right": (0.5, 0.5, 1, 1),
    "top-half": (0, 0, 1, 0.5), "bottom-half": (0, 0.5, 1, 1),
    "left-half": (0, 0, 0.5, 1), "right-half": (0.5, 0, 1, 1),
}


class ImageError(Exception):
    pass


# --------------------------------------------------------------------------- JPEG structure

def _segments(data):
    """Yield (marker, payload_start, payload_end) for JPEG header segments up to start-of-scan."""
    if data[:2] != b"\xff\xd8":
        return
    i = 2
    while i + 4 <= len(data):
        if data[i] != 0xFF:
            return
        marker = data[i + 1]
        if marker == 0xFF:  # fill byte
            i += 1
            continue
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        length = struct.unpack(">H", data[i + 2:i + 4])[0]
        yield marker, i + 4, i + 2 + length
        if marker == 0xDA:  # start of scan: image data follows
            return
        i += 2 + length


def jpeg_size(data):
    """(width, height) from the JPEG frame header, or None."""
    for marker, start, _end in _segments(data):
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            height, width = struct.unpack(">HH", data[start + 1:start + 5])
            return width, height
    return None


def strip_exif(data):
    """Drop APP1 (EXIF/XMP) segments so viewers don't re-apply an orientation we already applied."""
    if data[:2] != b"\xff\xd8":
        return data
    out, last = [data[:2]], 2
    for marker, start, end in _segments(data):
        if marker == 0xE1:
            out.append(data[last:start - 4])
            last = end
    out.append(data[last:])
    return b"".join(out)


def read_exif(data):
    """Return {'taken': 'YYYY:MM:DD HH:MM:SS', 'offset': '+HH:MM', 'orientation': int} (keys optional)."""
    found = {}
    for marker, start, end in _segments(data):
        if marker == 0xE1 and data[start:start + 6] == b"Exif\x00\x00":
            try:
                _parse_tiff(data[start + 6:end], found)
            except (struct.error, IndexError, ValueError):
                pass
            break
    return found


def _parse_tiff(tiff, found):
    order = {b"II": "<", b"MM": ">"}.get(tiff[:2])
    if not order:
        return
    u16 = lambda off: struct.unpack(order + "H", tiff[off:off + 2])[0]  # noqa: E731
    u32 = lambda off: struct.unpack(order + "I", tiff[off:off + 4])[0]  # noqa: E731

    def entries(ifd):
        count = u16(ifd)
        for n in range(min(count, 512)):
            base = ifd + 2 + 12 * n
            yield u16(base), u16(base + 2), u32(base + 4), base + 8

    def ascii_value(kind, count, value_at):
        if kind != 2:
            return None
        off = value_at if count <= 4 else u32(value_at)
        return tiff[off:off + count].split(b"\x00")[0].decode("ascii", "replace").strip()

    exif_ifd = None
    for tag, kind, count, value_at in entries(u32(4)):
        if tag == 0x0112:
            found["orientation"] = u16(value_at)
        elif tag == 0x8769:
            exif_ifd = u32(value_at)
        elif tag == 0x0132 and "taken" not in found:
            found["modified"] = ascii_value(kind, count, value_at)
    if exif_ifd:
        for tag, kind, count, value_at in entries(exif_ifd):
            if tag == 0x9003:
                found["taken"] = ascii_value(kind, count, value_at)
            elif tag == 0x9011:
                found["offset"] = ascii_value(kind, count, value_at)


# --------------------------------------------------------------------------- timestamps

_EXIF_TIME = re.compile(r"^(\d{4}):(\d{2}):(\d{2}) (\d{2}):(\d{2}):(\d{2})$")
_OFFSET = re.compile(r"^([+-])(\d{2}):?(\d{2})$")


def exif_local_time(exif):
    """Naive datetime in the photo's own local time, from EXIF DateTimeOriginal."""
    match = _EXIF_TIME.match(exif.get("taken") or "")
    if not match:
        return None
    try:
        return datetime(*map(int, match.groups()))
    except ValueError:
        return None


def exif_utc(exif):
    local = exif_local_time(exif)
    match = _OFFSET.match(exif.get("offset") or "")
    if local is None or not match:
        return None
    sign = -1 if match.group(1) == "-" else 1
    offset = timedelta(hours=int(match.group(2)), minutes=int(match.group(3))) * sign
    return (local - offset).replace(tzinfo=timezone.utc)


# --------------------------------------------------------------------------- resizing / zoom

def region_box(region):
    """Accept a region name or [left, top, right, bottom] fractions; return a validated tuple or None."""
    if region in (None, "", "full", "whole"):
        return None
    if isinstance(region, str):
        key = region.strip().lower().replace(" ", "-").replace("_", "-")
        if key not in REGIONS:
            raise ImageError(f"Unknown zoom region '{region}'. Use one of: {', '.join(REGIONS)}, "
                             "or a box [left, top, right, bottom] with values from 0 to 1.")
        return REGIONS[key]
    try:
        left, top, right, bottom = (float(v) for v in region)
    except (TypeError, ValueError):
        raise ImageError("A zoom box is four numbers [left, top, right, bottom] from 0 to 1.")
    if not (0 <= left < right <= 1 and 0 <= top < bottom <= 1):
        raise ImageError("A zoom box needs 0 ≤ left < right ≤ 1 and 0 ≤ top < bottom ≤ 1.")
    return left, top, right, bottom


def _magick():
    """ImageMagick 7 (`magick`) or 6 (`convert`), if installed."""
    found = shutil.which("magick")
    if found:
        return [found]
    found = shutil.which("convert")
    if found and os.name != "nt":  # on Windows `convert` is a disk utility, not ImageMagick
        return [found]
    return None


def backend():
    if os.environ.get("FGM_IMAGE_BACKEND"):  # tests: force a backend ("none" disables all)
        forced = os.environ["FGM_IMAGE_BACKEND"]
        return None if forced == "none" else forced
    try:
        import PIL.Image  # noqa: F401
        return "pillow"
    except ImportError:
        pass
    if shutil.which("sips"):
        return "sips"
    if _magick():
        return "imagemagick"
    return None


def _passthrough(data):
    if len(data) <= PASSTHROUGH_LIMIT:
        if data[:2] == b"\xff\xd8":
            return strip_exif(data) if read_exif(data).get("orientation", 1) == 1 else None, "image/jpeg"
        if data[:8] == b"\x89PNG\r\n\x1a\n":
            return data, "image/png"
    return None, None


def prepare(data, max_edge, box=None):
    """Return (jpeg_or_png_bytes, mime) upright, cropped to `box`, longest edge ≤ max_edge."""
    if box is None:
        size = jpeg_size(data) if data[:2] == b"\xff\xd8" else None
        if size and max(size) <= max_edge:
            small, mime = _passthrough(data)
            if small is not None:
                return small, mime
    kind = backend()
    if kind == "pillow":
        return _prepare_pillow(data, max_edge, box)
    if kind == "sips":
        return _prepare_sips(data, max_edge, box)
    if kind == "imagemagick":
        return _prepare_magick(data, max_edge, box)
    if box is None:
        small, mime = _passthrough(data)
        if small is not None:
            return small, mime
    raise ImageError("This computer has no image tool to shrink or zoom photos. On a Mac the built-in `sips` is "
                     "used; elsewhere install ImageMagick or Python's Pillow." if box is None else
                     "Zooming needs an image tool (macOS `sips`, ImageMagick, or Pillow), and none is installed.")


def _prepare_magick(data, max_edge, box):
    tool = _magick()

    def run(args, payload):
        try:
            done = subprocess.run(tool + args, input=payload, capture_output=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired) as error:
            raise ImageError(f"ImageMagick couldn't process this photo: {error}")
        if done.returncode != 0 or not done.stdout:
            raise ImageError("ImageMagick couldn't process this photo: "
                             + done.stderr.decode("utf-8", "replace").strip()[:200])
        return done.stdout

    upright = run(["-", "-auto-orient", "-strip", "-quality", "92", "jpg:-"], data)
    args = ["-"]
    size = jpeg_size(upright)
    if box and size:
        w, h = size
        cw, ch = max(1, int((box[2] - box[0]) * w)), max(1, int((box[3] - box[1]) * h))
        args += ["-crop", f"{cw}x{ch}+{int(box[0] * w)}+{int(box[1] * h)}", "+repage"]
    args += ["-resize", f"{int(max_edge)}x{int(max_edge)}>", "-quality", "85", "jpg:-"]
    return run(args, upright), "image/jpeg"


def _prepare_pillow(data, max_edge, box):
    import io
    from PIL import Image, ImageOps
    try:
        image = Image.open(io.BytesIO(data))
        image = ImageOps.exif_transpose(image)
    except Exception as error:  # noqa: BLE001
        raise ImageError(f"Could not open this photo: {error}")
    if box:
        w, h = image.size
        image = image.crop((int(box[0] * w), int(box[1] * h), int(box[2] * w), int(box[3] * h)))
    image.thumbnail((max_edge, max_edge))
    if image.mode not in ("RGB", "L"):
        image = image.convert("RGB")
    out = io.BytesIO()
    image.save(out, "JPEG", quality=85)
    return out.getvalue(), "image/jpeg"


_ROTATE_FOR_ORIENTATION = {3: 180, 6: 90, 8: 270}


def _prepare_sips(data, max_edge, box):
    sips = shutil.which("sips")
    with tempfile.TemporaryDirectory(prefix="fgm-") as tmp:
        source = os.path.join(tmp, "source")
        work = os.path.join(tmp, "work.jpg")
        with open(source, "wb") as handle:
            handle.write(data)

        def run(*args):
            done = subprocess.run([sips, *args], capture_output=True, text=True, timeout=60)
            if done.returncode != 0:
                raise ImageError(f"sips could not process this photo: {done.stderr.strip()[:200]}")

        run("-s", "format", "jpeg", source, "--out", work)
        with open(work, "rb") as handle:
            converted = handle.read()
        orientation = read_exif(converted).get("orientation", 1)
        if orientation in _ROTATE_FOR_ORIENTATION:
            run("-r", str(_ROTATE_FOR_ORIENTATION[orientation]), work)
        with open(work, "rb") as handle:
            upright = strip_exif(handle.read())
        with open(work, "wb") as handle:
            handle.write(upright)
        size = jpeg_size(upright)
        if box and size:
            w, h = size
            cw, ch = max(1, int((box[2] - box[0]) * w)), max(1, int((box[3] - box[1]) * h))
            run("--cropOffset", str(int(box[1] * h)), str(int(box[0] * w)), "-c", str(ch), str(cw), work)
            size = (cw, ch)
        if size is None or max(size) > max_edge:
            run("-Z", str(max_edge), work)
        run("-s", "formatOptions", "85", work)
        with open(work, "rb") as handle:
            return strip_exif(handle.read()), "image/jpeg"


def decode_codes(data):
    """Machine-read QR / barcodes when the optional zxing-cpp + Pillow packages are present."""
    try:
        import io
        import zxingcpp
        from PIL import Image, ImageOps
    except ImportError:
        return None
    try:
        image = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
        results = zxingcpp.read_barcodes(image, try_rotate=True, try_downscale=True)
    except Exception:  # noqa: BLE001
        return []
    seen, codes = set(), []
    for result in results:
        if not getattr(result, "valid", True):
            continue
        key = (str(result.format).split(".")[-1], result.text)
        if key not in seen:
            seen.add(key)
            codes.append({"format": key[0], "text": key[1]})
    return codes
