"""Contract boundary tests for ``scripts/factory_contract.py`` (#714).

Verifies:
  1. Every declared top-level, target-level, and nested ``gap_measurement`` field
     in ``manifests/package-factory.yaml`` has explicit view ownership.
  2. Each typed view exposes the fields it owns/exposes and excludes fields
     outside its boundary, and ``BUILD_INERT_KEYS`` matches ``TARGET_FIELDS``.
  3. Unknown schema versions (``2``, ``0``, ``"1"``, ``True``, ``None``) and
     undeclared fields are rejected before planning, publishing, validation,
     or verification.
  4. The CLI/JSON adapter works for shell and workflow consumers and enforces
     view boundaries.
  5. No script or workflow outside ``scripts/factory_contract.py`` directly
     deserializes ``manifests/package-factory.yaml``.
"""
from __future__ import annotations

import importlib.util
import json
import pathlib
import re
import subprocess
import sys

import pytest

yaml = pytest.importorskip("yaml")

ROOT = pathlib.Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "manifests" / "package-factory.yaml"
sys.path.insert(0, str(ROOT / "scripts"))
import factory_contract as fc  # noqa: E402


def _load(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _raw_manifest() -> dict:
    return yaml.safe_load(MANIFEST.read_text(encoding="utf-8"))


def _cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "factory_contract.py"), *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


# ------------------------------------------------------- field ownership proof


def test_every_declared_field_in_real_manifest_is_owned_by_a_view():
    raw = _raw_manifest()
    assert set(raw) <= set(fc.TOP_LEVEL_FIELDS), (
        f"undeclared top-level keys: {sorted(set(raw) - set(fc.TOP_LEVEL_FIELDS))}"
    )

    declared_target_fields: set[str] = set()
    for target_id, spec in raw["targets"].items():
        declared_target_fields.update(spec.keys())
        unknown = sorted(set(spec) - set(fc.TARGET_FIELDS))
        assert not unknown, f"{target_id}: undeclared target fields {unknown}"
        gm = spec.get("gap_measurement")
        if gm is not None:
            unknown_gm = sorted(set(gm) - fc.GAP_MEASUREMENT_FIELDS)
            assert not unknown_gm, f"{target_id}: undeclared gap_measurement fields {unknown_gm}"
            if gm.get("drift") is not None:
                unknown_drift = sorted(set(gm["drift"]) - fc.DRIFT_FIELDS)
                assert not unknown_drift, f"{target_id}: undeclared drift fields {unknown_drift}"
            for item in gm.get("consumed_indexes") or []:
                unknown_ci = sorted(set(item) - fc.CONSUMED_INDEX_FIELDS)
                assert not unknown_ci, f"{target_id}: undeclared consumed_indexes fields {unknown_ci}"

    assert declared_target_fields == set(fc.TARGET_FIELDS), (
        f"TARGET_FIELDS mismatch: extra={sorted(set(fc.TARGET_FIELDS) - declared_target_fields)}, "
        f"missing={sorted(declared_target_fields - set(fc.TARGET_FIELDS))}"
    )


@pytest.mark.parametrize("field_name,ownership", sorted(fc.TARGET_FIELDS.items()))
def test_every_target_field_is_exposed_by_exactly_its_declared_views(field_name, ownership):
    contract = fc.load_contract(MANIFEST, require_schema=True, strict=True)
    # Pick a real target that declares this field so we prove real data crosses the boundary.
    sample = next(
        tc for tc in contract.targets.values() if field_name in tc.as_dict()
    )
    for view_name in fc.VIEWS:
        view_dict = sample.view(view_name).as_dict()
        # VerificationView flattens gap_measurement into target_index and consumed_indexes.
        if field_name == "gap_measurement" and view_name == "verification":
            assert "target_index" in view_dict and "consumed_indexes" in view_dict
            continue
        if view_name in ownership.views:
            assert field_name in view_dict, (
                f"{field_name} owned/exposed by {ownership.views}, missing from {view_name}"
            )
        else:
            assert field_name not in view_dict, (
                f"{field_name} must not leak into {view_name} view"
            )
    # Primary owner must always expose it directly (or via flattened verification keys).
    assert ownership.owner in ownership.views
    assert field_name in fc.owned_fields(ownership.owner)


def test_build_inert_keys_are_derived_from_field_ownership_table():
    derived_inert = frozenset(
        name for name, meta in fc.TARGET_FIELDS.items() if meta.cache_live == "never"
    )
    assert fc.BUILD_INERT_KEYS == derived_inert

    contract = fc.load_contract(MANIFEST)
    for target_id, tc in contract.targets.items():
        payload = tc.build.cache_payload()
        raw = tc.as_dict()
        for field_name, meta in fc.TARGET_FIELDS.items():
            if field_name not in raw:
                continue
            if meta.cache_live == "always":
                assert field_name in payload, (target_id, field_name)
            elif meta.cache_live == "never":
                assert field_name not in payload, (target_id, field_name)
            elif meta.cache_live == "format_published_index":
                if tc.build.format in fc.FORMAT_INERT_KEYS:
                    assert field_name not in payload, (target_id, field_name)
                else:
                    assert field_name in payload, (target_id, field_name)


def test_typed_views_cover_all_real_targets():
    contract = fc.load_contract(MANIFEST, require_schema=True, strict=True)
    assert contract.schema_version == 1
    assert len(contract.upstreams) >= 3
    assert "skipjack" in contract.consumer_adapters
    assert "rust" in contract.dependency_catalog

    el10 = contract.target("el10")
    assert el10.build.format == "rpm"
    assert "x86_64" in el10.build.architectures
    assert "https://repo.tunaos.org/repo/10/x86_64/" in el10.build.urls_for("x86_64")
    assert el10.publication.destination_for("aarch64") == "rpm/el10/aarch64"
    assert el10.verification.system_repositories == ("crb", "epel")
    assert el10.reporting.status == "supported"

    hummingbird = contract.target("hummingbird")
    assert hummingbird.publication.destination_for("aarch64") == "hummingbird/20251124-aarch64"
    utah = hummingbird.verification.consumed_index("utah-packages")
    assert utah is not None and utah.index.startswith("oci://")
    assert hummingbird.reporting.gap_measurement is not None
    assert hummingbird.reporting.gap_measurement.drift is not None
    assert hummingbird.reporting.gap_measurement.drift.mode == "propose"

    arch = contract.target("arch")
    assert arch.build.published_index == {}
    assert arch.build.context_for("x86_64")["cpu_baseline"] == "x86-64"


# -------------------------------------------- reject unknown schema & fields


@pytest.mark.parametrize("bad_schema", [2, 0, -1, "1", True, False, None])
def test_unknown_schema_versions_are_rejected_at_boundary(tmp_path, bad_schema):
    manifest = tmp_path / "package-factory.yaml"
    manifest.write_text(
        yaml.safe_dump({
            "schema": bad_schema,
            "targets": {
                "el10": {
                    "status": "supported",
                    "format": "rpm",
                    "architectures": ["x86_64"],
                    "r2_path": "rpm/el10/{arch}",
                    "repository": "rpm-md",
                    "probe_image": "quay.io/centos/centos:stream10",
                }
            },
        }),
        encoding="utf-8",
    )
    with pytest.raises(fc.ContractError, match="unsupported schema version"):
        fc.load_contract(manifest)


def test_unknown_fields_are_rejected_at_boundary(tmp_path):
    manifest = tmp_path / "package-factory.yaml"
    manifest.write_text(
        yaml.safe_dump({
            "schema": 1,
            "targets": {
                "el10": {
                    "format": "rpm",
                    "architectures": ["x86_64"],
                    "undeclared_magic_flag": True,
                }
            },
        }),
        encoding="utf-8",
    )
    with pytest.raises(fc.ContractError, match="unknown target contract fields"):
        fc.load_contract(manifest)

    manifest.write_text(
        yaml.safe_dump({
            "schema": 1,
            "extra_top_section": {},
            "targets": {"el10": {"format": "rpm", "architectures": ["x86_64"]}},
        }),
        encoding="utf-8",
    )
    with pytest.raises(fc.ContractError, match="unknown top-level contract fields"):
        fc.load_contract(manifest)


@pytest.mark.parametrize("bad_schema", [2, "1", True])
def test_unknown_schema_rejected_before_planning_and_publishing(tmp_path, bad_schema):
    (tmp_path / "manifests").mkdir()
    (tmp_path / "packages" / "demo").mkdir(parents=True)
    factory_path = tmp_path / "manifests" / "package-factory.yaml"
    factory_path.write_text(
        yaml.safe_dump({
            "schema": bad_schema,
            "targets": {
                "el10": {
                    "status": "supported",
                    "format": "rpm",
                    "architectures": ["x86_64"],
                    "r2_path": "rpm/el10/{arch}",
                    "repository": "rpm-md",
                    "probe_image": "quay.io/centos/centos:stream10",
                }
            },
        }),
        encoding="utf-8",
    )
    (tmp_path / "packages" / "demo" / "package.yaml").write_text(
        "name: demo\ntargets: [el10]\n", encoding="utf-8"
    )

    planner = _load("plan_package_factory", "plan-package-factory.py")
    with pytest.raises(fc.ContractError, match="unsupported schema version"):
        planner.tideforge_cells(tmp_path)

    publisher = _load("publisher_contract", "publisher_contract.py")
    failures: list[str] = []

    def fail(msg: str) -> None:
        failures.append(msg)
        raise RuntimeError(msg)

    with pytest.raises(RuntimeError, match="unsupported schema version"):
        publisher.target_view("el10", "rpm", fail, factory=factory_path)
    assert failures

    validator_proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "validate-package-factory.py"), str(factory_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert validator_proc.returncode != 0
    assert "unsupported schema version" in validator_proc.stderr

    pubidx_proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "published_index.py"),
         "el10", "x86_64", "--manifest", str(factory_path)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert pubidx_proc.returncode != 0
    assert "unsupported schema version" in pubidx_proc.stderr


# ----------------------------------------------------------- CLI/JSON adapter


def test_cli_validate_and_views():
    res = _cli("validate", "--strict", "--json")
    assert res.returncode == 0, res.stderr
    payload = json.loads(res.stdout)
    assert payload["schema"] == 1
    assert payload["valid"] is True
    assert "el10" in payload["targets"]

    for view_name in sorted(fc.VIEWS):
        view_res = _cli("view", "hummingbird", view_name, "--json")
        assert view_res.returncode == 0, view_res.stderr
        view_data = json.loads(view_res.stdout)
        assert view_data["target_id"] == "hummingbird"

    all_res = _cli("view", "--all", "reporting", "--json")
    assert all_res.returncode == 0, all_res.stderr
    all_data = json.loads(all_res.stdout)
    assert "el10" in all_data and "hummingbird" in all_data


def test_cli_build_context_field_and_consumed_index():
    ctx_res = _cli("build-context", "alma10", "x86_64", "--json")
    assert ctx_res.returncode == 0, ctx_res.stderr
    ctx = json.loads(ctx_res.stdout)
    assert ctx["platform"] == "linux/amd64/v2"
    assert ctx["cpu_baseline"] == "x86-64-v2"
    assert "@sha256:" in ctx["image"]

    img_res = _cli("build-context", "alma10", "x86_64", "--field", "image")
    assert img_res.returncode == 0, img_res.stderr
    assert img_res.stdout.strip() == ctx["image"]

    sys_repos = _cli("field", "el10", "verification", "system_repositories", "--join")
    assert sys_repos.returncode == 0, sys_repos.stderr
    assert sys_repos.stdout.strip() == "crb epel"

    # Enforces view boundary: build view does not own/expose r2_path.
    bad_field = _cli("field", "el10", "build", "r2_path")
    assert bad_field.returncode != 0
    assert "not owned or exposed by build view" in bad_field.stderr

    pin_res = _cli("consumed-index", "hummingbird", "utah-packages")
    assert pin_res.returncode == 0, pin_res.stderr
    assert pin_res.stdout.strip().startswith("oci://ghcr.io/projectbluefin/utah-packages@sha256:")


# ----------------------------------------------------- single schema boundary


def test_no_other_script_or_workflow_deserializes_package_factory_directly():
    yaml_load_pattern = re.compile(
        r"yaml\.safe_load\([^\n]*package-factory\.yaml"
        r"|package-factory\.yaml[^\n]*yaml\.safe_load"
    )
    multi_line_pattern = re.compile(
        r"package-factory\.yaml.{0,200}yaml\.safe_load"
        r"|yaml\.safe_load.{0,200}package-factory\.yaml",
        re.DOTALL,
    )
    offenders: list[str] = []
    for folder in (ROOT / "scripts", ROOT / ".github" / "workflows"):
        for path in sorted(folder.rglob("*")):
            if not path.is_file() or path.suffix not in {".py", ".sh", ".yml", ".yaml"}:
                continue
            if path == ROOT / "scripts" / "factory_contract.py":
                continue
            text = path.read_text(encoding="utf-8")
            if yaml_load_pattern.search(text) or multi_line_pattern.search(text):
                offenders.append(path.relative_to(ROOT).as_posix())
    assert not offenders, (
        f"Consumers bypass factory_contract.py to parse package-factory.yaml: {offenders}"
    )
