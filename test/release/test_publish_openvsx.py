#!/usr/bin/env python3
# Copyright 2027 The Virgil Language Server Authors.
# SPDX-License-Identifier: Apache-2.0
"""Unit tests for scripts/publish-openvsx.py."""
import importlib.util
import io
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent.parent

OVSX_SPEC = importlib.util.spec_from_file_location(
    "publish_openvsx", ROOT / "scripts/publish-openvsx.py"
)
OVSX = importlib.util.module_from_spec(OVSX_SPEC)
OVSX_SPEC.loader.exec_module(OVSX)

MP_TEST_SPEC = importlib.util.spec_from_file_location(
    "test_publish_marketplace_helpers", ROOT / "test/release/test_publish_marketplace.py"
)
MP_TEST = importlib.util.module_from_spec(MP_TEST_SPEC)
MP_TEST_SPEC.loader.exec_module(MP_TEST)


def fake_ovsx(directory: Path) -> Path:
    path = directory / "ovsx"
    path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    path.chmod(0o755)
    return path


class PublishOpenVsxTests(unittest.TestCase):
    def test_rejects_ovsx_pat_env_on_live_publish(self):
        with tempfile.TemporaryDirectory() as tmp:
            assets = Path(tmp)
            MP_TEST.make_release_assets(assets, version="1.3.2")
            with self.assertRaisesRegex(OVSX.PublishError, "OVSX_PAT"):
                OVSX.publish_release(
                    assets_dir=assets,
                    ovsx=fake_ovsx(assets),
                    dry_run=False,
                    env={"OVSX_PAT": "stale-token"},
                )

    def test_rejects_missing_ovsx_binary_on_live_publish(self):
        with tempfile.TemporaryDirectory() as tmp:
            assets = Path(tmp)
            MP_TEST.make_release_assets(assets, version="1.3.2")
            with self.assertRaisesRegex(OVSX.PublishError, "ovsx executable not found"):
                OVSX.publish_release(
                    assets_dir=assets,
                    ovsx=assets / "missing-ovsx",
                    dry_run=False,
                    env={},
                )

    def test_dry_run_never_invokes_publish_or_query_when_skip_query(self):
        with tempfile.TemporaryDirectory() as tmp:
            assets = Path(tmp)
            MP_TEST.make_release_assets(assets, version="1.3.2", include_jvm=True)
            called = []
            buf = io.StringIO()
            result = OVSX.publish_release(
                assets_dir=assets,
                ovsx=Path("/nonexistent/ovsx"),
                dry_run=True,
                skip_query=True,
                query_fn=lambda: called.append("query"),
                publish_runner=lambda *a, **kw: called.append("publish"),
                out=buf,
            )
            self.assertEqual(called, [])
            self.assertTrue(result["dryRun"])
            self.assertEqual(result["planned"], list(OVSX.OPENVSX_TARGETS))
            output = buf.getvalue()
            self.assertIn("ovsx publish --trusted-publishing", output)
            self.assertNotIn("darwin-arm64-jvm", output)
            self.assertNotIn("--pre-release", output)

    def test_live_publish_all_four_targets_and_verifies(self):
        with tempfile.TemporaryDirectory() as tmp:
            assets = Path(tmp)
            MP_TEST.make_release_assets(assets, version="1.3.2", include_jvm=True)
            ovsx = fake_ovsx(assets)
            commands = []
            state: dict[str, bool] = {}

            def fake_publish(cmd, check=False):
                commands.append(cmd)
                vsix_name = Path(cmd[-1]).name
                for target in OVSX.OPENVSX_TARGETS:
                    if vsix_name == OVSX.MP.expected_filename(OVSX.DEFAULT_NAME, "1.3.2", target):
                        state[target] = False
                return subprocess.CompletedProcess(cmd, 0)

            result = OVSX.publish_release(
                assets_dir=assets,
                ovsx=ovsx,
                dry_run=False,
                env={},
                query_fn=lambda: dict(state),
                publish_runner=fake_publish,
                verify_attempts=2,
                verify_delay=0,
                out=io.StringIO(),
            )
            self.assertEqual(len(commands), 4)
            for cmd in commands:
                self.assertEqual(cmd[1:3], ["publish", "--trusted-publishing"])
                self.assertNotIn("--pat", cmd)
                self.assertNotIn("--pre-release", cmd)
                self.assertNotIn("--target", cmd)
                self.assertNotIn("--skip-duplicate", cmd)
            self.assertEqual(result["published"], list(OVSX.OPENVSX_TARGETS))
            self.assertEqual(result["skipped"], [])
            self.assertEqual(result["verified"], sorted(OVSX.OPENVSX_TARGETS))

    def test_prerelease_vsix_publishes_without_cli_pre_release_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            assets = Path(tmp)
            MP_TEST.make_release_assets(assets, version="1.4.0", preview=True)
            ovsx = fake_ovsx(assets)
            commands = []
            state: dict[str, bool] = {}

            def fake_publish(cmd, check=False):
                commands.append(cmd)
                vsix_name = Path(cmd[-1]).name
                for target in OVSX.OPENVSX_TARGETS:
                    if vsix_name == OVSX.MP.expected_filename(OVSX.DEFAULT_NAME, "1.4.0", target):
                        state[target] = True
                return subprocess.CompletedProcess(cmd, 0)

            result = OVSX.publish_release(
                assets_dir=assets,
                ovsx=ovsx,
                dry_run=False,
                env={},
                query_fn=lambda: dict(state),
                publish_runner=fake_publish,
                verify_attempts=1,
                verify_delay=0,
                out=io.StringIO(),
            )
            self.assertTrue(result["prerelease"])
            self.assertTrue(all("--pre-release" not in cmd for cmd in commands))

    def test_partial_publish_recovery_skips_existing_targets(self):
        with tempfile.TemporaryDirectory() as tmp:
            assets = Path(tmp)
            MP_TEST.make_release_assets(assets, version="1.3.2")
            ovsx = fake_ovsx(assets)
            state = {"linux-x64": False, "darwin-arm64": False}
            commands = []

            def fake_publish(cmd, check=False):
                commands.append(cmd)
                vsix_name = Path(cmd[-1]).name
                for target in OVSX.OPENVSX_TARGETS:
                    if vsix_name == OVSX.MP.expected_filename(OVSX.DEFAULT_NAME, "1.3.2", target):
                        state[target] = False
                return subprocess.CompletedProcess(cmd, 0)

            result = OVSX.publish_release(
                assets_dir=assets,
                ovsx=ovsx,
                dry_run=False,
                env={},
                query_fn=lambda: dict(state),
                publish_runner=fake_publish,
                verify_attempts=1,
                verify_delay=0,
                out=io.StringIO(),
            )
            self.assertEqual(result["skipped"], ["linux-x64", "darwin-arm64"])
            self.assertEqual(result["published"], ["darwin-x64", "universal"])
            self.assertEqual(len(commands), 2)

    def test_partial_failure_reports_progress_and_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            assets = Path(tmp)
            MP_TEST.make_release_assets(assets, version="1.3.2")
            ovsx = fake_ovsx(assets)
            calls = 0

            def fake_publish(cmd, check=False):
                nonlocal calls
                calls += 1
                return subprocess.CompletedProcess(cmd, 0 if calls == 1 else 1)

            with self.assertRaisesRegex(
                OVSX.PublishError,
                r"failed publishing darwin-arm64.*published in this run: \['linux-x64'\].*not yet attempted: \['darwin-x64', 'universal'\]",
            ):
                OVSX.publish_release(
                    assets_dir=assets,
                    ovsx=ovsx,
                    dry_run=False,
                    env={},
                    query_fn=lambda: {},
                    publish_runner=fake_publish,
                    out=io.StringIO(),
                )

    def test_conflict_on_prerelease_mismatch_refuses_without_publishing(self):
        with tempfile.TemporaryDirectory() as tmp:
            assets = Path(tmp)
            MP_TEST.make_release_assets(assets, version="1.3.2", preview=False)
            ovsx = fake_ovsx(assets)
            called = []
            with self.assertRaisesRegex(OVSX.PublishError, "conflict.*refusing to overwrite"):
                OVSX.publish_release(
                    assets_dir=assets,
                    ovsx=ovsx,
                    dry_run=False,
                    env={},
                    query_fn=lambda: {"linux-x64": True},
                    publish_runner=lambda *a, **kw: called.append(a),
                    out=io.StringIO(),
                )
            self.assertEqual(called, [])

    def test_query_openvsx_versions_parses_targets_and_404s(self):
        def fake_fetch(url):
            if "/linux-x64/" in url:
                return 200, {"version": "1.3.2", "targetPlatform": "linux-x64", "preRelease": False}
            if "/universal/" in url:
                return 200, {"version": "1.3.2", "targetPlatform": "universal", "preRelease": False}
            return 404, None

        found = OVSX.query_openvsx_versions(
            "virgil-language-server", "virgil-lsp-vscode", "1.3.2", fetch_fn=fake_fetch
        )
        self.assertEqual(found, {"linux-x64": False, "universal": False})

    def test_query_openvsx_versions_rejects_mismatched_target(self):
        def bad_fetch(url):
            if "/linux-x64/" in url:
                return 200, {"version": "1.3.2", "targetPlatform": "darwin-arm64", "preRelease": False}
            return 404, None

        with self.assertRaisesRegex(OVSX.PublishError, "targetPlatform"):
            OVSX.query_openvsx_versions(
                "virgil-language-server", "virgil-lsp-vscode", "1.3.2", fetch_fn=bad_fetch
            )

    def test_post_publish_verification_retries_and_times_out(self):
        with tempfile.TemporaryDirectory() as tmp:
            assets = Path(tmp)
            MP_TEST.make_release_assets(assets, version="1.3.2")
            pkgs = OVSX.MP.select_and_verify_packages(assets)
            responses = [
                {"linux-x64": False},
                {t: False for t in OVSX.OPENVSX_TARGETS},
            ]
            sleeps = []
            verified = OVSX.verify_openvsx_listings(
                packages=pkgs,
                query_fn=lambda: responses.pop(0),
                attempts=3,
                delay_seconds=2.5,
                sleep_fn=lambda s: sleeps.append(s),
            )
            self.assertEqual(sorted(verified), sorted(OVSX.OPENVSX_TARGETS))
            self.assertEqual(sleeps, [2.5])

            with self.assertRaisesRegex(OVSX.PublishError, "missing targets on Open VSX: universal"):
                OVSX.verify_openvsx_listings(
                    packages=pkgs,
                    query_fn=lambda: {"linux-x64": False, "darwin-arm64": False, "darwin-x64": False},
                    attempts=2,
                    delay_seconds=0,
                    sleep_fn=lambda _: None,
                )

    def test_non_default_registry_url_is_passed_to_ovsx(self):
        with tempfile.TemporaryDirectory() as tmp:
            assets = Path(tmp)
            MP_TEST.make_release_assets(assets, version="1.3.2")
            pkgs = OVSX.MP.select_and_verify_packages(assets)
            cmd = OVSX.build_publish_command(
                Path("ovsx"), pkgs[0], registry_url="https://staging.open-vsx.example"
            )
            self.assertIn("--registryUrl", cmd)
            self.assertIn("https://staging.open-vsx.example", cmd)


if __name__ == "__main__":
    unittest.main()
