#!/usr/bin/env python3
"""Version-aware target contract boundary for ``manifests/package-factory.yaml``.

``manifests/package-factory.yaml`` describes each target in a single block, and
that block mixes four distinct audiences:

  * **build**        -- how a target builds and what affects action-cache keys
                        (``format``, ``architectures``, ``repository``,
                        ``buildroot``, ``suites``, ``probe_image(s)``,
                        ``platforms``, ``cpu_baselines``, ``build_repositories``,
                        and ``published_index`` for ``rpm``/``deb``);
  * **publication**  -- where publishers write and promote bytes
                        (``r2_path``, ``r2_path_aarch64``, ``published_index``);
  * **verification** -- what clean-install and closure gates resolve against
                        (``system_repositories``, ``build_repositories``,
                        ``published_index``, ``probe_image(s)``,
                        ``gap_measurement.target_index``,
                        ``gap_measurement.consumed_indexes``);
  * **reporting**    -- target status, pending indexes, and gap/drift reports
                        (``status``, ``published_index_pending``,
                        ``gap_measurement``).

Every declared field belongs to an explicit entry in ``TARGET_FIELDS``.
``BUILD_INERT_KEYS`` is derived from that table rather than maintained as a
separate blacklist, so adding a field forces an explicit view and cache-identity
decision in one place.

Two places decide "did this change matter": ``scripts/plan-package-factory.py``
and ``scripts/tideforge-action-cache.py``. Both consume ``build_view`` so their
answers cannot drift.

CLI/JSON adapter usage:
    factory_contract.py validate [--manifest PATH] [--strict] [--json]
    factory_contract.py view TARGET VIEW [--manifest PATH] [--json]
    factory_contract.py view --all VIEW [--manifest PATH] [--json]
    factory_contract.py build-context TARGET ARCH [--manifest PATH] [--field FIELD | --json]
    factory_contract.py field TARGET VIEW FIELD [--manifest PATH] [--join] [--json] [--allow-missing]
    factory_contract.py consumed-index TARGET ID [--manifest PATH] [--json]
"""
from __future__ import annotations

import argparse
import copy
import dataclasses
import json
import pathlib
import re
import sys
from typing import Any

import yaml

_HERE = pathlib.Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))
from target_platform import build_context as _platform_build_context  # noqa: E402

ROOT = _HERE.parent
FACTORY = ROOT / "manifests" / "package-factory.yaml"

CURRENT_SCHEMA_VERSION = 1
SUPPORTED_SCHEMA_VERSIONS = frozenset({1})
VIEWS = frozenset({"build", "publication", "verification", "reporting"})
ALLOWED_FORMATS = frozenset({"rpm", "deb", "pkg.tar.zst", "gpkg"})
ALLOWED_ARCHITECTURES = frozenset({"x86_64", "aarch64", "amd64", "arm64"})
ALLOWED_STATUSES = frozenset({"supported", "scaffold"})
ALLOWED_R2_PREFIXES = ("rpm/", "apt/", "pacman/", "gentoo/", "hummingbird/", "xfce/")


class ContractError(ValueError):
    """The package-factory document does not have its required structure."""


@dataclasses.dataclass(frozen=True)
class FieldOwnership:
    """Declares which contract view owns a field and whether builds re-key on it."""

    owner: str
    views: frozenset[str]
    cache_live: str  # "always" | "never" | "format_published_index"

    def __post_init__(self) -> None:
        if self.owner not in VIEWS:
            raise ValueError(f"unknown owner view {self.owner!r}")
        if not self.views or not (self.views <= VIEWS):
            raise ValueError(f"invalid views set {self.views!r}")
        if self.owner not in self.views:
            raise ValueError(f"owner {self.owner!r} must be included in views {self.views!r}")
        if self.cache_live not in {"always", "never", "format_published_index"}:
            raise ValueError(f"invalid cache_live mode {self.cache_live!r}")


# Single authoritative registry of every top-level and target-level field.
TOP_LEVEL_FIELDS: dict[str, str] = {
    "schema": "contract",
    "upstreams": "reporting",
    "consumer_adapters": "verification",
    "targets": "targets",
    "dependency_catalog": "build",
}

TARGET_FIELDS: dict[str, FieldOwnership] = {
    "format": FieldOwnership(
        owner="build",
        views=frozenset({"build", "publication", "verification", "reporting"}),
        cache_live="always",
    ),
    "architectures": FieldOwnership(
        owner="build",
        views=frozenset({"build", "publication", "verification", "reporting"}),
        cache_live="always",
    ),
    "repository": FieldOwnership(
        owner="build",
        views=frozenset({"build", "reporting"}),
        cache_live="always",
    ),
    "buildroot": FieldOwnership(
        owner="build",
        views=frozenset({"build", "reporting"}),
        cache_live="always",
    ),
    "suites": FieldOwnership(
        owner="build",
        views=frozenset({"build"}),
        cache_live="always",
    ),
    "probe_image": FieldOwnership(
        owner="build",
        views=frozenset({"build", "publication", "verification"}),
        cache_live="always",
    ),
    "probe_images": FieldOwnership(
        owner="build",
        views=frozenset({"build", "publication", "verification"}),
        cache_live="always",
    ),
    "platforms": FieldOwnership(
        owner="build",
        views=frozenset({"build", "publication", "verification"}),
        cache_live="always",
    ),
    "cpu_baselines": FieldOwnership(
        owner="build",
        views=frozenset({"build", "publication", "verification"}),
        cache_live="always",
    ),
    "build_repositories": FieldOwnership(
        owner="build",
        views=frozenset({"build", "verification"}),
        cache_live="always",
    ),
    "system_repositories": FieldOwnership(
        owner="verification",
        # Verification consumes system_repositories, and cells share one action key
        # across build + verify so changing it must re-key the cell.
        views=frozenset({"verification"}),
        cache_live="always",
    ),
    "r2_path": FieldOwnership(
        owner="publication",
        views=frozenset({"publication"}),
        cache_live="never",
    ),
    "r2_path_aarch64": FieldOwnership(
        owner="publication",
        views=frozenset({"publication"}),
        cache_live="never",
    ),
    "published_index": FieldOwnership(
        owner="publication",
        views=frozenset({"build", "publication", "verification", "reporting"}),
        cache_live="format_published_index",
    ),
    "published_index_pending": FieldOwnership(
        owner="reporting",
        views=frozenset({"reporting", "publication"}),
        cache_live="never",
    ),
    "status": FieldOwnership(
        owner="reporting",
        views=frozenset({"reporting"}),
        cache_live="never",
    ),
    "gap_measurement": FieldOwnership(
        owner="reporting",
        views=frozenset({"reporting", "verification"}),
        cache_live="never",
    ),
}

GAP_MEASUREMENT_FIELDS = frozenset({
    "roots_manifest",
    "target_index",
    "reference_index",
    "source_reference_index",
    "drift",
    "consumed_indexes",
})
DRIFT_FIELDS = frozenset({"mode", "build_order", "compare_to", "report_json"})
CONSUMED_INDEX_FIELDS = frozenset({"id", "index", "serves"})

# Inert for every format: derived directly from TARGET_FIELDS rather than a
# second hand-maintained blacklist.
BUILD_INERT_KEYS = frozenset(
    name for name, meta in TARGET_FIELDS.items() if meta.cache_live == "never"
)

# Inert for these formats only: rpm and deb buildroots add published_index as a
# package source; pkg.tar.zst and gpkg buildroots never consult it.
FORMAT_INERT_KEYS: dict[str, frozenset[str]] = {
    "pkg.tar.zst": frozenset({"published_index"}),
    "gpkg": frozenset({"published_index"}),
}


def view_fields(view_name: str) -> frozenset[str]:
    """Return every target-level field exposed by ``view_name``."""
    if view_name not in VIEWS:
        raise ContractError(f"unknown view {view_name!r}; expected one of {sorted(VIEWS)}")
    return frozenset(
        name for name, meta in TARGET_FIELDS.items() if view_name in meta.views
    )


def owned_fields(view_name: str) -> frozenset[str]:
    """Return target-level fields whose primary owner is ``view_name``."""
    if view_name not in VIEWS:
        raise ContractError(f"unknown view {view_name!r}; expected one of {sorted(VIEWS)}")
    return frozenset(
        name for name, meta in TARGET_FIELDS.items() if meta.owner == view_name
    )


def normalise_published_index(value: Any) -> list[str]:
    """Normalise a ``published_index`` arch entry into a list of non-blank URLs."""
    if value is None:
        return []
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, list):
        raise TypeError(f"published_index entry must be a string or list, got {value!r}")
    return [str(url).strip() for url in value if str(url).strip()]


def _normalise_published_index_map(raw: Any, target_id: str) -> dict[str, tuple[str, ...]]:
    if raw is None:
        return {}
    if isinstance(raw, str):
        urls = normalise_published_index(raw)
        return {"": tuple(urls)} if urls else {}
    if not isinstance(raw, dict):
        raise ContractError(f"{target_id}: published_index must be a mapping or string")
    result: dict[str, tuple[str, ...]] = {}
    for arch, value in raw.items():
        if not isinstance(arch, str) or not arch:
            raise ContractError(f"{target_id}: published_index keys must be non-empty strings")
        if value is not None and not isinstance(value, (str, list)):
            raise ContractError(
                f"{target_id}: published_index[{arch!r}] must be a string or list"
            )
        if isinstance(value, list) and any(not isinstance(item, str) for item in value):
            raise ContractError(
                f"{target_id}: published_index[{arch!r}] list entries must be strings"
            )
        result[arch] = tuple(normalise_published_index(value))
    return result


def _string_list(raw: Any, label: str) -> tuple[str, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list) or any(not isinstance(item, str) or not item for item in raw):
        raise ContractError(f"{label} must be a list of non-empty strings")
    return tuple(raw)


def _string_map(raw: Any, label: str) -> dict[str, str]:
    if raw is None:
        return {}
    if not isinstance(raw, dict) or any(
        not isinstance(k, str) or not k or not isinstance(v, str) or not v
        for k, v in raw.items()
    ):
        raise ContractError(f"{label} must be a mapping of non-empty strings")
    return dict(raw)


@dataclasses.dataclass(frozen=True)
class UpstreamSpec:
    id: str
    url: str
    license_review: str

    def as_dict(self) -> dict[str, str]:
        return {"id": self.id, "url": self.url, "license_review": self.license_review}


@dataclasses.dataclass(frozen=True)
class ConsumerAdapterSpec:
    variant: str
    target: str
    manager: str
    architectures: dict[str, str]
    cpu_baselines: tuple[str, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "target": self.target,
            "manager": self.manager,
            "architectures": dict(self.architectures),
            "cpuBaselines": list(self.cpu_baselines),
        }


@dataclasses.dataclass(frozen=True)
class ConsumedIndexSpec:
    id: str
    index: str
    serves: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"id": self.id, "index": self.index}
        if self.serves:
            out["serves"] = list(self.serves)
        return out


@dataclasses.dataclass(frozen=True)
class DriftSpec:
    mode: str
    build_order: str = ""
    report_json: str = ""
    compare_to: str = ""

    def as_dict(self) -> dict[str, str]:
        out: dict[str, str] = {"mode": self.mode}
        if self.build_order:
            out["build_order"] = self.build_order
        if self.compare_to:
            out["compare_to"] = self.compare_to
        if self.report_json:
            out["report_json"] = self.report_json
        return out


@dataclasses.dataclass(frozen=True)
class GapMeasurementSpec:
    roots_manifest: str = ""
    target_index: str = ""
    reference_index: str = ""
    source_reference_index: str = ""
    drift: DriftSpec | None = None
    consumed_indexes: tuple[ConsumedIndexSpec, ...] = ()

    def target_index_for(self, arch: str) -> str:
        return self.target_index.replace("$arch", arch).replace("$basearch", arch)

    def consumed_index(self, index_id: str) -> ConsumedIndexSpec | None:
        for entry in self.consumed_indexes:
            if entry.id == index_id:
                return entry
        return None

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {}
        if self.roots_manifest:
            out["roots_manifest"] = self.roots_manifest
        if self.target_index:
            out["target_index"] = self.target_index
        if self.reference_index:
            out["reference_index"] = self.reference_index
        if self.source_reference_index:
            out["source_reference_index"] = self.source_reference_index
        if self.drift is not None:
            out["drift"] = self.drift.as_dict()
        if self.consumed_indexes:
            out["consumed_indexes"] = [item.as_dict() for item in self.consumed_indexes]
        return out


def _urls_for_map(index_map: dict[str, tuple[str, ...]], arch: str) -> list[str]:
    if arch in index_map:
        return list(index_map[arch])
    if "" in index_map and not arch:
        return list(index_map[""])
    if "" in index_map and len(index_map) == 1:
        return list(index_map[""])
    return []


def _context_source(
    probe_image: str,
    probe_images: dict[str, str],
    platforms: dict[str, str],
    cpu_baselines: dict[str, str],
    fmt: str,
) -> dict[str, Any]:
    raw: dict[str, Any] = {"format": fmt}
    if probe_image:
        raw["probe_image"] = probe_image
    if probe_images:
        raw["probe_images"] = dict(probe_images)
    if platforms:
        raw["platforms"] = dict(platforms)
    if cpu_baselines:
        raw["cpu_baselines"] = dict(cpu_baselines)
    return raw


@dataclasses.dataclass(frozen=True)
class BuildView:
    """Target contract fields relevant to building and action-cache identity."""

    target_id: str
    format: str
    architectures: tuple[str, ...]
    repository: str
    buildroot: str
    suites: tuple[str, ...]
    probe_image: str
    probe_images: dict[str, str]
    platforms: dict[str, str]
    cpu_baselines: dict[str, str]
    build_repositories: tuple[Any, ...]
    published_index: dict[str, tuple[str, ...]]
    _cache_raw: dict[str, Any] = dataclasses.field(repr=False, compare=False)

    def urls_for(self, arch: str) -> list[str]:
        return _urls_for_map(self.published_index, arch)

    def context_for(self, arch: str) -> dict[str, str]:
        return _platform_build_context(
            _context_source(
                self.probe_image,
                self.probe_images,
                self.platforms,
                self.cpu_baselines,
                self.format,
            ),
            arch,
        )

    def cache_payload(self) -> dict[str, Any]:
        """Return the build-relevant target dict for action-cache hashing and planner diffing."""
        return build_view(copy.deepcopy(self._cache_raw))

    def as_dict(self) -> dict[str, Any]:
        return {
            "target_id": self.target_id,
            "format": self.format,
            "architectures": list(self.architectures),
            "repository": self.repository,
            "buildroot": self.buildroot,
            "suites": list(self.suites),
            "probe_image": self.probe_image,
            "probe_images": dict(self.probe_images),
            "platforms": dict(self.platforms),
            "cpu_baselines": dict(self.cpu_baselines),
            "build_repositories": list(self.build_repositories),
            "published_index": {k: list(v) for k, v in self.published_index.items()},
        }


@dataclasses.dataclass(frozen=True)
class PublicationView:
    """Target contract fields relevant to publishing and promotion."""

    target_id: str
    format: str
    architectures: tuple[str, ...]
    r2_path: str
    r2_path_aarch64: str
    published_index: dict[str, tuple[str, ...]]
    published_index_pending: tuple[str, ...]
    probe_image: str
    probe_images: dict[str, str]
    platforms: dict[str, str]
    cpu_baselines: dict[str, str]

    def urls_for(self, arch: str) -> list[str]:
        return _urls_for_map(self.published_index, arch)

    def context_for(self, arch: str) -> dict[str, str]:
        return _platform_build_context(
            _context_source(
                self.probe_image,
                self.probe_images,
                self.platforms,
                self.cpu_baselines,
                self.format,
            ),
            arch,
        )

    def destination_for(self, arch: str) -> str:
        if arch == "aarch64" and self.r2_path_aarch64:
            return self.r2_path_aarch64
        return self.r2_path.replace("{arch}", arch)

    def as_dict(self) -> dict[str, Any]:
        return {
            "target_id": self.target_id,
            "format": self.format,
            "architectures": list(self.architectures),
            "r2_path": self.r2_path,
            "r2_path_aarch64": self.r2_path_aarch64,
            "published_index": {k: list(v) for k, v in self.published_index.items()},
            "published_index_pending": list(self.published_index_pending),
            "probe_image": self.probe_image,
            "probe_images": dict(self.probe_images),
            "platforms": dict(self.platforms),
            "cpu_baselines": dict(self.cpu_baselines),
        }


@dataclasses.dataclass(frozen=True)
class VerificationView:
    """Target contract fields relevant to installability and closure verification."""

    target_id: str
    format: str
    architectures: tuple[str, ...]
    system_repositories: tuple[str, ...]
    build_repositories: tuple[Any, ...]
    published_index: dict[str, tuple[str, ...]]
    probe_image: str
    probe_images: dict[str, str]
    platforms: dict[str, str]
    cpu_baselines: dict[str, str]
    target_index: str
    consumed_indexes: tuple[ConsumedIndexSpec, ...]

    def urls_for(self, arch: str) -> list[str]:
        return _urls_for_map(self.published_index, arch)

    def context_for(self, arch: str) -> dict[str, str]:
        return _platform_build_context(
            _context_source(
                self.probe_image,
                self.probe_images,
                self.platforms,
                self.cpu_baselines,
                self.format,
            ),
            arch,
        )

    def target_index_for(self, arch: str) -> str:
        return self.target_index.replace("$arch", arch).replace("$basearch", arch)

    def consumed_index(self, index_id: str) -> ConsumedIndexSpec | None:
        for entry in self.consumed_indexes:
            if entry.id == index_id:
                return entry
        return None

    def as_dict(self) -> dict[str, Any]:
        return {
            "target_id": self.target_id,
            "format": self.format,
            "architectures": list(self.architectures),
            "system_repositories": list(self.system_repositories),
            "build_repositories": list(self.build_repositories),
            "published_index": {k: list(v) for k, v in self.published_index.items()},
            "probe_image": self.probe_image,
            "probe_images": dict(self.probe_images),
            "platforms": dict(self.platforms),
            "cpu_baselines": dict(self.cpu_baselines),
            "target_index": self.target_index,
            "consumed_indexes": [item.as_dict() for item in self.consumed_indexes],
        }


@dataclasses.dataclass(frozen=True)
class ReportingView:
    """Target contract fields relevant to status, gap measurement, and drift."""

    target_id: str
    status: str
    format: str
    repository: str
    architectures: tuple[str, ...]
    buildroot: str
    published_index: dict[str, tuple[str, ...]]
    published_index_pending: tuple[str, ...]
    gap_measurement: GapMeasurementSpec | None

    def urls_for(self, arch: str) -> list[str]:
        return _urls_for_map(self.published_index, arch)

    def as_dict(self) -> dict[str, Any]:
        return {
            "target_id": self.target_id,
            "status": self.status,
            "format": self.format,
            "repository": self.repository,
            "architectures": list(self.architectures),
            "buildroot": self.buildroot,
            "published_index": {k: list(v) for k, v in self.published_index.items()},
            "published_index_pending": list(self.published_index_pending),
            "gap_measurement": (
                self.gap_measurement.as_dict() if self.gap_measurement is not None else None
            ),
        }


@dataclasses.dataclass(frozen=True)
class TargetContract:
    """One validated target entry with explicit audience views."""

    target_id: str
    schema_version: int
    build: BuildView
    publication: PublicationView
    verification: VerificationView
    reporting: ReportingView
    _raw: dict[str, Any] = dataclasses.field(repr=False, compare=False)

    def view(
        self, name: str
    ) -> BuildView | PublicationView | VerificationView | ReportingView:
        if name == "build":
            return self.build
        if name == "publication":
            return self.publication
        if name == "verification":
            return self.verification
        if name == "reporting":
            return self.reporting
        raise ContractError(f"unknown view {name!r}; expected one of {sorted(VIEWS)}")

    def as_dict(self) -> dict[str, Any]:
        return copy.deepcopy(self._raw)


@dataclasses.dataclass(frozen=True)
class FactoryContract:
    """Validated, version-aware representation of ``manifests/package-factory.yaml``."""

    schema_version: int
    upstreams: tuple[UpstreamSpec, ...]
    consumer_adapters: dict[str, ConsumerAdapterSpec]
    targets: dict[str, TargetContract]
    dependency_catalog: dict[str, dict[str, tuple[str, ...]]]
    _raw: dict[str, Any] = dataclasses.field(repr=False, compare=False)

    def target(self, target_id: str) -> TargetContract:
        contract = self.targets.get(target_id)
        if contract is None:
            raise ContractError(
                f"unknown target {target_id!r}; the contract declares {sorted(self.targets)}"
            )
        return contract

    def require_target(
        self, target_id: str, *, expected_format: str | None = None
    ) -> TargetContract:
        contract = self.target(target_id)
        if expected_format is not None and contract.build.format != expected_format:
            raise ContractError(
                f"target {target_id} is format {contract.build.format!r}, not {expected_format}"
            )
        return contract

    def capability(self, name: str, target_id: str) -> tuple[str, ...]:
        targets_map = self.dependency_catalog.get(name)
        if not targets_map or target_id not in targets_map:
            raise ContractError(
                f"dependency capability {name} has no mapping for {target_id}"
            )
        return targets_map[target_id]

    def as_dict(self) -> dict[str, Any]:
        return copy.deepcopy(self._raw)


def _parse_gap_measurement(raw: Any, target_id: str) -> GapMeasurementSpec | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ContractError(f"{target_id}: gap_measurement must be a mapping")
    unknown = sorted(set(raw) - GAP_MEASUREMENT_FIELDS)
    if unknown:
        raise ContractError(f"{target_id}: unknown gap_measurement fields: {unknown}")

    drift_spec: DriftSpec | None = None
    if "drift" in raw and raw["drift"] is not None:
        drift_raw = raw["drift"]
        if not isinstance(drift_raw, dict):
            raise ContractError(f"{target_id}: gap_measurement.drift must be a mapping")
        unknown_drift = sorted(set(drift_raw) - DRIFT_FIELDS)
        if unknown_drift:
            raise ContractError(
                f"{target_id}: unknown gap_measurement.drift fields: {unknown_drift}"
            )
        drift_spec = DriftSpec(
            mode=str(drift_raw.get("mode") or ""),
            build_order=str(drift_raw.get("build_order") or ""),
            report_json=str(drift_raw.get("report_json") or ""),
            compare_to=str(drift_raw.get("compare_to") or ""),
        )

    consumed: list[ConsumedIndexSpec] = []
    if "consumed_indexes" in raw and raw["consumed_indexes"] is not None:
        items = raw["consumed_indexes"]
        if not isinstance(items, list):
            raise ContractError(
                f"{target_id}: gap_measurement.consumed_indexes must be a list"
            )
        for idx, item in enumerate(items):
            if not isinstance(item, dict):
                raise ContractError(
                    f"{target_id}: consumed_indexes[{idx}] must be a mapping"
                )
            unknown_item = sorted(set(item) - CONSUMED_INDEX_FIELDS)
            if unknown_item:
                raise ContractError(
                    f"{target_id}: unknown consumed_indexes[{idx}] fields: {unknown_item}"
                )
            cid = item.get("id")
            cindex = item.get("index")
            if not isinstance(cid, str) or not cid:
                raise ContractError(
                    f"{target_id}: consumed_indexes[{idx}].id must be a non-empty string"
                )
            if not isinstance(cindex, str) or not cindex:
                raise ContractError(
                    f"{target_id}: consumed_indexes[{idx}].index must be a non-empty string"
                )
            serves = _string_list(
                item.get("serves"), f"{target_id}.consumed_indexes[{idx}].serves"
            )
            consumed.append(ConsumedIndexSpec(id=cid, index=cindex, serves=serves))

    return GapMeasurementSpec(
        roots_manifest=str(raw.get("roots_manifest") or ""),
        target_index=str(raw.get("target_index") or ""),
        reference_index=str(raw.get("reference_index") or ""),
        source_reference_index=str(raw.get("source_reference_index") or ""),
        drift=drift_spec,
        consumed_indexes=tuple(consumed),
    )


def _parse_upstreams(raw: Any, source: str, *, strict: bool) -> tuple[UpstreamSpec, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise ContractError(f"{source}: upstreams must be a list")
    specs: list[UpstreamSpec] = []
    seen_ids: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            raise ContractError(f"{source}: upstream entries must be mappings")
        uid = str(item.get("id") or "")
        url = str(item.get("url") or "")
        review = str(item.get("license_review") or "")
        if strict:
            if not uid or uid in seen_ids:
                raise ContractError(f"{source}: invalid or duplicate upstream id: {uid!r}")
            if not url.startswith("https://"):
                raise ContractError(f"{source}: {uid}: URL must use HTTPS")
            if review != "required":
                raise ContractError(f"{source}: {uid}: license_review must be required")
        seen_ids.add(uid)
        specs.append(UpstreamSpec(id=uid, url=url, license_review=review))
    return tuple(specs)


def _parse_consumer_adapters(
    raw: Any, source: str
) -> dict[str, ConsumerAdapterSpec]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ContractError(f"{source}: consumer_adapters must be a mapping")
    adapters: dict[str, ConsumerAdapterSpec] = {}
    for variant, entry in raw.items():
        if not isinstance(variant, str) or not variant or not isinstance(entry, dict):
            raise ContractError(f"{source}: invalid consumer adapter {variant!r}")
        adapters[variant] = ConsumerAdapterSpec(
            variant=variant,
            target=str(entry.get("target") or ""),
            manager=str(entry.get("manager") or ""),
            architectures=_string_map(
                entry.get("architectures"),
                f"{source}: consumer_adapters.{variant}.architectures",
            ),
            cpu_baselines=_string_list(
                entry.get("cpuBaselines"),
                f"{source}: consumer_adapters.{variant}.cpuBaselines",
            ),
        )
    return adapters


def _parse_dependency_catalog(
    raw: Any, source: str
) -> dict[str, dict[str, tuple[str, ...]]]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ContractError(f"{source}: dependency_catalog must be a mapping")
    catalog: dict[str, dict[str, tuple[str, ...]]] = {}
    for capability, mapping in raw.items():
        if not isinstance(capability, str) or not capability or not isinstance(mapping, dict):
            raise ContractError(
                f"{source}: dependency_catalog.{capability!r} must be a mapping"
            )
        target_map: dict[str, tuple[str, ...]] = {}
        for target_id, pkgs in mapping.items():
            target_map[str(target_id)] = _string_list(
                pkgs, f"{source}: dependency_catalog.{capability}.{target_id}"
            )
        catalog[capability] = target_map
    return catalog


def _parse_target(
    target_id: str,
    spec: dict[str, Any],
    schema_version: int,
    *,
    strict: bool,
) -> TargetContract:
    unknown = sorted(set(spec) - set(TARGET_FIELDS))
    if unknown:
        raise ContractError(f"{target_id}: unknown target contract fields: {unknown}")

    fmt = str(spec.get("format") or "")
    arches = _string_list(spec.get("architectures"), f"{target_id}.architectures")
    if len(arches) != len(set(arches)):
        raise ContractError(f"{target_id}: duplicate architectures declared: {list(arches)}")
    repository = str(spec.get("repository") or "")
    buildroot = str(spec.get("buildroot") or "")
    suites = _string_list(spec.get("suites"), f"{target_id}.suites")
    probe_image = str(spec.get("probe_image") or "") if spec.get("probe_image") is not None else ""
    probe_images = _string_map(spec.get("probe_images"), f"{target_id}.probe_images")
    platforms = _string_map(spec.get("platforms"), f"{target_id}.platforms")
    cpu_baselines = _string_map(spec.get("cpu_baselines"), f"{target_id}.cpu_baselines")
    raw_build_repos = spec.get("build_repositories")
    if raw_build_repos is None:
        build_repos: tuple[Any, ...] = ()
    elif not isinstance(raw_build_repos, list):
        raise ContractError(f"{target_id}.build_repositories must be a list")
    elif strict and any(not isinstance(item, str) or not item for item in raw_build_repos):
        raise ContractError(
            f"{target_id}.build_repositories must be a list of non-empty strings"
        )
    else:
        build_repos = tuple(raw_build_repos)
    system_repos = _string_list(
        spec.get("system_repositories"), f"{target_id}.system_repositories"
    )
    r2_path = str(spec.get("r2_path") or "")
    r2_path_aarch64 = str(spec.get("r2_path_aarch64") or "")
    published_index = _normalise_published_index_map(spec.get("published_index"), target_id)
    published_index_pending = _string_list(
        spec.get("published_index_pending"), f"{target_id}.published_index_pending"
    )
    status = str(spec.get("status") or "")
    gap = _parse_gap_measurement(spec.get("gap_measurement"), target_id)

    if strict:
        if status not in ALLOWED_STATUSES:
            raise ContractError(f"{target_id}: status must be supported or scaffold")
        for required_name, value in (
            ("format", fmt),
            ("architectures", arches),
            ("r2_path", r2_path),
            ("repository", repository),
        ):
            if not value:
                raise ContractError(f"{target_id}: {required_name} is required")
        if fmt not in ALLOWED_FORMATS:
            raise ContractError(f"{target_id}: unsupported format {fmt!r}")
        if not r2_path.startswith(ALLOWED_R2_PREFIXES):
            raise ContractError(f"{target_id}: r2_path has an unsupported namespace")
        if not all(arch in ALLOWED_ARCHITECTURES for arch in arches):
            raise ContractError(f"{target_id}: unsupported architecture")
        for arch in arches:
            try:
                ctx = _platform_build_context(spec, arch)
            except ValueError as exc:
                raise ContractError(f"{target_id}: {exc}") from exc
            if "/" not in ctx["image"]:
                raise ContractError(
                    f"{target_id}: probe image must be a fully-qualified container image"
                )

    build_published_index = (
        {} if fmt in FORMAT_INERT_KEYS and "published_index" in FORMAT_INERT_KEYS[fmt]
        else dict(published_index)
    )
    build = BuildView(
        target_id=target_id,
        format=fmt,
        architectures=arches,
        repository=repository,
        buildroot=buildroot,
        suites=suites,
        probe_image=probe_image,
        probe_images=probe_images,
        platforms=platforms,
        cpu_baselines=cpu_baselines,
        build_repositories=build_repos,
        published_index=build_published_index,
        _cache_raw=copy.deepcopy(spec),
    )
    publication = PublicationView(
        target_id=target_id,
        format=fmt,
        architectures=arches,
        r2_path=r2_path,
        r2_path_aarch64=r2_path_aarch64,
        published_index=dict(published_index),
        published_index_pending=published_index_pending,
        probe_image=probe_image,
        probe_images=probe_images,
        platforms=platforms,
        cpu_baselines=cpu_baselines,
    )
    verification = VerificationView(
        target_id=target_id,
        format=fmt,
        architectures=arches,
        system_repositories=system_repos,
        build_repositories=build_repos,
        published_index=dict(published_index),
        probe_image=probe_image,
        probe_images=probe_images,
        platforms=platforms,
        cpu_baselines=cpu_baselines,
        target_index=gap.target_index if gap is not None else "",
        consumed_indexes=gap.consumed_indexes if gap is not None else (),
    )
    reporting = ReportingView(
        target_id=target_id,
        status=status,
        format=fmt,
        repository=repository,
        architectures=arches,
        buildroot=buildroot,
        published_index=dict(published_index),
        published_index_pending=published_index_pending,
        gap_measurement=gap,
    )
    return TargetContract(
        target_id=target_id,
        schema_version=schema_version,
        build=build,
        publication=publication,
        verification=verification,
        reporting=reporting,
        _raw=copy.deepcopy(spec),
    )


def parse_contract(
    data: Any,
    *,
    source: str = "<contract>",
    require_schema: bool = False,
    strict: bool = False,
    allow_unknown_schema: bool = False,
) -> FactoryContract:
    """Validate a parsed YAML mapping and return a typed ``FactoryContract``."""
    if not isinstance(data, dict):
        raise ContractError(f"{source}: expected a YAML mapping")

    if "schema" in data:
        schema = data["schema"]
        if type(schema) is not int or (
            not allow_unknown_schema and schema not in SUPPORTED_SCHEMA_VERSIONS
        ):
            raise ContractError(
                f"{source}: unsupported schema version {schema!r}; "
                f"supported: {sorted(SUPPORTED_SCHEMA_VERSIONS)}"
            )
        schema_version = schema
    elif require_schema:
        raise ContractError(
            f"{source}: schema must be {CURRENT_SCHEMA_VERSION}"
        )
    else:
        schema_version = CURRENT_SCHEMA_VERSION

    unknown_top = sorted(set(data) - set(TOP_LEVEL_FIELDS))
    if unknown_top:
        raise ContractError(f"{source}: unknown top-level contract fields: {unknown_top}")

    raw_targets = data.get("targets")
    if not isinstance(raw_targets, dict) or not raw_targets:
        raise ContractError(f"{source}: targets must be a non-empty mapping")
    malformed = sorted(
        name for name, spec in raw_targets.items() if not isinstance(spec, dict)
    )
    if malformed:
        raise ContractError(f"{source}: target entries must be mappings: {malformed}")

    upstreams = _parse_upstreams(data.get("upstreams"), source, strict=strict)
    adapters = _parse_consumer_adapters(data.get("consumer_adapters"), source)
    catalog = _parse_dependency_catalog(data.get("dependency_catalog"), source)
    targets = {
        str(name): _parse_target(str(name), spec, schema_version, strict=strict)
        for name, spec in raw_targets.items()
    }
    return FactoryContract(
        schema_version=schema_version,
        upstreams=upstreams,
        consumer_adapters=adapters,
        targets=targets,
        dependency_catalog=catalog,
        _raw=copy.deepcopy(data),
    )


def load_contract_text(
    text: str,
    *,
    source: str = "<contract>",
    require_schema: bool = False,
    strict: bool = False,
    allow_unknown_schema: bool = False,
) -> FactoryContract:
    """Parse YAML text inside the contract boundary and return a ``FactoryContract``."""
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as error:
        raise ContractError(f"cannot load {source}: {error}") from error
    return parse_contract(
        data,
        source=source,
        require_schema=require_schema,
        strict=strict,
        allow_unknown_schema=allow_unknown_schema,
    )


def load_contract(
    path: pathlib.Path = FACTORY,
    *,
    require_schema: bool = False,
    strict: bool = False,
    allow_unknown_schema: bool = False,
) -> FactoryContract:
    """Load and validate ``manifests/package-factory.yaml`` through one typed boundary."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as error:
        raise ContractError(f"cannot load {path}: {error}") from error
    return load_contract_text(
        text,
        source=str(path),
        require_schema=require_schema,
        strict=strict,
        allow_unknown_schema=allow_unknown_schema,
    )


def load_factory(path: pathlib.Path = FACTORY) -> dict[str, Any]:
    """Load the validated factory document as a raw mapping."""
    return load_contract(path).as_dict()


def load_targets(path: pathlib.Path = FACTORY) -> dict[str, dict[str, Any]]:
    """Return the validated target mapping through the shared structural boundary."""
    return load_contract(path).as_dict()["targets"]


def recipe_architectures(
    recipe: dict[str, Any],
    target_id: str,
    target_data: dict[str, Any] | TargetContract | BuildView | PublicationView | VerificationView | ReportingView,
) -> list[str]:
    """Resolve optional per-target recipe admission, preserving declared order.

    Omitted targets inherit the factory's full architecture list. A recipe may
    narrow that list, but cannot introduce a target or architecture.
    """
    overrides = recipe.get("architectures", {})
    if not isinstance(overrides, dict):
        raise ContractError("recipe architectures must be a mapping")
    targets = recipe.get("targets") or []
    for name, values in overrides.items():
        if name not in targets:
            raise ContractError(f"recipe architectures target {name!r} is not in recipe targets")
        if (
            not isinstance(values, list)
            or not values
            or any(not isinstance(value, str) or not value for value in values)
        ):
            raise ContractError(
                f"recipe architectures for {name} must be a non-empty list of strings"
            )
        if len(values) != len(set(values)):
            raise ContractError(f"recipe architectures for {name} must be unique")
    if isinstance(target_data, TargetContract):
        declared = list(target_data.build.architectures)
    elif isinstance(
        target_data, (BuildView, PublicationView, VerificationView, ReportingView)
    ):
        declared = list(target_data.architectures)
    else:
        declared = list(target_data.get("architectures") or [])
    selected = overrides.get(target_id, declared)
    unsupported = sorted(set(selected) - set(declared))
    if unsupported:
        raise ContractError(
            f"recipe architectures for {target_id} include unsupported arch(es) "
            f"{unsupported}; target declares {declared}"
        )
    return list(selected)


def inert_keys(spec: Any) -> frozenset[str]:
    """Fields of this target contract that cannot change a build's output."""
    if not isinstance(spec, dict):
        return BUILD_INERT_KEYS
    return BUILD_INERT_KEYS | FORMAT_INERT_KEYS.get(spec.get("format"), frozenset())


def build_view(spec: Any) -> Any:
    """The target contract as a build sees it, with inert fields removed.

    Non-mappings pass through: a malformed contract must reach the caller
    that validates it, not be silently normalised into an empty dict here.
    """
    if isinstance(spec, TargetContract):
        return spec.build.cache_payload()
    if isinstance(spec, BuildView):
        return spec.cache_payload()
    if not isinstance(spec, dict):
        return spec
    drop = inert_keys(spec)
    return {key: value for key, value in spec.items() if key not in drop}


def tideforge_cell_id(package: str, target: str, architecture: str) -> str:
    """The identity a tideforge cell works under."""
    return f"tideforge-{package}-{target}-{architecture}"


def consumer_binding_inputs(
    bindings: Any,
    factory: dict[str, Any] | FactoryContract,
    target_id: str,
    architecture: str,
) -> list[dict]:
    """Pin this cell's consumers without importing another target's inputs."""
    factory_dict = factory.as_dict() if isinstance(factory, FactoryContract) else factory
    digest = re.compile(r"sha256:[0-9a-f]{64}\Z")
    fields = {
        "target",
        "sourceRevision",
        "contractDigest",
        "baseDigest",
        "baseReference",
        "approvedSources",
    }
    target_fields = {"variant", "flavor", "platform", "cpuBaseline", "hardwareScope"}
    if not isinstance(bindings, list):
        raise ValueError("consumer bindings must be an array")
    seen = set()
    for binding in bindings:
        if not isinstance(binding, dict) or set(binding) != fields:
            raise ValueError("invalid consumer binding shape")
        target = binding["target"]
        if not isinstance(target, dict) or set(target) != target_fields:
            raise ValueError("invalid consumer binding target")
        if any(not isinstance(value, str) or not value for value in target.values()):
            raise ValueError("consumer binding target fields must be strings")
        identifier = r"[a-z0-9][a-z0-9._-]*"
        if any(not re.fullmatch(identifier, target[field]) for field in ("variant", "flavor")):
            raise ValueError("invalid consumer target identifier")
        tokens = target["flavor"].split("-")
        scope = (
            "apple-silicon" if "asahi" in tokens else "apple-t2" if "t2" in tokens else "generic"
        )
        platform = target["platform"]
        baseline = (
            "armv8-a"
            if platform == "linux/arm64"
            else "x86-64-v2"
            if platform == "linux/amd64/v2"
            else "x86-64-v3"
            if target["variant"] in {"skipjack", "wahoo"}
            else "x86-64"
        )
        if (
            platform not in {"linux/amd64", "linux/amd64/v2", "linux/arm64"}
            or target["hardwareScope"] != scope
            or target["cpuBaseline"] != baseline
            or ("asahi" in tokens and "t2" in tokens)
            or (scope == "apple-silicon" and platform != "linux/arm64")
            or (scope == "apple-t2" and platform != "linux/arm64")
            or (platform == "linux/amd64/v2" and target["variant"] not in {"albacore", "yellowfin"})
            or (platform == "linux/amd64" and target["variant"] in {"albacore", "yellowfin"})
        ):
            raise ValueError("inconsistent consumer hardware or CPU identity")
        if not isinstance(binding["sourceRevision"], str) or not re.fullmatch(
            r"[0-9a-f]{40}", binding["sourceRevision"]
        ):
            raise ValueError("consumer binding revision must be immutable")
        if any(
            not isinstance(binding[field], str) or not digest.fullmatch(binding[field])
            for field in ("contractDigest", "baseDigest")
        ):
            raise ValueError("consumer binding digests must be immutable")
        if (
            not isinstance(binding["baseReference"], str)
            or binding["baseReference"].rsplit("@", 1)[-1] != binding["baseDigest"]
        ):
            raise ValueError("consumer binding base reference disagrees")
        if not isinstance(binding["approvedSources"], list):
            raise ValueError("consumer binding sources must be an array")
        if not re.fullmatch(
            r"[a-z0-9.-]+(?::[0-9]+)?/[a-z0-9._/-]+@sha256:[0-9a-f]{64}",
            binding["baseReference"],
        ):
            raise ValueError("invalid immutable base reference")
        for source in binding["approvedSources"]:
            if (
                not isinstance(source, dict)
                or not {"id", "url", "signingIdentity"} <= set(source)
                or set(source) - {"id", "url", "signingIdentity", "snapshotDigest"}
                or not isinstance(source["id"], str)
                or not re.fullmatch(identifier, source["id"])
                or not isinstance(source["url"], str)
                or not re.fullmatch(r"https://[^\s@]+", source["url"])
                or not isinstance(source["signingIdentity"], str)
                or not source["signingIdentity"]
                or (
                    "snapshotDigest" in source
                    and (
                        not isinstance(source["snapshotDigest"], str)
                        or not digest.fullmatch(source["snapshotDigest"])
                    )
                )
            ):
                raise ValueError("invalid approved source snapshot")
        adapter = factory_dict.get("consumer_adapters", {}).get(target["variant"], {})
        if (
            adapter.get("target") != target_id
            or adapter.get("architectures", {}).get(target["platform"]) != architecture
            or target["cpuBaseline"] not in adapter.get("cpuBaselines", [])
        ):
            raise ValueError("consumer binding belongs to another factory target or baseline")
        identity = tuple(target[field] for field in ("variant", "flavor", "platform"))
        if identity in seen:
            raise ValueError("duplicate consumer binding")
        seen.add(identity)
    return sorted(bindings, key=lambda item: json.dumps(item, sort_keys=True))


def _print_value(value: Any, *, as_json: bool, join: bool) -> None:
    if as_json:
        print(json.dumps(value, sort_keys=True))
    elif join and isinstance(value, (list, tuple)):
        print(" ".join(str(item) for item in value))
    elif isinstance(value, (list, tuple)):
        for item in value:
            print(item)
    elif isinstance(value, dict):
        print(json.dumps(value, sort_keys=True))
    elif value is None:
        print("")
    else:
        print(value)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Version-aware target-contract validator and JSON/CLI adapter"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_val = sub.add_parser("validate", help="validate the factory contract")
    p_val.add_argument("--manifest", type=pathlib.Path, default=FACTORY)
    p_val.add_argument("--strict", action="store_true")
    p_val.add_argument("--json", action="store_true")

    p_view = sub.add_parser("view", help="emit one audience view as JSON")
    p_view.add_argument("target", nargs="?")
    p_view.add_argument("view", choices=sorted(VIEWS))
    p_view.add_argument("--all", action="store_true", dest="all_targets")
    p_view.add_argument("--manifest", type=pathlib.Path, default=FACTORY)
    p_view.add_argument("--json", action="store_true")

    p_ctx = sub.add_parser("build-context", help="resolve target/arch container context")
    p_ctx.add_argument("target")
    p_ctx.add_argument("arch")
    p_ctx.add_argument("--manifest", type=pathlib.Path, default=FACTORY)
    p_ctx.add_argument("--field", choices=("image", "platform", "cpu_baseline"))
    p_ctx.add_argument("--json", action="store_true")

    p_field = sub.add_parser("field", help="read one field from a specific view")
    p_field.add_argument("target")
    p_field.add_argument("view", choices=sorted(VIEWS))
    p_field.add_argument("field")
    p_field.add_argument("--manifest", type=pathlib.Path, default=FACTORY)
    p_field.add_argument("--join", action="store_true")
    p_field.add_argument("--json", action="store_true")
    p_field.add_argument("--allow-missing", action="store_true")

    p_consumed = sub.add_parser(
        "consumed-index", help="resolve a target's pinned consumed index ref"
    )
    p_consumed.add_argument("target")
    p_consumed.add_argument("index_id")
    p_consumed.add_argument("--manifest", type=pathlib.Path, default=FACTORY)
    p_consumed.add_argument("--json", action="store_true")

    args = parser.parse_args(argv)
    try:
        if args.command == "validate":
            contract = load_contract(
                args.manifest,
                require_schema=args.strict,
                strict=args.strict,
            )
            payload = {
                "schema": contract.schema_version,
                "targets": sorted(contract.targets),
                "valid": True,
            }
            if args.json:
                print(json.dumps(payload, sort_keys=True))
            else:
                print(
                    f"Contract valid (schema={contract.schema_version}, "
                    f"targets={len(contract.targets)})"
                )
            return 0

        contract = load_contract(args.manifest)

        if args.command == "view":
            if args.all_targets:
                if args.target is not None:
                    raise ContractError("cannot combine --all with a target name")
                out = {
                    name: target.view(args.view).as_dict()
                    for name, target in sorted(contract.targets.items())
                }
                print(json.dumps(out, sort_keys=True))
                return 0
            if not args.target:
                raise ContractError("target name or --all is required")
            print(json.dumps(contract.target(args.target).view(args.view).as_dict(), sort_keys=True))
            return 0

        if args.command == "build-context":
            ctx = contract.target(args.target).build.context_for(args.arch)
            if args.field:
                if args.field not in ctx:
                    raise ContractError(
                        f"{args.target}/{args.arch}: build context has no {args.field!r}"
                    )
                print(ctx[args.field])
            else:
                print(json.dumps(ctx, sort_keys=True))
            return 0

        if args.command == "field":
            if args.field not in view_fields(args.view) and args.field not in {
                "target_index",
                "consumed_indexes",
            }:
                raise ContractError(
                    f"field {args.field!r} is not owned or exposed by {args.view} view"
                )
            if args.allow_missing and (
                not args.target or args.target not in contract.targets
            ):
                _print_value([], as_json=args.json, join=args.join)
                return 0
            view_obj = contract.target(args.target).view(args.view)
            value = view_obj.as_dict().get(args.field)
            _print_value(value, as_json=args.json, join=args.join)
            return 0

        if args.command == "consumed-index":
            entry = contract.target(args.target).verification.consumed_index(args.index_id)
            if entry is None:
                raise ContractError(
                    f"{args.target}: no consumed_indexes entry with id {args.index_id!r}"
                )
            if args.json:
                print(json.dumps(entry.as_dict(), sort_keys=True))
            else:
                print(entry.index)
            return 0
    except (ContractError, ValueError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
