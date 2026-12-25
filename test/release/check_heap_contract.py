#!/usr/bin/env python3
# Copyright 2026 The Virgil Language Server Authors.
# SPDX-License-Identifier: Apache-2.0
"""Stop a Virgil pin bump that changes the collector we rely on.

`HostRuntime.manageHeap` (src/os/x86-64-linux and src/os/x86-64-darwin) writes
variables of the pinned runtime's semispace collector (ADR-0024). Nothing in
the compiler notices if a new pin changes what they mean, and a mistake can
corrupt the server's memory. So the reviewed sources are recorded here by hash.
When this fails, read the changes, check the rules listed at `manageHeap`, run
the HeapPolicy unit tests and test/protocol/idle_memory.py, and only then
record the hashes that this prints.

The record describes the pin. When the submodule is checked out at another
revision than the superproject's gitlink (as check_pin.py reads it), as the
advisory Virgil master workflow does, this says so in one line and skips.

It is a record of what was reviewed, not evidence that the policy works.
"""
import hashlib
import subprocess
import sys
from pathlib import Path

from check_pin import PinError, read_gitlink

ROOT = Path(__file__).resolve().parents[2]
VIRGIL = ROOT / 'vendor' / 'virgil'
REVIEWED = {
    'gc/SemiSpace.v3': '3247dc15dd85bc4f55172b64cce57d70f87bb7c7cf848609f41325f0a79aece6',
    'gc/RiGc.v3': '2fdc915ebf1915edb646938901590a7fb65d26e72ae52ca1cef57f253cae0799',
    'native/RiRuntime.v3': '340a45785aee34e631ef0f45ea89363086d892a6d6204e0ce5e46d3088fbf299',
}


def checked_out():
    """The submodule's revision, or None if it isn't a repository of its own."""
    run = subprocess.run(['git', '-C', str(VIRGIL), 'rev-parse', '--show-toplevel', 'HEAD'],
                         capture_output=True, text=True)
    lines = run.stdout.splitlines()
    if run.returncode != 0 or Path(lines[0]).resolve() != VIRGIL.resolve():
        return None
    return lines[1]


def main():
    try:
        link = read_gitlink(ROOT)
    except PinError as error:
        print(f'heap contract: cannot read the vendor/virgil gitlink: {error}', file=sys.stderr)
        return 1
    revision = checked_out()
    if link is not None and revision is not None and revision != link:
        print(f'heap contract: skipped, vendor/virgil is checked out at {revision}, not at the gitlink {link}')
        return 0
    root = VIRGIL / 'rt'
    changed = []
    for name, want in REVIEWED.items():
        path = root / name
        got = hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else 'missing'
        if got != want:
            changed.append(f"    '{name}': '{got}',")
    if changed:
        print('The pinned runtime files behind the heap policy (ADR-0024) changed.', file=sys.stderr)
        print(f'Review them as {Path(__file__).name} says, then record:', file=sys.stderr)
        print('\n'.join(changed), file=sys.stderr)
        return 1
    print('heap contract: the reviewed runtime sources are unchanged')
    return 0


if __name__ == '__main__':
    sys.exit(main())
