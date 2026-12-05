#!/usr/bin/env bash
# Copyright 2026 The Virgil Language Server Authors.
# SPDX-License-Identifier: Apache-2.0
#
# Runs a gh command, retrying transient failures, for read-only calls only.
# A call that changes something may have succeeded on the server before the
# error, and a retry would repeat that change.
#
#   scripts/gh-retry.sh <gh arguments...>
#
# Each attempt's standard output goes to a temporary file, so only the
# successful attempt's output reaches standard output, byte for byte, and a
# failed paginated call's partial pages are discarded. Each attempt's standard
# error passes through. An attempt is retried at most twice: the delays before
# the second and third attempts are the seconds in GH_RETRY_DELAYS, which
# defaults to "5 15". With no arguments it prints a usage line and exits 2.
set -u

if [ "$#" -eq 0 ]; then
    echo "usage: $0 <gh arguments...>" >&2
    exit 2
fi

temporary=$(mktemp "${TMPDIR:-/tmp}/gh-retry.XXXXXX") || exit 1
trap 'rm -f -- "$temporary"' EXIT

delays=${GH_RETRY_DELAYS:-5 15}
delay_list=()
IFS=' ' read -r -a delay_list <<< "$delays"

attempt=1
while [ "$attempt" -le 3 ]; do
    gh "$@" > "$temporary"
    status=$?
    if [ "$status" -eq 0 ]; then
        cat "$temporary"
        exit "$?"
    fi
    if [ "$attempt" -ge 3 ]; then
        exit "$status"
    fi
    case $attempt in
        1) delay=${delay_list[0]:-0} ;;
        2) delay=${delay_list[1]:-0} ;;
    esac
    echo "gh-retry: attempt $attempt failed with exit status $status; retrying in ${delay}s" >&2
    sleep "$delay"
    attempt=$((attempt + 1))
done
