#!/usr/bin/env python3
# Copyright 2027 The Virgil Language Server Authors.
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for scripts/publish-marketplace.py."""
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parent.parent.parent
SPEC = importlib.util.spec_from_file_location(
    "publish_marketplace", ROOT / "scripts/publish-marketplace.py"
)
PM = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PM)


def make_vsix(
    directory: Path,
    target: str,
    version: str = "1.3.1",
    publisher: str = PM.DEFAULT_PUBLISHER,
    name: str = PM.DEFAULT_NAME,
    preview: bool = False,
    manifest_prerelease: bool | None = None,
    manifest_target: str | None = "AUTO",
    backend: str | None = None,
    include_server: bool | None = None,
    docs: tuple[str, ...] = PM.REQUIRED_VSIX_DOCS,
    filename: str | None = None,
) -> Path:
    if filename is None:
        filename = PM.expected_filename(name, version, target)
    path = directory / filename
    if manifest_prerelease is None:
        manifest_prerelease = preview
    if manifest_target == "AUTO":
        manifest_target = None if target == "universal" else target
    if include_server is None:
        include_server = target != "universal"

    pkg_json = {"name": name, "publisher": publisher, "version": version, "main": "./out/extension.js"}
    if preview:
        pkg_json["preview"] = True

    target_attr = f' TargetPlatform="{manifest_target}"' if manifest_target else ""
    prop_xml = (
        f'<Property Id="{PM.PRERELEASE_PROP}" Value="true" />'
        if manifest_prerelease
        else ""
    )
    vsixmanifest = (
        '<?xml version="1.0" encoding="utf-8"?>'
        '<PackageManifest Version="2.0.0" xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011">'
        "<Metadata>"
        f'<Identity Language="en-US" Id="{name}" Version="{version}" Publisher="{publisher}"{target_attr} />'
        f"<Properties>{prop_xml}</Properties>"
        "</Metadata>"
        "</PackageManifest>"
    )

    with zipfile.ZipFile(path, "w") as z:
        z.writestr("extension/package.json", json.dumps(pkg_json))
        z.writestr("extension.vsixmanifest", vsixmanifest)
        for doc in docs:
            z.writestr(doc, f"content for {doc}\n")
        if include_server:
            marker = {"target": "darwin-arm64" if target == "darwin-arm64-jvm" else target}
            if backend:
                marker["backend"] = backend
            z.writestr("extension/server-target.json", json.dumps(marker))
            z.writestr("extension/server/virgil-lsp", b"#!/bin/sh\n")
    return path


def write_sha256sums(directory: Path, files: list[Path]) -> Path:
    lines = []
    for path in sorted(files, key=lambda p: p.name):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        lines.append(f"{digest}  {path.name}")
    sums = directory / "SHA256SUMS"
    sums.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return sums


def make_release_assets(directory: Path, version: str = "1.3.1", preview: bool = False, include_jvm: bool = True):
    files = [
        make_vsix(directory, target, version=version, preview=preview)
        for target in PM.MARKETPLACE_TARGETS
    ]
    if include_jvm:
        files.append(
            make_vsix(
                directory,
                "darwin-arm64-jvm",
                version=version,
                preview=preview,
                manifest_target="darwin-arm64",
                backend="jvm",
                filename=f"{PM.DEFAULT_NAME}-{version}-darwin-arm64-jvm.vsix",
            )
        )
    write_sha256sums(directory, files)
    return files


def fake_vsce(directory: Path) -> Path:
    path = directory / "vsce"
    path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    path.chmod(0o755)
    return path


def marketplace_payload(version: str, targets: dict[str, bool]) -> dict:
    entries = []
    for target, is_pre in targets.items():
        entry = {"version": version, "properties": []}
        if target != "universal":
            entry["targetPlatform"] = target
        if is_pre:
            entry["properties"].append({"key": PM.PRERELEASE_PROP, "value": "true"})
        entries.append(entry)
    return {"versions": entries}


class PublishMarketplaceTests(unittest.TestCase):
    def test_select_and_verify_excludes_jvm_and_verifies_four_targets(self):
        with tempfile.TemporaryDirectory() as tmp:
            assets = Path(tmp)
            make_release_assets(assets, version="1.3.1", include_jvm=True)
            pkgs = PM.select_and_verify_packages(assets)
            self.assertEqual([p.target for p in pkgs], list(PM.MARKETPLACE_TARGETS))
            self.assertTrue(all(p.version == "1.3.1" and not p.prerelease for p in pkgs))

    def test_rejects_tampered_vsix_against_sha256sums(self):
        with tempfile.TemporaryDirectory() as tmp:
            assets = Path(tmp)
            make_release_assets(assets, version="1.3.1")
            vsix = assets / f"{PM.DEFAULT_NAME}-1.3.1-linux-x64.vsix"
            vsix.write_bytes(vsix.read_bytes() + b"tampered")
            with self.assertRaisesRegex(PM.PublishError, "SHA-256 mismatch"):
                PM.select_and_verify_packages(assets)

    def test_rejects_duplicate_sha256sums_entry(self):
        with tempfile.TemporaryDirectory() as tmp:
            assets = Path(tmp)
            make_release_assets(assets, version="1.3.1")
            sums = assets / "SHA256SUMS"
            first_line = sums.read_text(encoding="utf-8").splitlines()[0]
            sums.write_text(sums.read_text(encoding="utf-8") + first_line + "\n", encoding="utf-8")
            with self.assertRaisesRegex(PM.PublishError, "duplicate SHA256SUMS"):
                PM.select_and_verify_packages(assets)

    def test_rejects_jvm_vsix_substituted_for_darwin_arm64(self):
        with tempfile.TemporaryDirectory() as tmp:
            assets = Path(tmp)
            files = [
                make_vsix(assets, "linux-x64", version="1.3.1"),
                make_vsix(
                    assets,
                    "darwin-arm64",
                    version="1.3.1",
                    backend="jvm",
                ),
                make_vsix(assets, "darwin-x64", version="1.3.1"),
                make_vsix(assets, "universal", version="1.3.1"),
            ]
            write_sha256sums(assets, files)
            with self.assertRaisesRegex(PM.PublishError, "backend=jvm"):
                PM.select_and_verify_packages(assets)

    def test_rejects_universal_vsix_with_bundled_server(self):
        with tempfile.TemporaryDirectory() as tmp:
            assets = Path(tmp)
            files = [
                make_vsix(assets, "linux-x64", version="1.3.1"),
                make_vsix(assets, "darwin-arm64", version="1.3.1"),
                make_vsix(assets, "darwin-x64", version="1.3.1"),
                make_vsix(assets, "universal", version="1.3.1", include_server=True),
            ]
            write_sha256sums(assets, files)
            with self.assertRaisesRegex(PM.PublishError, "universal VSIX must not contain"):
                PM.select_and_verify_packages(assets)

    def test_rejects_missing_required_docs(self):
        with tempfile.TemporaryDirectory() as tmp:
            assets = Path(tmp)
            files = [
                make_vsix(assets, "linux-x64", version="1.3.1", docs=("extension/readme.md",)),
                make_vsix(assets, "darwin-arm64", version="1.3.1"),
                make_vsix(assets, "darwin-x64", version="1.3.1"),
                make_vsix(assets, "universal", version="1.3.1"),
            ]
            write_sha256sums(assets, files)
            with self.assertRaisesRegex(PM.PublishError, "missing required package documentation"):
                PM.select_and_verify_packages(assets)

    def test_rejects_semver_prerelease_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            assets = Path(tmp)
            make_release_assets(assets, version="1.3.1")
            with self.assertRaisesRegex(PM.PublishError, "plain major.minor.patch"):
                PM.select_and_verify_packages(assets, version="1.3.1-alpha.1")

    def test_rejects_mismatched_preview_and_vsixmanifest_prerelease(self):
        with tempfile.TemporaryDirectory() as tmp:
            assets = Path(tmp)
            files = [
                make_vsix(assets, "linux-x64", version="1.3.1", preview=True, manifest_prerelease=False),
                make_vsix(assets, "darwin-arm64", version="1.3.1", preview=True),
                make_vsix(assets, "darwin-x64", version="1.3.1", preview=True),
                make_vsix(assets, "universal", version="1.3.1", preview=True),
            ]
            write_sha256sums(assets, files)
            with self.assertRaisesRegex(PM.PublishError, "disagrees with package.json preview"):
                PM.select_and_verify_packages(assets)

    def test_rejects_vsce_pat_env_on_live_publish(self):
        with tempfile.TemporaryDirectory() as tmp:
            assets = Path(tmp)
            make_release_assets(assets, version="1.3.1")
            with self.assertRaisesRegex(PM.PublishError, "VSCE_PAT"):
                PM.publish_release(
                    assets_dir=assets,
                    vsce=fake_vsce(assets),
                    dry_run=False,
                    env={"VSCE_PAT": "secret-pat"},
                )

    def test_dry_run_never_invokes_publish_or_query_when_skip_query(self):
        with tempfile.TemporaryDirectory() as tmp:
            assets = Path(tmp)
            make_release_assets(assets, version="1.3.1")
            called = []
            buf = io.StringIO()
            result = PM.publish_release(
                assets_dir=assets,
                vsce=Path("/nonexistent/vsce"),
                dry_run=True,
                skip_query=True,
                query_fn=lambda _: called.append("query"),
                publish_runner=lambda *a, **kw: called.append("publish"),
                out=buf,
            )
            self.assertEqual(called, [])
            self.assertTrue(result["dryRun"])
            self.assertEqual(result["planned"], list(PM.MARKETPLACE_TARGETS))
            self.assertIn("vsce publish --oidc --packagePath", buf.getvalue())

    def test_live_publish_first_release_and_verifies_all_targets(self):
        with tempfile.TemporaryDirectory() as tmp:
            assets = Path(tmp)
            make_release_assets(assets, version="1.3.1")
            vsce = fake_vsce(assets)
            commands = []
            state: dict[str, bool] = {}

            def fake_query(_ext_id):
                if not state:
                    return None
                return marketplace_payload("1.3.1", state)

            def fake_publish(cmd, check=False):
                commands.append(cmd)
                vsix_name = Path(cmd[cmd.index("--packagePath") + 1]).name
                for target in PM.MARKETPLACE_TARGETS:
                    if vsix_name == PM.expected_filename(PM.DEFAULT_NAME, "1.3.1", target):
                        state[target] = "--pre-release" in cmd
                return subprocess.CompletedProcess(cmd, 0)

            buf = io.StringIO()
            result = PM.publish_release(
                assets_dir=assets,
                vsce=vsce,
                dry_run=False,
                env={},
                query_fn=fake_query,
                publish_runner=fake_publish,
                verify_attempts=2,
                verify_delay=0,
                out=buf,
            )
            self.assertEqual(len(commands), 4)
            for cmd in commands:
                self.assertIn("--oidc", cmd)
                self.assertNotIn("--pat", cmd)
                self.assertNotIn("--pre-release", cmd)
                self.assertNotIn("--skip-duplicate", cmd)
            self.assertEqual(result["published"], list(PM.MARKETPLACE_TARGETS))
            self.assertEqual(result["skipped"], [])
            self.assertEqual(result["verified"], sorted(PM.MARKETPLACE_TARGETS))

    def test_prerelease_publish_passes_pre_release_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            assets = Path(tmp)
            make_release_assets(assets, version="1.4.0", preview=True)
            vsce = fake_vsce(assets)
            commands = []
            state: dict[str, bool] = {}

            def fake_publish(cmd, check=False):
                commands.append(cmd)
                vsix_name = Path(cmd[cmd.index("--packagePath") + 1]).name
                for target in PM.MARKETPLACE_TARGETS:
                    if vsix_name == PM.expected_filename(PM.DEFAULT_NAME, "1.4.0", target):
                        state[target] = "--pre-release" in cmd
                return subprocess.CompletedProcess(cmd, 0)

            result = PM.publish_release(
                assets_dir=assets,
                vsce=vsce,
                dry_run=False,
                env={},
                query_fn=lambda _: marketplace_payload("1.4.0", state) if state else None,
                publish_runner=fake_publish,
                verify_attempts=1,
                verify_delay=0,
                out=io.StringIO(),
            )
            self.assertTrue(result["prerelease"])
            self.assertTrue(all("--pre-release" in cmd for cmd in commands))

    def test_partial_publish_recovery_skips_existing_targets(self):
        with tempfile.TemporaryDirectory() as tmp:
            assets = Path(tmp)
            make_release_assets(assets, version="1.3.1")
            vsce = fake_vsce(assets)
            state = {"linux-x64": False, "darwin-arm64": False}
            published_cmds = []

            def fake_publish(cmd, check=False):
                published_cmds.append(cmd)
                vsix_name = Path(cmd[cmd.index("--packagePath") + 1]).name
                for target in PM.MARKETPLACE_TARGETS:
                    if vsix_name == PM.expected_filename(PM.DEFAULT_NAME, "1.3.1", target):
                        state[target] = False
                return subprocess.CompletedProcess(cmd, 0)

            result = PM.publish_release(
                assets_dir=assets,
                vsce=vsce,
                dry_run=False,
                env={},
                query_fn=lambda _: marketplace_payload("1.3.1", state),
                publish_runner=fake_publish,
                verify_attempts=1,
                verify_delay=0,
                out=io.StringIO(),
            )
            self.assertEqual(result["skipped"], ["linux-x64", "darwin-arm64"])
            self.assertEqual(result["published"], ["darwin-x64", "universal"])
            self.assertEqual(len(published_cmds), 2)

    def test_partial_failure_reports_progress_and_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            assets = Path(tmp)
            make_release_assets(assets, version="1.3.1")
            vsce = fake_vsce(assets)
            attempts = 0

            def fake_publish(cmd, check=False):
                nonlocal attempts
                attempts += 1
                return subprocess.CompletedProcess(cmd, 0 if attempts == 1 else 1)

            with self.assertRaisesRegex(
                PM.PublishError,
                r"failed publishing darwin-arm64.*published in this run: \['linux-x64'\].*not yet attempted: \['darwin-x64', 'universal'\]",
            ):
                PM.publish_release(
                    assets_dir=assets,
                    vsce=vsce,
                    dry_run=False,
                    env={},
                    query_fn=lambda _: None,
                    publish_runner=fake_publish,
                    out=io.StringIO(),
                )

    def test_conflict_on_prerelease_mismatch_refuses_without_publishing(self):
        with tempfile.TemporaryDirectory() as tmp:
            assets = Path(tmp)
            make_release_assets(assets, version="1.3.1", preview=False)
            vsce = fake_vsce(assets)
            called = []
            with self.assertRaisesRegex(PM.PublishError, "conflict.*refusing to overwrite"):
                PM.publish_release(
                    assets_dir=assets,
                    vsce=vsce,
                    dry_run=False,
                    env={},
                    query_fn=lambda _: marketplace_payload("1.3.1", {"linux-x64": True}),
                    publish_runner=lambda *a, **kw: called.append(a),
                    out=io.StringIO(),
                )
            self.assertEqual(called, [])

    def test_post_publish_verification_retries_until_indexed(self):
        with tempfile.TemporaryDirectory() as tmp:
            assets = Path(tmp)
            make_release_assets(assets, version="1.3.1")
            pkgs = PM.select_and_verify_packages(assets)
            responses = [
                marketplace_payload("1.3.1", {"linux-x64": False, "darwin-arm64": False}),
                marketplace_payload("1.3.1", {t: False for t in PM.MARKETPLACE_TARGETS}),
            ]
            sleeps = []
            verified = PM.verify_marketplace_listings(
                packages=pkgs,
                extension_id="virgil-language-server.virgil-lsp-vscode",
                query_fn=lambda _: responses.pop(0),
                attempts=3,
                delay_seconds=5.0,
                sleep_fn=lambda s: sleeps.append(s),
            )
            self.assertEqual(sorted(verified), sorted(PM.MARKETPLACE_TARGETS))
            self.assertEqual(sleeps, [5.0])

    def test_post_publish_verification_timeout_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            assets = Path(tmp)
            make_release_assets(assets, version="1.3.1")
            pkgs = PM.select_and_verify_packages(assets)
            with self.assertRaisesRegex(PM.PublishError, "missing targets on Marketplace: universal"):
                PM.verify_marketplace_listings(
                    packages=pkgs,
                    extension_id="virgil-language-server.virgil-lsp-vscode",
                    query_fn=lambda _: marketplace_payload(
                        "1.3.1", {"linux-x64": False, "darwin-arm64": False, "darwin-x64": False}
                    ),
                    attempts=2,
                    delay_seconds=1.0,
                    sleep_fn=lambda _: None,
                )

    def test_query_marketplace_handles_not_found_and_errors(self):
        empty = lambda *a, **kw: subprocess.CompletedProcess(a[0], 0, stdout="", stderr="")
        self.assertIsNone(PM.query_marketplace(Path("vsce"), "p.e", runner=empty))

        not_found = lambda *a, **kw: subprocess.CompletedProcess(a[0], 1, stdout="", stderr="Extension not found")
        self.assertIsNone(PM.query_marketplace(Path("vsce"), "p.e", runner=not_found))

        network_err = lambda *a, **kw: subprocess.CompletedProcess(a[0], 1, stdout="", stderr="ECONNRESET")
        with self.assertRaisesRegex(PM.PublishError, "failed to query Marketplace"):
            PM.query_marketplace(Path("vsce"), "p.e", runner=network_err)


if __name__ == "__main__":
    unittest.main()
