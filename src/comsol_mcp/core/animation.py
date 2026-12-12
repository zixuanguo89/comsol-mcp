"""Animation and media utilities for COMSOL results.

Two independent layers live here:

1. **COMSOL layer** (needs a live session / Java model):

   * :func:`export_native_animation` — creates a COMSOL ``Animation`` export feature
     (``result().export().create(tag, "Animation")``) and runs it.  Output can be a
     GIF / AVI / WebM movie or a numbered image sequence (``type="imageseq"``).
     Exact COMSOL 6.4 properties used are documented in
     ``research/api_docs/API_REFERENCE.md`` §12 and re-listed in
     :data:`ANIMATION_PROPERTIES`.
   * :func:`capture_frames` — the *custom frame pipeline*: renders one PNG per
     time step / solution by changing the plot group's ``t`` (transient) or
     ``solnum`` (parametric sweep / eigenvalue / frequency) selector and running
     an Image export for every frame.  Colour legends are locked to a common data
     range so the resulting animation does not flicker.
   * :func:`plotgroup_animation_info` / :func:`detect_frame_mode` — introspection
     used to auto-detect how a plot group can be animated.
   * :func:`list_animation_features` / :func:`remove_animation_feature`.

2. **Media layer** (pure Python; Pillow + imageio+ffmpeg, no COMSOL):

   * :func:`frames_to_gif`, :func:`frames_to_mp4` — compose image files into an
     animated GIF or an H.264 MP4 (validated by re-opening the result).
   * :func:`gif_info`, :func:`video_info`, :func:`media_info` — probe frame count,
     duration, fps, dimensions.
   * :func:`media_add_title`, :func:`media_resize`, :func:`media_concat`,
     :func:`media_convert`, :func:`extract_frames`, :func:`contact_sheet`,
     :func:`first_frame` — post-processing of existing animations.
   * :func:`discover_frame_sequence`, :func:`list_frame_files` — frame discovery
     for COMSOL image sequences (``base1.png``, ``base2.png``, ...).

Design notes / verified COMSOL behaviours on COMSOL 6.4 (clientapi via MPh):

* A transient solution exposes the time list through
  ``model.sol(solTag).getPVals()`` and the solver sequence contains a ``Time``
  feature; a parametric sweep contains a ``Stationary`` feature and ``getPVals()``
  returns the swept parameter values.  :func:`detect_frame_mode` uses this.
* Per-frame selection: set the *plot group* property ``t`` (transient, accepts
  interpolated times too) or ``solnum`` (1-based solution index).  Both are
  verified live; setting them updates ``looplevel`` automatically on parametric
  sweeps.
* Image export feature properties: ``plotgroup``, ``imagetype``, ``pngfilename``,
  ``size="manualweb"``, ``width``/``height`` (strings; px when unit="px").
  A single Image export feature is reused for all frames (much faster than
  creating one feature per frame).
* Native ``imageseq`` output names frames ``<base><n>.png`` where ``<base>`` is
  ``imagefilename`` without its suffix and ``<n>`` is zero padded by the number of
  digits of the frame count (``f1.png``..``f4.png`` for 4 frames,
  ``frame01.png``..``frame11.png`` for 11).  :func:`discover_frame_sequence`
  handles both.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any, Callable, Iterable, Sequence

from ..errors import ComsolMCPError, ExportError, PropertyError, translate
from . import plotting, workspace
from .jutil import jget, jset, jstr, label_of, tags_of, type_of

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

#: Animation output kinds accepted by the COMSOL ``Animation`` export feature.
ANIMATION_KINDS: tuple[str, ...] = ("movie", "imageseq")

#: Movie container formats supported by COMSOL (``movietype``).
MOVIE_TYPES: tuple[str, ...] = ("gif", "avi", "webm")

#: ``movietype`` -> the COMSOL filename property that must be set.
ANIMATION_FILENAME_PROPERTIES: dict[str, str] = {
    "gif": "giffilename",
    "avi": "avifilename",
    "webm": "webmfilename",
    "imageseq": "imagefilename",
}

#: ``movietype`` -> output file suffix.
MOVIE_SUFFIXES: dict[str, str] = {"gif": ".gif", "avi": ".avi", "webm": ".webm"}

#: Image file suffixes treated as animation frames.
FRAME_IMAGE_SUFFIXES: frozenset[str] = frozenset(
    {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".webp"}
)

#: Suffixes of video containers that the media layer can read/write.
VIDEO_SUFFIXES: frozenset[str] = frozenset({".mp4", ".avi", ".webm", ".mov", ".mkv", ".m4v"})

#: Frame-source modes for the custom pipeline.
FRAME_MODES: tuple[str, ...] = ("auto", "time", "solutions", "static")

#: Colour-range modes for the custom pipeline.
RANGE_MODES: tuple[str, ...] = ("common", "auto", "manual")

DEFAULT_FPS = 10
DEFAULT_MAXFRAMES = 25
DEFAULT_WIDTH = 640
DEFAULT_HEIGHT = 480

#: Default title font size (px) for overlays.
DEFAULT_TITLE_FONT_SIZE = 18

#: Full property table of the COMSOL 6.4 Animation export feature
#: (see ``research/api_docs/API_REFERENCE.md`` §12).  Used for actionable errors.
ANIMATION_PROPERTIES: dict[str, str] = {
    "type": "imageseq | movie (default movie)",
    "movietype": "gif | avi | webm (default gif)",
    "giffilename": "output path for a GIF movie",
    "avifilename": "output path for an AVI movie",
    "webmfilename": "output path for a WebM movie",
    "imagefilename": "base path for image-sequence frames (base1.png, base2.png, ...)",
    "plotgroup": "plot group tag to animate",
    "fps": "positive integer frames per second (default 10)",
    "maxframes": "integer >= 2 number of frames (default 25)",
    "framesel": "all | number (default number)",
    "size": "current | hd | manual (default manual)",
    "width": "frame width in px when size=manual (default 640)",
    "height": "frame height in px when size=manual (default 480)",
    "lockratio": "true | false (default false)",
    "resolution": "frame resolution in dpi (default 96)",
    "sweeptype": "solutions | parameter | globalparameter | dde | streamline (default solutions)",
    "solnum": "integer array of solutions to animate (default all)",
    "solnumtype": "level1 | level2 | level3 | all | inner | outer (default all)",
    "looplevel": "integer array of solutions for the selected loop level",
    "looplevelinput": "all | manual | manualindices | interp (default all)",
    "multilooplevel": "1..3 loop level to animate",
    "target": "file | player (default file)",
    "background": "current | color | fromtheme | transparent (default color)",
    "options": "on | off (default off) optional image components",
    "title": "on | off plot title when options=on",
    "legend": "on | off color legend when options=on",
    "axes": "on | off axes when options=on",
    "grid": "on | off grid when options=on",
    "logo": "on | off logo when options=on",
    "antialias": "on | off (default on)",
    "reverse": "true | false (default false)",
    "zoomextents": "true | false (default false)",
    "aviqual": "0..1 AVI quality (default 0.75)",
    "webmcodec": "vp8 | vp9 (default vp9)",
}

# ---------------------------------------------------------------------------
# Small generic helpers
# ---------------------------------------------------------------------------

_TAG_PREFIXES: dict[str, str] = {"Animation": "anim", "Image": "img"}


def _natural_key(value: str | Path) -> list[Any]:
    """Sort key that orders ``frame2`` before ``frame10``."""
    parts = re.split(r"(\d+)", str(value))
    return [int(part) if part.isdigit() else part.lower() for part in parts]


def _subsample_indices(count: int, maximum: int | None) -> list[int]:
    """Return ``maximum`` evenly spread indices in ``range(count)`` (first+last kept)."""
    if maximum is None or maximum <= 0 or maximum >= count:
        return list(range(count))
    if maximum == 1:
        return [0]
    raw = [int(round(index * (count - 1) / (maximum - 1))) for index in range(maximum)]
    seen: set[int] = set()
    ordered: list[int] = []
    for index in raw:
        if index not in seen:
            seen.add(index)
            ordered.append(index)
    return ordered


def _format_number(value: float | int | str) -> str:
    """Format a COMSOL selector value (time/parameter) compactly and losslessly."""
    if isinstance(value, str):
        return value
    try:
        number = float(value)
    except (TypeError, ValueError):
        return str(value)
    if math.isfinite(number) and number == int(number):
        return str(int(number))
    return format(number, ".12g")


def _as_bool(value: Any, default: bool = True) -> bool:
    if value is None:
        return default
    if isinstance(value, str):
        return value.strip().lower() not in {"0", "false", "no", "off", "none", ""}
    return bool(value)


def _sha1(path: Path) -> str:
    digest = hashlib.sha1()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _resolve_media_output(output: str | Path | None, *, directory: str | Path | None,
                          stem: str, suffix: str, kind: str = "media") -> Path:
    """Resolve a media output path (absolute, relative or auto-generated)."""
    suffix = suffix if suffix.startswith(".") or not suffix else f".{suffix}"
    if output:
        target = Path(output).expanduser()
        if not target.is_absolute():
            target = Path.cwd() / target
        if not target.suffix:
            target = target.with_suffix(suffix)
        target.parent.mkdir(parents=True, exist_ok=True)
        return target
    base = Path(directory) if directory else workspace.run_dir(None, kind)
    return workspace.unique_path(base, stem, suffix)


# ---------------------------------------------------------------------------
# Optional dependency management (Pillow / imageio / ffmpeg)
# ---------------------------------------------------------------------------

def _require_pillow():
    try:  # pragma: no cover - hard dependency in practice
        from PIL import Image, ImageDraw, ImageFont
    except Exception as exc:  # noqa: BLE001
        raise ExportError(
            "Pillow (PIL) is required for GIF/animation composition.",
            hint="Install Pillow (pip install Pillow) in the Python environment running the MCP server.",
        ) from exc
    return Image, ImageDraw, ImageFont


def _require_imageio():
    try:
        import imageio.v2 as imageio
        import numpy as np
    except Exception as exc:  # noqa: BLE001
        raise ExportError(
            "imageio is required to write MP4/video animations.",
            hint="Install imageio and imageio-ffmpeg (pip install imageio imageio-ffmpeg). "
                 "GIF output only needs Pillow; use format='gif' instead.",
        ) from exc
    return imageio, np


def ffmpeg_executable() -> str | None:
    """Return the ffmpeg executable used for MP4 encoding (or ``None``)."""
    candidates: list[str] = []
    try:
        from ..config import settings as _settings
        configured = getattr(_settings(), "ffmpeg_path", "") or ""
        if configured:
            candidates.append(configured)
    except Exception:
        pass
    env = os.environ.get("COMSOL_MCP_FFMPEG")
    if env:
        candidates.append(env)
    found = shutil.which("ffmpeg")
    if found:
        candidates.append(found)
    try:
        import imageio_ffmpeg
        candidates.append(imageio_ffmpeg.get_ffmpeg_exe())
    except Exception:
        pass
    for candidate in candidates:
        try:
            if candidate and Path(candidate).exists():
                return str(candidate)
        except Exception:
            continue
    return None


def media_tools_status() -> dict:
    """Report availability of Pillow / imageio / ffmpeg for media generation."""
    status: dict[str, Any] = {"gif": False, "mp4": False}
    try:
        from PIL import __version__ as pillow_version
        status["pillow"] = pillow_version
        status["gif"] = True
    except Exception:
        status["pillow"] = None
    try:
        import imageio
        status["imageio"] = getattr(imageio, "__version__", "unknown")
    except Exception:
        status["imageio"] = None
    try:
        import imageio_ffmpeg
        status["imageio_ffmpeg"] = getattr(imageio_ffmpeg, "__version__", "unknown")
    except Exception:
        status["imageio_ffmpeg"] = None
    status["ffmpeg"] = ffmpeg_executable()
    status["mp4"] = bool(status.get("imageio") and status["ffmpeg"])
    status["notes"] = (
        "GIF needs Pillow only; MP4 needs imageio + imageio-ffmpeg (bundled ffmpeg)."
    )
    return status


# ---------------------------------------------------------------------------
# Frame discovery / loading
# ---------------------------------------------------------------------------

def list_frame_files(source: str | Path | Sequence[str | Path], *,
                     pattern: str | None = None,
                     max_frames: int | None = None) -> list[Path]:
    """Resolve a frame source into a naturally sorted list of image files.

    Args:
        source: a directory of frames, a single image file, or an explicit list
            of image paths.
        pattern: optional regular expression to filter file names when
            ``source`` is a directory.
        max_frames: keep at most this many frames (evenly spaced, first and last
            frame preserved).

    Raises:
        ExportError: when the source is missing or contains no image frames.
    """
    files: list[Path] = []
    if isinstance(source, (str, Path)):
        path = Path(source).expanduser()
        if not path.is_absolute():
            path = Path.cwd() / path
        if path.is_file():
            files = [path]
        elif path.is_dir():
            regex = re.compile(pattern) if pattern else None
            candidates = [
                item for item in path.iterdir()
                if item.is_file() and item.suffix.lower() in FRAME_IMAGE_SUFFIXES
                and (regex is None or regex.search(item.name))
            ]
            files = sorted(candidates, key=lambda item: _natural_key(item.name))
            if not files:
                raise ExportError(
                    f"No image frames found in directory '{path}'.",
                    hint="Expected PNG/JPG frames such as frame0001.png. "
                         "Check the directory or export frames first (anim_export_frames).",
                )
        else:
            raise ExportError(
                f"Frame source '{path}' does not exist.",
                hint="Pass an existing directory of image frames or a list of image paths.",
            )
    else:
        for item in source:
            frame = Path(item).expanduser()
            if not frame.is_absolute():
                frame = Path.cwd() / frame
            if frame.is_dir():
                try:
                    files.extend(list_frame_files(frame))
                except ExportError:
                    continue
                continue
            files.append(frame)
        missing = [str(frame) for frame in files if not frame.is_file()]
        if missing:
            raise ExportError(
                f"{len(missing)} frame file(s) do not exist.",
                hint=f"Missing: {missing[:5]}{' ...' if len(missing) > 5 else ''}",
            )
    if not files:
        raise ExportError("No frames were supplied.", hint="Pass a list of images or a frames directory.")
    files.sort(key=lambda item: _natural_key(item.name))
    if max_frames:
        files = [files[index] for index in _subsample_indices(len(files), int(max_frames))]
    return files


def discover_frame_sequence(directory: str | Path, *, stem: str | None = None,
                            pattern: str | None = None) -> dict:
    """Discover COMSOL image-sequence frames (``base1.png``, ``base2.png``, ...).

    COMSOL ``Animation`` exports with ``type="imageseq"`` zero-pad frame numbers
    using the number of digits of the frame count (``f1.png`` for 4 frames,
    ``frame01.png`` for 11 frames).  This helper finds them regardless of the
    padding width.

    Args:
        directory: directory that received the frames.
        stem: expected base name (``imagefilename`` without suffix).  When
            omitted the most common stem in the directory is used.
        pattern: explicit regular expression with one capture group for the
            frame number.

    Returns:
        ``{"directory", "frames": [str, ...], "count", "stem", "pattern",
        "first", "last"}``.
    """
    folder = Path(directory).expanduser()
    if not folder.is_absolute():
        folder = Path.cwd() / folder
    if not folder.is_dir():
        raise ExportError(
            f"Frame directory '{folder}' does not exist.",
            hint="COMSOL writes image-sequence frames into the directory of imagefilename.",
        )
    if pattern:
        regex = re.compile(pattern)
        candidates = sorted(
            (item for item in folder.iterdir()
             if item.is_file() and regex.search(item.name)),
            key=lambda item: _natural_key(item.name),
        )
        if not candidates:
            raise ExportError(
                f"No files matching pattern '{pattern}' in '{folder}'.",
                hint="Inspect the directory to find the frame naming scheme.",
            )
        return {
            "directory": str(folder),
            "frames": [str(item) for item in candidates],
            "count": len(candidates),
            "stem": stem,
            "pattern": pattern,
            "first": str(candidates[0]),
            "last": str(candidates[-1]),
        }

    generic = re.compile(r"^(?P<stem>.*?)(?P<number>\d+)\.(?:png|jpe?g|bmp|tiff?|webp)$",
                         re.IGNORECASE)
    groups: dict[str, list[tuple[int, Path]]] = {}
    for item in folder.iterdir():
        if not item.is_file() or item.suffix.lower() not in FRAME_IMAGE_SUFFIXES:
            continue
        match = generic.match(item.name)
        if not match:
            continue
        groups.setdefault(match.group("stem"), []).append((int(match.group("number")), item))
    if stem:
        chosen = stem if stem in groups else None
        if chosen is None:  # COMSOL sometimes keeps a numeric suffix on the base
            for key in groups:
                if key.startswith(stem) or stem.startswith(key):
                    chosen = key
                    break
    else:
        if not groups:
            raise ExportError(
                f"No numbered image-sequence frames found in '{folder}'.",
                hint="Expected files like base1.png/base2.png or frame01.png.",
            )
        chosen = max(groups, key=lambda key: (len(groups[key]), -len(key)))
    if chosen is None or chosen not in groups:
        raise ExportError(
            f"Could not identify image-sequence frames with base name '{stem}' in '{folder}'.",
            hint=f"Stems found: {sorted(groups) or 'none'}. "
                 "Pass pattern=... to match the actual naming scheme.",
        )
    ordered = sorted(groups[chosen], key=lambda pair: pair[0])
    return {
        "directory": str(folder),
        "frames": [str(item) for _, item in ordered],
        "count": len(ordered),
        "stem": chosen,
        "pattern": r"^{stem}\d+\.(png|jpe?g|bmp)$".format(stem=re.escape(chosen)),
        "first": str(ordered[0][1]),
        "last": str(ordered[-1][1]),
    }


# ---------------------------------------------------------------------------
# Frame preparation (Pillow)
# ---------------------------------------------------------------------------

def _is_pil_image(value: Any) -> bool:
    """Return True when ``value`` behaves like a PIL image."""
    return all(hasattr(value, attribute) for attribute in ("size", "mode", "save")) \
        and not isinstance(value, (str, Path))


def _to_rgb(image: Any, *, background: tuple[int, int, int] = (255, 255, 255)):
    """Convert any PIL image to RGB, compositing transparency on ``background``."""
    Image, _, _ = _require_pillow()
    if image.mode == "RGB":
        return image
    if image.mode in ("RGBA", "LA", "PA"):
        rgba = image.convert("RGBA")
        canvas = Image.new("RGB", rgba.size, background)
        canvas.paste(rgba, mask=rgba.split()[-1])
        return canvas
    return image.convert("RGB")


def _resize_keep_aspect(image: Any, max_width: int | None = None,
                        max_height: int | None = None):
    Image, _, _ = _require_pillow()
    width, height = image.size
    scale = 1.0
    if max_width and width > max_width:
        scale = min(scale, max_width / float(width))
    if max_height and height > max_height:
        scale = min(scale, max_height / float(height))
    if scale >= 1.0:
        return image
    return image.resize((max(1, int(round(width * scale))), max(1, int(round(height * scale)))),
                        Image.Resampling.LANCZOS)


def _uniform_frames(images: Sequence[Any]) -> list[Any]:
    """Resize all frames to the size of the first frame (GIF/video need one size)."""
    Image, _, _ = _require_pillow()
    if not images:
        raise ExportError("No frames to write.", hint="Supply at least one image.")
    target = images[0].size
    uniform: list[Any] = []
    for image in images:
        if image.size != target:
            image = image.resize(target, Image.Resampling.LANCZOS)
        uniform.append(image)
    return uniform


def _title_font(font_size: int | None):
    _, _, ImageFont = _require_pillow()
    size = int(font_size or DEFAULT_TITLE_FONT_SIZE)
    for name in ("arial.ttf", "Arial.ttf", "DejaVuSans.ttf", "segoeui.ttf"):
        try:
            return ImageFont.truetype(name, size=size)
        except Exception:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # older Pillow
        return ImageFont.load_default()


def add_title_to_image(image: Any, title: str, *, position: str = "top",
                       font_size: int | None = None,
                       color: tuple[int, int, int] = (255, 255, 255),
                       background: tuple[int, int, int] = (25, 25, 25),
                       padding: int = 8):
    """Draw a title bar (or overlay) with ``title`` onto one frame.

    Args:
        image: PIL image (any mode; converted to RGB).
        title: text; ``\\n`` creates multiple lines.
        position: ``top`` | ``bottom`` (adds a bar), ``overlay-top`` |
            ``overlay-bottom`` (semi-transparent overlay inside the image).
        font_size: font size in px (default 18).
        color: text colour.
        background: bar/overlay colour.
        padding: inner padding in px.
    """
    Image, ImageDraw, _ = _require_pillow()
    text = str(title or "")
    if not text:
        return image
    frame = _to_rgb(image)
    font = _title_font(font_size)
    lines = text.split("\n")
    draw = ImageDraw.Draw(frame)
    line_boxes = [draw.textbbox((0, 0), line or " ", font=font) for line in lines]
    line_height = max((box[3] - box[1]) for box in line_boxes) + 4
    text_width = max((box[2] - box[0]) for box in line_boxes)
    bar_height = line_height * len(lines) + 2 * padding
    overlay = position.lower().startswith("overlay")
    at_bottom = "bottom" in position.lower()

    if overlay:
        layer = Image.new("RGBA", frame.size, (0, 0, 0, 0))
        layer_draw = ImageDraw.Draw(layer)
        top = frame.height - bar_height if at_bottom else 0
        layer_draw.rectangle([0, top, frame.width, top + bar_height],
                             fill=(background[0], background[1], background[2], 175))
        y = top + padding
        for line, box in zip(lines, line_boxes):
            x = max(0, (frame.width - (box[2] - box[0])) // 2)
            layer_draw.text((x, y), line, font=font, fill=(*color, 255))
            y += line_height
        return Image.alpha_composite(frame.convert("RGBA"), layer).convert("RGB")

    canvas = Image.new("RGB", (frame.width, frame.height + bar_height), background)
    if at_bottom:
        canvas.paste(frame, (0, 0))
        y = frame.height + padding
    else:
        canvas.paste(frame, (0, bar_height))
        y = padding
    canvas_draw = ImageDraw.Draw(canvas)
    for line, box in zip(lines, line_boxes):
        x = max(0, (frame.width - (box[2] - box[0])) // 2)
        canvas_draw.text((x, y), line, font=font, fill=color)
        y += line_height
    return canvas


def _load_pil_frames(source: str | Path | Sequence[str | Path], *,
                     max_frames: int | None = None,
                     background: tuple[int, int, int] = (255, 255, 255)) -> list[Any]:
    """Load image files (or in-memory PIL images) as PIL frames (RGB)."""
    Image, _, _ = _require_pillow()
    if not isinstance(source, (str, Path)) and source \
            and all(_is_pil_image(item) for item in source):
        images = list(source)
        if max_frames:
            images = [images[index] for index in _subsample_indices(len(images), int(max_frames))]
        return [_to_rgb(image, background=background) for image in images]
    files = list_frame_files(source, max_frames=max_frames)
    images: list[Any] = []
    for path in files:
        try:
            with Image.open(path) as image:
                image.load()
                images.append(_to_rgb(image, background=background))
        except Exception as exc:  # noqa: BLE001
            raise ExportError(
                f"Could not open frame image '{path}': {exc}",
                hint="Ensure the file is a valid PNG/JPG/BMP image (not truncated).",
            ) from exc
    if not images:
        raise ExportError("No frames could be loaded.")
    return images


# ---------------------------------------------------------------------------
# GIF composition / probing
# ---------------------------------------------------------------------------

def gif_info(path: str | Path) -> dict:
    """Read frame count, per-frame durations, fps, loop and dimensions of a GIF."""
    Image, _, _ = _require_pillow()
    target = Path(path).expanduser()
    if not target.is_absolute():
        target = Path.cwd() / target
    data: dict[str, Any] = {
        "path": str(target),
        "exists": target.exists(),
        "size": target.stat().st_size if target.exists() else None,
        "format": "GIF",
        "kind": "gif",
        "frames": 0,
        "width": None,
        "height": None,
        "durations_ms": [],
        "duration_s": None,
        "fps": None,
        "loop": None,
        "valid": False,
    }
    if not target.exists():
        raise ExportError(
            f"GIF file '{target}' does not exist.",
            hint="Check the output path; animations are written to the artifact workspace by default.",
        )
    try:
        with Image.open(target) as image:
            frame_count = int(getattr(image, "n_frames", 1) or 1)
            durations: list[int] = []
            for index in range(frame_count):
                image.seek(index)
                durations.append(int(image.info.get("duration") or 0))
            data["frames"] = frame_count
            data["width"], data["height"] = image.size
            data["loop"] = image.info.get("loop")
            data["mode"] = image.mode
    except Exception as exc:  # noqa: BLE001
        raise ExportError(
            f"Could not read GIF '{target}': {exc}",
            hint="The file may be truncated; re-export the animation.",
        ) from exc
    positive = [value for value in durations if value > 0]
    mean_ms = (sum(positive) / len(positive)) if positive else 100.0
    total_ms = sum(durations) if positive else len(durations) * mean_ms
    data.update({
        "durations_ms": durations,
        "duration_s": round(total_ms / 1000.0, 3),
        "fps": round(1000.0 / mean_ms, 2) if mean_ms else None,
        "valid": frame_count >= 1 and bool(data["size"]),
    })
    return data


def frames_to_gif(source: str | Path | Sequence[str | Path], output: str | Path | None = None,
                  *, fps: int = DEFAULT_FPS, loop: int = 0, optimize: bool = True,
                  title: str | None = None, title_position: str = "top",
                  title_font_size: int | None = None, max_width: int | None = None,
                  max_frames: int | None = None, background: tuple[int, int, int] | None = None,
                  hold_last_s: float = 0.0,
                  directory: str | Path | None = None, verify: bool = True) -> dict:
    """Compose image frames into an animated GIF (Pillow) and validate it.

    Args:
        source: frames directory, single image, or list of image paths.
        output: output ``.gif`` path (auto-generated under the artifact root when
            omitted).
        fps: frames per second (converted to per-frame GIF duration).
        loop: 0 = loop forever, n = repeat n times, None = no loop information.
        optimize: run Pillow's GIF optimiser (smaller file).
        title: optional title text drawn on every frame.
        title_position: ``top`` | ``bottom`` | ``overlay-top`` | ``overlay-bottom``.
        title_font_size: title font size px (default 18).
        max_width: downscale frames wider than this (aspect preserved).
        max_frames: keep at most this many (evenly spaced) frames.
        background: RGB tuple used when compositing transparent frames.
        hold_last_s: extra display time for the final frame (seconds).
        directory: directory for auto-generated output.
        verify: reopen the GIF and validate frame count / dimensions.

    Returns:
        ``{"path", "exists", "size", "format", "frames", "width", "height",
        "duration_s", "fps", "loop", "valid", "requested_frames"}``.
    """
    Image, _, _ = _require_pillow()
    try:
        fps_value = float(fps)
    except (TypeError, ValueError):
        raise ExportError(f"Invalid fps '{fps}'.", hint="Use a positive number such as 10.") from None
    if fps_value <= 0:
        raise ExportError(f"Invalid fps '{fps}'.", hint="fps must be > 0 (e.g. 10).")
    bg = tuple(int(channel) for channel in (background or (255, 255, 255)))[:3]
    images = _load_pil_frames(source, max_frames=max_frames, background=bg)
    prepared: list[Any] = []
    for image in images:
        image = _resize_keep_aspect(image, max_width=max_width)
        if title:
            image = add_title_to_image(image, title, position=title_position,
                                       font_size=title_font_size)
        prepared.append(image)
    prepared = _uniform_frames(prepared)

    duration_ms = max(20, int(round(1000.0 / fps_value)))
    durations = [duration_ms] * len(prepared)
    if hold_last_s and hold_last_s > 0:
        durations[-1] += int(round(float(hold_last_s) * 1000))
    target = _resolve_media_output(output, directory=directory, stem="animation", suffix=".gif")
    try:
        prepared[0].save(
            str(target), format="GIF", save_all=True,
            append_images=prepared[1:], duration=durations,
            loop=loop if loop is None else int(loop), optimize=bool(optimize),
        )
    except Exception as exc:  # noqa: BLE001
        raise ExportError(
            f"Writing GIF '{target}' failed: {exc}",
            hint="Check available disk space and that the output directory is writable.",
        ) from exc
    if not target.exists() or target.stat().st_size == 0:
        raise ExportError(
            f"GIF '{target}' was not written.",
            hint="Check the output path and available disk space.",
        )
    info = gif_info(target) if verify else {
        "path": str(target), "exists": True, "size": target.stat().st_size,
        "frames": len(prepared), "valid": True,
    }
    info.update({
        "requested_frames": len(prepared),
        "requested_fps": fps_value,
        "source_count": len(images),
        "title": title,
        "fps": info.get("fps") or fps_value,
        "duration_s": info.get("duration_s") or round(sum(durations) / 1000.0, 3),
    })
    return info


# ---------------------------------------------------------------------------
# MP4 / video composition and probing
# ---------------------------------------------------------------------------

def video_info(path: str | Path) -> dict:
    """Probe a video file (MP4/AVI/WebM): frame count, fps, duration, dimensions."""
    target = Path(path).expanduser()
    if not target.is_absolute():
        target = Path.cwd() / target
    data: dict[str, Any] = {
        "path": str(target),
        "exists": target.exists(),
        "size": target.stat().st_size if target.exists() else None,
        "format": target.suffix.lstrip(".").upper() or None,
        "kind": "video",
        "frames": None,
        "width": None,
        "height": None,
        "duration_s": None,
        "fps": None,
        "valid": False,
    }
    if not target.exists():
        raise ExportError(
            f"Video file '{target}' does not exist.",
            hint="Check the output path; MP4 output requires imageio + imageio-ffmpeg.",
        )
    data["valid"] = bool(data["size"])
    try:
        imageio, _ = _require_imageio()
        reader = imageio.get_reader(str(target))
        try:
            meta = reader.get_meta_data() or {}
            size = meta.get("size") or meta.get("source_size")
            if size:
                data["width"], data["height"] = int(size[0]), int(size[1])
            fps = meta.get("fps")
            data["fps"] = round(float(fps), 2) if fps else None
            duration = meta.get("duration")
            try:
                frame_count = int(reader.count_frames())
            except Exception:
                frame_count = None
            if frame_count is not None and frame_count > 0:
                data["frames"] = frame_count
                if data["duration_s"] is None and fps:
                    data["duration_s"] = round(frame_count / float(fps), 3)
            if duration and float(duration) > 0:
                data["duration_s"] = round(float(duration), 3)
            data["codec"] = meta.get("codec")
        finally:
            try:
                reader.close()
            except Exception:
                pass
        data["valid"] = bool(data["size"]) and (data["frames"] is None or data["frames"] > 0)
    except Exception as exc:  # noqa: BLE001 - probing is best effort
        data["read_error"] = str(exc)[:300]
    return data


def frames_to_mp4(source: str | Path | Sequence[str | Path], output: str | Path | None = None,
                  *, fps: int = DEFAULT_FPS, quality: int = 8, codec: str = "libx264",
                  title: str | None = None, title_position: str = "top",
                  title_font_size: int | None = None, max_width: int | None = None,
                  max_frames: int | None = None, background: tuple[int, int, int] | None = None,
                  hold_last_s: float = 0.0, macro_block_size: int | None = None,
                  directory: str | Path | None = None, verify: bool = True) -> dict:
    """Compose image frames into an H.264 MP4 (imageio + imageio-ffmpeg).

    Args:
        source: frames directory, single image, or list of image paths.
        output: output ``.mp4`` path (auto-generated when omitted).
        fps: frames per second.
        quality: imageio-ffmpeg quality (0..10, 8 is a good default).
        codec: video codec (``libx264`` default, H.264).
        title/title_position/title_font_size: optional per-frame title overlay.
        max_width: downscale frames wider than this (aspect preserved).
        max_frames: keep at most this many (evenly spaced) frames.
        background: RGB tuple used when compositing transparent frames.
        hold_last_s: extra display time for the final frame (seconds).
        macro_block_size: ffmpeg macro-block size.  ``None`` (default) disables
            imageio's automatic resize; frames are only padded to even dimensions,
            which H.264/yuv420p requires.
        directory: directory for auto-generated output.
        verify: re-open the MP4 and check it contains frames.

    Raises:
        ExportError: when imageio/imageio-ffmpeg (ffmpeg binary) are unavailable.

    Returns:
        ``{"path", "exists", "size", "format", "frames", "width", "height",
        "duration_s", "fps", "valid", "codec", "requested_frames"}``.
    """
    imageio, np = _require_imageio()
    ffmpeg = ffmpeg_executable()
    if not ffmpeg:
        raise ExportError(
            "MP4 output requires an ffmpeg executable, but none was found.",
            hint="Install imageio-ffmpeg (pip install imageio-ffmpeg) or set "
                 "COMSOL_MCP_FFMPEG to the ffmpeg executable path. "
                 "GIF output only needs Pillow — use format='gif'.",
        )
    try:
        fps_value = float(fps)
    except (TypeError, ValueError):
        raise ExportError(f"Invalid fps '{fps}'.", hint="Use a positive number such as 10.") from None
    if fps_value <= 0:
        raise ExportError(f"Invalid fps '{fps}'.", hint="fps must be > 0 (e.g. 10).")
    bg = tuple(int(channel) for channel in (background or (255, 255, 255)))[:3]
    images = _load_pil_frames(source, max_frames=max_frames, background=bg)
    prepared: list[Any] = []
    for image in images:
        image = _resize_keep_aspect(image, max_width=max_width)
        if title:
            image = add_title_to_image(image, title, position=title_position,
                                       font_size=title_font_size)
        prepared.append(_even_dimensions(image, background=bg))
    prepared = _uniform_frames(prepared)
    arrays = [np.asarray(image.convert("RGB")) for image in prepared]

    target = _resolve_media_output(output, directory=directory, stem="animation", suffix=".mp4")
    try:
        imageio.mimsave(
            str(target), arrays, fps=fps_value, codec=str(codec), quality=int(quality),
            pixelformat="yuv420p", ffmpeg_log_level="error",
            macro_block_size=macro_block_size,
        )
    except Exception as exc:  # noqa: BLE001
        raise ExportError(
            f"Writing MP4 '{target}' failed: {exc}",
            hint="Check that imageio-ffmpeg/ffmpeg is working (media_tools_status) and "
                 "that the frames have valid dimensions.",
        ) from exc
    if not target.exists() or target.stat().st_size == 0:
        raise ExportError(
            f"MP4 '{target}' was not written.",
            hint="ffmpeg failed silently; check the ffmpeg binary with media_tools_status.",
        )
    info = video_info(target) if verify else {
        "path": str(target), "exists": True, "size": target.stat().st_size,
        "frames": len(prepared), "valid": True,
    }
    info.setdefault("width", prepared[0].width if prepared else None)
    info.setdefault("height", prepared[0].height if prepared else None)
    info.update({
        "requested_frames": len(prepared),
        "requested_fps": fps_value,
        "source_count": len(images),
        "title": title,
        "codec": codec,
        "fps": info.get("fps") or fps_value,
        "duration_s": info.get("duration_s") or round(len(prepared) / fps_value, 3),
    })
    return info


def _even_dimensions(image: Any, *, background: tuple[int, int, int] = (255, 255, 255)):
    """Pad an image by 1px (right/bottom) when width or height is odd.

    H.264 ``yuv420p`` (the universally playable pixel format) requires even
    dimensions; ffmpeg otherwise fails with 'width not divisible by 2'.
    """
    width, height = image.size
    new_width = width + (width % 2)
    new_height = height + (height % 2)
    if (new_width, new_height) == (width, height):
        return image
    Image, _, _ = _require_pillow()
    canvas = Image.new("RGB", (new_width, new_height), background)
    canvas.paste(_to_rgb(image, background=background), (0, 0))
    return canvas


# ---------------------------------------------------------------------------
# Generic media reading / transforms
# ---------------------------------------------------------------------------

def read_media_frames(source: str | Path | Sequence[str | Path], *,
                      max_frames: int | None = None) -> list[Any]:
    """Read frames from a GIF, a video (MP4/AVI/WebM) or a list/dir of images."""
    Image, _, _ = _require_pillow()
    if not isinstance(source, (str, Path)):
        return _load_pil_frames(source, max_frames=max_frames)
    path = Path(source).expanduser()
    if not path.is_absolute():
        path = Path.cwd() / path
    if path.is_dir() or not path.suffix:
        return _load_pil_frames(path, max_frames=max_frames)
    if not path.exists():
        raise ExportError(
            f"Media file '{path}' does not exist.",
            hint="Pass an existing GIF/MP4/AVI/WebM file or a directory of image frames.",
        )
    suffix = path.suffix.lower()
    frames: list[Any] = []
    if suffix == ".gif":
        from PIL import ImageSequence
        try:
            with Image.open(path) as image:
                for frame in ImageSequence.Iterator(image):
                    frames.append(_to_rgb(frame.copy()))
                    if max_frames and len(frames) >= max_frames:
                        break
        except Exception as exc:  # noqa: BLE001
            raise ExportError(f"Could not read GIF '{path}': {exc}") from exc
    elif suffix in VIDEO_SUFFIXES:
        imageio, _ = _require_imageio()
        try:
            reader = imageio.get_reader(str(path))
            try:
                for index, array in enumerate(reader):
                    frames.append(_to_rgb(Image.fromarray(array)))
                    if max_frames and len(frames) >= max_frames:
                        break
            finally:
                try:
                    reader.close()
                except Exception:
                    pass
        except Exception as exc:  # noqa: BLE001
            raise ExportError(
                f"Could not read video '{path}': {exc}",
                hint="Video decoding uses imageio-ffmpeg; run media_tools_status to verify.",
            ) from exc
    elif suffix in FRAME_IMAGE_SUFFIXES:
        frames = _load_pil_frames(path, max_frames=max_frames)
    else:
        raise ExportError(
            f"Unsupported media type '{suffix}'.",
            hint="Supported: GIF, MP4/AVI/WebM/MOV and PNG/JPG/BMP image frames.",
        )
    if not frames:
        raise ExportError(
            f"'{path}' contains no readable frames.",
            hint="Re-create the animation; the file may be empty or corrupt.",
        )
    return frames


def media_info(path: str | Path) -> dict:
    """Probe any media file: GIF, video (MP4/AVI/WebM/...) or a still image.

    Returns a dict that always contains ``path``, ``exists``, ``size``,
    ``kind`` (``gif`` | ``video`` | ``image``), ``frames``, ``width``,
    ``height``, ``duration_s``, ``fps`` and ``valid``.
    """
    target = Path(path).expanduser()
    if not target.is_absolute():
        target = Path.cwd() / target
    suffix = target.suffix.lower()
    if suffix == ".gif":
        return gif_info(target)
    if suffix in VIDEO_SUFFIXES:
        return video_info(target)
    if suffix in FRAME_IMAGE_SUFFIXES:
        Image, _, _ = _require_pillow()
        if not target.exists():
            raise ExportError(
                f"Image file '{target}' does not exist.",
                hint="Check the path; artifacts are written under the MCP artifact workspace.",
            )
        try:
            with Image.open(target) as image:
                image.load()
                width, height = image.size
                mode = image.mode
                image_format = image.format
        except Exception as exc:  # noqa: BLE001
            raise ExportError(f"Could not read image '{target}': {exc}") from exc
        return {
            "path": str(target), "exists": True, "size": target.stat().st_size,
            "kind": "image", "format": image_format or suffix.lstrip(".").upper(),
            "frames": 1, "width": width, "height": height,
            "duration_s": None, "fps": None, "mode": mode, "valid": True,
        }
    raise ExportError(
        f"Unsupported media file '{target}' (suffix '{suffix}').",
        hint="Supported: .gif, videos (.mp4/.avi/.webm/.mov) and images (.png/.jpg/.bmp).",
    )


def _infer_fps(source: str | Path) -> float | None:
    """Best-effort fps detection for a media source (GIF or video)."""
    try:
        path = Path(source)
        if path.suffix.lower() == ".gif":
            return gif_info(path).get("fps")
        if path.suffix.lower() in VIDEO_SUFFIXES:
            return video_info(path).get("fps")
    except Exception:
        pass
    return None


def _write_frames(images: Sequence[Any], output: Path, *, fps: float,
                  loop: int = 0, optimize: bool = True) -> dict:
    """Write prepared frames choosing GIF or video writer from the output suffix."""
    suffix = output.suffix.lower()
    if suffix == ".gif":
        return frames_to_gif(images, output, fps=fps, loop=loop, optimize=optimize)
    if suffix in VIDEO_SUFFIXES:
        return frames_to_mp4(images, output, fps=fps)
    raise ExportError(
        f"Unsupported animation output suffix '{suffix}'.",
        hint="Use .gif or .mp4 (also .avi/.webm are readable but not written directly).",
    )


def extract_frames(media_path: str | Path, directory: str | Path | None = None, *,
                   prefix: str = "frame", max_frames: int | None = None,
                   ext: str = ".png") -> dict:
    """Extract frames from a GIF/video into numbered PNG files.

    Returns:
        ``{"directory", "frames": [paths], "count"}``.
    """
    Image, _, _ = _require_pillow()
    frames = read_media_frames(media_path, max_frames=max_frames)
    folder = Path(directory) if directory else workspace.run_dir(None, "frames")
    folder.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    for index, frame in enumerate(frames, 1):
        target = folder / f"{prefix}{index:04d}{ext}"
        frame.save(target)
        written.append(str(target))
    return {"directory": str(folder), "frames": written, "count": len(written),
            "source": str(media_path)}


def first_frame(source: str | Path | Sequence[str | Path],
                output: str | Path | None = None, *,
                directory: str | Path | None = None) -> dict:
    """Extract the first frame of an animation to a PNG (used as preview)."""
    frames = read_media_frames(source, max_frames=1)
    target = _resolve_media_output(output, directory=directory, stem="preview", suffix=".png")
    frames[0].save(target)
    return {"path": str(target), "exists": target.exists(),
            "size": target.stat().st_size if target.exists() else None,
            "width": frames[0].width, "height": frames[0].height, "source": str(source)}


def media_add_title(source: str | Path, output: str | Path | None = None, *,
                    title: str, position: str = "top", font_size: int | None = None,
                    fps: float | None = None, max_frames: int | None = None,
                    loop: int = 0, directory: str | Path | None = None) -> dict:
    """Overlay/replace a title on every frame of a GIF or video.

    Output format is chosen from the output suffix (``.gif`` or ``.mp4``); it
    defaults to the source format.
    """
    frames = read_media_frames(source, max_frames=max_frames)
    titled = [add_title_to_image(frame, title, position=position, font_size=font_size)
              for frame in frames]
    input_path = Path(source)
    suffix = input_path.suffix.lower() if isinstance(source, (str, Path)) else ".gif"
    if suffix not in {".gif", *VIDEO_SUFFIXES}:
        suffix = ".gif"
    default_stem = input_path.stem + "_titled"
    target = _resolve_media_output(output, directory=directory, stem=default_stem, suffix=suffix)
    fps_value = float(fps or _infer_fps(source) or DEFAULT_FPS)
    info = _write_frames(titled, target, fps=fps_value, loop=loop)
    info.update({"source": str(source), "title": title, "position": position})
    return info


def media_resize(source: str | Path, output: str | Path | None = None, *,
                 width: int | None = None, height: int | None = None,
                 fps: float | None = None, max_frames: int | None = None,
                 loop: int = 0, directory: str | Path | None = None) -> dict:
    """Resize every frame of a GIF/video (exact size or proportional width)."""
    Image, _, _ = _require_pillow()
    frames = read_media_frames(source, max_frames=max_frames)
    original = frames[0].size
    if width and height:
        target_size = (int(width), int(height))
    elif width:
        ratio = int(width) / float(original[0])
        target_size = (int(width), max(1, int(round(original[1] * ratio))))
    elif height:
        ratio = int(height) / float(original[1])
        target_size = (max(1, int(round(original[0] * ratio))), int(height))
    else:
        raise ExportError(
            "Provide at least one of width/height for media_resize.",
            hint="Example: width=640 keeps the aspect ratio; width+height forces an exact size.",
        )
    resized = [frame.resize(target_size, Image.Resampling.LANCZOS) for frame in frames]
    input_path = Path(source)
    suffix = input_path.suffix.lower() if isinstance(source, (str, Path)) else ".gif"
    if suffix not in {".gif", *VIDEO_SUFFIXES}:
        suffix = ".gif"
    target = _resolve_media_output(output, directory=directory,
                                   stem=input_path.stem + "_resized", suffix=suffix)
    fps_value = float(fps or _infer_fps(source) or DEFAULT_FPS)
    info = _write_frames(resized, target, fps=fps_value, loop=loop)
    info.update({"source": str(source), "width": target_size[0], "height": target_size[1],
                 "original_width": original[0], "original_height": original[1]})
    return info


def media_concat(inputs: Sequence[str | Path], output: str | Path | None = None, *,
                 fps: float | None = None, loop: int = 0,
                 max_width: int | None = None,
                 directory: str | Path | None = None) -> dict:
    """Concatenate several GIF/video clips (and/or frame sets) into one animation."""
    if not inputs or len(inputs) < 1:
        raise ExportError("No input animations were supplied.",
                          hint="Pass a list of GIF/MP4 paths or frame directories.")
    frames: list[Any] = []
    sources: list[dict] = []
    fps_value = None
    for item in inputs:
        part = read_media_frames(item)
        frames.extend(part)
        sources.append({"source": str(item), "frames": len(part)})
        if fps_value is None:
            fps_value = _infer_fps(item)
    if max_width:
        frames = [_resize_keep_aspect(frame, max_width=max_width) for frame in frames]
    suffix = ".gif"
    if output:
        suffix = Path(output).suffix.lower()
        if suffix not in {".gif", *VIDEO_SUFFIXES}:
            suffix = ".gif"
    target = _resolve_media_output(output, directory=directory, stem="combined", suffix=suffix)
    info = _write_frames(frames, target, fps=float(fps or fps_value or DEFAULT_FPS), loop=loop)
    info.update({"sources": sources, "source_count": len(sources)})
    return info


def media_convert(source: str | Path, output: str | Path, *, fps: float | None = None,
                  loop: int = 0, max_frames: int | None = None) -> dict:
    """Convert between animation formats (e.g. GIF -> MP4 or MP4 -> GIF)."""
    frames = read_media_frames(source, max_frames=max_frames)
    target = Path(output).expanduser()
    if not target.is_absolute():
        target = Path.cwd() / target
    if target.suffix.lower() not in {".gif", *VIDEO_SUFFIXES}:
        raise ExportError(
            f"Unsupported output suffix '{target.suffix}'.",
            hint="Use .gif or .mp4 as the conversion target.",
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    fps_value = float(fps or _infer_fps(source) or DEFAULT_FPS)
    info = _write_frames(frames, target, fps=fps_value, loop=loop)
    info.update({"source": str(source), "converted": True})
    return info


def contact_sheet(source: str | Path | Sequence[str | Path],
                  output: str | Path | None = None, *, columns: int = 4,
                  thumb_width: int = 320, max_frames: int = 64,
                  title: str | None = None,
                  directory: str | Path | None = None) -> dict:
    """Build a PNG grid contact sheet from animation frames (visual QA helper)."""
    Image, ImageDraw, _ = _require_pillow()
    frames = read_media_frames(source, max_frames=max_frames)
    if not frames:
        raise ExportError("No frames available for a contact sheet.")
    thumbs: list[Any] = []
    for frame in frames:
        scale = thumb_width / float(frame.width)
        thumbs.append(frame.resize((thumb_width, max(1, int(round(frame.height * scale)))),
                                   Image.Resampling.LANCZOS))
    cols = max(1, int(columns))
    rows = int(math.ceil(len(thumbs) / cols))
    cell_w = thumb_width
    cell_h = max(image.height for image in thumbs)
    pad = 6
    label_h = 18
    sheet = Image.new("RGB", (cols * (cell_w + pad) + pad,
                              rows * (cell_h + label_h + pad) + pad), (245, 245, 245))
    draw = ImageDraw.Draw(sheet)
    font = _title_font(12)
    for index, image in enumerate(thumbs):
        row, col = divmod(index, cols)
        x = pad + col * (cell_w + pad)
        y = pad + row * (cell_h + label_h + pad)
        sheet.paste(image, (x, y))
        draw.text((x, y + image.height + 2), f"#{index + 1}", font=font, fill=(30, 30, 30))
    if title:
        sheet = add_title_to_image(sheet, title, position="top", font_size=16)
    target = _resolve_media_output(output, directory=directory, stem="contact_sheet", suffix=".png")
    sheet.save(target)
    return {"path": str(target), "exists": target.exists(),
            "size": target.stat().st_size if target.exists() else None,
            "frames": len(thumbs), "columns": cols, "rows": rows,
            "sheet_width": sheet.width, "sheet_height": sheet.height}


# ---------------------------------------------------------------------------
# COMSOL results-tree helpers
# ---------------------------------------------------------------------------

def _jm(model: Any) -> Any:
    """Return the raw COMSOL Java model for an MPh model or Java model."""
    return plotting.java_model(model)


def _get_child(container: Any, tag: str) -> Any:
    """Get a child node by tag from a clientapi list container."""
    for accessor in (lambda: container.get(tag), lambda: container(tag)):
        try:
            return accessor()
        except Exception:
            continue
    return None


def _unique_tag(container: Any, prefix: str) -> str:
    used = set(tags_of(container))
    index = 1
    while f"{prefix}{index}" in used:
        index += 1
    return f"{prefix}{index}"


def _remove_export(model: Any, tag: str) -> bool:
    """Remove an export feature through the list container (unambiguous API).

    ``ExportFeatureClient.remove()`` raises a JPype overload-ambiguity error, so
    the export *list* ``remove(tag)`` is used instead (verified live on 6.4).
    """
    try:
        plotting.results(model).export().remove(tag)
        return True
    except Exception:
        return False


def _node_properties(node: Any) -> list[str]:
    try:
        return sorted(str(name) for name in node.properties())
    except Exception:
        return []


def _set_node_properties(node: Any, properties: dict[str, Any], *,
                         context: str) -> list[str]:
    """Set several properties, raising an actionable PropertyError on failure."""
    applied: list[str] = []
    for name, value in properties.items():
        try:
            jset(node, name, value)
            applied.append(name)
        except Exception as exc:
            available = _node_properties(node)
            raise PropertyError(
                f"Could not set Animation export property '{name}' ({context}): {exc}",
                path=context,
                available=available,
            ) from exc
    return applied


# ---------------------------------------------------------------------------
# COMSOL: animation export feature introspection
# ---------------------------------------------------------------------------

def list_animation_features(model: Any) -> list[dict]:
    """List every ``Animation`` export feature in the model with its settings/path."""
    exports = plotting.results(model).export()
    out: list[dict] = []
    for tag in tags_of(exports):
        node = _get_child(exports, tag)
        if node is None:
            continue
        node_type = type_of(node)
        if "animation" not in node_type.lower():
            continue
        info: dict[str, Any] = {"tag": tag, "label": label_of(node), "type": node_type}
        for prop in ("plotgroup", "type", "movietype", "fps", "maxframes", "sweeptype",
                     "solnumtype", "target", "size", "width", "height", "background"):
            try:
                info[prop] = jget(node, prop)
            except Exception:
                continue
        path = None
        for prop in ("giffilename", "avifilename", "webmfilename", "imagefilename"):
            try:
                value = jstr(node.getString(prop))
            except Exception:
                continue
            if value:
                path = value
                info["file_property"] = prop
                break
        if path:
            info["path"] = path
            target = Path(path)
            if info.get("type") == "imageseq":
                parent = target.parent
                stem = target.stem
                try:
                    discovered = discover_frame_sequence(parent, stem=stem)
                    info["frame_count"] = discovered["count"]
                    info["frames"] = discovered["frames"][:10]
                    info["exists"] = discovered["count"] > 0
                except Exception:
                    info["exists"] = False
            else:
                info["exists"] = target.exists()
                info["size"] = target.stat().st_size if target.exists() else None
        out.append(info)
    return out


def remove_animation_feature(model: Any, tag: str) -> dict:
    """Remove an Animation export feature from the results tree."""
    exports = plotting.results(model).export()
    node = _get_child(exports, tag)
    if node is None:
        available = tags_of(exports)
        raise ComsolMCPError(
            f"Animation export feature '{tag}' does not exist.",
            hint=f"Export features in this model: {available}. Use anim_list to inspect.",
            code="node_not_found",
        )
    try:
        # NOTE: ExportFeatureClient.remove() has ambiguous JPype overloads; the
        # list container's remove(tag) is unambiguous and verified live.
        exports.remove(tag)
    except Exception as exc:  # noqa: BLE001
        raise translate(exc, context=f"Removing animation export '{tag}'") from exc
    return {"removed": tag, "remaining": tags_of(plotting.results(model).export())}


# ---------------------------------------------------------------------------
# COMSOL: solution / plot-group introspection
# ---------------------------------------------------------------------------

def solution_sequence_info(model: Any, solution_tag: str) -> dict:
    """Introspect a solver sequence: kind (transient/stationary/...), values, names.

    Returns ``{"solution", "kind", "solver_features", "values", "parameter_names",
    "count"}``.  ``values`` are the time list for a transient solution and the
    swept parameter values for a parametric sweep (from ``getPVals()``).
    """
    jm = _jm(model)
    info: dict[str, Any] = {
        "solution": solution_tag,
        "kind": "unknown",
        "solver_features": [],
        "values": [],
        "parameter_names": [],
        "count": 0,
    }
    try:
        solver = jm.sol(solution_tag)
    except Exception as exc:  # noqa: BLE001
        info["error"] = f"solution '{solution_tag}' not found: {exc}"
        return info
    feature_types: list[str] = []
    try:
        for feature_tag in tags_of(solver.feature()):
            node = _get_child(solver.feature(), feature_tag)
            feature_types.append(type_of(node) if node is not None else "")
    except Exception:
        pass
    info["solver_features"] = feature_types
    if "Time" in feature_types:
        info["kind"] = "transient"
    elif "Stationary" in feature_types:
        info["kind"] = "stationary"
    elif "Eigenvalue" in feature_types:
        info["kind"] = "eigenfrequency"
    elif "Frequency" in feature_types:
        info["kind"] = "frequency"
    elif feature_types:
        info["kind"] = "other"
    try:
        info["values"] = [float(value) for value in solver.getPVals()]
    except Exception:
        info["values"] = []
    try:
        names = solver.getPNames()
        info["parameter_names"] = [str(name) for name in names]
    except Exception:
        info["parameter_names"] = []
    info["count"] = len(info["values"])
    return info


def _dataset_solution_tag(container: Any, tag: str, depth: int = 0) -> str | None:
    """Resolve the solution tag of a dataset, following derived-dataset sources.

    Derived datasets (Revolve2D, Extrude2D, Mirror3D, CutPlane, ...) do not carry
    a ``solution`` property of their own -- they inherit it from the dataset they
    were built on (``data``).  Without this walk, animating a 3D revolution of a
    2D axisymmetric transient solution is rejected as "not time-dependent".
    """
    if depth > 8:
        return None
    node = _get_child(container, tag)
    if node is None:
        return None
    for prop in ("solution", "solutions"):
        try:
            value = jstr(node.getString(prop)) or None
        except Exception:
            value = None
        if value:
            return value
    for prop in ("data", "dataset", "source"):
        try:
            parent = jstr(node.getString(prop)) or None
        except Exception:
            parent = None
        if parent and parent != tag:
            resolved = _dataset_solution_tag(container, parent, depth + 1)
            if resolved:
                return resolved
    return None


def plotgroup_animation_info(model: Any, plotgroup: str) -> dict:
    """Describe how a plot group can be animated (dataset, solution, frame mode).

    Returns ``{"plotgroup", "type", "dataset", "solution", "solution_kind",
    "values", "parameter_names", "solnums", "feature_tags", "mode", "count"}``
    where ``mode`` is ``time`` (transient), ``solutions`` (parametric sweep /
    eigenvalue / frequency) or ``static``.
    """
    group = plotting.get_plot_group(model, plotgroup)
    dataset = None
    for prop in ("data", "dataset"):
        try:
            value = jstr(group.getString(prop))
        except Exception:
            continue
        if value:
            dataset = value
            break
    solution_tag = None
    solution_info: dict = {}
    if dataset:
        solution_tag = _dataset_solution_tag(plotting.results(model).dataset(), dataset)
    if solution_tag:
        solution_info = solution_sequence_info(model, solution_tag)
    solnums: list[int] = []
    try:
        allowed = group.getAllowedPropertyValues("solnum")
        if allowed is not None:
            for value in allowed:
                text = str(value)
                if text.strip().isdigit():
                    solnums.append(int(text))
    except Exception:
        pass
    feature_tags: list[str] = []
    try:
        feature_tags = [feature["tag"] for feature in plotting.list_plot_features(model, plotgroup)]
    except Exception:
        pass
    mode = detect_frame_mode({
        "solution_kind": solution_info.get("kind"),
        "values": solution_info.get("values") or [],
        "solnums": solnums,
    })
    values = solution_info.get("values") or []
    return {
        "plotgroup": plotgroup,
        "type": type_of(group),
        "dataset": dataset,
        "solution": solution_tag,
        "solution_kind": solution_info.get("kind"),
        "solver_features": solution_info.get("solver_features", []),
        "values": values,
        "parameter_names": solution_info.get("parameter_names", []),
        "solnums": solnums,
        "feature_tags": feature_tags,
        "mode": mode,
        "count": len(values) if mode == "time" else (len(solnums) if mode == "solutions" else 1),
    }


def detect_frame_mode(info: dict) -> str:
    """Decide how frames of a plot group should be selected.

    ``time`` when the underlying solution is transient with more than one stored
    time; ``solutions`` when the plot group exposes multiple solutions (parametric
    sweep, eigenfrequency, frequency domain); otherwise ``static``.
    """
    kind = str(info.get("solution_kind") or "")
    values = info.get("values") or []
    solnums = info.get("solnums") or []
    if kind == "transient" and len(values) > 1:
        return "time"
    if len(solnums) > 1:
        return "solutions"
    if len(values) > 1:
        return "solutions"
    return "static"


# ---------------------------------------------------------------------------
# COMSOL: per-frame rendering (custom pipeline)
# ---------------------------------------------------------------------------

def _validate_requested_times(times: Sequence[Any], info: dict) -> None:
    """Reject numeric samples beyond actual stored transient solutions before rendering.

    Keep symbolic/unit-bearing COMSOL expressions for the engine to evaluate.
    Never infer time limits from frequency, sweep or eigenvalue sequences.
    """
    if info.get("solution_kind") != "transient":
        return
    stored = info.get("values") or []
    if not stored:
        raise ExportError("The transient solution has no stored time values.",
                          hint="Complete the transient solve before rendering.")
    lower, upper = min(float(v) for v in stored), max(float(v) for v in stored)
    tolerance = max(1.0, abs(lower), abs(upper))*1e-10
    for value in times:
        try:
            t = float(value)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(t) or t < lower-tolerance or t > upper+tolerance:
            raise ExportError(f"Requested time {value!r} lies outside the stored "
                              f"transient solution [{lower:g}, {upper:g}].",
                              hint="Check job_status and result_solution_values; "
                                   "do not render beyond the last solved time.")


def _select_frame(plot_group_node: Any, prop: str | None, value: Any,
                  *, plotgroup: str, context: str = "") -> None:
    if prop is None:
        return
    try:
        jset(plot_group_node, prop, value)
    except Exception as exc:  # noqa: BLE001
        raise ExportError(
            f"Could not select animation frame ({prop}={value!r}) on plot group "
            f"'{plotgroup}': {exc}",
            hint="This plot group does not support the required time/solution selection. "
                 "Try anim_export (native COMSOL animation) or pass mode='solutions'. "
                 f"{context}".strip(),
        ) from exc


def _frame_feature_range(model: Any, plotgroup: str,
                         feature_tags: Sequence[str]) -> tuple[float, float] | None:
    """Read the common data range of the plot features currently rendered."""
    low = math.inf
    high = -math.inf
    found = False
    for feature_tag in feature_tags:
        try:
            feature = plotting.get_plot_feature(model, plotgroup, feature_tag)
        except Exception:
            continue
        try:
            actual = jget(feature, "rangeactualminmax")
            if actual is not None and len(actual) >= 2:
                low = min(low, float(actual[0]))
                high = max(high, float(actual[1]))
                found = True
                continue
        except Exception:
            pass
        try:
            data_min = float(jget(feature, "rangedatamin"))
            data_max = float(jget(feature, "rangedatamax"))
            low = min(low, data_min)
            high = max(high, data_max)
            found = True
        except Exception:
            continue
    if not found or not math.isfinite(low) or not math.isfinite(high):
        return None
    if high <= low:
        high = low + (abs(low) * 0.05 + 1.0)
    return low, high


def _lock_color_range(model: Any, plotgroup: str, feature_tags: Sequence[str],
                      low: float, high: float) -> list[str]:
    """Lock the colour legend of all plot features to ``[low, high]``."""
    updated: list[str] = []
    for feature_tag in feature_tags:
        try:
            feature = plotting.get_plot_feature(model, plotgroup, feature_tag)
        except Exception:
            continue
        props = set(_node_properties(feature))
        if "rangecoloractive" not in props and "rangedataactive" not in props:
            continue
        settings: dict[str, Any] = {}
        if "rangedataactive" in props:
            settings.update({"rangedataactive": True, "rangedatamin": float(low),
                             "rangedatamax": float(high)})
        if "rangecoloractive" in props:
            settings.update({"rangecoloractive": True, "rangecolormin": float(low),
                             "rangecolormax": float(high)})
        if not settings:
            continue
        try:
            _set_node_properties(feature, settings,
                                 context=f"plots/{plotgroup}/{feature_tag}")
            updated.append(feature_tag)
        except ComsolMCPError:
            continue
    return updated


def capture_frames(model: Any, plotgroup: str, *, directory: str | Path | None = None,
                   mode: str = "auto",
                   times: Sequence[float | int | str] | None = None,
                   solnums: Sequence[int] | None = None,
                   width: int = DEFAULT_WIDTH, height: int = DEFAULT_HEIGHT,
                   unit: str = "px", dpi: int | None = None,
                   background: str | None = None,
                   range_mode: str = "common",
                   color_range: tuple[float, float] | None = None,
                   colortable: str | None = None,
                   fixed_color_range: bool | None = None,
                   title: str | None = None,
                   image_properties: dict[str, Any] | None = None,
                   max_frames: int | None = None,
                   frame_prefix: str = "frame",
                   image_tag: str | None = None,
                   progress: Callable[[int, int, str], None] | None = None,
                   verify: bool = True) -> dict:
    """Render one PNG per time step / solution of a plot group (custom pipeline).

    This is the robust way to build an animation from any transient or
    parametric result: the plot group's ``t`` (transient) or ``solnum``
    (solutions) property is changed before each Image export.

    Args:
        model: MPh model or raw COMSOL Java model.
        plotgroup: plot group tag to render (must already exist and have features).
        directory: directory receiving ``frame0001.png`` ... (auto-generated when
            omitted).
        mode: ``auto`` | ``time`` | ``solutions`` | ``static``.  ``auto`` uses
            :func:`plotgroup_animation_info` to decide.
        times: explicit transient time values (also enables ``mode='time'``).
            Values are COMSOL time expressions/numbers in the study's time unit.
        solnums: explicit 1-based solution indices (enables ``mode='solutions'``).
        width/height: PNG dimensions in px.
        unit: image size unit (``px`` default).
        dpi: optional image ``resolution`` (dpi).
        background: Image export background mode (``current``|``color``|``transparent``).
        range_mode: ``common`` (lock all frames to one automatic colour range; no
            flicker), ``auto`` (per-frame COMSOL auto range) or ``manual`` (use
            ``color_range``).
        color_range: explicit ``(min, max)`` data range for ``range_mode='manual'``.
        colortable: optional COMSOL colour table (e.g. ``ThermalLight``).
        fixed_color_range: deprecated alias; ``False`` = ``range_mode='auto'``.
        title: title text drawn on each frame after export (Pillow).
        image_properties: extra Image export properties.
        max_frames: cap the number of frames (evenly spaced selection).
        frame_prefix: output file prefix (``frame`` -> ``frame0001.png``).
        image_tag: explicit Image export feature tag (auto ``animimg1``).
        progress: optional callback ``(done, total, message)``.
        verify: verify each written PNG with Pillow.

    Returns:
        ``{"plotgroup", "mode", "selector", "count", "frames": [paths],
        "frame_details", "directory", "width", "height", "color_range",
        "elapsed_s", "warnings"}``.
    """
    Image, _, _ = _require_pillow()
    if fixed_color_range is False and range_mode == "common":
        range_mode = "auto"
    if fixed_color_range is True and range_mode == "auto":
        range_mode = "common"
    range_mode = str(range_mode or "common").lower()
    if range_mode not in RANGE_MODES:
        raise ExportError(
            f"Unknown range_mode '{range_mode}'.",
            hint=f"Valid range modes: {', '.join(RANGE_MODES)}.",
        )
    info = plotgroup_animation_info(model, plotgroup)
    mode = str(mode or "auto").lower()
    if mode not in FRAME_MODES:
        raise ExportError(
            f"Unknown frame mode '{mode}'.",
            hint=f"Valid modes: {', '.join(FRAME_MODES)} (auto detects time vs solutions).",
        )
    if mode == "auto":
        if times is not None:
            mode = "time"
        elif solnums is not None:
            mode = "solutions"
        else:
            mode = info["mode"]
    if mode == "time" and not times and info["mode"] != "time":
        raise ExportError(
            f"Plot group '{plotgroup}' does not look time-dependent "
            f"(dataset '{info.get('dataset')}', solution kind "
            f"'{info.get('solution_kind')}').",
            hint="Solve a transient study and attach its dataset, or pass mode='solutions' "
                 "for a parametric sweep animation.",
        )

    # --- build the list of selectors -----------------------------------
    selectors: list[tuple[str | None, Any]] = []
    selector_kind = "none"
    display_values: list[Any] = []
    if mode == "time":
        values = list(times) if times is not None else list(info["values"])
        if not values:
            raise ExportError(
                f"No transient time values available for plot group '{plotgroup}'.",
                hint="Run the transient study first, or pass times=[...] explicitly.",
            )
        if times is not None:
            _validate_requested_times(values, info)
        selectors = [("t", _format_number(value)) for value in values]
        selector_kind = "time"
        display_values = values
    elif mode == "solutions":
        chosen: list[int] = []
        if solnums:
            chosen = [int(value) for value in solnums]
        elif info["solnums"]:
            chosen = list(info["solnums"])
        elif info["values"]:
            chosen = list(range(1, len(info["values"]) + 1))
        if not chosen:
            raise ExportError(
                f"No multiple solutions available for plot group '{plotgroup}'.",
                hint="The attached dataset has a single solution. Solve a parametric sweep, "
                     "eigenfrequency or frequency-domain study, or use mode='time'.",
            )
        selectors = [("solnum", int(value)) for value in chosen]
        selector_kind = "solution"
        display_values = [info["values"][value - 1] if info["values"] and 0 < value <= len(info["values"])
                          else value for value in chosen]
    else:  # static
        if info["mode"] != "static":
            # present one frame anyway (e.g. user asked for static preview)
            if times:
                selectors = [("t", _format_number(times[0]))]
                selector_kind = "time"
                display_values = [times[0]]
            elif info["mode"] == "time":
                selectors = [("t", _format_number(info["values"][-1]))]
                selector_kind, display_values = "time", [info["values"][-1]]
            elif info["solnums"]:
                selectors = [("solnum", int(info["solnums"][-1]))]
                selector_kind, display_values = "solution", [info["solnums"][-1]]
            else:
                selectors = [(None, None)]
        else:
            selectors = [(None, None)]
    if max_frames and len(selectors) > int(max_frames):
        indices = _subsample_indices(len(selectors), int(max_frames))
        selectors = [selectors[index] for index in indices]
        display_values = [display_values[index] for index in indices]

    frames_dir = Path(directory) if directory else workspace.run_dir(
        plotting.model_name(model), "animation_frames")
    frames_dir.mkdir(parents=True, exist_ok=True)
    plot_group_node = plotting.get_plot_group(model, plotgroup)
    feature_tags = info.get("feature_tags") or []
    warnings: list[str] = []
    color_range_used: tuple[float, float] | None = None
    range_locked: list[str] = []
    start = time.perf_counter()

    # --- optional: lock a common colour range ---------------------------
    if range_mode == "manual":
        if not color_range or len(color_range) != 2:
            raise ExportError(
                "range_mode='manual' needs color_range=(min, max).",
                hint="Pass color_range=(293.15, 400.0) for a temperature animation.",
            )
        color_range_used = (float(color_range[0]), float(color_range[1]))
    elif range_mode == "common" and feature_tags:
        low, high = math.inf, -math.inf
        for prop, value in selectors:
            _select_frame(plot_group_node, prop, value, plotgroup=plotgroup,
                          context="(while computing the common colour range)")
            try:
                plotting.run_plot(model, plotgroup)
            except Exception:
                continue
            found = _frame_feature_range(model, plotgroup, feature_tags)
            if found:
                low = min(low, found[0])
                high = max(high, found[1])
        if math.isfinite(low) and math.isfinite(high):
            color_range_used = (low, high)
        else:
            warnings.append("Could not determine a common data range; using per-frame COMSOL range.")
    if color_range_used:
        range_locked = _lock_color_range(model, plotgroup, feature_tags,
                                         color_range_used[0], color_range_used[1])

    # --- render frames ---------------------------------------------------
    export_props: dict[str, Any] = {
        "plotgroup": plotgroup,
        "imagetype": "png",
        "size": "manualweb",
        "width": str(int(width)),
        "height": str(int(height)),
        "unit": str(unit or "px"),
    }
    if dpi:
        export_props["resolution"] = str(int(dpi))
    if background:
        export_props["background"] = background
    export_props.update(image_properties or {})
    export_tag = image_tag or _unique_tag(plotting.results(model).export(), "animimg")
    created = plotting.create_image_export(model, plotgroup, tag=export_tag,
                                           imagetype="png", properties=export_props)
    export_node = _get_child(plotting.results(model).export(), created["tag"])
    if export_node is None:
        raise ExportError("Could not create the Image export feature for frame rendering.")

    frame_paths: list[str] = []
    frame_details: list[dict] = []
    total = len(selectors)
    try:
        for index, (prop, value) in enumerate(selectors):
            _select_frame(plot_group_node, prop, value, plotgroup=plotgroup,
                          context=f"(frame {index + 1}/{total})")
            target = frames_dir / f"{frame_prefix}{index + 1:04d}.png"
            try:
                jset(export_node, "pngfilename", str(target))
                export_node.run()
            except Exception as exc:  # noqa: BLE001
                raise ExportError(
                    f"Rendering frame {index + 1}/{total} of plot group '{plotgroup}' failed: {exc}",
                    hint="Check that the plot group renders (plot_run) and that its dataset "
                         "contains a solution for the selected time/solution.",
                ) from exc
            if not target.exists() or target.stat().st_size == 0:
                raise ExportError(
                    f"Frame {index + 1}/{total} was not written to '{target}'.",
                    hint="The Image export produced no file; verify the plot group has a solution.",
                )
            entry: dict[str, Any] = {
                "index": index + 1,
                "path": str(target),
                "size": target.stat().st_size,
                "selector": prop,
                "value": value,
            }
            if verify:
                try:
                    with Image.open(target) as image:
                        entry["width"], entry["height"] = image.size
                except Exception:
                    entry["valid"] = False
            if prop is not None and index < len(display_values):
                entry["data_value"] = display_values[index]
            frame_paths.append(str(target))
            frame_details.append(entry)
            if progress is not None:
                try:
                    progress(index + 1, total, f"frame {index + 1}/{total}")
                except Exception:
                    pass
    finally:
        try:
            if not _remove_export(model, created["tag"]):
                export_node.remove()  # last-resort fallback
        except Exception:
            pass

    # --- distinctness check ---------------------------------------------
    if len(frame_paths) > 1:
        digests = {_sha1(Path(path)) for path in frame_paths}
        if len(digests) == 1:
            warnings.append(
                "All rendered frames are pixel-identical. The selected plot group may not "
                "depend on the animated variable, or the solution selection was ignored."
            )
    elapsed = time.perf_counter() - start
    return {
        "plotgroup": plotgroup,
        "type": info.get("type"),
        "dataset": info.get("dataset"),
        "solution": info.get("solution"),
        "solution_kind": info.get("solution_kind"),
        "mode": mode if mode != "static" else "static",
        "selector": selector_kind,
        "selectors": [{"property": prop, "value": value} for prop, value in selectors],
        "values": display_values,
        "count": len(frame_paths),
        "frames": frame_paths,
        "frame_details": frame_details,
        "directory": str(frames_dir),
        "width": int(width),
        "height": int(height),
        "color_range": ({"min": color_range_used[0], "max": color_range_used[1],
                         "mode": range_mode, "locked_features": range_locked}
                        if color_range_used else {"mode": range_mode}),
        "warnings": warnings,
        "elapsed_s": round(elapsed, 2),
    }


# ---------------------------------------------------------------------------
# COMSOL: native Animation export
# ---------------------------------------------------------------------------

def _new_animation_feature(model: Any, tag: str | None = None) -> tuple[str, Any]:
    exports = plotting.results(model).export()
    export_tag = tag or _unique_tag(exports, "anim")
    try:
        node = exports.create(export_tag, "Animation")
    except Exception as exc:  # noqa: BLE001
        raise ExportError(
            f"Could not create an Animation export feature ('{export_tag}'): {exc}",
            hint="Check that the model has a results/solution and that the tag is unused "
                 "(anim_list shows existing animation export features).",
        ) from exc
    return export_tag, node


def export_native_animation(model: Any, plotgroup: str, *,
                            kind: str = "movie",
                            movietype: str = "gif",
                            output: str | Path | None = None,
                            directory: str | Path | None = None,
                            frame_directory: str | Path | None = None,
                            fps: int = DEFAULT_FPS, maxframes: int = DEFAULT_MAXFRAMES,
                            width: int = DEFAULT_WIDTH, height: int = DEFAULT_HEIGHT,
                            size: str = "manual", dpi: int | None = None,
                            sweeptype: str | None = None,
                            solnumtype: str | None = None,
                            solnum: Sequence[int] | None = None,
                            looplevel: Sequence[int] | None = None,
                            looplevelinput: str | None = None,
                            multilooplevel: int | None = None,
                            framesel: str | None = None,
                            target: str = "file",
                            background: str | None = None,
                            reverse: bool | None = None,
                            options: str | None = None,
                            legend: str | None = None,
                            title_option: str | None = None,
                            axes: str | None = None,
                            grid: str | None = None,
                            antialias: str | None = None,
                            zoomextents: bool | None = None,
                            extra_properties: dict[str, Any] | None = None,
                            tag: str | None = None,
                            verify: bool = True) -> dict:
    """Run a native COMSOL ``Animation`` export (GIF/AVI/WebM or image sequence).

    Args:
        model: MPh model or raw COMSOL Java model.
        plotgroup: plot group tag to animate.
        kind: ``movie`` (default) or ``imageseq``.
        movietype: for movies: ``gif`` (default) | ``avi`` | ``webm``.
        output: movie output path; for ``imageseq`` a frame base path such as
            ``C:/out/frame`` (``.png`` is appended by COMSOL as ``frame1.png``...).
            Auto-generated under the artifact root when omitted.
        directory: directory for auto-generated movie output.
        frame_directory: directory for auto-generated image-sequence frames.
        fps: frames per second (movies).
        maxframes: number of frames (COMSOL minimum is 2; fewer stored solutions
            yield fewer frames).
        width/height: frame size in px (with ``size='manual'``).
        size: ``manual`` | ``current`` | ``hd``.
        dpi: optional frame resolution.
        sweeptype: ``solutions`` | ``parameter`` | ``globalparameter`` | ...
        solnumtype: ``all`` | ``level1`` | ``level2`` | ``level3`` | ``inner`` | ``outer``.
        solnum: explicit integer solution numbers to animate.
        looplevel / looplevelinput / multilooplevel: solution loop selection.
        framesel: ``all`` | ``number``.
        target: ``file`` (default) | ``player``.
        background: ``current`` | ``color`` | ``fromtheme`` | ``transparent``.
        reverse: play the animation backwards.
        options/legend/title_option/axes/grid/antialias: image option switches
            (``on``/``off``) — the ``title`` property is ``title_option`` here to
            avoid clashing with the plot group title.
        zoomextents: zoom to the plot extents.
        extra_properties: any other COMSOL Animation export property (see
            :data:`ANIMATION_PROPERTIES`).
        tag: explicit export feature tag (auto ``anim1``...).
        verify: validate the produced file (GIF frame count via Pillow, video via
            imageio, image sequence by discovering the frames).

    Returns:
        ``{"path", "format", "type", "movietype", "plotgroup", "exists", "size",
        "frames", "frame_paths", "width", "height", "fps", "duration_s",
        "valid", "export_tag"}``.
    """
    kind = str(kind or "movie").strip().lower()
    movietype = str(movietype or "gif").strip().lower()
    if kind in MOVIE_TYPES:  # convenience: anim_export(format="gif")
        movietype = kind
        kind = "movie"
    if kind in ("image_sequence", "sequence", "frames"):
        kind = "imageseq"
    if kind not in ANIMATION_KINDS:
        raise ExportError(
            f"Unknown animation kind '{kind}'.",
            hint="Use kind='movie' (GIF/AVI/WebM) or kind='imageseq' (numbered PNG frames).",
        )
    if kind == "movie" and movietype not in MOVIE_TYPES:
        raise ExportError(
            f"Unknown movie type '{movietype}'.",
            hint="Valid movietype values: gif, avi, webm. GIF works without any external "
                 "dependency and is validated with Pillow.",
        )
    if int(maxframes) < 2:
        raise ExportError(
            f"maxframes must be >= 2 (got {maxframes}).",
            hint="COMSOL requires at least 2 frames for an animation. Use imageseq for a single still.",
        )
    fps_value = max(1, int(fps or DEFAULT_FPS))
    width_value = max(16, int(width or DEFAULT_WIDTH))
    height_value = max(16, int(height or DEFAULT_HEIGHT))

    export_tag, node = _new_animation_feature(model, tag)
    properties: dict[str, Any] = {
        "plotgroup": plotgroup,
        "type": kind,
        "target": target,
        "size": size or "manual",
        "width": str(width_value),
        "height": str(height_value),
        "maxframes": str(int(maxframes)),
    }
    if dpi:
        properties["resolution"] = str(int(dpi))
    frame_base: Path | None = None
    output_path: Path | None = None
    if kind == "movie":
        suffix = MOVIE_SUFFIXES[movietype]
        if output:
            output_path = Path(output).expanduser()
            if not output_path.is_absolute():
                output_path = Path.cwd() / output_path
            if not output_path.suffix:
                output_path = output_path.with_suffix(suffix)
        else:
            target_dir = Path(directory) if directory else workspace.run_dir(
                plotting.model_name(model), "animations")
            output_path = workspace.unique_path(target_dir, f"{plotgroup}_{movietype}", suffix)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        properties[ANIMATION_FILENAME_PROPERTIES[movietype]] = str(output_path)
        properties["fps"] = str(fps_value)
    else:  # imageseq
        if output:
            frame_base = Path(output).expanduser()
            if not frame_base.is_absolute():
                frame_base = Path.cwd() / frame_base
            if frame_base.suffix:
                frame_base = frame_base.with_suffix("")
        else:
            target_dir = Path(frame_directory) if frame_directory else workspace.run_dir(
                plotting.model_name(model), "animation_frames")
            frame_base = target_dir / f"{plotgroup}_frame"
        frame_base.parent.mkdir(parents=True, exist_ok=True)
        properties["imagefilename"] = str(frame_base)

    for name, value in (
        ("sweeptype", sweeptype), ("solnumtype", solnumtype), ("framesel", framesel),
        ("looplevelinput", looplevelinput), ("background", background),
        ("options", options), ("legend", legend), ("title", title_option),
        ("axes", axes), ("grid", grid), ("antialias", antialias),
    ):
        if value is not None:
            properties[name] = value
    if solnum:
        properties["solnum"] = [int(v) for v in solnum]
    if looplevel:
        properties["looplevel"] = [int(v) for v in looplevel]
    if multilooplevel is not None:
        properties["multilooplevel"] = int(multilooplevel)
    if reverse is not None:
        properties["reverse"] = bool(reverse)
    if zoomextents is not None:
        properties["zoomextents"] = bool(zoomextents)
    properties.update(extra_properties or {})

    started = time.perf_counter()
    try:
        _set_node_properties(node, properties, context=f"exports/{export_tag}")
        node.run()
    except ComsolMCPError:
        _remove_export(model, export_tag)
        raise
    except Exception as exc:  # noqa: BLE001
        _remove_export(model, export_tag)
        raise ExportError(
            f"COMSOL Animation export failed for plot group '{plotgroup}': {exc}",
            hint="Verify the plot group renders (plot_run), that a solution exists, and that "
                 "maxframes >= 2. For details see anim_list / plot_list.",
        ) from exc
    elapsed = time.perf_counter() - started
    result: dict[str, Any] = {
        "plotgroup": plotgroup,
        "type": kind,
        "movietype": movietype if kind == "movie" else None,
        "export_tag": export_tag,
        "fps": fps_value if kind == "movie" else None,
        "maxframes": int(maxframes),
        "requested_width": width_value,
        "requested_height": height_value,
        "elapsed_s": round(elapsed, 2),
        "valid": False,
    }
    if kind == "movie":
        assert output_path is not None
        result["path"] = str(output_path)
        result["exists"] = output_path.exists()
        result["size"] = output_path.stat().st_size if output_path.exists() else None
        if not output_path.exists() or (result["size"] or 0) == 0:
            raise ExportError(
                f"COMSOL did not write the animation file '{output_path}'.",
                hint="The export feature ran but produced no file. Check anim_list for the "
                     "feature settings and that the plot group has renderable data.",
            )
        media = {"frames": None, "width": width_value, "height": height_value,
                 "duration_s": None}
        if verify:
            try:
                if movietype == "gif":
                    media = gif_info(output_path)
                else:
                    media = video_info(output_path)
            except ComsolMCPError:
                raise
            except Exception as exc:  # noqa: BLE001
                result["warning"] = f"Could not validate the movie file: {exc}"
        result.update({
            "frames": media.get("frames"),
            "width": media.get("width") or width_value,
            "height": media.get("height") or height_value,
            "duration_s": media.get("duration_s"),
            "format": movietype.upper(),
            "valid": bool(output_path.exists()) and bool(result["size"])
                     and (media.get("frames") is None or (media.get("frames") or 0) >= 1),
        })
        if verify and movietype == "gif":
            frames = media.get("frames") or 0
            if frames < 2:
                result["warning"] = (
                    f"The GIF contains {frames} frame(s); an animation needs at least 2. "
                    "Increase maxframes or animate a result with more stored solutions."
                )
        result["fps"] = media.get("fps") or fps_value
    else:
        assert frame_base is not None
        frames_directory = frame_base.parent
        discovered: dict[str, Any]
        if verify:
            try:
                discovered = discover_frame_sequence(frames_directory, stem=frame_base.name)
            except ComsolMCPError:
                discovered = {"frames": [], "count": 0}
        else:
            discovered = {"frames": [], "count": 0}
        result.update({
            "path": str(frame_base),
            "directory": str(frames_directory),
            "exists": discovered["count"] > 0,
            "size": sum(Path(path).stat().st_size for path in discovered["frames"])
                    if discovered["frames"] else None,
            "frames": discovered["count"],
            "frame_paths": discovered["frames"],
            "format": "PNG sequence",
            "valid": discovered["count"] > 0,
        })
        if verify and discovered["count"] < 2:
            result["warning"] = (
                f"Only {discovered['count']} image-sequence frame(s) were written; "
                "check maxframes and the number of stored solutions."
            )
    return result


def native_image_sequence(model: Any, plotgroup: str, *,
                          output: str | Path | None = None,
                          frame_directory: str | Path | None = None,
                          maxframes: int = DEFAULT_MAXFRAMES,
                          width: int = DEFAULT_WIDTH, height: int = DEFAULT_HEIGHT,
                          fps: int = DEFAULT_FPS,
                          sweeptype: str | None = None,
                          solnumtype: str | None = None,
                          solnum: Sequence[int] | None = None,
                          tag: str | None = None,
                          extra_properties: dict[str, Any] | None = None,
                          verify: bool = True) -> dict:
    """Export a numbered PNG image sequence with COMSOL's native ``imageseq``."""
    return export_native_animation(
        model, plotgroup, kind="imageseq", output=output,
        frame_directory=frame_directory, maxframes=maxframes, width=width,
        height=height, fps=fps, sweeptype=sweeptype, solnumtype=solnumtype,
        solnum=solnum, tag=tag, extra_properties=extra_properties, verify=verify,
    )


# ---------------------------------------------------------------------------
# High-level composition helpers
# ---------------------------------------------------------------------------

def capture_and_compose(model: Any, plotgroup: str, *,
                        formats: Sequence[str] = ("gif",),
                        output: str | Path | None = None,
                        output_directory: str | Path | None = None,
                        frames_directory: str | Path | None = None,
                        fps: int = DEFAULT_FPS,
                        width: int = DEFAULT_WIDTH, height: int = DEFAULT_HEIGHT,
                        mode: str = "auto",
                        times: Sequence[float | int | str] | None = None,
                        solnums: Sequence[int] | None = None,
                        max_frames: int | None = None,
                        range_mode: str = "common",
                        color_range: tuple[float, float] | None = None,
                        colortable: str | None = None,
                        title: str | None = None,
                        loop: int = 0,
                        keep_frames: bool = True,
                        progress: Callable[[str, float], None] | None = None) -> dict:
    """Render frames of a plot group and compose them into GIF and/or MP4.

    This is the workhorse behind the ``anim_create`` MCP tool: it captures frames
    with :func:`capture_frames` and writes the requested media formats with
    :func:`frames_to_gif` / :func:`frames_to_mp4`.

    Args:
        model: MPh model or raw Java model.
        plotgroup: plot group tag.
        formats: any of ``gif``, ``mp4`` (order preserved).
        output: explicit output path (used only when a single format is requested).
        output_directory: directory for generated GIF/MP4 files.
        frames_directory: directory for intermediate PNG frames.
        fps, width, height, mode, times, solnums, max_frames, range_mode,
        color_range, colortable: see :func:`capture_frames`.
        title: optional title overlay on every frame.
        loop: GIF loop count (0 = forever).
        keep_frames: keep the intermediate PNG frames on disk.
        progress: optional callback ``(message, fraction)``.

    Returns:
        ``{"plotgroup", "mode", "frames": <capture result>, "gif"?: {...},
        "mp4"?: {...}, "formats": [...], "preview": path}``.
    """
    normalized = []
    for fmt in formats or ("gif",):
        value = str(fmt).strip().lower().lstrip(".")
        if value == "jpg":
            value = "jpeg"
        if value not in ("gif", "mp4"):
            raise ExportError(
                f"Unsupported animation format '{fmt}'.",
                hint="Supported formats: gif, mp4 (mp4 needs imageio + imageio-ffmpeg).",
            )
        if value not in normalized:
            normalized.append(value)
    if not normalized:
        raise ExportError("No animation formats requested.",
                          hint="Use formats=['gif'] and/or formats=['gif','mp4'].")
    if progress:
        try:
            progress("capturing frames", 0.0)
        except Exception:
            pass
    capture = capture_frames(
        model, plotgroup, directory=frames_directory, mode=mode, times=times,
        solnums=solnums, width=width, height=height, range_mode=range_mode,
        color_range=color_range, colortable=colortable, max_frames=max_frames,
    )
    frame_paths = capture["frames"]
    if len(frame_paths) < 2:
        raise ExportError(
            f"Only {len(frame_paths)} frame(s) could be rendered for plot group "
            f"'{plotgroup}' — an animation needs at least 2.",
            hint="Animate a transient study with several time steps or a parametric sweep "
                 "with several solutions (the plot group must use that dataset).",
        )
    directory = Path(output_directory) if output_directory else workspace.run_dir(
        plotting.model_name(model), "animations")
    directory.mkdir(parents=True, exist_ok=True)
    stem = f"{workspace.sanitize(plotgroup)}"
    result: dict[str, Any] = {
        "plotgroup": plotgroup,
        "formats": normalized,
        "frames": capture,
        "frame_count": len(frame_paths),
        "fps": int(fps or DEFAULT_FPS),
        "width": int(width),
        "height": int(height),
        "preview": frame_paths[0],
        "artifacts": [],
    }
    single_output = Path(output).expanduser() if output else None
    for fmt in normalized:
        if progress:
            try:
                progress(f"composing {fmt}", 0.6 if fmt == "gif" else 0.9)
            except Exception:
                pass
        if fmt == "gif":
            target = None
            if single_output is not None and len(normalized) == 1:
                target = single_output if single_output.suffix.lower() == ".gif" \
                    else single_output.with_suffix(".gif")
            gif = frames_to_gif(frame_paths, target, fps=fps, loop=loop,
                                title=title, directory=directory,
                                title_font_size=None,
                                title_position="top")
            gif["title"] = title
            result["gif"] = gif
            result["artifacts"].append({"kind": "gif", "path": gif["path"],
                                        "size": gif.get("size"),
                                        "frames": gif.get("frames")})
        else:
            target = None
            if single_output is not None and len(normalized) == 1:
                target = single_output if single_output.suffix.lower() == ".mp4" \
                    else single_output.with_suffix(".mp4")
            mp4 = frames_to_mp4(frame_paths, target, fps=fps, title=title,
                                directory=directory)
            mp4["title"] = title
            result["mp4"] = mp4
            result["artifacts"].append({"kind": "mp4", "path": mp4["path"],
                                        "size": mp4.get("size"),
                                        "frames": mp4.get("frames")})
    if not keep_frames:
        # Preserve the first frame as the preview before deleting the frame set.
        try:
            preview_target = directory / f"{stem}_preview.png"
            shutil.copyfile(frame_paths[0], preview_target)
            result["preview"] = str(preview_target)
            result["frames"]["preview"] = str(preview_target)
        except Exception:
            pass
        for path in frame_paths:
            try:
                Path(path).unlink(missing_ok=True)
            except Exception:
                pass
        try:
            Path(capture["directory"]).rmdir()
        except Exception:
            pass
    if progress:
        try:
            progress("done", 1.0)
        except Exception:
            pass
    result["primary"] = (result.get("mp4") or {}).get("path") or (result.get("gif") or {}).get("path")
    return result
