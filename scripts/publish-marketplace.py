#!/usr/bin/env python3
# Copyright 2027 The Virgil Language Server Authors.
# SPDX-License-Identifier: Apache-2.0
"""Publish tested release VSIX files to the Visual Studio Marketplace via OIDC.

Consumes the exact VSIX files and SHA256SUMS produced by release.yml, checks
each package's digest, target metadata, bundled server state, and required
documentation, skips targets already published with matching metadata (for
idempotent partial-failure recovery), refuses conflicts without overwriting,
publishes missing targets with `vsce publish --oidc --packagePath`, and
verifies all four Marketplace target listings afterward.

The darwin-arm64-jvm VSIX is never published to the Visual Studio Marketplace,
which has no separate JVM platform target; it stays on GitHub Releases.
"""
import argparse
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
import zipfile

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PUBLISHER = "virgil-language-server"
DEFAULT_NAME = "virgil-lsp-vscode"
DEFAULT_VSCE = ROOT / "clients/vscode/node_modules/.bin/vsce"
MARKETPLACE_TARGETS = ("linux-x64", "darwin-arm64", "darwin-x64", "universal")
REQUIRED_VSIX_DOCS = (
    "extension/readme.md",
    "extension/changelog.md",
    "extension/LICENSE.txt",
    "extension/THIRD_PARTY_NOTICES.md",
    "extension/PRIVACY.md",
)
SHA256_LINE = re.compile(r"^([0-9a-f]{64})  ([^\s/\\][^/\\]*)$")
PLAIN_SEMVER = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")
PRERELEASE_PROP = "Microsoft.VisualStudio.Code.PreRelease"


class PublishError(Exception):
    """Raised when preflight verification, Marketplace state, or publish fails."""


@dataclass(frozen=True)
class PackageInfo:
    target: str
    path: Path
    sha256: str
    publisher: str
    name: str
    version: str
    prerelease: bool


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(1 << 16)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def parse_sha256sums(path: Path) -> dict[str, str]:
    if not path.is_file():
        raise PublishError(f"missing SHA256SUMS file: {path}")
    entries: dict[str, str] = {}
    for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line:
            continue
        match = SHA256_LINE.fullmatch(line)
        if not match:
            raise PublishError(f"{path}:{lineno}: malformed SHA256SUMS entry: {raw!r}")
        digest, filename = match.groups()
        if filename in entries:
            raise PublishError(f"{path}:{lineno}: duplicate SHA256SUMS entry for {filename}")
        entries[filename] = digest
    if not entries:
        raise PublishError(f"{path}: SHA256SUMS is empty")
    return entries


def expected_filename(name: str, version: str, target: str) -> str:
    suffix = "" if target == "universal" else f"-{target}"
    return f"{name}-{version}{suffix}.vsix"


def infer_version(assets_dir: Path, name: str) -> str:
    pattern = re.compile(rf"^{re.escape(name)}-([0-9]+\.[0-9]+\.[0-9]+)\.vsix$")
    matches = sorted(
        m.group(1)
        for p in assets_dir.iterdir()
        if p.is_file() and (m := pattern.fullmatch(p.name))
    )
    if not matches:
        raise PublishError(
            f"cannot infer extension version in {assets_dir}: no universal {name}-<x.y.z>.vsix found"
        )
    if len(matches) > 1:
        raise PublishError(
            f"multiple universal VSIX versions found in {assets_dir}: {', '.join(matches)}; pass --version"
        )
    return matches[0]


def inspect_vsix(
    path: Path,
    expected_target: str,
    expected_publisher: str,
    expected_name: str,
    expected_version: str,
    expected_sha256: str,
    require_docs: bool = True,
) -> PackageInfo:
    if expected_target not in MARKETPLACE_TARGETS:
        raise PublishError(f"unsupported Marketplace target: {expected_target}")
    if not PLAIN_SEMVER.fullmatch(expected_version):
        raise PublishError(
            f"Marketplace extension version must be plain major.minor.patch, got {expected_version!r}"
        )
    if not path.is_file():
        raise PublishError(f"missing VSIX file for {expected_target}: {path}")
    actual_sha256 = sha256_file(path)
    if actual_sha256 != expected_sha256:
        raise PublishError(
            f"{path.name}: SHA-256 mismatch (got {actual_sha256}, SHA256SUMS has {expected_sha256})"
        )
    if not zipfile.is_zipfile(path):
        raise PublishError(f"{path.name}: not a valid zip archive")
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            if "extension/package.json" not in names:
                raise PublishError(f"{path.name}: missing extension/package.json")
            if "extension.vsixmanifest" not in names:
                raise PublishError(f"{path.name}: missing extension.vsixmanifest")
            manifest = json.loads(z.read("extension/package.json").decode("utf-8"))
            xml_root = ET.fromstring(z.read("extension.vsixmanifest"))
            server_target_raw = (
                z.read("extension/server-target.json").decode("utf-8")
                if "extension/server-target.json" in names
                else None
            )
            doc_sizes = {
                doc: z.getinfo(doc).file_size
                for doc in REQUIRED_VSIX_DOCS
                if doc in names
            }
    except (zipfile.BadZipFile, KeyError, ValueError, ET.ParseError, OSError) as exc:
        raise PublishError(f"{path.name}: failed to inspect VSIX: {exc}") from exc

    if manifest.get("publisher") != expected_publisher:
        raise PublishError(
            f"{path.name}: publisher is {manifest.get('publisher')!r}, expected {expected_publisher!r}"
        )
    if manifest.get("name") != expected_name:
        raise PublishError(
            f"{path.name}: name is {manifest.get('name')!r}, expected {expected_name!r}"
        )
    if manifest.get("version") != expected_version:
        raise PublishError(
            f"{path.name}: version is {manifest.get('version')!r}, expected {expected_version!r}"
        )

    identity = xml_root.find("{*}Metadata/{*}Identity")
    if identity is None:
        raise PublishError(f"{path.name}: extension.vsixmanifest lacks Metadata/Identity")
    actual_target = identity.attrib.get("TargetPlatform")
    wanted_target = None if expected_target == "universal" else expected_target
    if actual_target != wanted_target:
        raise PublishError(
            f"{path.name}: VSIX TargetPlatform is {actual_target!r}, expected {wanted_target!r}"
        )

    properties = {
        p.attrib.get("Id"): p.attrib.get("Value")
        for p in xml_root.findall("{*}Metadata/{*}Properties/{*}Property")
    }
    manifest_prerelease = properties.get(PRERELEASE_PROP) == "true"
    package_preview = manifest.get("preview") is True
    if manifest_prerelease != package_preview:
        raise PublishError(
            f"{path.name}: extension.vsixmanifest PreRelease ({manifest_prerelease}) disagrees with "
            f"package.json preview ({package_preview})"
        )

    has_bundled_server = any(
        n.startswith("extension/server/") and not n.endswith("/") for n in names
    )
    if expected_target == "universal":
        if has_bundled_server or server_target_raw is not None:
            raise PublishError(f"{path.name}: universal VSIX must not contain a bundled server")
    else:
        if not has_bundled_server or server_target_raw is None:
            raise PublishError(f"{path.name}: platform VSIX {expected_target} lacks bundled server payload")
        try:
            marker = json.loads(server_target_raw)
        except ValueError as exc:
            raise PublishError(f"{path.name}: invalid server-target.json: {exc}") from exc
        if marker.get("target") != expected_target:
            raise PublishError(
                f"{path.name}: server-target.json target is {marker.get('target')!r}, "
                f"expected {expected_target!r}"
            )
        if marker.get("backend") == "jvm":
            raise PublishError(
                f"{path.name}: refuses to publish JVM VSIX (backend=jvm) as Marketplace target {expected_target}"
            )

    if require_docs:
        missing_docs = [doc for doc in REQUIRED_VSIX_DOCS if doc not in doc_sizes]
        if missing_docs:
            raise PublishError(
                f"{path.name}: missing required package documentation: {', '.join(missing_docs)}"
            )
        empty_docs = [doc for doc, size in doc_sizes.items() if size == 0]
        if empty_docs:
            raise PublishError(
                f"{path.name}: empty required package documentation: {', '.join(empty_docs)}"
            )

    return PackageInfo(
        target=expected_target,
        path=path,
        sha256=actual_sha256,
        publisher=expected_publisher,
        name=expected_name,
        version=expected_version,
        prerelease=manifest_prerelease,
    )


def select_and_verify_packages(
    assets_dir: Path,
    publisher: str = DEFAULT_PUBLISHER,
    name: str = DEFAULT_NAME,
    version: str | None = None,
    require_docs: bool = True,
) -> list[PackageInfo]:
    if not assets_dir.is_dir():
        raise PublishError(f"assets directory does not exist: {assets_dir}")
    checksums = parse_sha256sums(assets_dir / "SHA256SUMS")
    resolved_version = version or infer_version(assets_dir, name)
    if not PLAIN_SEMVER.fullmatch(resolved_version):
        raise PublishError(
            f"Marketplace extension version must be plain major.minor.patch, got {resolved_version!r}"
        )
    packages: list[PackageInfo] = []
    for target in MARKETPLACE_TARGETS:
        filename = expected_filename(name, resolved_version, target)
        if filename not in checksums:
            raise PublishError(f"SHA256SUMS has no entry for {filename}")
        pkg = inspect_vsix(
            path=assets_dir / filename,
            expected_target=target,
            expected_publisher=publisher,
            expected_name=name,
            expected_version=resolved_version,
            expected_sha256=checksums[filename],
            require_docs=require_docs,
        )
        packages.append(pkg)

    prerelease_flags = {pkg.prerelease for pkg in packages}
    if len(prerelease_flags) > 1:
        raise PublishError("inconsistent pre-release flags across target VSIXs")
    return packages


def parse_marketplace_versions(extension_data: dict | None, version: str) -> dict[str, bool]:
    """Return target -> is_prerelease for published entries matching version.

    Marketplace may sign or repackage served VSIXs, so listing checks compare
    published version, target platform, and pre-release metadata rather than
    served archive bytes.
    """
    if extension_data is None:
        return {}
    if not isinstance(extension_data, dict):
        raise PublishError(f"unexpected Marketplace response type: {type(extension_data).__name__}")
    versions = extension_data.get("versions")
    if versions is None:
        return {}
    if not isinstance(versions, list):
        raise PublishError("unexpected Marketplace response: versions is not a list")
    found: dict[str, bool] = {}
    for entry in versions:
        if not isinstance(entry, dict) or entry.get("version") != version:
            continue
        raw_target = entry.get("targetPlatform")
        target = raw_target if isinstance(raw_target, str) and raw_target else "universal"
        props = entry.get("properties") or []
        is_prerelease = any(
            isinstance(p, dict)
            and p.get("key") == PRERELEASE_PROP
            and str(p.get("value", "")).lower() == "true"
            for p in props
        )
        if target in found and found[target] != is_prerelease:
            raise PublishError(
                f"conflicting Marketplace listings for {version} ({target}): mixed pre-release flags"
            )
        found[target] = is_prerelease
    return found


def query_marketplace(vsce: Path, extension_id: str, runner=subprocess.run) -> dict | None:
    proc = runner(
        [str(vsce), "show", "--json", extension_id],
        capture_output=True,
        text=True,
        check=False,
    )
    stdout = (proc.stdout or "").strip()
    stderr = (proc.stderr or "").strip()
    if proc.returncode != 0:
        combined = f"{stdout}\n{stderr}".lower()
        if "not found" in combined or "404" in combined:
            return None
        raise PublishError(
            f"failed to query Marketplace for {extension_id} (exit {proc.returncode}): {stderr or stdout}"
        )
    if not stdout or stdout == "undefined" or stdout == "null":
        return None
    try:
        return json.loads(stdout)
    except ValueError as exc:
        raise PublishError(f"invalid JSON from `vsce show --json {extension_id}`: {exc}") from exc


def plan_publication(
    packages: list[PackageInfo],
    published_targets: dict[str, bool],
) -> tuple[list[PackageInfo], list[PackageInfo]]:
    to_publish: list[PackageInfo] = []
    to_skip: list[PackageInfo] = []
    for pkg in packages:
        if pkg.target in published_targets:
            if published_targets[pkg.target] != pkg.prerelease:
                raise PublishError(
                    f"conflict for {pkg.publisher}.{pkg.name} {pkg.version} ({pkg.target}): "
                    f"Marketplace has pre-release={published_targets[pkg.target]}, "
                    f"local VSIX has pre-release={pkg.prerelease}; refusing to overwrite"
                )
            to_skip.append(pkg)
        else:
            to_publish.append(pkg)
    return to_publish, to_skip


def build_publish_command(vsce: Path, pkg: PackageInfo) -> list[str]:
    cmd = [str(vsce), "publish", "--oidc", "--packagePath", str(pkg.path)]
    if pkg.prerelease:
        cmd.append("--pre-release")
    return cmd


def verify_marketplace_listings(
    packages: list[PackageInfo],
    extension_id: str,
    query_fn,
    attempts: int = 6,
    delay_seconds: float = 10.0,
    sleep_fn=time.sleep,
) -> dict[str, bool]:
    if attempts < 1:
        raise PublishError("verify attempts must be at least 1")
    version = packages[0].version
    expected = {pkg.target: pkg.prerelease for pkg in packages}
    last_published: dict[str, bool] = {}
    for attempt in range(1, attempts + 1):
        data = query_fn(extension_id)
        last_published = parse_marketplace_versions(data, version)
        conflicts = [
            t for t, pre in expected.items()
            if t in last_published and last_published[t] != pre
        ]
        if conflicts:
            raise PublishError(
                f"post-publish verification conflict for {extension_id} {version}: "
                f"pre-release mismatch on {', '.join(sorted(conflicts))}"
            )
        missing = [t for t in MARKETPLACE_TARGETS if t not in last_published]
        if not missing:
            return last_published
        if attempt < attempts:
            sleep_fn(delay_seconds)
    missing = [t for t in MARKETPLACE_TARGETS if t not in last_published]
    raise PublishError(
        f"post-publish verification timed out for {extension_id} {version}; "
        f"missing targets on Marketplace: {', '.join(missing)}"
    )


def publish_release(
    assets_dir: Path,
    vsce: Path = DEFAULT_VSCE,
    publisher: str = DEFAULT_PUBLISHER,
    name: str = DEFAULT_NAME,
    version: str | None = None,
    dry_run: bool = False,
    skip_query: bool = False,
    require_docs: bool = True,
    verify_attempts: int = 6,
    verify_delay: float = 10.0,
    env: dict[str, str] | None = None,
    query_fn=None,
    publish_runner=subprocess.run,
    sleep_fn=time.sleep,
    out=None,
) -> dict:
    stream = out or sys.stdout
    run_env = os.environ if env is None else env
    if not dry_run and run_env.get("VSCE_PAT"):
        raise PublishError(
            "VSCE_PAT is set in the environment; unset it so OIDC trusted publishing cannot be overridden"
        )
    if not dry_run and not vsce.is_file():
        raise PublishError(f"vsce executable not found: {vsce}")

    packages = select_and_verify_packages(
        assets_dir=assets_dir,
        publisher=publisher,
        name=name,
        version=version,
        require_docs=require_docs,
    )
    extension_id = f"{publisher}.{name}"
    resolved_version = packages[0].version
    query = query_fn or (lambda ext_id: query_marketplace(vsce, ext_id))

    published_before: dict[str, bool] = {}
    if not skip_query:
        published_before = parse_marketplace_versions(query(extension_id), resolved_version)
    to_publish, to_skip = plan_publication(packages, published_before)

    print(
        f"Marketplace publish plan for {extension_id} {resolved_version} "
        f"(pre-release={packages[0].prerelease}):",
        file=stream,
    )
    for pkg in to_skip:
        print(f"  SKIP    {pkg.target:12s} {pkg.path.name} (already published, sha256={pkg.sha256[:12]})", file=stream)
    for pkg in to_publish:
        cmd = build_publish_command(vsce, pkg)
        print(f"  PUBLISH {pkg.target:12s} {pkg.path.name} (sha256={pkg.sha256[:12]})", file=stream)
        if dry_run:
            print(f"          dry-run command: {' '.join(cmd)}", file=stream)

    if dry_run:
        return {
            "extensionId": extension_id,
            "version": resolved_version,
            "prerelease": packages[0].prerelease,
            "dryRun": True,
            "skipped": [p.target for p in to_skip],
            "planned": [p.target for p in to_publish],
        }

    published_now: list[str] = []
    for index, pkg in enumerate(to_publish):
        cmd = build_publish_command(vsce, pkg)
        proc = publish_runner(cmd, check=False)
        if proc.returncode != 0:
            remaining = [p.target for p in to_publish[index + 1 :]]
            raise PublishError(
                f"failed publishing {pkg.target} ({pkg.path.name}, exit {proc.returncode}). "
                f"Already present: {[p.target for p in to_skip]}; "
                f"published in this run: {published_now}; "
                f"not yet attempted: {remaining}. "
                f"Re-run the publish workflow for this tag to resume only the missing targets "
                f"without replacing published versions."
            )
        published_now.append(pkg.target)

    verified = verify_marketplace_listings(
        packages=packages,
        extension_id=extension_id,
        query_fn=query,
        attempts=verify_attempts,
        delay_seconds=verify_delay,
        sleep_fn=sleep_fn,
    )
    print(
        f"Verified all {len(MARKETPLACE_TARGETS)} Marketplace target listings for "
        f"{extension_id} {resolved_version}: {', '.join(MARKETPLACE_TARGETS)}",
        file=stream,
    )
    return {
        "extensionId": extension_id,
        "version": resolved_version,
        "prerelease": packages[0].prerelease,
        "dryRun": False,
        "skipped": [p.target for p in to_skip],
        "published": published_now,
        "verified": sorted(verified),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--assets", type=Path, required=True, help="Directory with VSIX files and SHA256SUMS")
    parser.add_argument("--vsce", type=Path, default=DEFAULT_VSCE, help="Path to pinned vsce binary")
    parser.add_argument("--publisher", default=DEFAULT_PUBLISHER, help="Expected Marketplace publisher ID")
    parser.add_argument("--name", default=DEFAULT_NAME, help="Expected extension name")
    parser.add_argument("--version", help="Expected extension version (inferred from universal VSIX if omitted)")
    parser.add_argument("--dry-run", action="store_true", help="Verify assets and print plan without publishing")
    parser.add_argument(
        "--skip-query",
        action="store_true",
        help="Do not contact the Marketplace query API (for offline dry runs)",
    )
    parser.add_argument(
        "--allow-missing-docs",
        action="store_true",
        help="Allow VSIXs without bundled changelog/notices/privacy docs (legacy releases only)",
    )
    parser.add_argument("--verify-attempts", type=int, default=6, help="Post-publish verification attempts")
    parser.add_argument("--verify-delay", type=float, default=10.0, help="Seconds between verification attempts")
    args = parser.parse_args(argv)
    if args.skip_query and not args.dry_run:
        parser.error("--skip-query is only allowed with --dry-run")
    try:
        publish_release(
            assets_dir=args.assets,
            vsce=args.vsce,
            publisher=args.publisher,
            name=args.name,
            version=args.version,
            dry_run=args.dry_run,
            skip_query=args.skip_query,
            require_docs=not args.allow_missing_docs,
            verify_attempts=args.verify_attempts,
            verify_delay=args.verify_delay,
        )
    except PublishError as exc:
        print(f"publish-marketplace.py: error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
