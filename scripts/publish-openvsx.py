#!/usr/bin/env python3
# Copyright 2027 The Virgil Language Server Authors.
# SPDX-License-Identifier: Apache-2.0
"""Publish tested release VSIX files to the Open VSX Registry via OIDC.

Consumes the exact VSIX files and SHA256SUMS produced by release.yml, reuses
scripts/publish-marketplace.py's digest, manifest, bundled-server, and required
documentation checks, skips targets already published on Open VSX with matching
version and pre-release metadata (for idempotent partial-failure recovery),
refuses conflicts without overwriting, publishes missing targets with pinned
`ovsx publish --trusted-publishing <vsix>`, and verifies all four target
listings afterward.

The darwin-arm64-jvm VSIX is never published to Open VSX, which has no separate
JVM platform target; it stays on GitHub Releases.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OVSX = ROOT / "clients/vscode/node_modules/.bin/ovsx"
DEFAULT_REGISTRY_URL = "https://open-vsx.org"


def _load_marketplace_module():
    module = sys.modules.get("virgil_lsp_publish_marketplace")
    if module is None:
        spec = importlib.util.spec_from_file_location(
            "virgil_lsp_publish_marketplace",
            Path(__file__).resolve().with_name("publish-marketplace.py"),
        )
        module = importlib.util.module_from_spec(spec)
        sys.modules["virgil_lsp_publish_marketplace"] = module
        spec.loader.exec_module(module)
    return module


MP = _load_marketplace_module()
PublishError = MP.PublishError
PackageInfo = MP.PackageInfo
DEFAULT_NAMESPACE = MP.DEFAULT_PUBLISHER
DEFAULT_NAME = MP.DEFAULT_NAME
OPENVSX_TARGETS = MP.MARKETPLACE_TARGETS


def target_api_url(
    registry_url: str,
    namespace: str,
    name: str,
    target: str,
    version: str,
) -> str:
    base = registry_url.rstrip("/")
    parts = [urllib.parse.quote(p, safe="") for p in (namespace, name, target, version)]
    return f"{base}/api/{'/'.join(parts)}"


def fetch_json_url(url: str, timeout: float = 30.0) -> tuple[int, dict | None]:
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": "virgil-lsp-publish-openvsx",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8")
            return resp.status, json.loads(body)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return 404, None
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace").strip()
        except OSError:
            pass
        raise PublishError(f"Open VSX query {url} failed with HTTP {exc.code}: {detail}") from exc
    except (urllib.error.URLError, TimeoutError, ValueError, OSError) as exc:
        raise PublishError(f"Open VSX query {url} failed: {exc}") from exc


def query_openvsx_versions(
    namespace: str,
    name: str,
    version: str,
    registry_url: str = DEFAULT_REGISTRY_URL,
    fetch_fn=fetch_json_url,
) -> dict[str, bool]:
    """Query Open VSX per target and return target -> preRelease for published targets.

    Compares registry metadata (version, targetPlatform, preRelease) rather than
    downloaded VSIX bytes, in case the registry signs or transforms served packages.
    """
    published: dict[str, bool] = {}
    for target in OPENVSX_TARGETS:
        url = target_api_url(registry_url, namespace, name, target, version)
        status, data = fetch_fn(url)
        if status == 404:
            continue
        if status != 200 or not isinstance(data, dict):
            raise PublishError(f"unexpected Open VSX response for {url}: status={status}")
        if data.get("error"):
            raise PublishError(f"Open VSX returned error for {url}: {data['error']}")
        got_version = data.get("version")
        if got_version != version:
            raise PublishError(
                f"Open VSX response for {url} has version {got_version!r}, expected {version!r}"
            )
        got_target = data.get("targetPlatform") or "universal"
        if got_target != target:
            raise PublishError(
                f"Open VSX response for {url} has targetPlatform {got_target!r}, expected {target!r}"
            )
        pre = data.get("preRelease")
        if not isinstance(pre, bool):
            pre = bool(pre)
        published[target] = pre
    return published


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
                    f"Open VSX has preRelease={published_targets[pkg.target]}, "
                    f"local VSIX has pre-release={pkg.prerelease}; refusing to overwrite"
                )
            to_skip.append(pkg)
        else:
            to_publish.append(pkg)
    return to_publish, to_skip


def build_publish_command(
    ovsx: Path,
    pkg: PackageInfo,
    registry_url: str = DEFAULT_REGISTRY_URL,
) -> list[str]:
    # ovsx reads targetPlatform and Microsoft.VisualStudio.Code.PreRelease directly
    # from the prepackaged VSIX; passing --pre-release or --target triggers a warning
    # that packaging options are ignored for prepackaged files.
    cmd = [str(ovsx), "publish", "--trusted-publishing"]
    if registry_url.rstrip("/") != DEFAULT_REGISTRY_URL:
        cmd += ["--registryUrl", registry_url]
    cmd.append(str(pkg.path))
    return cmd


def verify_openvsx_listings(
    packages: list[PackageInfo],
    query_fn,
    attempts: int = 6,
    delay_seconds: float = 10.0,
    sleep_fn=time.sleep,
) -> dict[str, bool]:
    if attempts < 1:
        raise PublishError("verify attempts must be at least 1")
    extension_id = f"{packages[0].publisher}.{packages[0].name}"
    version = packages[0].version
    expected = {pkg.target: pkg.prerelease for pkg in packages}
    last_published: dict[str, bool] = {}
    for attempt in range(1, attempts + 1):
        last_published = query_fn()
        conflicts = [
            t for t, pre in expected.items()
            if t in last_published and last_published[t] != pre
        ]
        if conflicts:
            raise PublishError(
                f"post-publish verification conflict for {extension_id} {version}: "
                f"preRelease mismatch on {', '.join(sorted(conflicts))}"
            )
        missing = [t for t in OPENVSX_TARGETS if t not in last_published]
        if not missing:
            return last_published
        if attempt < attempts:
            sleep_fn(delay_seconds)
    missing = [t for t in OPENVSX_TARGETS if t not in last_published]
    raise PublishError(
        f"post-publish verification timed out for {extension_id} {version}; "
        f"missing targets on Open VSX: {', '.join(missing)}"
    )


def publish_release(
    assets_dir: Path,
    ovsx: Path = DEFAULT_OVSX,
    namespace: str = DEFAULT_NAMESPACE,
    name: str = DEFAULT_NAME,
    version: str | None = None,
    registry_url: str = DEFAULT_REGISTRY_URL,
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
    if not dry_run and run_env.get("OVSX_PAT"):
        raise PublishError(
            "OVSX_PAT is set in the environment; unset it because OVSX_PAT overrides "
            "OIDC trusted publishing in ovsx"
        )
    if not dry_run and not ovsx.is_file():
        raise PublishError(f"ovsx executable not found: {ovsx}")

    packages = MP.select_and_verify_packages(
        assets_dir=assets_dir,
        publisher=namespace,
        name=name,
        version=version,
        require_docs=require_docs,
    )
    extension_id = f"{namespace}.{name}"
    resolved_version = packages[0].version
    query = query_fn or (
        lambda: query_openvsx_versions(
            namespace=namespace,
            name=name,
            version=resolved_version,
            registry_url=registry_url,
        )
    )

    published_before: dict[str, bool] = {}
    if not skip_query:
        published_before = query()
    to_publish, to_skip = plan_publication(packages, published_before)

    print(
        f"Open VSX publish plan for {extension_id} {resolved_version} "
        f"(pre-release={packages[0].prerelease}):",
        file=stream,
    )
    for pkg in to_skip:
        print(
            f"  SKIP    {pkg.target:12s} {pkg.path.name} (already published, sha256={pkg.sha256[:12]})",
            file=stream,
        )
    for pkg in to_publish:
        cmd = build_publish_command(ovsx, pkg, registry_url=registry_url)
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
        cmd = build_publish_command(ovsx, pkg, registry_url=registry_url)
        proc = publish_runner(cmd, check=False)
        if proc.returncode != 0:
            remaining = [p.target for p in to_publish[index + 1 :]]
            raise PublishError(
                f"failed publishing {pkg.target} ({pkg.path.name}, exit {proc.returncode}). "
                f"Already present: {[p.target for p in to_skip]}; "
                f"published in this run: {published_now}; "
                f"not yet attempted: {remaining}. "
                f"Re-run the Open VSX publish workflow for this tag to resume only the missing "
                f"targets without replacing published versions."
            )
        published_now.append(pkg.target)

    verified = verify_openvsx_listings(
        packages=packages,
        query_fn=query,
        attempts=verify_attempts,
        delay_seconds=verify_delay,
        sleep_fn=sleep_fn,
    )
    print(
        f"Verified all {len(OPENVSX_TARGETS)} Open VSX target listings for "
        f"{extension_id} {resolved_version}: {', '.join(OPENVSX_TARGETS)}",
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
    parser.add_argument("--ovsx", type=Path, default=DEFAULT_OVSX, help="Path to pinned ovsx binary")
    parser.add_argument("--namespace", default=DEFAULT_NAMESPACE, help="Expected Open VSX namespace")
    parser.add_argument("--name", default=DEFAULT_NAME, help="Expected extension name")
    parser.add_argument("--version", help="Expected extension version (inferred from universal VSIX if omitted)")
    parser.add_argument("--registry-url", default=DEFAULT_REGISTRY_URL, help="Open VSX registry base URL")
    parser.add_argument("--dry-run", action="store_true", help="Verify assets and print plan without publishing")
    parser.add_argument(
        "--skip-query",
        action="store_true",
        help="Do not contact the Open VSX query API (for offline dry runs)",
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
            ovsx=args.ovsx,
            namespace=args.namespace,
            name=args.name,
            version=args.version,
            registry_url=args.registry_url,
            dry_run=args.dry_run,
            skip_query=args.skip_query,
            require_docs=not args.allow_missing_docs,
            verify_attempts=args.verify_attempts,
            verify_delay=args.verify_delay,
        )
    except PublishError as exc:
        print(f"publish-openvsx.py: error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
