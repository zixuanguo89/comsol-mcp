# Animation and Video Guide

This server produces animations from solved COMSOL models in three ways:

1. **Native COMSOL Animation export** — a result export feature that renders the frames
   inside COMSOL (`anim_export`).
2. **Image-sequence export** — COMSOL writes numbered PNG frames, then a media tool
   composes GIF/MP4 (`anim_export_frames` + `media_frames_to_gif`/`media_frames_to_mp4`).
3. **Custom frame pipeline** — the server drives the plot group over solutions/time
   steps itself, exports each frame with the image exporter, and composes the result
   (`anim_create`, `anim_quick`). Most robust and gives title/fps control.

Always animate an **already solved** model with at least 2 stored solutions
(time steps, frequencies or parameter values).

## Native animation export (COMSOL 6.4)

`anim_export(plotgroup="pg1", format="gif", output="...gif", fps=12, maxframes=40)`
creates `result.export.create(tag, "Animation")` with:

| Property | Values |
|---|---|
| `plotgroup` | plot group tag (required) |
| `type` | `movie` (default) \| `imageseq` |
| `movietype` | `gif` \| `avi` \| `webm` (depends on codecs installed) |
| `giffilename`, `avifilename`, `webmfilename` | output paths |
| `fps` | frames per second (default 10) |
| `maxframes` | upper frame limit (>= 2) |
| `framesel` | `all` \| `number` |
| `sweeptype` | `solutions` \| `parameter` \| `globalparameter` \| `streamline` |
| `size` | `current` \| `hd` \| `manual`; `width`, `height`, `lockratio`, `resolution` |
| `background` | `current` \| `color` \| `fromtheme` \| `transparent`; `customcolor` |
| `options`, `axes`, `grid`, `legend`, `logo`, `title`, `fontsize` | display toggles |
| `solnum`, `solnumtype`, `looplevel`, `timeinterp` | solution selection |
| `cumulative`, `cycletype`, `reverse`, `repeat` | playback/format options |
| `imagefilename` | base path for `imageseq` frames (`base1.png`, `base2.png`, ...) |

Native GIF export is the quickest path; WebM/AVI may fail if the codec is unavailable —
check the returned file and fall back to the frame pipeline.

## Frame pipeline (recommended default)

```
anim_quick("T", plot_type="surface2d", fps=12, max_frames=40)
# -> GIF (and MP4 when imageio/ffmpeg are available)
```

Under the hood:

1. A plot group is created (Surface/Volume/LineGraph) if one does not exist.
2. For each stored solution index (time step / frequency / parameter value) the
   solution selection of the plot's dataset is set to that index.
3. `plot_export_image` writes `frame_<i>.png` into an artifact run directory.
4. Frames are composed with Pillow into an animated GIF (`duration = 1000/fps`,
   `loop=0`), and into MP4 when `imageio` + `imageio-ffmpeg` are installed.
5. The result is validated: frame count, pixel dimensions, duration, file size.

Lower-level tools: `anim_create` (explicit frame source/range), `anim_export_frames`
(COMSOL-side image sequence), `media_frames_to_gif`, `media_frames_to_mp4`,
`media_info` (inspect frame count/duration/size), `anim_add_title` where available.

## Recommended settings

| Goal | Frames | fps | Size |
|---|---|---|---|
| Quick review GIF for chat | 15–30 | 10–15 | 640–800 px |
| Presentation GIF | 40–80 | 12–20 | 900–1200 px |
| MP4 (slides/report) | 60–200 | 20–30 | 1280–1920 px |

* Fewer than 8 frames looks choppy; more than ~200 frames makes large files and slow
  exports. Subsample time steps (e.g. `max_frames=40`) instead of storing every step.
* `fps=0`/`maxframes=1` are invalid — the tools reject them.
* Keep the plot range/colour scale **fixed** across frames (`rangemin`/`rangemax`) and
  lock the camera, otherwise the animation "breathes".
* For transient heat transfer: T(x,t) is the classic demo (see the installed model
  `heat_conduction_in_slab`). For structural: eigenmode animation (displacement phase)
  or transient deformation. For particles/rays: trajectory animations.

## Validation checklist

1. File exists and size > ~5 KB (GIF) / > ~10 KB (MP4).
2. `media_info` reports `n_frames >= 2` and the intended fps/duration.
3. First frame opens (Pillow) and is not blank.
4. Return: absolute path(s), frame count, duration, dimensions and what is animated.

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| Only 1 frame | solution has only one stored step; extend `tlist`/`plist` and re-solve |
| PNG frames identical | plot's dataset not stepping through solutions; check dataset/solution |
| Native GIF export fails | codec unavailable; use the frame pipeline |
| MP4 fails | `imageio-ffmpeg` missing; GIF still produced — report that |
| Animation huge | reduce frames/size, or lower fps |
| "No solutions" | solve the study first; animation tools do not solve |
| Colours jump | set fixed colour range and camera before exporting frames |
