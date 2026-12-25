# Copyright 2026 The Virgil Language Server Authors.
# SPDX-License-Identifier: Apache-2.0

VIRGIL ?= vendor/virgil
# Host detection never selects the JVM target; V3C_TARGET=jvm does, and then
# builds into a directory of its own by default. See "The JVM target" below.
ifeq ($(V3C_TARGET),jvm)
BUILD  ?= build/jvm-target
else
BUILD  ?= build
endif
V3C    := scripts/v3c.sh
# Flags for every executable. The pinned runtime's unrolled GC clearing and
# copying loops still benefit from the global register allocator at the default
# optimization level. See docs/decisions/0015-gc-global-register-allocation.md.
V3C_FLAGS = '-global-regalloc=RiGc.*'

# Offline protocol shape budget; includes mandatory semantic/lifecycle oracles.
PROTOCOL_SHAPES_SEED  ?= 0
PROTOCOL_SHAPES_CASES ?= 2000
PROTOCOL_SHAPES = python3 test/protocol/shapes.py $(BUILD)/virgil-lsp --seed $(PROTOCOL_SHAPES_SEED) \
	--cases $(PROTOCOL_SHAPES_CASES) --artifacts $(BUILD)/protocol-shapes

# `make check-format` checks the tracked Virgil sources with `virgil-lsp format
# --check`, except under these directories, whose bytes and positions tests
# depend on (docs/decisions/0019-formatter.md, decision 6).
FORMAT_EXCLUDE = \
	vendor/ \
	test/fixtures/ \
	test/e2e/nvim/fixture/ \
	test/e2e/lazyvim/fixture/ \
	docs/examples/
CHECK_FORMAT = scripts/check-format.sh "$(BUILD)" $(foreach d,$(FORMAT_EXCLUDE),":(exclude)$(d)")

# Opt-in seeded source mutations, outside `make test`; see test/protocol/README.md.
SOURCE_MUTATIONS_SEED  ?= 20261028
SOURCE_MUTATIONS_CASES ?= 100

# Aeneas front end plus the libraries it depends on, as listed in the pinned
# checkout's aeneas/DEPS. lib/test is excluded here and added only to tests.
AENEAS_DEPS = $(filter-out lib/test/%,$(shell cat $(VIRGIL)/aeneas/DEPS 2>/dev/null))
AENEAS_SRC  = $(VIRGIL)/aeneas/src/*/*.v3 $(addprefix $(VIRGIL)/,$(AENEAS_DEPS))
# Virgil libraries the server uses that Aeneas does not.
VIRGIL_LIBS = $(VIRGIL)/lib/file/json/JsonParser.v3

# The host target, as scripts/v3c.sh selects it. Exported so that every
# compilation uses the same one. src/os/<target>/ holds its system calls.
ifndef V3C_TARGET
V3C_TARGET := $(shell scripts/v3c.sh -print-target 2>/dev/null)
endif
export V3C_TARGET
OS_SRC      = $(sort $(wildcard src/os/$(V3C_TARGET)/*.v3))

# The JVM target's runtime class and the JDK that compiles it and runs the
# jars. JVM_DEPS is a prerequisite of every executable, and empty for native
# targets, which need no JDK.
JAVA        ?= java
JAVAC       ?= $(JAVA) -m jdk.compiler/com.sun.tools.javac.Main
JAVAC_FLAGS  = -source 8 -target 8 -encoding UTF-8 -Xlint:all -Xlint:-options -Werror
JVM_RT_SRC   = $(sort $(wildcard src/os/jvm/*.java))
JVM_RT       = $(BUILD)/jvm/rt
# The JVM target's own build directory when a native one builds it.
JVM_BUILD   ?= $(BUILD)/jvm-target
ifeq ($(V3C_TARGET),jvm)
JVM_DEPS     = $(JVM_RT)/V3S_System.class
JVM_BUILD    = $(BUILD)
export JVM_RT JAVA
ifeq ($(BENCH),1)
$(error BENCH=1 needs a native target: the JVM target has no collection counts or allocation totals for the benchmark probes)
endif
endif

# src/main.v3 and src/worker/WorkerMain.v3 hold the entry points of the server
# and the analysis worker, and must be passed first. Make's sort orders by bytes,
# while sort(1) follows the locale, and the file order shapes the JVM build's
# class files: the release checks the packaged jars against the tested ones,
# which are built on another host.
ENTRY_SRC   = src/main.v3 src/worker/WorkerMain.v3
SERVER_LIB  = $(filter-out $(ENTRY_SRC) src/os/%,$(sort $(shell find src -name '*.v3'))) $(OS_SRC)
# The worker's heap, chosen from measurements in
# docs/decisions/0004-analysis-worker-process.md. The server keeps the default.
# The JVM target's worker gets its own -Xmx, adopted in #463 from
# docs/testing-notes/jvm-memory.md; scripts/v3c.sh sets the JVM server's.
ifeq ($(V3C_TARGET),jvm)
WORKER_HEAP ?= 256m
else
WORKER_HEAP ?= 384m
endif
# BENCH=1 is for a separate build directory only. Normal compilation removes
# BenchProbe and all its calls. GcStats.enabled counts bytes without verbose output.
BENCH ?= 0
# PARSE_REUSE=0 turns off lean parsing of unchanged files (AnalysisParseReuse),
# which is on by default, also for a separate build directory only.
PARSE_REUSE ?= 1
# MERGE=0 builds a server that never merges a partial analysis into a complete
# snapshot (AnalysisSnapshotMerge, ADR-0022), for A/B benchmarks, also for a
# separate build directory only.
MERGE ?= 1
# BODY_CHECKS=0 builds a server whose partial analyses always check every body
# (LspBodyChecks, ADR-0023), for A/B benchmarks, also for a separate build
# directory only.
BODY_CHECKS ?= 1
# HEAP_POLICY=0 builds a server and worker that fill their heaps before they
# collect and never return free pages (HeapPolicy, ADR-0024), also for a
# separate build directory only.
HEAP_POLICY ?= 1
# REUSE=0 builds a server that analyzes a project again at every save, open, or
# close, though no source changed (LspResultReuse), for A/B benchmarks, also for
# a separate build directory only.
REUSE ?= 1
comma := ,
ifeq ($(BENCH),1)
BENCH_FIELDS = BenchProbe.enabled=true,GcStats.enabled=true
endif
PARSE_FIELDS :=
ifeq ($(PARSE_REUSE),0)
PARSE_FIELDS := AnalysisParseReuse.DEFAULT=false
BENCH_FIELDS := $(if $(BENCH_FIELDS),$(BENCH_FIELDS)$(comma))$(PARSE_FIELDS)
endif
MERGE_FIELDS :=
ifeq ($(MERGE),0)
MERGE_FIELDS := AnalysisSnapshotMerge.DEFAULT=false
BENCH_FIELDS := $(if $(BENCH_FIELDS),$(BENCH_FIELDS)$(comma))$(MERGE_FIELDS)
endif
ifeq ($(BODY_CHECKS),0)
BENCH_FIELDS := $(if $(BENCH_FIELDS),$(BENCH_FIELDS)$(comma))LspBodyChecks.DEFAULT=false
endif
ifeq ($(HEAP_POLICY),0)
BENCH_FIELDS := $(if $(BENCH_FIELDS),$(BENCH_FIELDS)$(comma))HeapPolicy.DEFAULT=false
endif
ifeq ($(REUSE),0)
BENCH_FIELDS := $(if $(BENCH_FIELDS),$(BENCH_FIELDS)$(comma))LspResultReuse.DEFAULT=false
endif
ifneq ($(BENCH_FIELDS),)
BENCH_FLAGS = -redef-field=$(BENCH_FIELDS)
endif
# test/unit/main.v3 holds the test entry point and must be passed first.
TEST_SRC    = test/unit/main.v3 $(filter-out test/unit/main.v3,$(sort $(shell find test/unit -name '*.v3')))
BUILDINFO   = $(BUILD)/gen/BuildInfo.v3
# The unit tests compile as UNIT_SHARDS programs, $(BUILD)/unit-tests-0 and on,
# because one program holding them all outgrew the pinned compiler's fixed
# heap. Each holds the groups that test/unit/UnitShards.v3 puts in its shard;
# when a shard nears the limit again, raise the count. See docs/development.md.
UNIT_SHARDS ?= 2
UNIT_SHARD_INDEXES := $(shell UNIT_SHARDS='$(subst ','"'"',$(strip $(UNIT_SHARDS)))' \
	awk 'BEGIN { count = ENVIRON["UNIT_SHARDS"]; \
		if (count ~ /^[0123456789]+$$/ && count + 0 > 0) \
			for (i = 0; i < count + 0; i++) print i }')
ifeq ($(UNIT_SHARD_INDEXES),)
$(error UNIT_SHARDS must be a positive integer, not '$(UNIT_SHARDS)')
endif
UNIT_TEST_EXES = $(foreach i,$(UNIT_SHARD_INDEXES),$(BUILD)/unit-tests-$(i))
# The executables run-unit-tests runs, every shard in order. A plain = lets a
# command-line override work, and test_cleanup.py uses that to exercise the
# wrapper without the real tests.
UNIT_TESTS  = $(UNIT_TEST_EXES)
# How many unit-test groups run at once; empty means one for each CPU, up to 8.
UNIT_JOBS  ?=
# UNIT_SHUFFLE=1 shuffles the unit-test groups with a random seed; UNIT_SEED=N
# shuffles them with the given seed instead, and the two refuse to combine. Both
# print the seed, so a failing log says how to rerun the same order. Both empty
# (the default) runs the groups in deterministic sorted order.
UNIT_SHUFFLE ?=
UNIT_SEED    ?=
# How many other suites `make test` runs at once; empty means one for each CPU,
# up to 4.
SUITE_JOBS ?=
# Runs only shard I of N of the suites, e.g. `make test-suites SHARD=2/3`. The
# shards hold every suite once, balanced by the times in SUITE_TIMES; see
# docs/development.md#build-and-test.
SHARD ?=
SUITE_TIMES = test/suite-times.txt
# SUITE_REPORT=FILE writes a JSON report of the suites run, and SUITE_DIGESTS
# lists executables whose SHA-256 digests it records, for CI's shard check
# (test/suites.py --verify). Both are empty by default.
SUITE_REPORT ?=
SUITE_DIGESTS ?=

# The suites `make test` runs after the unit tests, through test/suites.py,
# each a quoted shell command. The longest on macOS CI come first, so that the
# short ones fill in at the end. Two long suites run in parts, so that no
# single suite sets the run's length: test_nvim_results.py by test class and
# test/cli/run.sh by section. test/test_suites.py checks that the parts cover
# every class and section. `make V3C_TARGET=jvm test` runs only the suites
# that the JVM build supports: native_only drops a suite there. See "The JVM
# target" below.
native_only = $(if $(filter jvm,$(V3C_TARGET)),,$(1))
SUITES = \
	'python3 test/e2e/test_nvim_results.py $(BUILD)/virgil-lsp StreamTest' \
	'test/release/run.sh' \
	'test/cli/run.sh $(BUILD)/virgil-lsp analyze' \
	'python3 scripts/bench-tolerance.py --smoke --exe $(BUILD)/virgil-lsp --output /dev/null' \
	'env VIRGIL_LSP_EXE=$(BUILD)/virgil-lsp python3 test/protocol/test_source_mutations.py' \
	'python3 test/protocol/worker.py $(BUILD)/virgil-lsp' \
	'python3 test/unit/test_run.py' \
	'test/cli/run.sh $(BUILD)/virgil-lsp format' \
	'python3 test/e2e/test_editor_results_render.py' \
	'python3 test/fixtures/projects/test_cleanup.py' \
	$(call native_only,'python3 test/format/corpus.py $(BUILD)/virgil-lsp') \
	'python3 test/test_suites.py' \
	'python3 test/e2e/test_nvim_results.py $(BUILD)/virgil-lsp ReaderTest TargetTest CheckLuaTest' \
	'python3 test/e2e/test_lazyvim_results.py' \
	'$(PROTOCOL_SHAPES)' \
	'python3 test/protocol/outline_parse_budget.py $(BUILD)/virgil-lsp' \
	'python3 test/benchmarks/test_client.py' \
	'python3 test/protocol/inlay_hints.py $(BUILD)/virgil-lsp' \
	'test/protocol/run.sh $(BUILD)/virgil-lsp' \
	'python3 test/diagnostics/run.py $(BUILD)/virgil-lsp' \
	'python3 test/e2e/test_editor_results.py' \
	'python3 test/e2e/clean-install/test_install.py' \
	'python3 test/e2e/test_coverage.py' \
	'python3 test/benchmarks/test_report.py' \
	'$(BUILD)/type-depth-probe' \
	'python3 test/test_git_hooks.py' \
	'python3 test/protocol/formatting.py $(BUILD)/virgil-lsp' \
	'python3 test/protocol/fingerprints.py $(BUILD)/virgil-lsp' \
	'python3 test/test_ci_budgets.py' \
	'python3 test/protocol/out_of_sync_edits.py $(BUILD)/virgil-lsp' \
	'python3 test/protocol/document_symbol_budget.py $(BUILD)/virgil-lsp' \
	'python3 test/protocol/current_repair.py $(BUILD)/virgil-lsp' \
	'test/cli/run.sh $(BUILD)/virgil-lsp basics stdio' \
	'test/e2e/nvim/run.sh $(BUILD)/virgil-lsp' \
	'python3 test/benchmarks/test_tolerance.py' \
	'python3 test/protocol/body_fallback.py $(BUILD)/virgil-lsp' \
	'python3 test/protocol/semantic_tokens.py $(BUILD)/virgil-lsp' \
	'python3 test/test_gh_retry.py' \
	'python3 test/protocol/bundled_library.py $(BUILD)/virgil-lsp' \
	'python3 scripts/bench-lsp.py --smoke --exe $(BUILD)/virgil-lsp --output /dev/null' \
	'python3 test/protocol/target_analysis.py $(BUILD)/virgil-lsp' \
	'python3 test/protocol/implementation.py $(BUILD)/virgil-lsp' \
	'$(CHECK_FORMAT)' \
	'python3 test/protocol/call_hierarchy.py $(BUILD)/virgil-lsp' \
	$(call native_only,'python3 test/protocol/coordinates.py $(BUILD)/virgil-lsp') \
	'python3 test/protocol/type_hierarchy.py $(BUILD)/virgil-lsp' \
	'python3 test/protocol/test_reply_shapes.py' \
	'python3 test/protocol/type_definition.py $(BUILD)/virgil-lsp' \
	'python3 test/protocol/capacity_warning.py $(BUILD)/virgil-lsp' \
	'python3 test/protocol/client_initialization.py $(BUILD)/virgil-lsp' \
	'python3 test/protocol/folding_ranges.py $(BUILD)/virgil-lsp' \
	'python3 test/test_vscode_relaunch_rate.py' \
	$(call native_only,'$(BUILD)/retain-probe') \
	'python3 test/e2e/clean-install/test_readme.py' \
	'python3 test/protocol/code_actions.py $(BUILD)/virgil-lsp' \
	'python3 test/protocol/first_project.py $(BUILD)/virgil-lsp' \
	$(call native_only,'python3 test/protocol/idle_memory.py $(BUILD)/virgil-lsp') \
	'python3 test/protocol/selection_ranges.py $(BUILD)/virgil-lsp'
RUN_SUITES = python3 test/suites.py $(if $(SUITE_JOBS),--jobs=$(SUITE_JOBS)) \
  $(if $(SHARD),--shard=$(SHARD) --times=$(SUITE_TIMES)) \
  $(if $(SUITE_REPORT),--report=$(SUITE_REPORT)) $(foreach f,$(SUITE_DIGESTS),--record-digest=$(f)) $(SUITES)

.PHONY: $(BUILD)/unit-tests all test test-suites print-suites print-format-exclude install-hooks check-format test-protocol-shapes test-source-mutations test-unit run-unit-tests test-nvim test-lazyvim check-virgil buildinfo project-fixtures print-worker-heap clean

all: $(BUILD)/virgil-lsp $(BUILD)/virgil-lsp-worker

$(BUILD)/benchmark-build.json: $(BUILD)/virgil-lsp $(BUILD)/virgil-lsp-worker
	python3 scripts/bench-build-info.py $(BUILD) $(WORKER_HEAP) $(BENCH) $(if $(PARSE_FIELDS),0,1) $(V3C_TARGET) $(V3C_FLAGS) $(BENCH_FLAGS) -- \
	  $(SERVER_LIB) $(BUILDINFO) $(AENEAS_SRC) $(VIRGIL_LIBS)

# One command builds the opt-in probes and runs all corpus/scenario blocks.
.PHONY: bench bench-build bench-metadata
bench-metadata: $(BUILD)/benchmark-build.json

bench-build:
	$(MAKE) BUILD=$(BUILD)/bench BENCH=1 all bench-metadata

bench: bench-build
	python3 scripts/bench-lsp.py --exe $(BUILD)/bench/virgil-lsp --require-probes $(BENCH_ARGS)

check-virgil:
	@test -f $(VIRGIL)/aeneas/DEPS || { \
	  echo "error: Virgil sources not found at $(VIRGIL)"; \
	  echo "       run: git submodule update --init --recursive"; exit 1; }

buildinfo: check-virgil
	@mkdir -p $(BUILD)/gen
	@scripts/gen-buildinfo.sh $(BUILDINFO)

$(BUILD)/virgil-lsp: buildinfo src/main.v3 $(SERVER_LIB) $(JVM_DEPS)
	$(V3C) $(V3C_FLAGS) $(BENCH_FLAGS) -output=$(BUILD) -program-name=virgil-lsp \
	  src/main.v3 $(SERVER_LIB) $(BUILDINFO) $(AENEAS_SRC) $(VIRGIL_LIBS)

# The server starts this executable from its own directory.
$(BUILD)/virgil-lsp-worker: buildinfo src/worker/WorkerMain.v3 $(SERVER_LIB) $(JVM_DEPS)
	$(V3C) $(V3C_FLAGS) $(BENCH_FLAGS) -heap-size=$(WORKER_HEAP) -output=$(BUILD) -program-name=virgil-lsp-worker \
	  src/worker/WorkerMain.v3 $(SERVER_LIB) $(BUILDINFO) $(AENEAS_SRC) $(VIRGIL_LIBS)

# The real worker, with deterministic stalls enabled only for tests. Share the
# normal worker's sources, heap and build info so the server accepts its hello.
$(BUILD)/stall/virgil-lsp-worker: buildinfo src/worker/WorkerMain.v3 $(SERVER_LIB) $(JVM_DEPS)
	@mkdir -p $(BUILD)/stall
	$(V3C) $(V3C_FLAGS) -redef-field=$(if $(PARSE_FIELDS),$(PARSE_FIELDS)$(comma))WorkerStall.enabled=true \
	  -heap-size=$(WORKER_HEAP) -output=$(BUILD)/stall -program-name=virgil-lsp-worker \
	  src/worker/WorkerMain.v3 $(SERVER_LIB) $(BUILDINFO) $(AENEAS_SRC) $(VIRGIL_LIBS)

# The server with the format command's test hook enabled, for the native CLI
# tests of format --write (src/workspace/FormatHook.v3). Ordinary builds
# compile the hook and its options out. Native targets only: nothing uses a
# JVM build with the hook, so none can be made.
ifneq ($(V3C_TARGET),jvm)
$(BUILD)/format-hook/virgil-lsp: buildinfo src/main.v3 $(SERVER_LIB)
	@mkdir -p $(BUILD)/format-hook
	$(V3C) $(V3C_FLAGS) -redef-field=FormatHook.enabled=true -output=$(BUILD)/format-hook -program-name=virgil-lsp \
	  src/main.v3 $(SERVER_LIB) $(BUILDINFO) $(AENEAS_SRC) $(VIRGIL_LIBS)
endif

project-fixtures:
	python3 test/fixtures/projects/prepare.py $(BUILD)

# One unit-test shard. Its number reaches UnitShards at compile time, so the
# registrations of the other shards' tests drop them before anything is lowered.
# Aeneas keeps only the last -redef-field, so BENCH_FIELDS joins the shard's.
# `make -j` compiles the shards at once.
$(UNIT_TEST_EXES): $(BUILD)/unit-tests-%: buildinfo project-fixtures $(TEST_SRC) $(SERVER_LIB) $(JVM_DEPS)
	$(V3C) $(V3C_FLAGS) -redef-field=$(if $(BENCH_FIELDS),$(BENCH_FIELDS)$(comma))UnitShards.count=$(words $(UNIT_SHARD_INDEXES)),UnitShards.index=$* \
	  -output=$(BUILD) -program-name=unit-tests-$* \
	  $(TEST_SRC) $(SERVER_LIB) $(BUILDINFO) $(AENEAS_SRC) $(VIRGIL_LIBS) $(VIRGIL)/lib/test/*.v3

# Builds every shard; there is no single unit-test program any more.
$(BUILD)/unit-tests: $(UNIT_TEST_EXES)

# A separate process is essential: prior analyses could hide the initial static
# cache roots in the heap baseline. The probe also accepts source-file arguments.
$(BUILD)/retain-probe: buildinfo test/analysis/RetainProbe.v3 $(SERVER_LIB) $(JVM_DEPS)
	$(V3C) $(V3C_FLAGS) $(BENCH_FLAGS) -output=$(BUILD) -program-name=retain-probe \
	  test/analysis/RetainProbe.v3 $(SERVER_LIB) $(BUILDINFO) $(AENEAS_SRC) $(VIRGIL_LIBS)

$(BUILD)/type-depth-probe: buildinfo test/analysis/TypeDepthProbe.v3 $(SERVER_LIB) $(JVM_DEPS)
	$(V3C) $(V3C_FLAGS) -heap-size=1g -output=$(BUILD) -program-name=type-depth-probe \
	  test/analysis/TypeDepthProbe.v3 $(SERVER_LIB) $(BUILDINFO) $(AENEAS_SRC) $(VIRGIL_LIBS)

# Formats many files in one process for test/format/corpus.py.
$(BUILD)/format-corpus-probe: buildinfo test/format/FormatCorpusProbe.v3 $(SERVER_LIB) $(JVM_DEPS)
	$(V3C) $(V3C_FLAGS) -output=$(BUILD) -program-name=format-corpus-probe \
	  test/format/FormatCorpusProbe.v3 $(SERVER_LIB) $(BUILDINFO) $(AENEAS_SRC) $(VIRGIL_LIBS)

# The unit tests need two fixture directories to be unreadable. test/unit/run.py
# applies that for the test processes only and restores it however they end, so
# the build directory stays removable. Without ARGS, it runs each group of tests
# in a process of its own, in its shard, UNIT_JOBS at once, and lists the slowest
# tests. set -f keeps ARGS patterns away from the shell's pathname expansion
# while word splitting still separates several of them. Pass a glob with ARGS,
# e.g. `make test-unit ARGS='ProjectExpansion:*'`, to run the matches in one
# process for each shard that holds some.
run-unit-tests:
	set -f; python3 test/unit/run.py $(if $(UNIT_JOBS),--jobs=$(UNIT_JOBS)) \
	    $(if $(UNIT_SEED),--seed=$(UNIT_SEED)) $(if $(filter 1,$(UNIT_SHUFFLE)),--shuffle) \
	    $(BUILD) $(UNIT_TESTS) -- $(ARGS)

test-unit: $(UNIT_TEST_EXES) $(BUILD)/virgil-lsp-worker $(BUILD)/stall/virgil-lsp-worker
	$(MAKE) --no-print-directory run-unit-tests

# Unit and CLI tests start the worker next to their executables. The unit tests
# run first, since they use every CPU themselves. The JVM build runs only the
# suites: the unit tests and retain-probe measure the native collector's heap
# and allocation, so they don't build for it (docs/development.md). The
# formatter corpus check doesn't depend on the target, so it runs natively only.
# test-suites runs the suites without the unit tests, or one SHARD of them.
ifeq ($(V3C_TARGET),jvm)
SUITE_EXES = $(BUILD)/virgil-lsp $(BUILD)/virgil-lsp-worker $(BUILD)/stall/virgil-lsp-worker $(BUILD)/type-depth-probe
test: $(SUITE_EXES)
	$(RUN_SUITES)
else
SUITE_EXES = $(BUILD)/virgil-lsp $(BUILD)/virgil-lsp-worker $(BUILD)/stall/virgil-lsp-worker $(BUILD)/retain-probe $(BUILD)/type-depth-probe \
  $(BUILD)/format-corpus-probe $(BUILD)/format-hook/virgil-lsp
test: $(SUITE_EXES) $(UNIT_TEST_EXES)
	$(MAKE) --no-print-directory run-unit-tests ARGS=
	$(RUN_SUITES)
endif
test-suites: $(SUITE_EXES)
	$(RUN_SUITES)

# Prints each suite's command on a line of its own, for test/test_suites.py.
print-suites:
	@printf '%s\n' $(SUITES)

# Prints each FORMAT_EXCLUDE directory on a line of its own, so that
# .githooks/pre-commit shares the exclusion list with make check-format.
print-format-exclude:
	@printf '%s\n' $(FORMAT_EXCLUDE)

# Points git at the tracked hooks in .githooks/. Skip once with --no-verify,
# or disable with `git config --unset core.hooksPath`.
install-hooks:
	@git config core.hooksPath .githooks
	@echo "git hooks: core.hooksPath set to .githooks (pre-commit, pre-push)"
	@echo "         skip one commit/push with --no-verify, or disable with"
	@echo "         git config --unset core.hooksPath"

# Seed and total budget are overridable for wider deterministic local runs.
test-protocol-shapes: $(BUILD)/virgil-lsp $(BUILD)/virgil-lsp-worker
	$(PROTOCOL_SHAPES)

# Also a suite of `make test`.
check-format: $(BUILD)/virgil-lsp
	$(CHECK_FORMAT)

# Not part of `make test` or CI. Pass SOURCE_MUTATIONS_ARGS for other bounds,
# --stress, or --replay CASE.json.
test-source-mutations: $(BUILD)/virgil-lsp $(BUILD)/virgil-lsp-worker
	python3 test/protocol/source_mutations.py $(BUILD)/virgil-lsp --seed $(SOURCE_MUTATIONS_SEED) \
	  --cases $(SOURCE_MUTATIONS_CASES) --artifacts $(BUILD)/source-mutations $(SOURCE_MUTATIONS_ARGS)

# Optional locally; CI sets REQUIRE_NVIM=1 so a missing/old editor fails.
test-nvim: $(BUILD)/virgil-lsp $(BUILD)/virgil-lsp-worker
	test/e2e/nvim/run.sh $(BUILD)/virgil-lsp

# Not part of `make test`: needs tmux and GitHub access, and takes about a
# minute. CI runs it in a job of its own (test/e2e/lazyvim/README.md#ci).
test-lazyvim: $(BUILD)/virgil-lsp $(BUILD)/virgil-lsp-worker
	test/e2e/lazyvim/run.sh $(BUILD)/virgil-lsp

# The JVM target's runtime class, src/os/jvm/V3S_System.java, and its tests.
# Not part of `make test`: they need a JDK, which only the JVM target does.
# The class is built for Java 8, the level of upstream's rt/jvm/Makefile. The
# default JAVAC needs JDK 9 or later; set JAVA or JAVAC to use another JDK.
.PHONY: jvm-runtime test-jvm-runtime jvm test-jvm
# Every class file in $(JVM_RT) belongs in each jar, not only V3S_System.class.
jvm-runtime: $(JVM_RT)/V3S_System.class

$(JVM_RT)/V3S_System.class: $(JVM_RT_SRC)
	rm -rf $(JVM_RT) && mkdir -p $(JVM_RT)
	$(JAVAC) $(JAVAC_FLAGS) -d $(JVM_RT) $(JVM_RT_SRC)

# Pass ARGS to run only the tests whose names contain one of its words.
test-jvm-runtime: jvm-runtime check-virgil
	rm -rf $(BUILD)/jvm/upstream $(BUILD)/jvm/test && mkdir -p $(BUILD)/jvm/upstream $(BUILD)/jvm/test
	$(JAVAC) -source 8 -target 8 -nowarn -Xlint:-options -d $(BUILD)/jvm/upstream $(VIRGIL)/rt/jvm/src/V3S_System.java
	$(JAVAC) $(JAVAC_FLAGS) -cp $(JVM_RT) -d $(BUILD)/jvm/test test/jvm/V3SSystemTest.java
	$(JAVA) -cp $(JVM_RT):$(BUILD)/jvm/test -Djava.io.tmpdir=$${TMPDIR:-/tmp} \
	  -Dv3s.runtime.classes=$(JVM_RT) \
	  -Dv3s.upstream.classes=$(BUILD)/jvm/upstream \
	  V3SSystemTest $(ARGS) </dev/null

# The JVM target, for development: `make jvm` builds the server and worker
# from the same sources and build information as `make`, as jars with
# launchers, in $(JVM_BUILD). `make V3C_TARGET=jvm <target>` builds or runs
# any other target for it, such as `test`, in build/jvm-target by default.
# test-jvm runs the runtime's tests, the JVM server/worker smoke test, and
# the parser guard's deep-start regression on the default JVM thread stack.
# Neither the JVM build nor its tests are part of `make test`; both need a JDK.
ifeq ($(V3C_TARGET),jvm)
jvm: all
else
jvm:
	$(MAKE) --no-print-directory V3C_TARGET=jvm BUILD=$(JVM_BUILD) all
endif

# The smoke test expects the JVM default WORKER_HEAP unless one is given.
test-jvm: test-jvm-runtime jvm
	python3 test/jvm/smoke.py $(JVM_BUILD)/virgil-lsp \
	  $(if $(filter-out file,$(origin WORKER_HEAP)),--worker-heap=$(WORKER_HEAP))
	JAVA='$(JAVA)' JAVAC='$(JAVAC)' python3 test/jvm/deepstart.py $(JVM_BUILD)/virgil-lsp.jar

# scripts/package-release.sh records the worker heap in its build manifest.
print-worker-heap:
	@echo '$(WORKER_HEAP)'

clean:
	python3 test/fixtures/projects/prepare.py $(BUILD) --cleanup
	rm -rf $(BUILD)
