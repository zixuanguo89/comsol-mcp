"""MCP tools: simulation animations — COMSOL-native exports + GIF/MP4 pipelines.

Domain prefixes:

* ``anim_*``  — animations of COMSOL results (native ``Animation`` export features
  and the custom per-frame rendering pipeline) plus post-processing of existing
  animation files (title, resize, combine, preview, frame extraction, convert).
* ``media_*`` — pure file-level utilities: image frames -> GIF/MP4, media probing
  and dependency diagnostics.  ``media_*`` tools never touch COMSOL.

The flagship requirement is that a solved transient or parametric model can
reliably produce a real animated GIF (and MP4 when ffmpeg/imageio are available).
Use ``anim_quick`` for a one-call animation, ``anim_create`` when a plot group
already exists, ``anim_export`` for COMSOL's own animation encoder and
``anim_export_frames`` for a numbered PNG sequence.
"""

from __future__ import annotations

from typing import Any

from ..core import animation as anim_core
from ..core import plotting
from .common import App, add_tool, run_tool

#: ``anim_quick`` plot_type -> (COMSOL plot group type, plot feature type)
_QUICK_PLOT_TYPES: dict[str, tuple[str, str]] = {
    "surface": ("PlotGroup3D", "Surface"),
    "surface3d": ("PlotGroup3D", "Surface"),
    "surface2d": ("PlotGroup2D", "Surface"),
    "volume": ("PlotGroup3D", "Volume"),
    "slice": ("PlotGroup3D", "Slice"),
    "contour": ("PlotGroup3D", "Contour"),
    "contour2d": ("PlotGroup2D", "Contour"),
    "isosurface": ("PlotGroup3D", "Isosurface"),
    "arrow": ("PlotGroup3D", "ArrowSurface"),
    "arrow2d": ("PlotGroup2D", "ArrowSurface"),
    "arrow3d": ("PlotGroup3D", "ArrowSurface"),
    "streamline": ("PlotGroup3D", "Streamline"),
    "line": ("PlotGroup1D", "LineGraph"),
    "linegraph": ("PlotGroup1D", "LineGraph"),
    "point": ("PlotGroup1D", "PointGraph"),
    "global": ("PlotGroup1D", "Global"),
}


def _switch(value: bool | str | None) -> str | None:
    """Convert a Python bool (or 'on'/'off') to a COMSOL switch value."""
    if value is None:
        return None
    if isinstance(value, str):
        return value
    return "on" if value else "off"


def register(server, app: App) -> None:
    # ------------------------------------------------------------------
    # Native COMSOL animation exports
    # ------------------------------------------------------------------
    def anim_export(plotgroup: str, format: str = "gif", output: str | None = None,
                    kind: str = "movie", fps: int = 10, maxframes: int = 25,
                    width: int = 640, height: int = 480, size: str = "manual",
                    sweeptype: str | None = None, solnumtype: str | None = None,
                    solnum: list[int] | None = None, looplevel: list[int] | None = None,
                    framesel: str | None = None, background: str | None = None,
                    reverse: bool | None = None,
                    image_options: str | None = None,
                    show_legend: bool | None = None, show_title: bool | None = None,
                    extra_properties: dict[str, Any] | None = None,
                    tag: str | None = None, model: str | None = None) -> str:
        """Export a COMSOL-native animation of a plot group (movie or image sequence).

        Creates ``result().export().create(tag, "Animation")``, applies the COMSOL
        6.4 Animation properties, runs it, and validates the output (GIF frame
        count with Pillow, video frame count with imageio).

        Args:
            plotgroup: plot group tag to animate, e.g. "pg1" (see anim_list / plot_list).
            format: movie container: "gif" (no external deps, default), "avi" or "webm".
            output: output path. Movie: e.g. "C:/out/heat.gif". For kind="imageseq"
                pass the frame base path, e.g. "C:/out/frame" -> frame1.png, frame2.png, ...
                Omit to auto-generate under the artifact workspace.
            kind: "movie" (default) or "imageseq" (numbered PNG frames).
            fps: frames per second for movies (positive int, default 10).
            maxframes: number of frames (>= 2, default 25). Fewer stored solutions
                produce fewer frames; COMSOL samples the available range evenly.
            width: frame width in px (default 640, used when size="manual").
            height: frame height in px (default 480).
            size: "manual" (default) | "current" | "hd".
            sweeptype: "solutions" (default) | "parameter" | "globalparameter" |
                "dde" | "streamline".
            solnumtype: parametric sweep selection: "all" (default) | "level1" |
                "level2" | "level3" | "inner" | "outer".
            solnum: explicit 1-based solution numbers to animate, e.g. [1,3,5].
            looplevel: explicit loop-level solution indices, e.g. [1,2,3,4].
            framesel: "all" | "number" (COMSOL default "number" = use maxframes).
            background: "current" | "color" | "fromtheme" | "transparent".
            reverse: true = play the animation backwards (time reversal).
            image_options: "on"/"off" — enable optional image components (title/legend/axes/logo).
            show_legend: plot legend on/off when image_options="on".
            show_title: plot title on/off when image_options="on".
            extra_properties: raw COMSOL Animation export properties to override,
                e.g. {"repeat": "forever", "resolution": "150"}.
            tag: explicit export feature tag (auto "anim1", "anim2", ...).
            model: model name/tag (None = current model).

        Returns:
            JSON with path, size, format, frame count, dimensions, fps, duration and
            valid flag; for image sequences also frame_paths.
        """
        def _run():
            m = app.models.get(model)
            return anim_core.export_native_animation(
                m, plotgroup, kind=kind, movietype=format, output=output, fps=fps,
                maxframes=maxframes, width=width, height=height, size=size,
                sweeptype=sweeptype, solnumtype=solnumtype, solnum=solnum,
                looplevel=looplevel, framesel=framesel, background=background,
                reverse=reverse, options=image_options,
                legend=_switch(show_legend), title_option=_switch(show_title),
                extra_properties=extra_properties, tag=tag,
            )
        return run_tool(_run, context="anim_export")

    def anim_export_frames(plotgroup: str, directory: str | None = None,
                           base: str | None = None, maxframes: int = 25,
                           width: int = 640, height: int = 480,
                           solnumtype: str | None = None,
                           solnum: list[int] | None = None,
                           sweeptype: str | None = None,
                           tag: str | None = None, model: str | None = None) -> str:
        """Export a numbered PNG image sequence from a COMSOL plot group (native imageseq).

        This is COMSOL's own frame exporter: it writes ``<base>1.png``,
        ``<base>2.png``, ... and is the fastest way to dump every animation frame
        to disk (later compose them with media_frames_to_gif / media_frames_to_mp4,
        or use anim_create which does both steps automatically).

        Args:
            plotgroup: plot group tag to export, e.g. "pg1".
            directory: directory for the frames (default: artifact workspace).
            base: frame base name/path, e.g. "C:/out/frame" -> frame1.png, ...;
                the actual COMSOL naming is discovered automatically.
            maxframes: maximum number of frames to write (>= 2, default 25).
            width: frame width in px (default 640).
            height: frame height in px (default 480).
            solnumtype: "all" | "level1" | "level2" | "level3" | "inner" | "outer".
            solnum: explicit 1-based solution numbers, e.g. [1,2,3,4].
            sweeptype: "solutions" (default) | "parameter" | "globalparameter".
            tag: explicit Animation export feature tag.
            model: model name/tag (None = current model).

        Returns:
            JSON with directory, frame_paths, frame count, base path and validity.
        """
        def _run():
            m = app.models.get(model)
            return anim_core.native_image_sequence(
                m, plotgroup, output=base, frame_directory=directory,
                maxframes=maxframes, width=width, height=height,
                solnumtype=solnumtype, solnum=solnum, sweeptype=sweeptype, tag=tag,
            )
        return run_tool(_run, context="anim_export_frames")

    def anim_create(plotgroup: str, formats: list[str] | None = None,
                    fps: int = 10, width: int = 640, height: int = 480,
                    mode: str = "auto", times: list[float] | None = None,
                    solnums: list[int] | None = None, max_frames: int | None = None,
                    range_mode: str = "common",
                    color_range: list[float] | None = None,
                    colortable: str | None = None, title: str | None = None,
                    loop: int = 0, output: str | None = None,
                    output_directory: str | None = None,
                    frames_directory: str | None = None,
                    keep_frames: bool = False, model: str | None = None) -> str:
        """Render a simulation animation from an existing plot group (custom pipeline).

        Recommended default for building animations: exports one PNG per transient
        time step (plot-group property ``t``) or per solution (property ``solnum``)
        with a fixed colour range, then composes the frames into a GIF and/or MP4.
        Works for transient heat/flow/structural studies and for parametric sweeps,
        eigenfrequency and frequency-domain solution sets.

        Args:
            plotgroup: plot group tag with the quantity to animate, e.g. "pg1".
            formats: ["gif"] (default), ["gif","mp4"] or ["mp4"]. MP4 requires
                imageio + imageio-ffmpeg (media_tools_status reports availability).
            fps: animation speed, frames per second (default 10).
            width: frame width in px (default 640).
            height: frame height in px (default 480).
            mode: "auto" (default; detects transient vs parametric from the dataset),
                "time" (transient time steps), "solutions" (1-based solution index),
                "static" (single frame).
            times: explicit time values for transient frames, e.g. [0,1,2,5,10]
                (interpolated times are supported by COMSOL).
            solnums: explicit 1-based solution indices, e.g. [1,2,3,4].
            max_frames: cap the number of frames (evenly spaced selection).
            range_mode: "common" (default; one colour range for all frames, no flicker),
                "auto" (per-frame COMSOL range) or "manual" (use color_range).
            color_range: [min, max] data range for range_mode="manual",
                e.g. [293.15, 400.0] for a temperature animation.
            colortable: COMSOL colour table name, e.g. "ThermalLight" or "Rainbow".
            title: optional title text burned into every frame (Pillow overlay).
            loop: GIF loop count (0 = loop forever, default).
            output: explicit output file path (only when one format is requested),
                e.g. "C:/out/heat.gif".
            output_directory: directory for generated GIF/MP4 files.
            frames_directory: directory for intermediate PNG frames.
            keep_frames: keep intermediate PNG frames on disk (default false).
            model: model name/tag (None = current model).

        Returns:
            JSON with frame count/directory/frames, mode used, colour range and the
            generated "gif"/"mp4" objects (path, size, frame count, duration, valid),
            plus "preview" (first frame PNG) and "primary" (best artifact path).
        """
        def _run():
            m = app.models.get(model)
            color = tuple(color_range) if color_range else None
            return anim_core.capture_and_compose(
                m, plotgroup, formats=formats or ["gif"], output=output,
                output_directory=output_directory,
                frames_directory=frames_directory, fps=fps, width=width,
                height=height, mode=mode, times=times, solnums=solnums,
                max_frames=max_frames, range_mode=range_mode,
                color_range=color, colortable=colortable, title=title, loop=loop,
                keep_frames=keep_frames,
            )
        return run_tool(_run, context="anim_create")

    def anim_quick(expression: str, plot_type: str = "surface2d",
                   dataset: str | None = None, formats: list[str] | None = None,
                   fps: int = 10, width: int = 640, height: int = 480,
                   mode: str = "auto", times: list[float] | None = None,
                   solnums: list[int] | None = None, max_frames: int | None = None,
                   range_mode: str = "common",
                   color_range: list[float] | None = None,
                   colortable: str | None = None,
                   title: str | None = None, output: str | None = None,
                   output_directory: str | None = None,
                   frames_directory: str | None = None,
                   model: str | None = None) -> str:
        """One-call animation: plot an expression over time/solutions and write GIF/MP4.

        Creates a plot group + plot feature for ``expression``, renders every
        transient time step (or every parametric solution), locks the colour range
        and composes a GIF (+MP4 if requested) — the fastest path from a solved model
        to a real animation file.

        Args:
            expression: COMSOL expression to plot, e.g. "T", "ht.T", "u", "sqrt(u^2+v^2)".
            plot_type: "surface2d" (default for 2D models) | "surface3d" | "volume" |
                "slice" | "contour2d" | "isosurface" | "arrow2d" | "arrow3d" |
                "streamline" | "line" | "global" | "point".
            dataset: dataset tag, e.g. "dset1" (None = COMSOL default dataset).
            formats: ["gif"] (default) | ["gif","mp4"] | ["mp4"] (mp4 needs imageio-ffmpeg).
            fps: frames per second (default 10).
            width: frame width px (default 640).
            height: frame height px (default 480).
            mode: "auto" (default) | "time" | "solutions" | "static".
            times: explicit transient times, e.g. [0,2,4,6,8,10].
            solnums: explicit 1-based solution indices.
            max_frames: cap number of frames.
            range_mode: "common" (default) | "auto" | "manual".
            color_range: [min, max] data range for range_mode="manual".
            colortable: COMSOL colour table, e.g. "ThermalLight".
            title: title text burned into each frame.
            output: explicit output path for a single-format run.
            output_directory: directory for generated GIF/MP4 files.
            frames_directory: directory for intermediate PNG frames.
            model: model name/tag (None = current model).

        Returns:
            JSON with plotgroup, expression, frame count, colour range and the
            generated gif/mp4 artifact objects (path, size, frames, duration, valid).
        """
        def _run():
            m = app.models.get(model)
            key = str(plot_type or "surface2d").strip().lower().replace("-", "_").replace(" ", "_")
            if key not in _QUICK_PLOT_TYPES:
                from ..errors import ExportError
                raise ExportError(
                    f"Unknown plot_type '{plot_type}'.",
                    hint="Valid plot types: " + ", ".join(sorted(_QUICK_PLOT_TYPES)) + ".",
                )
            group_type, feature_type = _QUICK_PLOT_TYPES[key]
            group = plotting.create_plot_group(m, group_type, dataset=dataset)
            feature_properties: dict[str, Any] = {}
            if colortable:
                feature_properties["colortable"] = colortable
            feature = plotting.add_plot_feature(
                m, group["tag"], feature_type, expression=expression,
                properties=feature_properties or None,
            )
            plotting.run_plot(m, group["tag"])
            result = anim_core.capture_and_compose(
                m, group["tag"], formats=formats or ["gif"], output=output,
                output_directory=output_directory,
                frames_directory=frames_directory, fps=fps, width=width,
                height=height, mode=mode, times=times, solnums=solnums,
                max_frames=max_frames, range_mode=range_mode,
                color_range=tuple(color_range) if color_range else None,
                colortable=colortable, title=title, keep_frames=False,
            )
            result.update({
                "expression": expression,
                "plot_type": key,
                "feature": feature["tag"],
                "plotgroup_type": group_type,
            })
            return result
        return run_tool(_run, context="anim_quick")

    def anim_list(model: str | None = None) -> str:
        """List animation export features and plot groups that can be animated.

        Use this first to discover: (a) existing COMSOL Animation export features
        and their settings/output files, (b) every plot group with its dataset,
        solution, frame mode ("time"/"solutions"/"static") and frame count, and
        (c) whether GIF/MP4 tooling is available.

        Args:
            model: model name/tag (None = current model).
        """
        def _run():
            m = app.models.get(model)
            animations = anim_core.list_animation_features(m)
            groups: list[dict] = []
            for group in plotting.list_plot_groups(m):
                item: dict[str, Any] = {"tag": group.get("tag"), "label": group.get("label"),
                                        "type": group.get("type")}
                try:
                    item.update(anim_core.plotgroup_animation_info(m, group["tag"]))
                except Exception as exc:  # noqa: BLE001 - listing must not fail
                    item["error"] = str(exc)[:300]
                groups.append(item)
            return {
                "animations": animations,
                "animation_count": len(animations),
                "plotgroups": groups,
                "plotgroup_count": len(groups),
                "media": anim_core.media_tools_status(),
            }
        return run_tool(_run, context="anim_list")

    def anim_remove(tag: str, model: str | None = None) -> str:
        """Remove a COMSOL Animation export feature from the results tree.

        Args:
            tag: animation export feature tag, e.g. "anim1" (see anim_list).
            model: model name/tag (None = current model).
        """
        def _run():
            return anim_core.remove_animation_feature(app.models.get(model), tag)
        return run_tool(_run, context="anim_remove")

    # ------------------------------------------------------------------
    # Animation post-processing (GIF / MP4 transforms)
    # ------------------------------------------------------------------
    def anim_add_title(source: str, title: str, output: str | None = None,
                       position: str = "top", font_size: int | None = None,
                       fps: float | None = None) -> str:
        """Add a title bar/overlay to every frame of an existing GIF or video.

        Args:
            source: input animation path (.gif, .mp4, .avi, .webm).
            title: title text (\\n creates multiple lines).
            output: output path (.gif or .mp4); defaults to beside the input with
                a "_titled" suffix; format follows the output suffix.
            position: "top" (default) | "bottom" | "overlay-top" | "overlay-bottom".
            font_size: title font size in px (default 18).
            fps: output frame rate (default: detected from the source, else 10).
        """
        def _run():
            return anim_core.media_add_title(source, output, title=title,
                                             position=position, font_size=font_size,
                                             fps=fps)
        return run_tool(_run, context="anim_add_title")

    def anim_resize(source: str, output: str | None = None,
                    width: int | None = None, height: int | None = None,
                    fps: float | None = None) -> str:
        """Resize an animation (GIF/video) — proportional or exact dimensions.

        Args:
            source: input animation path.
            output: output path (.gif or .mp4); defaults beside the input with a
                "_resized" suffix.
            width: target width in px (height follows the aspect ratio when only
                width is given).
            height: target height in px (width follows the aspect ratio when only
                height is given).
            fps: output frame rate (default: detected from the source, else 10).
        """
        def _run():
            return anim_core.media_resize(source, output, width=width, height=height,
                                          fps=fps)
        return run_tool(_run, context="anim_resize")

    def anim_combine(inputs: list[str], output: str | None = None,
                     fps: float | None = None, max_width: int | None = None) -> str:
        """Concatenate several animations (or frame sets) into one GIF/MP4.

        Args:
            inputs: list of animation paths (.gif/.mp4) or frame directories, played
                in the given order.
            output: output path (.gif or .mp4); default auto-generated .gif.
            fps: output frame rate (default: detected from the first input, else 10).
            max_width: downscale all frames to at most this width.
        """
        def _run():
            return anim_core.media_concat(inputs, output, fps=fps, max_width=max_width)
        return run_tool(_run, context="anim_combine")

    def anim_preview(source: str, output: str | None = None,
                     contact_sheet: bool = False, columns: int = 4,
                     max_frames: int = 24) -> str:
        """Extract a preview image of an animation (first frame and/or contact sheet).

        Args:
            source: animation path (.gif/.mp4) or frames directory.
            output: output PNG path (auto-generated when omitted).
            contact_sheet: true = also build a grid montage of up to ``max_frames``
                frames (useful to visually QA the animation).
            columns: contact sheet column count (default 4).
            max_frames: maximum frames in the contact sheet (default 24).
        """
        def _run():
            result: dict[str, Any] = {"source": source}
            result["preview"] = anim_core.first_frame(
                source, None if contact_sheet else output)
            if contact_sheet:
                result["contact_sheet"] = anim_core.contact_sheet(
                    source, output, columns=columns, max_frames=max_frames)
            return result
        return run_tool(_run, context="anim_preview")

    def anim_extract_frames(source: str, directory: str | None = None,
                            prefix: str = "frame",
                            max_frames: int | None = None) -> str:
        """Extract frames from a GIF/video into numbered PNG files.

        Args:
            source: animation path (.gif, .mp4, .avi, .webm).
            directory: output directory (default: artifact workspace).
            prefix: file prefix, e.g. "frame" -> frame0001.png.
            max_frames: maximum number of frames to extract.
        """
        def _run():
            return anim_core.extract_frames(source, directory, prefix=prefix,
                                            max_frames=max_frames)
        return run_tool(_run, context="anim_extract_frames")

    def anim_convert(source: str, output: str, fps: float | None = None,
                     max_frames: int | None = None) -> str:
        """Convert an animation between formats (e.g. GIF -> MP4 or MP4 -> GIF).

        Args:
            source: input animation path.
            output: output path; suffix decides the container (.gif or .mp4).
            fps: output frame rate (default: detected from the source, else 10).
            max_frames: use at most this many frames.
        """
        def _run():
            return anim_core.media_convert(source, output, fps=fps,
                                           max_frames=max_frames)
        return run_tool(_run, context="anim_convert")

    # ------------------------------------------------------------------
    # Media utilities (frames -> GIF/MP4, probing, diagnostics)
    # ------------------------------------------------------------------
    def media_frames_to_gif(frames: list[str], output: str | None = None,
                            fps: int = 10, loop: int = 0, optimize: bool = True,
                            title: str | None = None, title_position: str = "top",
                            title_font_size: int | None = None,
                            max_width: int | None = None,
                            max_frames: int | None = None,
                            hold_last_s: float = 0.0) -> str:
        """Compose PNG/JPG image frames into an animated GIF (Pillow; no COMSOL needed).

        Args:
            frames: list of image paths, or a one-element list containing a frames
                directory, e.g. ["C:/out/frames"] (files are sorted naturally).
            output: output .gif path (auto-generated when omitted).
            fps: frames per second (default 10; converted to GIF frame duration).
            loop: 0 = loop forever (default), n = repeat n times.
            optimize: optimise the GIF palette/file size.
            title: optional title text drawn on every frame.
            title_position: "top" (default) | "bottom" | "overlay-top" | "overlay-bottom".
            title_font_size: title font size px (default 18).
            max_width: downscale frames wider than this.
            max_frames: keep at most this many frames (evenly spaced).
            hold_last_s: extra seconds to show the last frame.
        """
        def _run():
            return anim_core.frames_to_gif(
                frames, output, fps=fps, loop=loop, optimize=optimize,
                title=title, title_position=title_position,
                title_font_size=title_font_size, max_width=max_width,
                max_frames=max_frames, hold_last_s=hold_last_s)
        return run_tool(_run, context="media_frames_to_gif")

    def media_frames_to_mp4(frames: list[str], output: str | None = None,
                            fps: int = 10, quality: int = 8,
                            title: str | None = None, title_position: str = "top",
                            max_width: int | None = None,
                            max_frames: int | None = None,
                            hold_last_s: float = 0.0) -> str:
        """Compose PNG/JPG image frames into an H.264 MP4 (imageio + imageio-ffmpeg).

        Requires imageio and imageio-ffmpeg (check media_tools_status). Frames are
        padded to even dimensions automatically (H.264 requirement).

        Args:
            frames: list of image paths or a one-element frames directory list.
            output: output .mp4 path (auto-generated when omitted).
            fps: frames per second (default 10).
            quality: imageio-ffmpeg quality 0..10 (8 = good, default).
            title: optional title text drawn on every frame.
            title_position: "top" (default) | "bottom" | "overlay-top" | "overlay-bottom".
            max_width: downscale frames wider than this.
            max_frames: keep at most this many frames (evenly spaced).
            hold_last_s: extra seconds to show the last frame.
        """
        def _run():
            return anim_core.frames_to_mp4(
                frames, output, fps=fps, quality=quality, title=title,
                title_position=title_position, max_width=max_width,
                max_frames=max_frames, hold_last_s=hold_last_s)
        return run_tool(_run, context="media_frames_to_mp4")

    def media_info(path: str) -> str:
        """Probe an animation or image: frame count, duration, fps, dimensions, size.

        Args:
            path: media file path (.gif, .mp4/.avi/.webm/.mov or .png/.jpg/.bmp).
        """
        def _run():
            return anim_core.media_info(path)
        return run_tool(_run, context="media_info")

    def media_tools_status() -> str:
        """Report media tooling availability: Pillow, imageio, imageio-ffmpeg, ffmpeg.

        Use before requesting MP4 output; GIF output only needs Pillow.
        """
        def _run():
            return anim_core.media_tools_status()
        return run_tool(_run, context="media_tools_status")

    for fn in (
        anim_export, anim_export_frames, anim_create, anim_quick, anim_list,
        anim_remove, anim_add_title, anim_resize, anim_combine, anim_preview,
        anim_extract_frames, anim_convert, media_frames_to_gif,
        media_frames_to_mp4, media_info, media_tools_status,
    ):
        add_tool(server, fn)
