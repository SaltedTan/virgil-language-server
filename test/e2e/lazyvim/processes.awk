# Copyright 2026 The Virgil Language Server Authors.
# SPDX-License-Identifier: Apache-2.0
#
# run_processes in run.sh supplies the process table, the recorded PIDs (P),
# the groups already checked (C), the work directory (W) and the mode (M).

# tmux and the anchor can name a work directory containing "virgil-lsp".
# Ignore each literal prefix, but keep the executable name after it.
function server_command(cmd,    at) {
  while (work != "" && (at = index(cmd, work))) {
    if (index(substr(cmd, 1, at - 1), "virgil-lsp")) return 1
    cmd = substr(cmd, at + length(work))
  }
  return index(cmd, "virgil-lsp")
}

BEGIN {
  work = ENVIRON["W"]
  n = split(ENVIRON["P"], line, "\n")
  for (i = 1; i <= n; i++) {
    if (split(line[i], f, " ") < 3) continue
    if (f[3] != "nvim") server[f[2]] = 1
    else { nvim[f[1]] = f[2]; anchor[f[1]] = f[4]; if (f[4] != "") run[f[4]] = f[1] }
  }
}
{
  cmd = $0
  sub(/^ *[0-9]+ +[0-9]+ +[^ ]+ +/, "", cmd)
  pid[NR] = $1; pgid[NR] = $2; command[NR] = cmd
  if (($1 in run) && $2 == nvim[run[$1]] && $3 !~ /^Z/ && cmd == (work run[$1] ".anchor 86400"))
    counts[run[$1]] = 1
}
END {
  if (ENVIRON["M"] == "groups") {
    for (r in nvim) {
      if (index(ENVIRON["C"], " " r " ")) continue
      if (r in counts) print "+", r, anchor[r]; else print "-", r
    }
    exit
  }
  for (r in counts) group[nvim[r]] = 1
  for (i = 1; i <= NR; i++) {
    if (ENVIRON["M"] == "servers" && !server_command(command[i])) continue
    if ((pgid[i] in group) || ((pid[i] in server) && index(command[i], "virgil-lsp")) ||
      index(command[i], work))
      print pid[i], command[i]
  }
}
