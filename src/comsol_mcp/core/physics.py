"""Physics-domain helpers for physics interfaces, features and multiphysics couplings.

This module isolates everything that is COMSOL-specific about the ``phys_*`` /
``multiphysics_*`` MCP tools:

* catalog validation of physics-interface and feature type names (with
  dimension awareness and "did you mean" suggestions),
* human-friendly boundary-condition alias recipes (``temperature`` ->
  ``TemperatureBoundary`` + ``T0``) verified against COMSOL 6.4,
* the known multiphysics coupling type names mined from 1,873 demo models,
* navigation/creation helpers for the Java clientapi (interfaces, features,
  nested features, selections, property groups, couplings).

Only the tool module calls the language model facing functions; these helpers
are pure Python and can be imported without a running COMSOL.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from difflib import get_close_matches
from functools import lru_cache
from typing import Any, Iterable, Sequence

from .. import catalog as _catalog
from ..errors import ComsolMCPError, PropertyError
from .jutil import (
    as_entity_list,
    jcast,
    jget,
    jprops,
    jset,
    jstr,
    label_of,
    tag_of,
    type_of,
)

# ---------------------------------------------------------------------------
# Catalog: physics interfaces and their feature types
# ---------------------------------------------------------------------------

DIM_LABELS = {
    "S3D": "3D",
    "S2D": "2D",
    "S2DAxi": "2D axisymmetric",
    "S1D": "1D",
    "S1DAxi": "1D axisymmetric",
    "Global": "global",
}

#: Catalog dimension keys that can host a physics interface with space dimension N.
SDIM_KEYS: dict[int, tuple[str, ...]] = {
    3: ("S3D",),
    2: ("S2D", "S2DAxi"),
    1: ("S1D", "S1DAxi"),
    0: ("Global",),
}


@lru_cache(maxsize=None)
def _catalog_data() -> dict:
    path = _catalog.CATALOG_DIR / "physics_catalog.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # pragma: no cover - catalog is shipped with the package
        return {}


@lru_cache(maxsize=None)
def _interface_index() -> dict[str, dict[str, dict]]:
    """type -> {dimension_key: catalog entry}."""
    index: dict[str, dict[str, dict]] = {}
    for dim, items in _catalog_data().get("interfaces", {}).items():
        for item in items:
            index.setdefault(item["type"], {})[dim] = item
    return index


@lru_cache(maxsize=None)
def _feature_registry() -> dict[str, dict]:
    return {item["name"]: item for item in _catalog_data().get("features", [])}


def all_interface_types() -> list[str]:
    """All physics-interface type strings known to COMSOL 6.4 (932 total)."""
    return sorted(_interface_index())


def all_feature_types() -> list[str]:
    """All physics-feature type strings known to COMSOL 6.4 (7343 total)."""
    return sorted(_feature_registry())


def canonical_interface_type(name: str | None) -> str | None:
    """Resolve a user supplied interface type/tag/description to the canonical type."""
    if not name:
        return None
    token = str(name).strip()
    if not token:
        return None
    index = _interface_index()
    if token in index:
        return token
    lowered = token.lower()
    for type_name in sorted(index):
        if type_name.lower() == lowered:
            return type_name
    # tag prefixes (e.g. "ht" for HeatTransfer)
    for type_name in sorted(index):
        for entry in index[type_name].values():
            if str(entry.get("id") or "").lower() == lowered:
                return type_name
    # descriptions, e.g. "Heat_transfer_in_solids"
    normalised = re.sub(r"[\s_\-]+", " ", token.lower())
    for type_name in sorted(index):
        for entry in index[type_name].values():
            descr = re.sub(r"[\s_\-]+", " ", str(entry.get("descr") or "").lower())
            if descr and (descr == normalised):
                return type_name
    return None


def interface_entries(type_name: str) -> dict[str, dict]:
    return dict(_interface_index().get(type_name, {}))


def interface_dimensions(type_name: str) -> list[str]:
    keys = list(_interface_index().get(type_name, {}))
    order = {key: i for i, key in enumerate(DIM_LABELS)}
    return sorted(keys, key=lambda key: order.get(key, 99))


def interface_tag_prefix(type_name: str) -> str | None:
    for entry in interface_entries(type_name).values():
        prefix = entry.get("id")
        if prefix:
            return str(prefix)
    return None


def interface_description(type_name: str) -> str | None:
    for entry in interface_entries(type_name).values():
        descr = entry.get("descr")
        if descr:
            return str(descr).replace("_", " ")
    return None


def _dim_keys(dimension: Any) -> tuple[str, ...] | None:
    """Normalise a dimension argument to catalog keys (None = no restriction)."""
    if dimension is None:
        return None
    if isinstance(dimension, (int, float)):
        return SDIM_KEYS.get(int(dimension))
    text = str(dimension).strip()
    key = _catalog.dim_key(text)
    if key is None:
        match = re.search(r"[123]", text)
        return SDIM_KEYS.get(int(match.group())) if match else None
    if key in ("S1D", "S2D", "S3D"):
        return SDIM_KEYS[int(key[1])]
    if key == "Global":
        return ("Global",)
    return (key,)


def feature_types(interface_type: str, dimension: Any = None, *,
                  include_all_dims: bool = False) -> list[str]:
    """Allowed feature type strings for a physics interface.

    ``dimension`` may be 3 / "3D" / "S3D"; when given (and not
    ``include_all_dims``) the feature list is filtered to the interfaces of that
    space dimension (2D includes the axisymmetric variant).  Falls back to the
    union over all dimensions when no entry exists for the requested dimension.
    """
    entries = _interface_index().get(interface_type) or {}
    if not entries:
        return []
    keys: Sequence[str] = list(entries)
    if dimension is not None and not include_all_dims:
        wanted = _dim_keys(dimension) or ()
        keys = [key for key in wanted if key in entries] or list(entries)
    seen: set[str] = set()
    out: list[str] = []
    for key in keys:
        for name in entries[key].get("features", []):
            if name not in seen:
                seen.add(name)
                out.append(str(name))
    return out


def feature_dimension_keys(interface_type: str, feature_type: str) -> list[str]:
    """Catalog dimension keys in which ``feature_type`` is allowed."""
    entries = _interface_index().get(interface_type) or {}
    lowered = str(feature_type).lower()
    return [key for key, entry in entries.items()
            if any(str(name).lower() == lowered for name in entry.get("features", []))
            and key]


def canonical_feature_type(interface_type: str, feature_type: str,
                           dimension: Any = None) -> str | None:
    """Return the catalog spelling of a feature type, or ``None``."""
    if not feature_type:
        return None
    token = str(feature_type).strip()
    available = feature_types(interface_type, dimension)
    if token in available:
        return token
    lowered = token.lower()
    for name in available:
        if name.lower() == lowered:
            return name
    return None


def interface_supported_in_dimension(interface_type: str, space_dim: int) -> bool:
    keys = SDIM_KEYS.get(int(space_dim), ())
    return any(key in _interface_index().get(interface_type, {}) for key in keys)


def supported_dimension_labels(interface_type: str) -> list[str]:
    return [DIM_LABELS.get(key, key) for key in interface_dimensions(interface_type)]


def suggest(value: str, candidates: Iterable[str], limit: int = 5) -> list[str]:
    """Close-match suggestions from a candidate list (case-insensitive fallback)."""
    candidates_list = [str(c) for c in candidates]
    if not candidates_list:
        return []
    matches = get_close_matches(str(value), candidates_list, n=limit, cutoff=0.45)
    if matches:
        return matches
    lowered = str(value).lower()
    return [c for c in candidates_list if lowered in c.lower()][:limit]


def suggest_interface_type(value: str, dimension: Any = None) -> list[str]:
    """Suggest close catalog interface types (optionally restricted to a dimension)."""
    if dimension is None:
        return suggest(value, all_interface_types())
    wanted = _dim_keys(dimension) or ()
    candidates: list[str] = []
    for type_name in all_interface_types():
        if any(key in _interface_index().get(type_name, {}) for key in wanted):
            candidates.append(type_name)
    return suggest(value, candidates) or suggest(value, all_interface_types())


def suggest_feature(interface_type: str, value: str, dimension: Any = None) -> list[str]:
    """Suggest close allowed feature types for an interface."""
    available = feature_types(interface_type, dimension)
    matches = suggest(value, available)
    if matches:
        return matches
    return suggest(value, all_feature_types())


def feature_tag_prefix(feature_type: str) -> str:
    """COMSOL-style default tag prefix for a feature type (e.g. TemperatureBoundary -> temp)."""
    meta = _feature_registry().get(str(feature_type)) or {}
    prefix = meta.get("id")
    if prefix:
        return str(prefix)
    cleaned = re.sub(r"[^A-Za-z0-9]", "", str(feature_type))
    return (cleaned[:5] or "feat").lower()


def feature_description(feature_type: str) -> str | None:
    meta = _feature_registry().get(str(feature_type)) or {}
    descr = meta.get("descr")
    return str(descr).replace("_", " ") if descr else None



# ---------------------------------------------------------------------------
# Multiphysics coupling types (mined from 1,873 COMSOL demo models)
# ---------------------------------------------------------------------------

MULTIPHYSICS_TYPES: tuple[str, ...] = (
    "NonIsothermalFlow", "ElectromagneticHeating", "PiezoelectricEffect",
    "AcousticStructureBoundary", "ThermalExpansion", "ReactingFlowDS",
    "ElectromechanicalForces", "ElectrochemicalHeating",
    "NonDeformingBoundaryDeformedGeometry", "FluidStructureInteractionBC",
    "WettedWall", "PlasmaConductivityMultiphysicsCoupling",
    "ElectronHeatSourceMultiphysicsCoupling",
    "DeformingElectrodeSurfaceDeformedGeometry", "TwoPhaseFlowLevelSet",
    "NonIsothermalReactingFlow", "MultiphaseFlowInPorousMedia",
    "Magnetohydrodynamics", "AcousticThermoacousticBoundary",
    "PotentialCoupling", "HeatAndMoisture", "Magnetomechanics",
    "SpaceChargeDensityCoupling", "ElectricParticleFieldInteraction",
    "ThermoacousticStructureBoundary", "TwoPhaseFlowPhaseField",
    "EquilibriumDischargeHeatSource", "HeatTransferWithSurfaceToSurfaceRadiation",
    "PoroelasticCoupling", "NonIsothermalPlasmaFlowMultiphysicsCoupling",
    "ShellBeamConnection", "AcousticPorousBoundary", "SolidShellConnection",
    "MultiphaseFlowMixtureModel", "SolidBeamConnection3D",
    "PiezoelectricEffectLS", "BackgroundFluidFlowCoupling",
    "AcousticPipeAcousticConnection", "PipeWallHeatTransfer",
    "NavierStokesDarcyCoupling", "ReactingFlowH2GasPhase",
    "ReactingFlowO2GasPhase", "PhaseTransformationLatentHeat",
    "BeamRotorBearingCoupling", "MagneticForcesRotatingMachinery",
    "BackgroundPotentialFlowCoupling", "LayeredShellStructCladding",
    "MoistureFlow", "Welle", "PhaseTransformationStrain",
    "LumpedStructureConnection", "SolidBearingCoupling", "FluidPipeInteraction",
    "EquilibriumDischargeBoundaryHeatSource", "ThermalExpansionTL",
    "ElectromechanicsBoundary", "ElectrostrictiveEffect",
    "MagnetomechanicsBoundary", "NonlinearMagnetostriction",
    "MagneticParticleFieldInteraction",
    "MagneticScalarScalarPotentialCoupling", "AcousticBEMFEMBoundary",
    "AcousticStreamingDomainCoupling", "PiezoelectricEffectTimeExplicit",
    "ThermoviscousAcousticThermoelasticityBoundary", "ThinFilmAndPorousMediaFlow",
    "TernaryFlowPhaseField", "PrecipitationInFluidFlow", "ThermalExpansionLS",
    "LayeredShellShellConnection", "LayeredShellStructTransition",
    "EmbeddedReinforcement", "PhaseFieldDamage", "ThermoelectricEffect",
    "HeatTransferWithRadiationInParticipatingMedia",
    "FluidStructureInteractionPair", "StructureThinFilmFlowInteraction",
    "SpaceChargeLimitedEmission", "Electrode",
    "NonIsothermalPlasmaFlowTimePeriodicMultiphysicsCoupling",
    "PlasmaConductivityTimePeriodicMultiphysicsCoupling",
    "ElectronHeatSourceTimePeriodicMultiphysicsCoupling",
    "UnsaturatedPoroelasticCoupling", "SchrodingerPoissonCoupling",
    "ShrinkageAndSwelling", "PorousStructureBoundary",
    "AcousticStructureBoundaryTimeExplicit",
    "CouplingThermoviscousBoundaryLayerImpedance",
    "AcousticStreamingBoundaryCoupling",
    "ThermoviscousAcousticThermalPerturbationBoundary",
    "SolidShellConnection2DAxis",
    "PairConvectedAcousticStructureBoundaryTimeExplicit",
    "PrecipitationInFluidFlowGlobal", "DispersedTwoPhaseFlowDS",
    "ElectromagneticHeatingLayeredShell", "PiezoresistivityLS",
    "ThermalConnectionLayeredShellEdges", "Marangoni",
    "PiezoresistiveEffectBoundary", "PiezoresistiveEffectShell",
    "Pyroelectricity", "PipeConnection", "RayHeatSource",
    "SolidRotorBearingCoupling", "SemiconductorElectromagneticWavesCoupling",
)

#: Default tag prefixes for well-known couplings (COMSOL conventions).
COUPLING_TAG_PREFIX: dict[str, str] = {
    "ThermalExpansion": "te",
    "NonIsothermalFlow": "nitf",
    "ElectromagneticHeating": "emh",
    "AcousticStructureBoundary": "asb",
    "FluidStructureInteractionBC": "fsi",
    "PiezoelectricEffect": "pze",
    "ElectromechanicalForces": "emf",
    "ElectrochemicalHeating": "ech",
    "Magnetohydrodynamics": "mhd",
    "ThermoelectricEffect": "the",
    "PoroelasticCoupling": "pel",
    "HeatAndMoisture": "hm",
    "WettedWall": "ww",
}


def canonical_coupling_type(name: str | None) -> str | None:
    if not name:
        return None
    token = str(name).strip()
    if token in MULTIPHYSICS_TYPES:
        return token
    lowered = token.lower()
    for type_name in MULTIPHYSICS_TYPES:
        if type_name.lower() == lowered:
            return type_name
    return None


def coupling_tag_prefix(coupling_type: str) -> str:
    prefix = COUPLING_TAG_PREFIX.get(coupling_type)
    if prefix:
        return prefix
    cleaned = re.sub(r"[^A-Za-z0-9]", "", coupling_type)
    return (cleaned[:6] or "cpl").lower()


def suggest_coupling_type(value: str) -> list[str]:
    return suggest(value, MULTIPHYSICS_TYPES)


# ---------------------------------------------------------------------------
# Ergonomic boundary-condition alias recipes (all verified on COMSOL 6.4)
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Vector:
    """Recipe placeholder: expand ``value`` to one entry per displacement component."""

    value: Any

    def expand(self, space_dim: int) -> list[Any]:
        return [self.value] * int(space_dim)


@dataclass(frozen=True)
class BCRule:
    """A named boundary/domain condition mapped onto a COMSOL physics feature."""

    feature_type: str
    entity: str  # "domain" | "boundary" | "edge" | "point"
    description: str
    properties: dict[str, str] = field(default_factory=dict)
    prop_aliases: dict[str, str] = field(default_factory=dict)
    prereq: tuple[tuple[str, Any], ...] = ()
    vector_props: tuple[str, ...] = ()
    #: Mutually exclusive input modes: {user property name: replacement prereq}.
    #: The first matching mode replaces ``prereq`` (e.g. BoundaryLoad switches from
    #: forceType=ForceArea to TotalForce when the user passes a total force).
    modes: dict[str, tuple[tuple[str, Any], ...]] = field(default_factory=dict)

    def entity_dim(self, space_dim: int) -> int:
        offsets = {"domain": 0, "boundary": 1, "edge": 2, "point": 3}
        return max(int(space_dim) - offsets.get(self.entity, 0), 0)

    def resolve_property(self, name: str) -> str:
        """Map a user-friendly property alias to the real COMSOL property name."""
        return self.prop_aliases.get(name, name)

    def resolve_prereq(self, user_properties: dict[str, Any] | None = None) -> list[tuple[str, Any]]:
        """Return the prerequisite property writes for the requested input mode."""
        user_properties = user_properties or {}
        triggered = [(trigger, override) for trigger, override in self.modes.items()
                     if trigger in user_properties]
        if len(triggered) > 1:
            raise ComsolMCPError(
                f"Conflicting inputs {[trigger for trigger, _ in triggered]} for "
                f"'{self.feature_type}': they select different load types.",
                hint=("Pass only one of: F/load (force per area), "
                      "force/total_force (total force) or pressure/p (pressure)."),
                code="conflicting_bc_inputs",
                details={"conflicting": [trigger for trigger, _ in triggered]},
            )
        if triggered:
            override = list(triggered[0][1])
            explicit = user_properties.get("forceType")
            mode_value = dict(override).get("forceType")
            if explicit is not None and mode_value is not None \
                    and str(explicit).lower() != str(mode_value).lower():
                raise ComsolMCPError(
                    f"Input properties request forceType='{explicit}' but the "
                    f"supplied load type maps to forceType='{mode_value}'.",
                    hint="Do not mix explicit forceType with load-vector aliases; "
                         "pass the matching property instead (F/load, force, pressure).",
                    code="conflicting_bc_inputs",
                )
            return override
        return list(self.prereq)

    def expand_vector_props(self, properties: dict[str, Any], space_dim: int) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for key, value in properties.items():
            real = self.resolve_property(key)
            if real in self.vector_props and isinstance(value, (str, int, float)):
                out[real] = Vector(value).expand(space_dim)
            elif real in self.vector_props and isinstance(value, list) and len(value) == 1:
                out[real] = value * int(space_dim)
            else:
                out[real] = value
        return out


def _rules(*pairs: tuple[str, BCRule]) -> dict[str, BCRule]:
    return dict(pairs)


BC_ALIASES: dict[str, dict[str, BCRule]] = {
    # ------------------------------------------------------------------ heat
    "HeatTransfer": _rules(
        ("temperature", BCRule(
            "TemperatureBoundary", "boundary",
            "Fixed temperature (Dirichlet) T0 on boundaries, e.g. T0='400[K]'.",
            properties={"T0": "prescribed temperature [K]"},
            prop_aliases={"T": "T0", "temperature": "T0", "value": "T0"})),
        ("heat_flux", BCRule(
            "HeatFluxBoundary", "boundary",
            "General inward heat flux q0 [W/m^2]; for a convective flux use bc='convection'.",
            properties={"q0_input": "inward heat flux density [W/m^2]"},
            prop_aliases={"q0": "q0_input", "q": "q0_input", "flux": "q0_input"})),
        ("convection", BCRule(
            "HeatFluxBoundary", "boundary",
            "Convective heat flux h*(Text-T); sets HeatFluxType=ConvectiveHeatFlux, "
            "properties h [W/(m^2*K)] and Text [K].",
            properties={"h": "heat transfer coefficient [W/(m^2*K)]",
                        "Text": "external fluid temperature [K]"},
            prop_aliases={"h": "h", "Text": "Text", "T_ext": "Text", "Tinf": "Text",
                          "T_inf": "Text"},
            prereq=(("HeatFluxType", "ConvectiveHeatFlux"),))),
        ("radiation", BCRule(
            "SurfaceToAmbientRadiation", "boundary",
            "Surface-to-ambient radiation; sets epsilon_rad_mat=userdef, "
            "properties epsilon_rad [-] and Tamb [K].",
            properties={"epsilon_rad": "surface emissivity (0-1)",
                        "Tamb": "ambient temperature [K]"},
            prop_aliases={"epsilon": "epsilon_rad", "emissivity": "epsilon_rad",
                          "T_amb": "Tamb", "T_ambient": "Tamb", "Tamb": "Tamb"},
            prereq=(("epsilon_rad_mat", "userdef"),))),
        ("heat_source", BCRule(
            "HeatSource", "domain",
            "Volumetric heat source Q0 [W/m^3] in domains.",
            properties={"Q0": "volumetric heat source [W/m^3]"},
            prop_aliases={"Q": "Q0", "q": "Q0", "source": "Q0"})),
        ("initial", BCRule(
            "init", "domain",
            "Initial temperature Tinit [K] (updates the default 'init' feature).",
            properties={"Tinit": "initial temperature [K]"},
            prop_aliases={"T": "Tinit", "temperature": "Tinit"})),
        ("insulation", BCRule(
            "ThermalInsulation", "boundary",
            "Thermal insulation (zero normal heat flux) on boundaries.")),
    ),
    # --------------------------------------------------------------- solid
    "SolidMechanics": _rules(
        ("fixed", BCRule("Fixed", "boundary",
                         "Fixed constraint (all displacement components zero).")),
        ("prescribed_displacement", BCRule(
            "Displacement2", "boundary",
            "Prescribed displacement on boundaries; Direction=prescribed and "
            "U0 vector [m], e.g. U0=['0.01[mm]','0','0'].",
            properties={"U0": "prescribed displacement vector [m]"},
            prop_aliases={"u": "U0", "u0": "U0", "displacement": "U0"},
            prereq=(("Direction", Vector("prescribed")),),
            vector_props=("U0",))),
        ("roller", BCRule("Roller", "boundary",
                          "Roller/symmetry constraint (no displacement along the normal).")),
        ("boundary_load", BCRule(
            "BoundaryLoad", "boundary",
            "Boundary load. By default a per-area traction F [N/m^2] is applied "
            "through forceType='ForceArea' + 'forceReferenceArea' (aliases F/load). "
            "Alternatively pass a total force with 'total_force'/'force' [N] "
            "(forceType='TotalForce') or a normal pressure with 'pressure'/'p' [Pa] "
            "(forceType='FollowerPressure'). NOTE: the COMSOL feature property 'F' "
            "is only the DERIVED resultant force - it does not apply a load.",
            properties={"forceReferenceArea": "force per reference area [N/m^2] "
                                             "(default, forceType='ForceArea')",
                        "force": "total force [N] (forceType='TotalForce')",
                        "pressure": "pressure [Pa] (forceType='FollowerPressure')"},
            prop_aliases={"F": "forceReferenceArea", "load": "forceReferenceArea",
                          "total_force": "force", "p": "pressure"},
            prereq=(("forceType", "ForceArea"),),
            modes={
                "F": (("forceType", "ForceArea"),),
                "load": (("forceType", "ForceArea"),),
                "force": (("forceType", "TotalForce"),),
                "total_force": (("forceType", "TotalForce"),),
                "pressure": (("forceType", "FollowerPressure"),),
                "p": (("forceType", "FollowerPressure"),),
            })),
        ("pressure_load", BCRule(
            "BoundaryLoad", "boundary",
            "Normal pressure load [Pa] (forceType='FollowerPressure'). COMSOL's "
            "positive pressure acts inward along the boundary normal.",
            properties={"pressure": "pressure [Pa] (positive = inward normal)"},
            prop_aliases={"p": "pressure"},
            prereq=(("forceType", "FollowerPressure"),))),
        ("body_load", BCRule(
            "BodyLoad", "domain",
            "Body load. Default forceType=ForceVolume: the applied load vector is "
            "'forceReferenceVolume' [N/m^3] (aliases F/load); 'F' on the feature is "
            "the DERIVED resultant and does NOT apply a load. For "
            "forceType='TotalForce' pass 'force' [N] (or alias 'total_force').",
            properties={"forceReferenceVolume": "force per reference volume [N/m^3] "
                                               "(forceType='ForceVolume')",
                        "force": "total force [N] (forceType='TotalForce')"},
            prop_aliases={"F": "forceReferenceVolume", "load": "forceReferenceVolume",
                          "total_force": "force"},
            prereq=(("forceType", "ForceVolume"),),
            modes={
                "F": (("forceType", "ForceVolume"),),
                "load": (("forceType", "ForceVolume"),),
                "force": (("forceType", "TotalForce"),),
                "total_force": (("forceType", "TotalForce"),),
            })),
        ("initial", BCRule(
            "init", "domain",
            "Initial displacement u and velocity ut in domains.",
            properties={"u": "initial displacement vector [m]",
                        "ut": "initial velocity vector [m/s]"},
            vector_props=("u", "ut"))),
    ),
    # ---------------------------------------------------------- laminar flow
    "LaminarFlow": _rules(
        ("inlet", BCRule(
            "InletBoundary", "boundary",
            "Velocity inlet (BoundaryCondition=Velocity by default); U0in normal speed [m/s].",
            properties={"U0in": "normal inflow speed [m/s]"},
            prop_aliases={"U0": "U0in", "velocity": "U0in", "U": "U0in",
                          "speed": "U0in"})),
        ("outlet", BCRule(
            "OutletBoundary", "boundary",
            "Pressure outlet (BoundaryCondition=Pressure by default); p0 gauge pressure [Pa].",
            properties={"p0": "gauge pressure [Pa]"},
            prop_aliases={"p": "p0", "pressure": "p0"})),
        ("wall", BCRule(
            "WallBC", "boundary",
            "Wall (BoundaryCondition=NoSlip by default; other values: Slip, NavierSlip, ...).",
            properties={"BoundaryCondition": "NoSlip | Slip | NavierSlip | ..."})),
        ("symmetry", BCRule("Symmetry", "boundary",
                            "Symmetry boundary for the flow.")),
        ("volume_force", BCRule(
            "VolumeForce", "domain",
            "Volume (body) force F vector [N/m^3] in domains.",
            properties={"F": "volume force vector [N/m^3]"},
            prop_aliases={"force": "F"})),
        ("initial", BCRule(
            "init", "domain",
            "Initial velocity u_init [m/s] and pressure p_init [Pa] in domains.",
            properties={"u_init": "initial velocity vector [m/s]",
                        "p_init": "initial pressure [Pa]"},
            vector_props=("u_init",))),
    ),
    # ------------------------------------------------------- electrostatics
    "Electrostatics": _rules(
        ("ground", BCRule("Ground", "boundary",
                          "Ground (electric potential fixed to V0=0).")),
        ("electric_potential", BCRule(
            "ElectricPotential", "boundary",
            "Fixed electric potential V0 [V] on boundaries.",
            properties={"V0": "electric potential [V]"},
            prop_aliases={"V": "V0", "voltage": "V0", "potential": "V0"})),
        ("surface_charge", BCRule(
            "SurfaceChargeDensity", "boundary",
            "Surface charge density rhoqs [C/m^2] on boundaries.",
            properties={"rhoqs": "surface charge density [C/m^2]"},
            prop_aliases={"rho_s": "rhoqs", "rho": "rhoqs", "sigma": "rhoqs",
                          "charge": "rhoqs"})),
        ("space_charge", BCRule(
            "SpaceChargeDensity", "domain",
            "Space charge density rhoq [C/m^3] in domains.",
            properties={"rhoq": "space charge density [C/m^3]"},
            prop_aliases={"rho_v": "rhoq", "rho": "rhoq"})),
        ("zero_charge", BCRule("ZeroCharge", "boundary",
                               "Zero charge (electric insulation) on boundaries.")),
        ("initial", BCRule(
            "init", "domain",
            "Initial electric potential V [V] in domains.",
            properties={"V": "initial electric potential [V]"},
            prop_aliases={"V": "V"})),
    ),
    # ------------------------------------------------------- electric currents
    "ConductiveMedia": _rules(
        ("terminal", BCRule(
            "Terminal", "boundary",
            "Electrical terminal; set TerminalType='Voltage' plus V0 [V], or "
            "TerminalType='Current' plus I0 [A].",
            properties={"TerminalType": "Voltage | Current | Circuit | Power | ...",
                        "V0": "terminal voltage [V]", "I0": "terminal current [A]"},
            prop_aliases={"V": "V0", "voltage": "V0", "I": "I0",
                          "current": "I0"})),
        ("ground", BCRule(
            "Ground", "boundary",
            "Electrical ground; optional ground potential V0 [V].",
            properties={"V0": "ground potential [V]"},
            prop_aliases={"V": "V0"})),
        ("electric_potential", BCRule(
            "ElectricPotential", "boundary",
            "Fixed electric potential V0 [V] on boundaries.",
            properties={"V0": "electric potential [V]"},
            prop_aliases={"V": "V0", "voltage": "V0"})),
        ("normal_current_density", BCRule(
            "NormalCurrentDensity", "boundary",
            "Inward normal current density nJ [A/m^2] on boundaries.",
            properties={"nJ": "normal current density [A/m^2]"},
            prop_aliases={"J": "nJ", "jn": "nJ"})),
        ("initial", BCRule(
            "init", "domain",
            "Initial electric potential V2 [V] in domains.",
            properties={"V2": "initial electric potential [V]"},
            prop_aliases={"V": "V2"})),
    ),
    # ----------------------------------------------------- pressure acoustics
    "PressureAcoustics": _rules(
        ("sound_hard", BCRule("SoundHard", "boundary",
                              "Sound hard boundary (zero normal velocity).")),
        ("sound_soft", BCRule("SoundSoft", "boundary",
                              "Sound soft boundary (zero acoustic pressure).")),
        ("normal_velocity", BCRule(
            "NormalVelocity", "boundary",
            "Prescribed normal velocity nvel [m/s] on boundaries.",
            properties={"nvel": "normal velocity [m/s]"},
            prop_aliases={"vn": "nvel", "v_n": "nvel", "velocity": "nvel"})),
        ("impedance", BCRule(
            "Impedance", "boundary",
            "User-defined acoustic impedance; sets ImpedanceModel=UserDefined, "
            "property Zn [Pa*s/m].",
            properties={"Zn": "specific acoustic impedance [Pa*s/m]"},
            prop_aliases={"Z": "Zn", "impedance": "Zn"},
            prereq=(("ImpedanceModel", "UserDefined"),))),
        ("pressure", BCRule(
            "Pressure", "boundary",
            "Prescribed acoustic pressure p0 [Pa] on boundaries.",
            properties={"p0": "acoustic pressure [Pa]"},
            prop_aliases={"p": "p0"})),
        ("initial", BCRule(
            "init", "domain",
            "Initial acoustic pressure p2 [Pa] in domains.",
            properties={"p2": "initial pressure [Pa]"},
            prop_aliases={"p": "p2"})),
    ),
    # ---------------------------------------------------------------- ewfd
    "ElectromagneticWavesFrequencyDomain": _rules(
        ("pec", BCRule("PerfectElectricConductor", "boundary",
                       "Perfect electric conductor (PEC) boundary.")),
        ("pmc", BCRule("PerfectMagneticConductor", "boundary",
                       "Perfect magnetic conductor (PMC) boundary.")),
        ("port", BCRule(
            "Port", "boundary",
            "Waveguide/coaxial port; PortName identifies the port, Pin input power [W].",
            properties={"PortName": "port name/number",
                        "PortExcitation": "on | off",
                        "Pin": "input power [W]"},
            prop_aliases={"power": "Pin", "P_in": "Pin"})),
        ("scattering", BCRule(
            "Scattering", "boundary",
            "Scattering boundary condition (plane/cylindrical/spherical incident field).",
            properties={"IncidentField": "NoIncidentField | EField | HField | GaussianBeam"},
            prop_aliases={"incident_field": "IncidentField"})),
        ("initial", BCRule(
            "init", "domain",
            "Initial electric field E vector [V/m] in domains.",
            properties={"E": "initial electric field vector [V/m]"},
            vector_props=("E",))),
    ),
    # ------------------------------------------------------ diluted species
    "DilutedSpecies": _rules(
        ("concentration", BCRule(
            "Concentration", "boundary",
            "Fixed species concentration c0 [mol/m^3] on boundaries.",
            properties={"c0": "concentration [mol/m^3]"},
            prop_aliases={"c": "c0", "conc": "c0"})),
        ("inflow", BCRule(
            "Inflow", "boundary",
            "Inflow boundary with species concentration c0 [mol/m^3].",
            properties={"c0": "inflow concentration [mol/m^3]"},
            prop_aliases={"c": "c0", "conc": "c0"})),
        ("outflow", BCRule("Outflow", "boundary",
                           "Outflow boundary (convective flux out).")),
        ("no_flux", BCRule("NoFlux", "boundary",
                           "No flux (insulation) boundary for all species.")),
        ("reactions", BCRule(
            "Reactions", "domain",
            "Species reaction rate R_c [mol/(m^3*s)] in domains.",
            properties={"R_c": "reaction rate [mol/(m^3*s)]"},
            prop_aliases={"R": "R_c", "reaction": "R_c"})),
        ("initial", BCRule(
            "init", "domain",
            "Initial species concentration initc [mol/m^3] in domains.",
            properties={"initc": "initial concentration [mol/m^3]"},
            prop_aliases={"c": "initc", "concentration": "initc"})),
    ),
}


def bc_aliases(interface_type: str) -> dict[str, BCRule]:
    return dict(BC_ALIASES.get(interface_type, {}))


def find_bc_rule(interface_type: str, alias: str) -> tuple[str | None, BCRule | None]:
    """Resolve an alias (or a raw COMSOL feature type) to a BC recipe."""
    rules = BC_ALIASES.get(interface_type) or {}
    if not rules:
        return None, None
    token = str(alias).strip()
    if token in rules:
        return token, rules[token]
    lowered = token.lower()
    for name, rule in rules.items():
        if name.lower() == lowered:
            return name, rule
    for name, rule in rules.items():
        if rule.feature_type.lower() == lowered:
            return name, rule
    return None, None


def entity_dim_for(entity_kind: str, space_dim: int) -> int:
    offsets = {"domain": 0, "boundary": 1, "edge": 2, "point": 3}
    return max(int(space_dim) - offsets.get(entity_kind, 0), 0)


# ---------------------------------------------------------------------------
# Java navigation helpers
# ---------------------------------------------------------------------------

def _safe(fn, default=None):
    try:
        return fn()
    except Exception:
        return default


def model_components(java_model) -> list[str]:
    tags = _safe(lambda: [jstr(t) for t in java_model.component().tags()], [])
    return list(tags or [])


def default_component(java_model) -> str:
    components = model_components(java_model)
    if not components:
        raise ComsolMCPError(
            "The model has no components.",
            hint="Create a component/geometry first (e.g. model_create with dimension=3).",
            code="no_component",
        )
    return components[0]


def component_node(java_model, comp_tag: str):
    try:
        return java_model.component(comp_tag)
    except Exception as exc:
        raise ComsolMCPError(
            f"Component '{comp_tag}' does not exist.",
            hint=f"Available components: {model_components(java_model)}.",
            code="component_not_found",
        ) from exc


def component_geometry_tags(java_model, comp_tag: str) -> list[str]:
    comp = component_node(java_model, comp_tag)
    return list(_safe(lambda: [jstr(t) for t in comp.geom().tags()], []) or [])


def first_geometry(java_model, comp_tag: str) -> str:
    tags = component_geometry_tags(java_model, comp_tag)
    if not tags:
        raise ComsolMCPError(
            f"Component '{comp_tag}' has no geometry sequence.",
            hint="Create one (geometry_add / model_create) before adding physics.",
            code="no_geometry",
        )
    return tags[0]


def geometry_space_dim(java_model, comp_tag: str, geom_tag: str) -> int:
    comp = component_node(java_model, comp_tag)
    try:
        return int(comp.geom(geom_tag).getSDim())
    except Exception as exc:
        raise ComsolMCPError(
            f"Could not read the space dimension of geometry '{geom_tag}'.",
            hint=f"Available geometries: {component_geometry_tags(java_model, comp_tag)}.",
            code="geometry_not_found",
        ) from exc


def component_physics(java_model, comp_tag: str) -> list[tuple[str, Any]]:
    """[(tag, Physics wrapper)] for one component."""
    comp = component_node(java_model, comp_tag)
    tags = _safe(lambda: [jstr(t) for t in comp.physics().tags()], [])
    out: list[tuple[str, Any]] = []
    for tag in tags or []:
        try:
            out.append((tag, comp.physics(tag)))
        except Exception:
            continue
    return out


def all_physics(java_model) -> list[tuple[str, str, Any]]:
    """[(component, tag, Physics wrapper)] for the whole model."""
    out: list[tuple[str, str, Any]] = []
    for comp_tag in model_components(java_model):
        for tag, physics in component_physics(java_model, comp_tag):
            out.append((comp_tag, tag, physics))
    return out


def interface_info(java_model, comp_tag: str, tag: str, physics) -> dict:
    """Compact description of one physics interface."""
    geom_tag = jstr(_safe(lambda: physics.geom(), ""))
    space_dim = None
    if geom_tag:
        space_dim = _safe(lambda: geometry_space_dim(java_model, comp_tag, geom_tag))
    feature_tags = _safe(lambda: [jstr(t) for t in physics.feature().tags()], []) or []
    return {
        "component": comp_tag,
        "tag": tag,
        "label": label_of(physics),
        "type": type_of(physics),
        "geom": geom_tag or None,
        "space_dim": space_dim,
        "active": bool(_safe(lambda: physics.isActive(), True)),
        "n_features": len(feature_tags),
    }


def find_interface(java_model, ref: str) -> tuple[str, Any]:
    """Locate a physics interface by tag, label or type; returns (component, wrapper)."""
    token = str(ref or "").strip()
    if not token:
        raise ComsolMCPError(
            "No physics interface was specified.",
            hint="Use phys_list to see available interfaces (tag/label/type).",
            code="interface_required",
        )
    component_hint: str | None = None
    if "/" in token:
        component_hint, token = token.split("/", 1)
    candidates = []
    for comp_tag in ([component_hint] if component_hint else model_components(java_model)):
        for tag, physics in component_physics(java_model, comp_tag):
            candidates.append((comp_tag, tag, physics))
    if not candidates:
        raise ComsolMCPError(
            "The model contains no physics interfaces.",
            hint="Add one with phys_add, e.g. phys_add(type='HeatTransfer', tag='ht').",
            code="no_physics",
        )

    def _match() -> tuple[str, Any] | None:
        for comp_tag, tag, physics in candidates:
            if tag == token:
                return comp_tag, physics
        for comp_tag, tag, physics in candidates:
            if label_of(physics) == token:
                return comp_tag, physics
        lowered = token.lower()
        for comp_tag, tag, physics in candidates:
            if tag.lower() == lowered or label_of(physics).lower() == lowered:
                return comp_tag, physics
        for comp_tag, tag, physics in candidates:
            if type_of(physics).lower() == lowered:
                return comp_tag, physics
        fuzzy = [(c, p) for c, t, p in
                 ((c, t, p) for c, t, p in candidates)
                 if lowered in t.lower() or lowered in label_of(p).lower()
                 or lowered in type_of(p).lower()]
        if len(fuzzy) == 1:
            return fuzzy[0]
        return None

    found = _match()
    if found is not None:
        return found
    available = [interface_info(java_model, comp_tag, tag, physics)
                 for comp_tag, tag, physics in candidates]
    raise ComsolMCPError(
        f"Physics interface '{ref}' was not found.",
        hint=(f"Available interfaces: {[a['tag'] for a in available]}. "
              "Use phys_list for details."),
        code="interface_not_found",
        details={"available": available},
    )


def interface_space_dim(java_model, comp_tag: str, physics) -> int:
    geom_tag = jstr(_safe(lambda: physics.geom(), ""))
    if geom_tag:
        sdim = _safe(lambda: geometry_space_dim(java_model, comp_tag, geom_tag))
        if sdim:
            return int(sdim)
    return 3


def next_tag(existing: Iterable[str], prefix: str) -> str:
    """Generate a COMSOL-style unique tag (``prefix`` + lowest free integer)."""
    used = {str(tag) for tag in existing}
    base = re.sub(r"[^A-Za-z0-9_]", "", str(prefix or "")) or "feat"
    if base not in used and not any(tag.startswith(base) for tag in used):
        return base
    index = 1
    while f"{base}{index}" in used:
        index += 1
    return f"{base}{index}"


def _child_features(parent) -> list[tuple[str, str, Any]]:
    """(tag, label, wrapper) for direct physics features of an interface/feature."""
    tags = _safe(lambda: [jstr(t) for t in parent.feature().tags()], [])
    out: list[tuple[str, str, Any]] = []
    for tag in tags or []:
        try:
            obj = parent.feature(tag)
        except Exception:
            continue
        out.append((tag, label_of(obj), obj))
    return out


def top_level_features(physics) -> list[tuple[str, str, Any]]:
    return _child_features(physics)


def _find_nested_feature(parent, token: str, max_depth: int = 4,
                         _path: str = "") -> list[tuple[Any, Any, str]]:
    """Find (parent, feature, path) matches for ``token`` in nested features."""
    matches: list[tuple[Any, Any, str]] = []
    if max_depth <= 0:
        return matches
    lowered = token.lower()
    for tag, label, obj in _child_features(parent):
        path = f"{_path}/{tag}" if _path else tag
        if tag == token or label == token or tag.lower() == lowered \
                or label.lower() == lowered:
            matches.append((parent, obj, path))
        matches.extend(_find_nested_feature(obj, token, max_depth - 1, path))
    return matches


def resolve_feature(physics, ref: str) -> Any:
    """Resolve a physics feature by tag/label; nested paths use ``parent/sub``."""
    _parent, feature = resolve_feature_path(physics, ref)
    return feature


def resolve_feature_path(physics, ref: str) -> tuple[Any, Any]:
    """Resolve a (possibly nested) physics feature, returning (parent, feature)."""
    token = str(ref or "").strip()
    if not token:
        raise ComsolMCPError(
            "No physics feature was specified.",
            hint="Use phys_features to list feature tags.",
            code="feature_required",
        )
    parts = [part for part in re.split(r"[./]", token) if part]
    parent: Any = physics
    found: Any = None
    for index, part in enumerate(parts):
        children = _child_features(parent)
        match = None
        for tag, label, obj in children:
            if tag == part:
                match = obj
                break
        if match is None:
            for tag, label, obj in children:
                if label == part:
                    match = obj
                    break
        if match is None:
            lowered = part.lower()
            for tag, label, obj in children:
                if tag.lower() == lowered or label.lower() == lowered:
                    match = obj
                    break
        if match is None:
            lowered = part.lower()
            fuzzy = [obj for tag, label, obj in children
                     if lowered in tag.lower() or lowered in label.lower()]
            if len(fuzzy) == 1:
                match = fuzzy[0]
        if match is None:
            available = [{"tag": tag, "label": label, "type": type_of(obj)}
                         for tag, label, obj in children]
            parent_kind = "physics interface" if index == 0 else f"feature '{parts[index - 1]}'"
            if index == 0 and len(parts) == 1:
                # allow a bare sub-feature tag, e.g. "plsty" under "lemm1"
                nested = _find_nested_feature(physics, part, max_depth=4)
                if len(nested) == 1:
                    return nested[0][0], nested[0][1]
                if len(nested) > 1:
                    paths = [path for _parent, _obj, path in nested]
                    raise ComsolMCPError(
                        f"Physics feature '{part}' is ambiguous (found {len(nested)}).",
                        hint=f"Pass a nested path, e.g. one of {paths}.",
                        code="ambiguous_feature",
                        details={"matches": paths},
                    )
            raise ComsolMCPError(
                f"Physics feature '{part}' was not found under {parent_kind}.",
                hint=f"Available features: {[a['tag'] for a in available]}. Use phys_features.",
                code="feature_not_found",
                details={"available": available},
            )
        found = match
        if index < len(parts) - 1:
            parent = match
    return parent, found


def feature_entity_dim(feature) -> int | None:
    try:
        return int(feature.selection().dim())
    except Exception:
        return None


def selection_summary(feature, *, max_entities: int = 500) -> dict:
    """Entity dimension plus explicit/named selection of a physics feature."""
    out: dict[str, Any] = {"entity_dim": None, "named_selection": None,
                           "entities": None, "n_entities": 0}
    try:
        selection = feature.selection()
    except Exception:
        return out
    out["entity_dim"] = _safe(lambda: int(selection.dim()))
    named = _safe(lambda: jstr(selection.named()), "")
    out["named_selection"] = named or None
    try:
        entities = as_entity_list(selection.entities())
    except Exception:
        entities = []
    out["n_entities"] = len(entities)
    if len(entities) > max_entities:
        out["entities"] = entities[:max_entities]
        out["entities_truncated"] = len(entities) - max_entities
    else:
        out["entities"] = entities
    if not entities and not named:
        out["warning"] = ("No entities selected - assign one with phys_set_selection "
                          "or bc alias 'selection'.")
    return out


def set_feature_selection(feature, entities: Any = None, named: str | None = None,
                          all_entities: bool = False) -> dict:
    """Assign entities / a named selection / all entities to a feature selection."""
    try:
        selection = feature.selection()
    except Exception as exc:
        raise ComsolMCPError(
            "This feature has no entity selection.",
            hint="Only physics features (and couplings) have selections.",
            code="no_selection",
        ) from exc
    if all_entities:
        selection.all()
    elif named:
        selection.named(str(named))
    elif entities is not None:
        if isinstance(entities, str):
            token = entities.strip()
            if token.lower() == "all":
                selection.all()
            elif token:
                selection.named(token)
            else:
                selection.set(jcast([]))
        else:
            ints = [int(entity) for entity in entities]
            selection.set(jcast(ints))
    return selection_summary(feature)


def available_properties(node) -> list[str]:
    try:
        return sorted(str(name) for name in node.properties())
    except Exception:
        return []


def _coerce_value(node, name: str, value: Any) -> Any:
    """Best-effort Python->Java value coercion based on the property value type."""
    try:
        value_type = jstr(node.getValueType(name))
    except Exception:
        return value
    if value_type == "Int" and isinstance(value, (str, float)):
        try:
            return int(float(value))
        except Exception:
            return value
    if value_type == "Double" and isinstance(value, str):
        try:
            return float(value)
        except Exception:
            return value
    if value_type == "Boolean" and isinstance(value, (int, str)):
        if isinstance(value, str) and value.strip().lower() in ("true", "false"):
            return value.strip().lower() == "true"
        return bool(value)
    if value_type.endswith("Array") and not value_type.endswith("Matrix") \
            and isinstance(value, (str, int, float, bool)):
        return [value]
    return value


def set_node_properties(node, properties: dict[str, Any] | None, *,
                        description: str = "") -> dict:
    """Set several properties with dynamic-property retry and actionable errors."""
    if not properties:
        return {}
    pending: dict[str, Any] = dict(properties)
    applied: dict[str, Any] = {}
    available = available_properties(node)
    for name in list(pending):
        if name not in available:
            continue
        value = _coerce_value(node, name, pending.pop(name))
        try:
            jset(node, name, value)
        except Exception as exc:
            raise PropertyError(
                f"Could not set property '{name}' on {description or 'node'}: {exc}",
                path=description,
                available=available,
            ) from exc
        applied[name] = jget(node, name)
    if pending:
        # Some properties only become available after another one is changed
        # (e.g. HeatFluxBoundary 'Text' appears after HeatFluxType=ConvectiveHeatFlux).
        available = available_properties(node)
        for name in list(pending):
            if name not in available:
                continue
            value = _coerce_value(node, name, pending.pop(name))
            try:
                jset(node, name, value)
            except Exception as exc:
                raise PropertyError(
                    f"Could not set property '{name}' on {description or 'node'}: {exc}",
                    path=description,
                    available=available,
                ) from exc
            applied[name] = jget(node, name)
    if pending:
        unknown = sorted(pending)
        available = available_properties(node)
        suggestions = suggest(unknown[0], available)
        did_you_mean = f" Did you mean {suggestions}?" if suggestions else ""
        raise PropertyError(
            f"Unknown or unavailable property/properties {unknown} on "
            f"{description or 'node'}.{did_you_mean}",
            path=description,
            available=available,
        )
    return applied


def feature_summary(feature, *, include_properties: bool = False) -> dict:
    """JSON-safe summary of one physics feature (or physics-feature-like node)."""
    summary: dict[str, Any] = {
        "tag": tag_of(feature),
        "label": label_of(feature),
        "type": type_of(feature),
    }
    summary["active"] = bool(_safe(lambda: feature.isActive(), True))
    summary.update(selection_summary(feature))
    child_tags = _safe(lambda: [jstr(t) for t in feature.feature().tags()], []) or []
    if child_tags:
        summary["n_children"] = len(child_tags)
    if include_properties:
        summary["properties"] = jprops(feature)
    return summary


def feature_tree(physics, *, include_properties: bool = False, max_depth: int = 4,
                 max_nodes: int = 500) -> list[dict]:
    """Nested list of features (and sub-features) of a physics interface."""
    count = 0

    def walk(parent, depth: int) -> list[dict]:
        nonlocal count
        nodes: list[dict] = []
        for _tag, _label, child in _child_features(parent):
            if count >= max_nodes:
                break
            count += 1
            node = feature_summary(child, include_properties=include_properties)
            if depth < max_depth:
                children = _safe(lambda: [jstr(t) for t in child.feature().tags()], []) or []
                if children:
                    node["children"] = walk(child, depth + 1)
            nodes.append(node)
        return nodes

    return walk(physics, 0)


def flat_features(physics, *, include_properties: bool = False) -> list[dict]:
    """Flat list of all features (including nested ones) of a physics interface."""
    out: list[dict] = []

    def walk(parent, parent_tag: str | None, depth: int) -> None:
        if depth > 4 or len(out) >= 500:
            return
        for tag, label, child in _child_features(parent):
            if len(out) >= 500:
                return
            node = feature_summary(child, include_properties=include_properties)
            if parent_tag:
                node["parent"] = parent_tag
            out.append(node)
            walk(child, tag, depth + 1)

    walk(physics, None, 0)
    return out


def feature_tags(physics) -> list[str]:
    return [tag for tag, _label, _obj in top_level_features(physics)]


# ---------------------------------------------------------------------------
# Interface-level property groups (EquationForm, PhysicalModelProperty, ...)
# ---------------------------------------------------------------------------

def interface_property_groups(physics, *, include_values: bool = True,
                              max_properties: int = 80,
                              max_value_length: int = 200) -> list[dict]:
    """List the interface-level property groups (``physics.prop()``)."""
    tags = _safe(lambda: [jstr(t) for t in physics.prop().tags()], []) or []
    groups: list[dict] = []
    for tag in tags:
        try:
            group = physics.prop(tag)
        except Exception:
            continue
        entry: dict[str, Any] = {"tag": tag, "label": label_of(group)}
        if include_values:
            names = available_properties(group)
            values: dict[str, Any] = {}
            for name in names[:max_properties]:
                try:
                    value = jget(group, name)
                except Exception:
                    continue
                if isinstance(value, str) and len(value) > max_value_length:
                    value = value[:max_value_length] + "..."
                elif isinstance(value, list) and len(value) > 20:
                    value = value[:20] + ["..."]
                values[name] = value
            entry["properties"] = values
            if len(names) > max_properties:
                entry["n_properties"] = len(names)
                entry["properties_truncated"] = len(names) - max_properties
        else:
            entry["property_names"] = available_properties(group)
        groups.append(entry)
    return groups


def find_property_group(physics, group: str | None) -> tuple[str, Any]:
    """Find an interface-level property group by tag/label."""
    tags = _safe(lambda: [jstr(t) for t in physics.prop().tags()], []) or []
    if not tags:
        raise ComsolMCPError(
            "This physics interface exposes no interface-level property groups.",
            hint="Set a feature property instead with phys_set_property.",
            code="no_property_groups",
        )
    wrappers = []
    for tag in tags:
        try:
            wrappers.append((tag, physics.prop(tag)))
        except Exception:
            continue
    token = str(group or "").strip()
    if token:
        for tag, wrapper in wrappers:
            if tag == token:
                return tag, wrapper
        for tag, wrapper in wrappers:
            if label_of(wrapper) == token:
                return tag, wrapper
        lowered = token.lower()
        for tag, wrapper in wrappers:
            if tag.lower() == lowered or label_of(wrapper).lower() == lowered:
                return tag, wrapper
        fuzzy = [(tag, wrapper) for tag, wrapper in wrappers
                 if lowered in tag.lower() or lowered in label_of(wrapper).lower()]
        if len(fuzzy) == 1:
            return fuzzy[0]
    available = [{"tag": tag, "label": label_of(wrapper)} for tag, wrapper in wrappers]
    suggestions = suggest(token, tags) if token else []
    raise ComsolMCPError(
        f"Interface property group '{group}' was not found.",
        hint=(f"Available groups: {suggestions or [a['tag'] for a in available]}. "
              "Use phys_interface_properties."),
        code="property_group_not_found",
        details={"available": available},
    )


def set_interface_property(physics, group: str | None, name: str, value: Any) -> dict:
    """Set one property inside an interface-level property group.

    When ``group`` is empty the property is searched across all groups and set
    if it is unambiguous.
    """
    if group:
        tag, wrapper = find_property_group(physics, group)
        applied = set_node_properties(wrapper, {name: value},
                                      description=f"property group '{tag}'")
        return {"group": tag, "properties": applied}
    matches = []
    for tag in _safe(lambda: [jstr(t) for t in physics.prop().tags()], []) or []:
        try:
            wrapper = physics.prop(tag)
        except Exception:
            continue
        if name in available_properties(wrapper):
            matches.append((tag, wrapper))
    if not matches:
        raise ComsolMCPError(
            f"Property '{name}' was not found in any interface property group.",
            hint="Call phys_interface_properties to list group tags and properties.",
            code="property_not_found",
        )
    if len(matches) > 1:
        raise ComsolMCPError(
            f"Property '{name}' exists in several property groups "
            f"{[tag for tag, _ in matches]}.",
            hint="Pass the group tag explicitly (see phys_interface_properties).",
            code="ambiguous_property",
        )
    tag, wrapper = matches[0]
    applied = set_node_properties(wrapper, {name: value},
                                  description=f"property group '{tag}'")
    return {"group": tag, "properties": applied}


def interface_fields(physics) -> list[dict]:
    """Dependent-variable fields of a physics interface."""
    tags = _safe(lambda: [jstr(t) for t in physics.field().tags()], []) or []
    out = []
    for tag in tags:
        try:
            field_obj = physics.field(tag)
        except Exception:
            continue
        out.append({"tag": tag, "label": label_of(field_obj), "type": type_of(field_obj)})
    return out


# ---------------------------------------------------------------------------
# Multiphysics couplings (model.multiphysics())
# ---------------------------------------------------------------------------

def component_couplings(java_model, comp_tag: str) -> list[tuple[str, Any]]:
    comp = component_node(java_model, comp_tag)
    tags = _safe(lambda: [jstr(t) for t in comp.multiphysics().tags()], [])
    out: list[tuple[str, Any]] = []
    for tag in tags or []:
        try:
            out.append((tag, comp.multiphysics(tag)))
        except Exception:
            continue
    return out


def all_couplings(java_model) -> list[tuple[str, str, Any]]:
    out: list[tuple[str, str, Any]] = []
    for comp_tag in model_components(java_model):
        for tag, coupling in component_couplings(java_model, comp_tag):
            out.append((comp_tag, tag, coupling))
    return out


def find_coupling(java_model, ref: str) -> tuple[str, Any]:
    token = str(ref or "").strip()
    if not token:
        raise ComsolMCPError(
            "No multiphysics coupling was specified.",
            hint="Use multiphysics_list to see couplings (tag/label/type).",
            code="coupling_required",
        )
    candidates = all_couplings(java_model)
    if not candidates:
        raise ComsolMCPError(
            "The model contains no multiphysics couplings.",
            hint="Add one with multiphysics_add, e.g. "
                 "multiphysics_add(type='ThermalExpansion', tag='te1').",
            code="no_couplings",
        )

    def _match():
        for comp_tag, tag, coupling in candidates:
            if tag == token:
                return comp_tag, coupling
        for comp_tag, tag, coupling in candidates:
            if label_of(coupling) == token:
                return comp_tag, coupling
        lowered = token.lower()
        for comp_tag, tag, coupling in candidates:
            if tag.lower() == lowered or label_of(coupling).lower() == lowered:
                return comp_tag, coupling
        fuzzy = [(comp, coupling) for comp, tag, coupling in candidates
                 if lowered in tag.lower() or lowered in label_of(coupling).lower()]
        if len(fuzzy) == 1:
            return fuzzy[0]
        return None

    found = _match()
    if found is not None:
        return found
    available = [coupling_summary(coupling) | {"component": comp_tag, "tag": tag}
                 for comp_tag, tag, coupling in candidates]
    raise ComsolMCPError(
        f"Multiphysics coupling '{ref}' was not found.",
        hint=f"Available couplings: {[a['tag'] for a in available]}. Use multiphysics_list.",
        code="coupling_not_found",
        details={"available": available},
    )


def coupling_summary(coupling, *, include_properties: bool = False) -> dict:
    summary: dict[str, Any] = {
        "tag": tag_of(coupling),
        "label": label_of(coupling),
        "type": type_of(coupling),
    }
    summary["active"] = bool(_safe(lambda: coupling.isActive(), True))
    summary.update(selection_summary(coupling))
    child_tags = _safe(lambda: [jstr(t) for t in coupling.feature().tags()], []) or []
    summary["n_children"] = len(child_tags)
    if include_properties:
        summary["properties"] = jprops(coupling)
    return summary


def coupling_children(coupling, *, include_properties: bool = False,
                      max_depth: int = 3, max_nodes: int = 200) -> list[dict]:
    count = 0

    def walk(parent, depth: int) -> list[dict]:
        nonlocal count
        nodes = []
        for tag, _label, child in _child_features(parent):
            if count >= max_nodes:
                break
            count += 1
            node = coupling_summary(child, include_properties=include_properties)
            if depth < max_depth:
                kids = _safe(lambda: [jstr(t) for t in child.feature().tags()], []) or []
                if kids:
                    node["children"] = walk(child, depth + 1)
            nodes.append(node)
        return nodes

    return walk(coupling, 0)


def geometries_for_component(java_model, comp_tag: str) -> list[str]:
    return component_geometry_tags(java_model, comp_tag)


# ---------------------------------------------------------------------------
# Output compaction
# ---------------------------------------------------------------------------

def compact_value(value: Any, *, max_string: int = 300, max_items: int = 25) -> Any:
    """Bound long property values so tool output stays compact."""
    if isinstance(value, str):
        return value if len(value) <= max_string else value[:max_string] + "..."
    if isinstance(value, (list, tuple)):
        items = [compact_value(item, max_string=max_string, max_items=max_items)
                 for item in value[:max_items]]
        if len(value) > max_items:
            items.append(f"... ({len(value) - max_items} more)")
        return items
    if isinstance(value, dict):
        return {str(key): compact_value(item, max_string=max_string, max_items=max_items)
                for key, item in value.items()}
    return value


def compact_properties(properties: dict[str, Any] | None, **kwargs: Any) -> dict[str, Any]:
    return {str(key): compact_value(value, **kwargs)
            for key, value in (properties or {}).items()}

