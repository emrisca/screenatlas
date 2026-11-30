import io
import re
import stat
import warnings

from .browse import read_screenshots
from .importer import _is_reparse_or_link, _read_folder_candidate


def _managed_image(root, entry):
    path = entry["relative_path"]
    digest = entry["sha256"]
    if not isinstance(path, str) or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError(f"screenshot {entry['id']} has an invalid managed image path")
    if path != f"screens/{digest}.png":
        raise ValueError(f"screenshot {entry['id']} has an invalid managed image path")
    for directory in (root, root / "screens"):
        info = directory.lstat()
        if _is_reparse_or_link(info) or not stat.S_ISDIR(info.st_mode):
            raise ValueError(f"screenshot {entry['id']} image directory is a link or not a directory")
    target = root / "screens" / f"{digest}.png"
    info = target.lstat()
    if _is_reparse_or_link(info) or not stat.S_ISREG(info.st_mode):
        raise ValueError(f"screenshot {entry['id']} image is a link or not a regular file")
    return _read_folder_candidate(target)


def _difference_hash(root, entry, image_module):
    try:
        data = _managed_image(root, entry)
        with warnings.catch_warnings():
            warnings.simplefilter("error", image_module.DecompressionBombWarning)
            with image_module.open(io.BytesIO(data)) as image:
                if image.format != "PNG":
                    raise ValueError("managed image is not a PNG")
                pixels = list(image.convert("L").resize((9, 8), image_module.Resampling.LANCZOS).getdata())
        result = 0
        for row in range(8):
            for col in range(8):
                result = (result << 1) | (pixels[row * 9 + col] > pixels[row * 9 + col + 1])
        return result
    except (OSError, ValueError, image_module.DecompressionBombWarning, image_module.DecompressionBombError) as exc:
        raise ValueError(f"cannot read image for screenshot {entry['id']}: {exc}") from exc


def find_similar(root, screenshot_id, limit=10):
    if not 1 <= limit <= 100:
        raise ValueError("similarity limit must be between 1 and 100")
    entries = read_screenshots(root)
    target = next((entry for entry in entries if entry["id"] == screenshot_id), None)
    if target is None:
        raise ValueError(f"unknown screenshot ID: {screenshot_id}")
    try:
        from PIL import Image
    except ImportError as exc:
        raise ValueError('visual similarity requires Pillow; install it with python -m pip install "Pillow>=9.1"') from exc
    reference = _difference_hash(root, target, Image)
    matches = []
    for entry in entries:
        if entry["id"] != screenshot_id:
            distance = (reference ^ _difference_hash(root, entry, Image)).bit_count()
            matches.append({"id": entry["id"], "relative_path": entry["relative_path"], "distance": distance})
    matches.sort(key=lambda item: (item["distance"], item["id"]))
    return matches[:limit]
