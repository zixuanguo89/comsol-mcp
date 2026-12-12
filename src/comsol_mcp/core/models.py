"""Model registry: create / load / save / clone models and track the "current" one.

MPh model objects are cheap wrappers around the Java model handle; the registry
remembers user-facing names, COMSOL tags and originating files so that tools can
refer to models by name or tag.  Loaded models survive COMSOL restarts only if
they were saved, therefore a restart clears the registry.
"""

from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path
from typing import Any

from ..config import settings as global_settings
from ..errors import ComsolMCPError, ModelNotFoundError
from .session import SessionManager, session


class ModelManager:
    def __init__(self, session_manager: SessionManager | None = None) -> None:
        self.session = session_manager or session()
        self._records: dict[str, dict[str, Any]] = {}
        self._current: str | None = None

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------
    def _client(self):
        return self.session.ensure()

    def _unique_name(self, desired: str) -> str:
        base = (desired or "Model").strip() or "Model"
        if base not in self._records:
            return base
        index = 2
        while f"{base} {index}" in self._records:
            index += 1
        return f"{base} {index}"

    def _register(self, model: Any, name: str | None = None, source: str | None = None) -> dict:
        desired = name or model.name() or "Model"
        name = self._unique_name(desired)
        try:
            model.rename(name)
        except Exception:
            pass
        record = {
            "name": name,
            "tag": str(model.java.tag()),
            "source": source,
            "created": time.time(),
            "model": model,
        }
        self._records[name] = record
        self._current = name
        return record

    @staticmethod
    def _public(record: dict) -> dict:
        return {
            "name": record["name"],
            "tag": record["tag"],
            "source": record["source"],
            "created": record["created"],
        }

    # ------------------------------------------------------------------
    # Query
    # ------------------------------------------------------------------
    def list(self) -> list[dict]:
        out = []
        for record in self._records.values():
            item = self._public(record)
            item["current"] = record["name"] == self._current
            out.append(item)
        return out

    def names(self) -> list[str]:
        return list(self._records)

    def current_name(self) -> str | None:
        return self._current

    def resolve(self, ref: str | None) -> dict:
        if ref is None or ref in ("", "current", "active"):
            if self._current is None:
                if not self._records:
                    raise ComsolMCPError("No model is loaded.",
                                         hint="Use model_create or model_load first.",
                                         code="no_model")
                raise ComsolMCPError("No current model selected.", code="no_model")
            return self._records[self._current]
        if ref in self._records:
            return self._records[ref]
        for record in self._records.values():
            if record["tag"] == ref:
                return record
        self.sync_from_client()
        if ref in self._records:
            return self._records[ref]
        for record in self._records.values():
            if record["tag"] == ref:
                return record
        raise ModelNotFoundError(ref, self.names())

    def get(self, ref: str | None = None):
        return self.resolve(ref)["model"]

    def set_current(self, ref: str | None) -> dict:
        record = self.resolve(ref)
        self._current = record["name"]
        return {**self._public(record), "current": True}

    def sync_from_client(self) -> list[dict]:
        """Discover models that exist in COMSOL but not yet in the registry."""
        client = self.session.client
        if client is None:
            return self.list()
        # Only reconcile a complete listing. Never rename a Desktop model on read.
        live = {str(m.java.tag()): m for m in client.models()}
        previous = {r["tag"]: r for r in self._records.values()}
        current = self._records.get(self._current, {}).get("tag")
        records = {}
        for tag, model in live.items():
            label = model.name() or tag
            name = label
            i = 2
            while name in records or (name in live and name != tag):
                name = f"{label} {i}"
                i += 1
            old = previous.get(tag, {"created": time.time(), "source": None})
            records[name] = dict(old, name=name, model=model, tag=tag)
        self._records = records
        self._current = next((n for n, r in records.items() if r["tag"] == current), None)
        if len(records) == 1:
            self._current = next(iter(records))
        return self.list()

    # ------------------------------------------------------------------
    # Mutations
    # ------------------------------------------------------------------
    def create(self, name: str | None = None, *, dimension: int | None = 3,
               component: str = "comp1", geometry: str = "geom1",
               axisymmetric: bool = False) -> dict:
        client = self._client()
        model = client.create(name or "Model")
        if dimension:
            comp = model.java.component().create(component, True)
            geom = comp.geom().create(geometry, int(dimension))
            if axisymmetric:
                # 2D axisymmetric formulation: the r=0 edge becomes the symmetry axis
                geom.axisymmetric(True)
        record = self._register(model, name=name)
        return {**self._public(record), "current": True}

    def load(self, path: str, name: str | None = None) -> dict:
        client = self._client()
        file = Path(path).expanduser()
        if not file.exists():
            raise ComsolMCPError(f"Model file not found: {file}",
                                 hint="Pass an absolute path to an existing .mph file.",
                                 code="file_not_found")
        model = client.load(str(file))
        record = self._register(model, name=name or file.stem, source=str(file))
        return {**self._public(record), "current": True}

    def save(self, ref: str | None = None, path: str | None = None, *,
             versioned: bool = False, tag: str | None = None) -> dict:
        record = self.resolve(ref)
        model = record["model"]
        settings = global_settings()
        if path is None:
            stem = record["name"].replace(" ", "_")
            stamp = time.strftime("%Y%m%d_%H%M%S")
            suffix = f"_{tag or stamp}" if (versioned or tag) else ""
            path = str(Path(settings.model_root) / f"{stem}{suffix}.mph")
        target = Path(path).expanduser()
        target.parent.mkdir(parents=True, exist_ok=True)
        model.java.save(str(target))
        record["source"] = str(target)
        return {"ok": True, "model": record["name"], "path": str(target),
                "size": target.stat().st_size if target.exists() else None}

    def snapshot(self, ref: str | None = None, tag: str | None = None) -> str:
        record = self.resolve(ref)
        settings = global_settings()
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        safe = record["name"].replace(" ", "_")
        path = Path(settings.scratch_root) / "snapshots" / safe / f"{tag or stamp}.mph"
        path.parent.mkdir(parents=True, exist_ok=True)
        record["model"].java.save(str(path))
        record["snapshots"] = record.get("snapshots", []) + [str(path)]
        return str(path)

    def clone(self, ref: str | None = None, new_name: str | None = None) -> dict:
        """Clone a model through a temporary save/load (robust across clientapi versions)."""
        record = self.resolve(ref)
        settings = global_settings()
        tmp = Path(settings.scratch_root) / "clones" / f"clone_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}.mph"
        tmp.parent.mkdir(parents=True, exist_ok=True)
        record["model"].java.save(str(tmp))
        client = self._client()
        model = client.load(str(tmp))
        new_record = self._register(model, name=new_name or f"{record['name']} copy")
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass
        return {**self._public(new_record), "current": True}

    def rename(self, ref: str | None, new_name: str) -> dict:
        record = self.resolve(ref)
        if new_name in self._records and self._records[new_name] is not record:
            raise ComsolMCPError(f"A model named '{new_name}' already exists.", code="name_conflict")
        record["model"].rename(new_name)
        old = record["name"]
        del self._records[old]
        record["name"] = new_name
        self._records[new_name] = record
        if self._current == old:
            self._current = new_name
        return {**self._public(record), "current": True}

    def remove(self, ref: str | None = None) -> dict:
        record = self.resolve(ref)
        client = self._client()
        client.java.remove(record["tag"])
        name = record["name"]
        self._records.pop(name, None)
        if self._current == name:
            self._current = next(iter(self._records), None)
        return {"ok": True, "removed": name, "remaining": self.names()}

    def clear(self) -> dict:
        client = self.session.client
        if client is not None:
            try:
                client.clear()
            except Exception:
                pass
        self._records.clear()
        self._current = None
        return {"ok": True, "models": []}

    def reset_registry(self) -> dict:
        """Forget all models without touching COMSOL (after a server restart)."""
        self._records.clear()
        self._current = None
        return {"ok": True, "models": []}

    def describe(self, ref: str | None = None) -> dict:
        record = self.resolve(ref)
        model = record["model"]
        info = {**self._public(record), "current": record["name"] == self._current}
        try:
            info.update({
                "components": model.components(),
                "geometries": model.geometries(),
                "physics": model.physics(),
                "multiphysics": model.multiphysics(),
                "materials": model.materials(),
                "meshes": model.meshes(),
                "studies": model.studies(),
                "solutions": model.solutions(),
                "datasets": model.datasets(),
                "plots": model.plots(),
                "exports": model.exports(),
                "functions": model.functions(),
                "selections": model.selections(),
                "parameter_count": len(model.parameters()),
                "comsol_version": model.version() if hasattr(model, "version") else None,
            })
        except Exception as exc:
            raise ComsolMCPError(f"Could not inspect model: {exc}", code="inspect_error") from exc
        return info


MODELS: ModelManager | None = None


def models() -> ModelManager:
    global MODELS
    if MODELS is None:
        MODELS = ModelManager()
    return MODELS
