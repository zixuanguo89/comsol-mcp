"""MCP tools: render exported images/animations as MCP image content.

COMSOL exports live on disk (PNG / JPEG / GIF / MP4). These tools let the MCP
client *see* the result inline: ``visual_view_image`` returns the picture as an
MCP image content block, and ``visual_view_animation`` returns a filmstrip of
sampled frames from a GIF/MP4 so an agent can review the animation without
opening the file.
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import Image

from ..errors import ComsolMCPError
from .common import App, add_tool

_IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp", ".tif", ".tiff"}
_VIDEO_SUFFIXES = {".mp4", ".avi", ".webm", ".mov", ".mkv"}


def _pil():
    try:
        from PIL import Image as PILImage
        return PILImage
    except Exception as exc:  # pragma: no cover
        raise ComsolMCPError("Pillow is required for image viewing.",
                             hint="pip install pillow", code="dependency_missing") from exc


def _to_png_bytes(pil_image, max_width: int) -> bytes:
    img = pil_image.convert("RGB") if pil_image.mode not in ("RGB", "RGBA", "L") else pil_image
    if max_width and img.width > max_width:
        ratio = max_width / img.width
        img = img.resize((max_width, max(1, int(img.height * ratio))))
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def _image_info(pil_image) -> dict:
    return {"width": pil_image.width, "height": pil_image.height, "mode": pil_image.mode}


def register(server, app: App) -> None:
    def visual_view_image(path: str, max_width: int = 1400) -> list[Image | str]:
        """Display an exported COMSOL image inline (PNG/JPEG/BMP/GIF/WebP).

        Use the path returned by plot_export_image / plot_quick / export tools.
        Returns the image itself as MCP image content plus a short text summary.

        Args:
            path: absolute path to the image file.
            max_width: downscale to this pixel width to keep payloads small (0 = original).
        """
        file = Path(path).expanduser()
        if not file.exists():
            raise ComsolMCPError(f"Image not found: {file}", code="file_not_found",
                                 hint="Use the artifact path returned by the export tool.")
        if file.suffix.lower() not in _IMAGE_SUFFIXES:
            raise ComsolMCPError(
                f"Unsupported image format '{file.suffix}'. Supported: {sorted(_IMAGE_SUFFIXES)}",
                code="unsupported_format",
                hint="For animations use visual_view_animation.",
            )
        PILImage = _pil()
        img = PILImage.open(file)
        info = _image_info(img)
        n_frames = getattr(img, "n_frames", 1)
        data = _to_png_bytes(img, max_width)
        frames_note = f", {n_frames} frames" if n_frames > 1 else ""
        summary = (f"{file.name}: {info['width']}x{info['height']} {img.format or ''} "
                   f"{file.stat().st_size} bytes{frames_note} (showing first frame)")
        return [Image(data=data, format="png"), summary]

    def visual_view_animation(path: str, frames: int = 6, max_width: int = 900) -> list[Image | str]:
        """Display sampled frames of a COMSOL animation (GIF/MP4/AVI/WebM) as a filmstrip.

        Returns up to ``frames`` image content blocks (evenly sampled) plus a
        summary (frame count, duration, fps when available). Useful to review an
        animation produced by the anim_* tools without opening an external player.

        Args:
            path: absolute path to the GIF/MP4/AVI/WebM file.
            frames: number of frames to sample (1-12).
            max_width: downscale each sampled frame to this width.
        """
        file = Path(path).expanduser()
        if not file.exists():
            raise ComsolMCPError(f"Animation not found: {file}", code="file_not_found")
        suffix = file.suffix.lower()
        frames = max(1, min(12, int(frames)))
        PILImage = _pil()
        images: list[Any] = []
        summary: dict[str, Any] = {"path": str(file), "size": file.stat().st_size}
        if suffix == ".gif":
            img = PILImage.open(file)
            total = getattr(img, "n_frames", 1)
            duration = 0
            step = max(1, total // frames)
            picks = list(range(0, total, step))[:frames]
            for index in picks:
                img.seek(index)
                images.append(img.copy())
                try:
                    duration += img.info.get("duration", 0) or 0
                except Exception:
                    pass
            summary.update({"type": "gif", "frames": total, "sampled": len(images),
                            "duration_ms": duration})
        elif suffix in _VIDEO_SUFFIXES:
            try:
                import imageio.v3 as iio
            except Exception as exc:  # pragma: no cover
                raise ComsolMCPError("imageio is required to inspect video files.",
                                     hint="pip install imageio imageio-ffmpeg",
                                     code="dependency_missing") from exc
            meta = {}
            try:
                meta = iio.immeta(str(file), plugin="pyav") or {}
            except Exception:
                meta = {}
            n_frames = int(meta.get("nframes") or 0)
            fps = meta.get("fps")
            if n_frames <= 0:
                # fall back to reading a bounded number of frames
                collected = []
                try:
                    for index, frame in enumerate(iio.imiter(str(file))):
                        if index % max(1, frames) == 0:
                            collected.append(frame)
                        if len(collected) >= frames:
                            break
                except Exception as exc:
                    raise ComsolMCPError(f"Could not read video '{file}': {exc}",
                                         code="video_read_error") from exc
                picks_frames = collected
            else:
                step = max(1, n_frames // frames)
                picks_idx = list(range(0, n_frames, step))[:frames]
                picks_frames = []
                for index in picks_idx:
                    try:
                        picks_frames.append(iio.imread(str(file), index=index))
                    except Exception:
                        break
            for arr in picks_frames:
                images.append(PILImage.fromarray(arr))
            summary.update({"type": "video", "frames": n_frames or None, "fps": fps,
                            "sampled": len(images)})
        else:
            raise ComsolMCPError(f"Unsupported animation format '{suffix}'.",
                                 hint="Supported: .gif .mp4 .avi .webm",
                                 code="unsupported_format")
        content: list[Image | str] = []
        for img in images:
            content.append(Image(data=_to_png_bytes(img, max_width), format="png"))
        content.append(json.dumps(summary, ensure_ascii=False))
        return content

    add_tool(server, visual_view_image)
    add_tool(server, visual_view_animation)
