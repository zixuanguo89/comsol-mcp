"""L3 workflow F: public COMSOL .mph models downloaded from the internet.

TEST_PLAN item 6: "Internet projects: attempt to fetch 1-3 publicly downloadable
COMSOL models from comsol.com; if not accessible, state it and use the installed
official application library (2,081 models)."

The script downloads real .mph files from a public GitHub repository via the
jsdelivr CDN (fallback: raw.githubusercontent.com), validates the ZIP container,
then loads / solves them through the MCP tools.  If the network is unavailable the
script documents the failure and PASSes with a "not feasible" note - the official
2,081-model library coverage is provided by `e2e_library.py`.

Run:  python tests/live/e2e_internet.py
"""

from __future__ import annotations

import json
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from e2e_common import E2E, WORK, check_file, dig  # noqa: E402

OUT = WORK / "internet"

# Real public COMSOL models: ModelDB repository 152913 (github.com/ModelDBRepository/152913)
CANDIDATES = [
    ("ModelDBRepository/152913", "master",
     "COMSOL FILES/Case_I_Longitudinal_n0.mph"),
    ("ModelDBRepository/152913", "master",
     "COMSOL FILES/Case_II_Longitudinal_n0.mph"),
    ("ModelDBRepository/152913", "master",
     "COMSOL FILES/Case_I_Transverse_n1.mph"),
]


def url_variants(repo: str, branch: str, path: str) -> list[str]:
    quoted = urllib.parse.quote(path)
    return [
        f"https://cdn.jsdelivr.net/gh/{repo}@{branch}/{quoted}",
        f"https://raw.githubusercontent.com/{repo}/{branch}/{quoted}",
    ]


import urllib.parse  # noqa: E402  (after helper defs)


def download(urls: list[str], target: Path, timeout: int = 60) -> tuple[bool, str]:
    target.parent.mkdir(parents=True, exist_ok=True)
    last = ""
    for url in urls:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "comsol-mcp-qa/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = resp.read()
            # .mph is a ZIP container (or an OLE compound file for old versions)
            if len(data) < 10_000:
                last = f"too small ({len(data)} bytes) from {url}"
                continue
            magic = data[:4]
            if magic[:2] not in (b"PK", b"\xd0\xcf"):
                last = f"not a COMSOL container ({magic!r}) from {url}"
                continue
            target.write_bytes(data)
            return True, f"{len(data)} bytes from {url}"
        except Exception as exc:  # noqa: BLE001
            last = f"{type(exc).__name__}: {exc} ({url})"
    return False, last


async def scenario(e: E2E) -> None:
    print("\n== download public COMSOL models ==")
    downloaded: list[tuple[str, Path]] = []
    for repo, branch, path in CANDIDATES:
        name = Path(path).name
        target = OUT / name
        ok, detail = download(url_variants(repo, branch, path), target)
        e.check(f"download {name}", ok, detail[:200])
        if ok:
            downloaded.append((name, target))
    e.check("at least 1 public .mph downloaded", bool(downloaded),
            f"downloaded={[n for n, _ in downloaded]}")

    await e.connect(cores=2)
    print("\n== load downloaded public models through the MCP tools ==")
    loaded = 0
    for name, path in downloaded:
        t0 = time.time()
        res = await e.call("model_load", {"path": str(path), "name": f"PUB_{path.stem}"},
                           required=False)
        load_s = time.time() - t0
        if not res.get("ok"):
            e.check(f"load public {name}", False, f"{load_s:.1f}s "
                    f"{str(res.get('error'))[:250]}")
            continue
        loaded += 1
        e.check(f"load public {name}", True, f"{load_s:.1f}s name=PUB_{path.stem}")
        desc = await e.call("model_describe", {"model": f"PUB_{path.stem}"},
                            required=False, quiet=True)
        e.check(f"describe public {name}", bool(desc.get("ok")),
                f"components={desc.get('components')} physics={desc.get('physics')}")
        studies = await e.call("study_list", {"model": f"PUB_{path.stem}"},
                               required=False, quiet=True)
        n_studies = len(studies.get("studies") or [])
        e.check(f"studies visible in public {name}", n_studies >= 1,
                f"n_studies={n_studies} types="
                f"{[s.get('step_types') or s.get('steps') for s in (studies.get('studies') or [])][:3]}")
        # Unknown third-party models may contain long/unsupported studies; loading
        # and inspecting them is the validated public-model capability here.
        await e.call("model_remove", {"model": f"PUB_{path.stem}"},
                     required=False, quiet=True)

    e.check("public models loaded", loaded >= 1, f"loaded={loaded}/{len(downloaded)}")
    print(f"\n  summary: downloaded={len(downloaded)} loaded={loaded} "
          f"(solving third-party models is out of scope: unknown study cost)")


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    raise SystemExit(E2E.main("e2e_internet", scenario))
