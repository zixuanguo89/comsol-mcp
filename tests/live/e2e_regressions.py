"""QA regression checks for bugs found during the end-to-end QA cycle.

Covers the fixes / findings reported while the QA suite was running:
  1. `phys_toggle_feature` UnboundLocalError (reported -> physics-tools fixed it).
  2. 2-D result dimension mapping: `result_*(\"kind='volume'\")` on a 2-D model must
     resolve to the surface (domain) feature, not a 3-D volume feature.
  3. Session recovery after `session_kill`: the documented path
     (`session_kill` -> `session_start`) vs the working path
     (`session_stop` -> `session_start`).

Run:  python tests/live/e2e_regressions.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from e2e_common import E2E, WORK, check_png, dig, scalar_value, to_float  # noqa: E402

OUT = WORK / "regressions"


async def scenario(e: E2E) -> None:
    await e.connect(cores=2)

    print("\n== BUG-1 regression: phys_toggle_feature ==")
    await e.call("model_create", {"name": "REG_2D", "dimension": 2})
    await e.call("geom_primitive", {"kind": "Rectangle", "tag": "r1",
                                    "size": ["0.1", "0.05"]})
    await e.call("geom_build")
    await e.call("phys_add", {"type": "HeatTransfer", "tag": "ht"})
    # COMSOL refuses to disable its auto-created default features (ins1/init1/...),
    # so create a custom feature and toggle that one.
    await e.call("phys_add_feature", {"interface": "ht", "feature_type": "HeatSource",
                                      "dim": 2, "entities": [1],
                                      "properties": {"Q0": "1e4[W/m^3]"}},
                 required=False)
    feats = await e.call("phys_features", {"interface": "ht"}, quiet=True)
    tags = [f.get("tag") for f in (feats.get("features") or [])]
    custom = next((t for t in tags if t and (t.startswith("hts") or t.startswith("hs"))), None)
    if custom is None:
        custom = next((t for t in tags if t and not t.startswith(("ins", "init", "lemm", "free"))), None)
    off = await e.call("phys_toggle_feature", {"interface": "ht",
                                               "feature": custom,
                                               "active": False}, required=False)
    on = await e.call("phys_toggle_feature", {"interface": "ht",
                                              "feature": custom,
                                              "active": True}, required=False)
    e.check("phys_toggle_feature disables a custom feature",
            bool(off.get("ok")) and off.get("active") is False,
            f"feature={custom} active={off.get('active')} err={str(off.get('error'))[:120]}")
    e.check("phys_toggle_feature re-enables a custom feature",
            bool(on.get("ok")) and on.get("active") is True,
            f"feature={custom} active={on.get('active')}")
    default_off = await e.call("phys_toggle_feature", {"interface": "ht",
                                                       "feature": "ins1",
                                                       "active": False}, required=False)
    e.check("disabling a COMSOL default feature returns a structured, actionable error",
            (not default_off.get("ok"))
            and default_off.get("code") == "feature_not_deactivatable"
            and bool(default_off.get("hint")),
            f"code={default_off.get('code')} hint={str(default_off.get('hint'))[:100]}")

    print("\n== BUG-2 regression: 2-D result kind mapping ==")
    await e.call("mat_create", {"name": "REG Steel", "tag": "mat1",
                                "properties": {"density": "8000[kg/m^3]",
                                               "thermalconductivity": "50[W/(m*K)]",
                                               "heatcapacity": "500[J/(kg*K)]"},
                                "all_domains": True})
    await e.call("phys_add_bc", {"interface": "ht", "bc": "temperature",
                                 "selection": [1], "properties": {"T0": "300[K]"}},
                 required=False)
    await e.call("mesh_create_sequence", {"auto_size": 4})
    await e.call("mesh_build")
    await e.call("study_stationary", {"study": "std1"})
    avg = await e.call("result_average", {"expressions": ["T"], "kind": "volume"},
                       required=False)
    mx = await e.call("result_minmax", {"expressions": ["T"], "kind": "volume"},
                      required=False)
    e.check("2-D kind='volume' maps to a surface (domain) feature",
            avg.get("eval_type") == "AvSurface" and
            str(dig(mx, "results", "max", "type")) == "MaxSurface",
            f"avg_type={avg.get('eval_type')} max_type={dig(mx, 'results', 'max', 'type')} "
            f"value={scalar_value(avg)}")
    e.check("2-D domain average is finite (~300 K)",
            scalar_value(avg) is not None and abs(scalar_value(avg) - 300) < 5,
            f"avg={scalar_value(avg)} K")

    print("\n== session recovery after session_kill (BUG-4 evidence) ==")
    await e.call("session_kill")
    st = await e.call("session_status", quiet=True)
    e.check("after session_kill: connected=False", st.get("connected") is False,
            f"connected={st.get('connected')}")
    start = await e.call("session_start", {"cores": 2}, required=False)
    if start.get("connected"):
        e.check("session_kill -> session_start recovery", True,
                f"version={start.get('version')}")
    else:
        e.check("session_kill -> session_start recovery (known bug: client still attached)",
                False, str(start.get("error"))[:220])
        restart = await e.call("session_restart", {"cores": 2}, required=False)
        e.check("working recovery: session_kill -> session_restart",
                bool(restart.get("connected")), f"version={restart.get('version')}")


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    raise SystemExit(E2E.main("e2e_regressions", scenario))
