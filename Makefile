# SPDX-License-Identifier: Apache-2.0

CC ?= cc
AR ?= ar
AS ?= as
ASFLAGS ?= --64
CFLAGS ?= -O2 -g
JS_RUNTIME ?= bun
TSAN_CC ?= clang-20
STRICT = -std=c99 -pedantic-errors -Wall -Wextra -Werror -Wstrict-prototypes -Wmissing-prototypes -Wshadow -Wvla
PROFILE ?= linux_x64
AMALGAMATION ?= 1
ifeq ($(PROFILE),linux_x64)
BUILD ?= build
PLATFORM = posix
EXE =
HOST_EXTRA =
RUN_LDFLAGS = -rdynamic
RUN_LIBS = -ldl -lffi
API_ROOT = .
SEED_IMPORT =
HOST_LIBS = -ldl
EVAL_EXPORT = -rdynamic
TEST_GROUP = all
HOST_FAILURE = /dev/full
ARENA_TEST = $(BUILD)/arena_test$(EXE)
else ifeq ($(PROFILE),windows_x64)
BUILD ?= build/windows
PLATFORM = windows
EXE = .exe
HOST_EXTRA = $(BUILD)/windows_io.o
# The seed owns the thread stack required by the default evaluator depth limit.
RUN_LDFLAGS = -municode -Wl,--stack,8388608 -Wl,--exclude-all-symbols -Wl,--out-implib,$(BUILD)/crust.exe.a
RUN_LIBS = -lffi -lbcrypt
API_ROOT = $(BUILD)/profile
HOST_LIBS = -lbcrypt
EVAL_EXPORT = -Wl,--export-all-symbols
TEST_GROUP = semantic
HOST_FAILURE = $(BUILD)
X64_FORMAT = coff
SEED_IMPORT = $(BUILD)/crust.exe.a
SEED_EXPORTS = $(API_ROOT)/include/host_exports.def
CPPFLAGS += -I$(API_ROOT)/include

else
$(error Unsupported PROFILE '$(PROFILE)'; expected linux_x64 or windows_x64)
endif
CPPFLAGS += -Iinclude $(FFI_CFLAGS)
ifeq ($(AMALGAMATION),1)
CORE = $(BUILD)/crust0_amalg.o $(BUILD)/profile_$(PROFILE).o
else ifeq ($(AMALGAMATION),0)
CORE = $(BUILD)/core.o $(BUILD)/read.o $(BUILD)/check.o $(BUILD)/profile_$(PROFILE).o
else
$(error Unsupported AMALGAMATION '$(AMALGAMATION)'; expected 0 or 1)
endif
RUNNER = $(BUILD)/eval.o $(BUILD)/eval_ffi.o $(BUILD)/run.o $(BUILD)/run_$(PLATFORM).o
HOST = $(BUILD)/host.o $(BUILD)/host_$(PLATFORM).o $(HOST_EXTRA)
PRELUDE = $(addprefix $(API_ROOT)/,api/crust0.crs api/crust0_host.crs api/crust0_eval.crs api/crust0_run.crs) stages/host_$(PLATFORM).crs stages/host.crs
API_HEADERS = $(addprefix include/,$(addsuffix .h,crust0 crust0_host crust0_x64 crust0_stage crust0_eval crust0_run))
API_GENERATED = $(addprefix $(API_ROOT)/,$(patsubst include/%.h,api/%.crs,$(API_HEADERS)) include/crust0_abi.h include/host_symbols.inc stages/asm/model.crs) $(SEED_EXPORTS)
C_LIBRARY = $(or $(shell python3 tests/prepare.py --build $(BUILD) --sources c/package.crs),$(error Stage package query failed))
RESOURCE_EXPORTS = $(or $(shell python3 tests/prepare.py --build $(BUILD) --exports resources/package.crs),$(error Stage package query failed))
OVERLOAD_EXPORTS = $(or $(shell python3 tests/prepare.py --build $(BUILD) --exports overload/package.crs),$(error Stage package query failed))
C_STAGE = $(C_LIBRARY) stages/c/main.crs
ASM_LIBRARY = $(or $(shell python3 tests/prepare.py --build $(BUILD) --sources asm/package.crs),$(error Stage package query failed))
READER = $(or $(shell python3 tests/prepare.py --build $(BUILD) --sources reader/package.crs),$(error Stage package query failed))
HIGHLIGHT = $(or $(shell python3 tests/prepare.py --build $(BUILD) --sources highlight/package.crs),$(error Stage package query failed))
CCN = $(or $(shell python3 tests/prepare.py --build $(BUILD) --sources ccn/package.crs),$(error Stage package query failed))
SOURCE = $(or $(shell python3 tests/prepare.py --build $(BUILD) --sources source/package.crs),$(error Stage package query failed))
RESOURCE_LIBRARY = $(or $(shell python3 tests/prepare.py --build $(BUILD) --sources resources/package.crs),$(error Stage package query failed))
OVERLOAD = $(or $(shell python3 tests/prepare.py --build $(BUILD) --sources overload/local-sources.crs),$(error Stage package query failed))
OVERLOAD_LIBRARY = $(or $(shell python3 tests/prepare.py --build $(BUILD) --sources overload/package.crs),$(error Stage package query failed))
OVERLOAD_RESOURCE_LIBRARY = $(or $(shell python3 tests/prepare.py --build $(BUILD) --sources overload/resources-package.crs),$(error Stage package query failed))

.PHONY: all clean check witness api test-tools check-highlight check-ccn check-vscode check-overload check-overload-alloc check-c check-stage check-examples check-resources check-resource-alloc check-reader check-modules check-native check-asm check-cache
.PHONY: amalgamate check-amalgamation FORCE
all: $(BUILD)/crust$(EXE) $(SEED_IMPORT)

.PHONY: fetch-llvm-release fetch-llvm-main check-llvm-fetch
fetch-llvm-release:
	python3 tools/fetch_llvm.py release --directory '$(BUILD)/toolchains/llvm'

fetch-llvm-main:
	python3 tools/fetch_llvm.py main --directory '$(BUILD)/toolchains/llvm'

check-llvm-fetch:
	python3 tests/llvm_fetch.py

.PHONY: test-tools
test-tools: $(BUILD)/crust$(EXE) $(BUILD)/libcrust0.a $(BUILD)/libcrust0_host.a $(BUILD)/libcrust0_run.a
	python3 tests/prepare.py --build $(BUILD) --cflags='$(CFLAGS)' --ldflags='$(LDFLAGS)'

# Give prepared outputs an explicit recipe. On a later Windows build, Make's
# implicit C rule would overwrite the ASM object and discard its symbol map.
$(BUILD)/crust-c$(EXE) $(BUILD)/crust-c-seed$(EXE) $(BUILD)/crust-highlight$(EXE) $(BUILD)/crust-ccn$(EXE) $(BUILD)/crust-resource$(EXE) $(BUILD)/crust-overload$(EXE) $(BUILD)/crust-overload-resource$(EXE) $(BUILD)/crust-asm-library.o: test-tools
	@test -s '$@' || { echo 'test-tools failed to produce $@' >&2; exit 1; }

$(API_GENERATED) &: tools/api.py $(API_HEADERS)
	python3 tools/api.py --profile $(PROFILE) --output-root $(API_ROOT)

$(BUILD)/run_$(PLATFORM).o: $(API_ROOT)/include/crust0_abi.h $(API_ROOT)/include/host_symbols.inc

$(BUILD):
	mkdir -p $@

$(BUILD)/%.o: src/%.c include/crust0.h | $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(STRICT) -MMD -MP -c $< -o $@

crust0_amalg.c: tools/amalgamate.py src/core.c src/read.c src/check.c
	python3 tools/amalgamate.py

amalgamate:
	python3 tools/amalgamate.py

$(BUILD)/crust0_amalg.o: crust0_amalg.c | $(BUILD)
	$(CC) $(CPPFLAGS) -Isrc $(CFLAGS) $(STRICT) -MMD -MP -c $< -o $@

# A mode change must relink even when the other mode's objects already exist.
$(BUILD)/core-mode: FORCE | $(BUILD)
	@set -e; crust_mode_tmp='$@.tmp.'$$$$; \
	trap 'rm -f "$$crust_mode_tmp"' 0; \
	printf '%s\n' '$(PROFILE) $(AMALGAMATION)' > "$$crust_mode_tmp"; \
	if ! cmp -s "$$crust_mode_tmp" '$@'; then mv "$$crust_mode_tmp" '$@'; fi

$(BUILD)/crust$(EXE) $(BUILD)/crust0$(EXE) $(BUILD)/libcrust0.a: $(BUILD)/core-mode

$(HOST): $(BUILD)/%.o: runtime/%.c include/crust0_host.h | $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(STRICT) -MMD -MP -c $< -o $@

$(BUILD)/crust0$(EXE): $(BUILD)/crust-asm-library.o $(CORE) $(BUILD)/driver.o $(BUILD)/driver_$(PLATFORM).o $(HOST)
	$(CC) $(CFLAGS) $(filter-out $(BUILD)/core-mode,$^) $(LDFLAGS) $(HOST_LIBS) -o $@

$(BUILD)/prelude.inc: tools/prelude.py $(PRELUDE) | $(BUILD)
	python3 tools/prelude.py $@ --profile $(PROFILE) --api-root $(API_ROOT)

$(BUILD)/run_main.o: CPPFLAGS += -I$(BUILD)
$(BUILD)/run_main.o: $(BUILD)/prelude.inc

$(BUILD)/crust$(EXE) $(SEED_IMPORT) &: $(CORE) $(RUNNER) $(BUILD)/run_main.o $(BUILD)/run_entry_$(PLATFORM).o $(HOST) $(SEED_EXPORTS) Makefile
	$(CC) $(CFLAGS) $(filter-out $(BUILD)/core-mode Makefile,$^) $(RUN_LDFLAGS) $(LDFLAGS) $(FFI_LDFLAGS) $(RUN_LIBS) -o $(BUILD)/crust$(EXE)

$(BUILD)/libcrust0_run.a: $(RUNNER)
	rm -f $@
	$(AR) rcs $@ $^

$(BUILD)/libcrust0.a: $(CORE) Makefile
	rm -f $@
	$(AR) rcs $@ $(CORE)

$(BUILD)/libcrust0_host.a: $(HOST)
	$(AR) rcs $@ $^

$(BUILD)/windows_library.dll: tests/windows_library.c tests/native.c $(API_ROOT)/include/crust0_abi.h
	$(CC) $(CPPFLAGS) $(CFLAGS) $(STRICT) -shared -Wl,--export-all-symbols tests/windows_library.c tests/native.c $(LDFLAGS) -o $@

$(BUILD)/windows_seed.exe: tests/windows_seed.c $(CORE) $(RUNNER) $(HOST) $(BUILD)/driver_windows.o $(BUILD)/core-mode
	$(CC) $(CPPFLAGS) $(CFLAGS) $(STRICT) $(filter-out $(BUILD)/core-mode,$^) $(LDFLAGS) $(FFI_LDFLAGS) -lffi -lbcrypt -o $@

$(BUILD)/windows_process.exe: tests/windows_process.c Makefile | $(BUILD)
	$(CC) $(CFLAGS) $(STRICT) -municode $< $(LDFLAGS) -o $@

$(BUILD)/windows_cache_fixture.exe: tests/windows_cache_fixture.c $(API_ROOT)/include/crust0_abi.h Makefile | $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(STRICT) $< -municode $(LDFLAGS) -o $@

$(BUILD)/windows_cache_fixture.dll: tests/windows_cache_fixture.c $(API_ROOT)/include/crust0_abi.h Makefile | $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(STRICT) $< -shared -Wl,--export-all-symbols $(LDFLAGS) -o $@

$(BUILD)/libcrust_asm.a: $(BUILD)/crust-asm-library.o
	$(AR) rcs $@ $^


# Native test drivers embed stage sources. Rebuild after source package preparation.
$(BUILD)/crust-ownership-generics-test$(EXE): tests/ownership_generics_driver-package.crs test-tools
	python3 tests/prepare.py --build $(BUILD) --compile-package tests/ownership_generics_driver-package.crs --output $@ --cflags='$(CFLAGS)' --ldflags='$(BUILD)/libcrust0.a $(BUILD)/libcrust0_host.a $(HOST_LIBS) $(LDFLAGS)'

$(BUILD)/crust-conditional-test$(EXE): tests/conditional_driver-package.crs test-tools
	python3 tests/prepare.py --build $(BUILD) --compile-package tests/conditional_driver-package.crs --output $@ --cflags='$(CFLAGS)' --ldflags='$(BUILD)/libcrust0.a $(BUILD)/libcrust0_host.a $(HOST_LIBS) $(LDFLAGS)'

$(BUILD)/crust-owned-union-test$(EXE): tests/owned_union_driver-package.crs test-tools
	python3 tests/prepare.py --build $(BUILD) --compile-package tests/owned_union_driver-package.crs --output $@ --cflags='$(CFLAGS)' --ldflags='$(BUILD)/libcrust0.a $(BUILD)/libcrust0_host.a $(HOST_LIBS) $(LDFLAGS)'

.PHONY: test-tools check-ownership-generics

$(BUILD)/crust-ownership-generics-clone$(EXE): tests/ownership_generics_clone-package.crs test-tools
	python3 tests/prepare.py --build $(BUILD) --compile-package tests/ownership_generics_clone-package.crs --output $@ --cflags='$(CFLAGS)' --ldflags='$(BUILD)/libcrust0.a $(BUILD)/libcrust0_host.a $(HOST_LIBS) $(LDFLAGS)'

check-ownership-generics: all test-tools $(BUILD)/crust-ownership-generics-test$(EXE) $(BUILD)/crust-ownership-generics-clone$(EXE) $(BUILD)/crust-owned-union-test$(EXE) $(BUILD)/crust-conditional-test$(EXE)
	python3 tests/owned_union.py --build $(BUILD)
	$(BUILD)/crust-ownership-generics-clone$(EXE)
	python3 tests/ownership_generics.py --build $(BUILD) --sanitize
	python3 tests/generics_ownership_imports.py --build $(BUILD) --cc '$(CC)' --cflags='$(CFLAGS)' --ldflags='$(LDFLAGS)'
	python3 tests/ownership_generics_alloc.py --build $(BUILD) --amalgamation $(AMALGAMATION)

.PHONY: test-tools check-generics

check-generics: all test-tools
	python3 tests/generics.py --build $(BUILD) --cc '$(CC)' --cflags='$(CFLAGS)' --ldflags='$(LDFLAGS)'
	python3 tests/generics_source.py --build $(BUILD) --cc '$(CC)' --cflags='$(CFLAGS)' --ldflags='$(LDFLAGS)'

.PHONY: test-tools check-union check-union-alloc

$(BUILD)/crust-union-test$(EXE): $(BUILD)/crust-c$(EXE) $(API_ROOT)/api/crust0_x64.crs $(API_ROOT)/api/crust0_eval.crs tests/union_alloc.crs tests/union_driver.crs $(BUILD)/libcrust0_run.a $(BUILD)/libcrust_asm.a test-tools
	python3 tests/prepare.py --build $(BUILD) --compile-package tests/union-package.crs --output $@ --cflags='$(CFLAGS)' --ldflags='$(BUILD)/libcrust0_run.a $(RUN_LIBS) $(BUILD)/libcrust_asm.a $(BUILD)/libcrust0.a $(BUILD)/libcrust0_host.a $(LDFLAGS)'

check-union: all test-tools $(BUILD)/crust-union-test$(EXE)
	python3 tests/union.py --build $(BUILD)

# Both union modes publish fixtures in union-tests.
check-union-alloc: all test-tools check-union $(BUILD)/crust-union-test$(EXE)
	python3 tests/union.py --build $(BUILD) --sanitize-stage

.PHONY: check-format
check-format: all test-tools
	python3 tests/format.py --build $(BUILD)
ifeq ($(PROFILE),windows_x64)
	python3 tests/windows_tools.py --build $(BUILD) --case formatter
endif

check-highlight: all test-tools
	python3 stages/highlight/test.py --build $(BUILD)

check-ccn: all test-tools
	python3 tests/ccn.py --build $(BUILD) --cc '$(CC)' --cflags='$(CFLAGS)' --ldflags='$(LDFLAGS)'

check-vscode: test-tools $(BUILD)/crust$(EXE)
	CRUST_HIGHLIGHT=$(abspath $(BUILD))/crust-highlight$(EXE) CRUST_LAUNCHER=$(abspath $(BUILD))/crust$(EXE) $(JS_RUNTIME) test ./editors/vscode
ifeq ($(PROFILE),windows_x64)
	python3 tests/windows_tools.py --build $(BUILD) --case editor
endif

$(BUILD)/crust-ownership-test$(EXE): tests/ownership_driver-package.crs test-tools
	python3 tests/prepare.py --build $(BUILD) --compile-package tests/ownership_driver-package.crs --output $@ --cflags='$(CFLAGS)' --ldflags='$(BUILD)/libcrust0.a $(BUILD)/libcrust0_host.a $(HOST_LIBS) $(LDFLAGS)'

$(BUILD)/crust-ownership-erasure$(EXE): tests/ownership_erasure-package.crs test-tools
	python3 tests/prepare.py --build $(BUILD) --compile-package tests/ownership_erasure-package.crs --output $@ --cflags='$(CFLAGS)' --ldflags='$(BUILD)/libcrust0.a $(BUILD)/libcrust0_host.a $(HOST_LIBS) $(LDFLAGS)'

$(BUILD)/crust-ownership-import-test$(EXE): tests/ownership_import_driver-package.crs test-tools
	python3 tests/prepare.py --build $(BUILD) --compile-package tests/ownership_import_driver-package.crs --output $@ --cflags='$(CFLAGS)' --ldflags='$(BUILD)/libcrust0.a $(BUILD)/libcrust0_host.a $(HOST_LIBS) $(LDFLAGS)'

.PHONY: check-ownership-imports
check-ownership-imports: $(BUILD)/crust-ownership-import-test$(EXE)
	python3 tests/ownership_imports.py --build $(BUILD)

.PHONY: test-tools check-ownership check-ownership-alloc check-ownership-ergonomics

check-ownership: all test-tools $(BUILD)/crust-ownership-test$(EXE) $(BUILD)/crust-ownership-erasure$(EXE) $(BUILD)/crust-ownership-import-test$(EXE)
	python3 tests/ownership.py --build $(BUILD)
	python3 tests/ownership_index.py --build $(BUILD)
	python3 tests/ownership_views.py --build $(BUILD)
	python3 tests/ownership_native.py --build $(BUILD)
	python3 tests/ownership_arrays.py --build $(BUILD)
ifeq ($(PROFILE),windows_x64)
	python3 tests/windows_ownership.py --build $(BUILD)
endif

check-ownership-ergonomics: all test-tools $(BUILD)/crust-ownership-test$(EXE)
	python3 tests/ownership_ergonomics.py --build $(BUILD)

check-ownership-alloc: all test-tools
	python3 tests/ownership_alloc.py --build $(BUILD) --amalgamation $(AMALGAMATION)

$(BUILD)/intrusive.s: $(BUILD)/crust0$(EXE) examples/intrusive/raw.crs
	$(BUILD)/crust0$(EXE) -S -o $@ examples/intrusive/raw.crs

$(BUILD)/intrusive.o: $(BUILD)/intrusive.s
	$(AS) $(ASFLAGS) $< -o $@

$(BUILD)/intrusive$(EXE): $(BUILD)/intrusive.o $(BUILD)/libcrust0_host.a
	$(CC) -no-pie $^ $(LDFLAGS) -o $@

$(BUILD)/intrusive-c$(EXE): benchmarks/bootstrap/intrusive.c $(BUILD)/libcrust0_host.a
	$(CC) $(CPPFLAGS) $(CFLAGS) $(STRICT) $^ $(LDFLAGS) -o $@

witness: $(BUILD)/intrusive$(EXE) $(BUILD)/intrusive-c$(EXE)
	$(BUILD)/intrusive$(EXE)
	$(BUILD)/intrusive-c$(EXE)

$(BUILD)/%_test$(EXE): tests/%_test.c $(BUILD)/libcrust0.a $(BUILD)/libcrust0_host.a
	$(CC) $(CPPFLAGS) $(CFLAGS) $(STRICT) $^ $(LDFLAGS) $(HOST_LIBS) -pthread -o $@

$(BUILD)/core_test$(EXE) $(BUILD)/check_test$(EXE) $(BUILD)/x64_test$(EXE) $(BUILD)/parallel_test$(EXE): $(BUILD)/%_test$(EXE): tests/%_test.c $(BUILD)/libcrust_asm.a $(BUILD)/libcrust0.a $(BUILD)/libcrust0_host.a
	$(CC) $(CPPFLAGS) $(CFLAGS) $(STRICT) $^ $(LDFLAGS) $(HOST_LIBS) -pthread -o $@

$(BUILD)/arena_test$(EXE): tests/arena_$(PROFILE)_test.c $(BUILD)/libcrust0.a
	$(CC) $(CPPFLAGS) $(CFLAGS) $(STRICT) $^ $(LDFLAGS) -Wl,--wrap=madvise -o $@

$(BUILD)/eval_test$(EXE): tests/eval_test.c tests/eval_lookup_$(PLATFORM).c tests/native.c $(BUILD)/eval.o $(BUILD)/eval_ffi.o $(BUILD)/libcrust0.a $(BUILD)/libcrust0_host.a
	$(CC) $(CPPFLAGS) $(CFLAGS) $(STRICT) $^ $(EVAL_EXPORT) $(LDFLAGS) $(RUN_LIBS) -o $@

api:
	python3 tools/api.py --profile $(PROFILE) --output-root $(API_ROOT)

check-amalgamation:
	python3 tools/check_amalgamation.py --cc '$(CC)' --cflags='$(CFLAGS) $(STRICT)'

check: all $(BUILD)/crust0$(EXE) $(BUILD)/core_test$(EXE) $(ARENA_TEST) $(BUILD)/read_test$(EXE) $(BUILD)/check_test$(EXE) $(BUILD)/host_test$(EXE) $(BUILD)/parallel_test$(EXE) $(BUILD)/x64_test$(EXE) $(BUILD)/eval_test$(EXE)
	$(BUILD)/core_test$(EXE)
	$(ARENA_TEST)
	$(BUILD)/read_test$(EXE)
	$(BUILD)/check_test$(EXE)
	$(BUILD)/host_test$(EXE) $(BUILD)/host-test.tmp $(HOST_FAILURE)
	$(BUILD)/parallel_test$(EXE)
	$(BUILD)/x64_test$(EXE) $(X64_FORMAT)
	python3 tests/eval.py --build $(BUILD)
	python3 tools/api.py --profile $(PROFILE) --output-root $(API_ROOT) --check
	python3 tests/run.py --group $(TEST_GROUP) --compiler $(BUILD)/crust0$(EXE) --cc '$(CC)' --assembler '$(AS) $(ASFLAGS)' --cflags='$(CFLAGS)' --ldflags='$(LDFLAGS)'
ifeq ($(PROFILE),windows_x64)
	python3 tests/windows.py --build $(BUILD) --cc '$(CC)'
endif

ifeq ($(TEST_GROUP),all)
# The custom stage in the full C suite links the ASM backend.
check-c: $(BUILD)/libcrust_asm.a
endif
check-c: $(BUILD)/crust-c$(EXE)
	python3 tests/run.py --group $(TEST_GROUP) --backend c --compiler $(BUILD)/crust-c$(EXE) --cc '$(CC)' --assembler '$(AS) $(ASFLAGS)' --cflags='$(CFLAGS)' --ldflags='$(LDFLAGS)'
	python3 tests/c_body.py --build $(BUILD) --cflags='$(CFLAGS)' --ldflags='$(LDFLAGS)'
ifeq ($(PROFILE),windows_x64)
	python3 tests/c_generations.py --build $(BUILD) --cc '$(CC)' --ldflags='$(LDFLAGS)'
endif

.PHONY: check-reader-composition
check-reader-composition: all test-tools
	python3 tests/prepare.py --build $(BUILD) --compile-package tests/reader_composition-package.crs --output $(BUILD)/reader-composition$(EXE) --cflags='$(CFLAGS)' --ldflags='$(BUILD)/libcrust0.a $(BUILD)/libcrust0_host.a $(HOST_LIBS) $(LDFLAGS)'
	$(BUILD)/reader-composition$(EXE)

check-stage check-reader: check-reader-composition

check-reader: all test-tools $(BUILD)/crust0$(EXE)
	$(BUILD)/crust$(EXE) tests/annotations.crs
	python3 stages/reader/test.py --build $(BUILD) --cc '$(CC)' --ldflags='$(LDFLAGS)'

$(BUILD)/kind_composition$(EXE): tests/kind_composition-package.crs test-tools
	python3 tests/prepare.py --build $(BUILD) --compile-package tests/kind_composition-package.crs --output $@ --cflags='$(CFLAGS)' --ldflags='$(BUILD)/libcrust0.a $(BUILD)/libcrust0_host.a $(HOST_LIBS) $(LDFLAGS)'

$(BUILD)/resource-backends$(EXE): $(BUILD)/libcrust_asm.a $(BUILD)/crust-c$(EXE) tests/resource_backends.crs tests/resource_backends_package.crs tests/ownership_input.crs $(API_ROOT)/api/crust0_eval.crs test-tools
	python3 tests/prepare.py --build $(BUILD) --compile-package tests/resource_backends_package.crs --output $@ --cflags='$(CFLAGS)' --ldflags='$(BUILD)/libcrust0_run.a $(BUILD)/libcrust_asm.a $(BUILD)/libcrust0.a $(BUILD)/libcrust0_host.a $(RUN_LIBS) $(LDFLAGS)'

check-resources: all test-tools $(BUILD)/kind_composition$(EXE) $(BUILD)/resource-backends$(EXE)
	python3 tests/resources.py --build $(BUILD)
	python3 tests/resource_returns.py --build $(BUILD)
	python3 tests/resource_backends.py --build $(BUILD)
	python3 tests/extension_kinds.py --build $(BUILD)

$(BUILD)/composition-test$(EXE): tests/composition_driver-package.crs test-tools
	python3 tests/prepare.py --build $(BUILD) --compile-package tests/composition_driver-package.crs --output $@ --cflags='$(CFLAGS)' --ldflags='$(BUILD)/libcrust0.a $(BUILD)/libcrust0_host.a $(HOST_LIBS) $(LDFLAGS)'

check-overload: all test-tools $(BUILD)/crust0$(EXE) $(BUILD)/composition-test$(EXE)
	python3 tests/overload.py --build $(BUILD)
	python3 tests/overload_resources.py --build $(BUILD)
	python3 tests/overload_hooks.py --build $(BUILD) --cflags='$(CFLAGS)' --ldflags='$(LDFLAGS)'
	python3 tests/nesting.py --build $(BUILD)
	python3 tests/composition.py --build $(BUILD)

check-overload-alloc: all test-tools
	python3 tests/overload_alloc.py --build $(BUILD) --amalgamation $(AMALGAMATION)

check-resource-alloc: all test-tools
	python3 tests/resources_alloc.py --build $(BUILD) --amalgamation $(AMALGAMATION)

check-examples: all test-tools
	python3 tests/source_order.py --build $(BUILD) --cc '$(CC)' --cflags='$(CFLAGS)' --ldflags='$(LDFLAGS)' --group examples

check-modules: check-examples
	python3 tests/modules.py --build $(BUILD) --cc '$(CC)' --cflags='$(CFLAGS)' --ldflags='$(LDFLAGS)'

check-asm: all test-tools $(BUILD)/crust0$(EXE)
	python3 tests/asm.py --build $(BUILD) --cc '$(CC)' --ldflags='$(LDFLAGS)'
ifeq ($(PROFILE),windows_x64)
	python3 tests/windows_backends.py --build $(BUILD) --backend asm
endif

check-cache: $(BUILD)/crust$(EXE)
	python3 tests/stage_packages.py --build $(BUILD)
ifeq ($(PROFILE),windows_x64)
	python3 tests/windows_cache.py --build $(BUILD)
else
	python3 tests/cache.py --build $(BUILD)
endif

check-native: all test-tools
ifeq ($(PROFILE),windows_x64)
	python3 tests/windows_bootstrap.py --build $(BUILD)
else
	python3 tests/native.py --build $(BUILD)
endif

PARALLEL = $(or $(shell python3 tests/prepare.py --build $(BUILD) --sources parallel/package.crs),$(error Stage package query failed))

ifeq ($(PROFILE),linux_x64)
.PHONY: vim check-vim check-vim-upstream check-vim-ssh check-vim-compare
vim: all
	$(BUILD)/crust examples/vim/main.crs

.PHONY: vim-web check-vim-web check-vim-web-upstream check-vim-browser
vim-web: all
	$(BUILD)/crust examples/vim/main.crs --web
	python3 tools/vim_web.py

check-vim-web: vim-web
	python3 tests/vim_ownership.py --crust $(BUILD)/crust --web
	$(BUILD)/crust stages/build/run.crs stages/ccn/ownership-tool.crs -w --CCN 15 -- lib/vim/*.crs examples/vim/*.crs examples/vim/web/*.crs
	$(JS_RUNTIME) tests/vim_web.js
	python3 tests/vim_compare.py --web $(JS_RUNTIME)

check-vim-web-upstream: vim-web
	python3 tests/vim.py --upstream build/vim-upstream --web $(JS_RUNTIME)

check-vim-browser: vim-web
	python3 tests/vim_browser.py

check-vim: vim
	python3 tests/vim_ownership.py --crust $(BUILD)/crust
	$(BUILD)/crust examples/vim/main.crs --embedded
	$(BUILD)/crust stages/build/run.crs stages/ccn/ownership-tool.crs -w --CCN 15 -- lib/vim/*.crs examples/vim/*.crs
	python3 tests/vim.py

check-vim-compare: vim
	python3 tests/vim_compare.py

check-vim-upstream: vim
	python3 tests/vim.py --upstream build/vim-upstream

check-vim-ssh: vim
	python3 tests/vim.py --ssh
endif

.PHONY: test-tools check-parallel check-tasks

check-tasks: all
	python3 tests/tasks.py --build $(BUILD)
ifeq ($(PROFILE),linux_x64)
	python3 tests/tasks.py --build $(BUILD) --thread-sanitizer '$(TSAN_CC)'
endif

check-parallel: all test-tools
	python3 tests/parallel.py --build $(BUILD) --cc '$(CC)' --cflags='$(CFLAGS)' --ldflags='$(LDFLAGS)'
ifeq ($(PROFILE),windows_x64)
	python3 tests/windows_tools.py --build $(BUILD) --case parallel
endif

clean:
	rm -rf $(BUILD)

-include $(wildcard $(BUILD)/*.d)

$(BUILD)/ownership-clock.o: benchmarks/ownership/clock_linux_x64.c | $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(STRICT) -c $< -o $@

$(BUILD)/ownership-cost$(EXE): benchmarks/ownership/driver-package.crs $(BUILD)/ownership-clock.o test-tools
	python3 tests/prepare.py --build $(BUILD) --compile-package $< --output $@ --cflags='$(CFLAGS)' --ldflags='$(BUILD)/ownership-clock.o $(BUILD)/libcrust0.a $(BUILD)/libcrust0_host.a $(HOST_LIBS) $(LDFLAGS)'

.PHONY: ownership-benchmark-config
ownership-benchmark-config:
	@printf '%s\n' 'CC=$(CC) CFLAGS=$(CFLAGS) LDFLAGS=$(LDFLAGS) AMALGAMATION=$(AMALGAMATION)'

check-stage: check-examples $(BUILD)/crust0$(EXE)
	python3 tests/source_order.py --build $(BUILD) --cc '$(CC)' --cflags='$(CFLAGS)' --ldflags='$(LDFLAGS)' --group stage
	python3 tests/abi.py --build $(BUILD) --cc '$(CC)' --cflags='$(CFLAGS)' --ldflags='$(LDFLAGS)' --amalgamation $(AMALGAMATION)

.PHONY: check-llvm check-simd
check-simd: all test-tools
	python3 tests/simd.py --build $(BUILD) --bun "$(JS_RUNTIME)" $(if $(CRUST_LLVM_DIRECTORY),--llvm "$(CRUST_LLVM_DIRECTORY)")

$(BUILD)/llvm-alloc-wrap.o: tests/c_stage_alloc.c | $(BUILD)
	$(CC) $(CPPFLAGS) $(CFLAGS) $(STRICT) -c $< -o $@

$(BUILD)/llvm-test-driver$(EXE): $(BUILD)/crust-c$(EXE) tests/llvm_driver.crs tests/intrinsics.crs tests/llvm_alloc.crs tests/llvm_driver_package.crs $(BUILD)/llvm-alloc-wrap.o test-tools
	python3 tests/prepare.py --build $(BUILD) --compile-package tests/llvm_driver_package.crs --output $@ --cflags='$(CFLAGS)' --ldflags='$(BUILD)/llvm-alloc-wrap.o -Wl,--wrap=crust0_host_alloc -Wl,--wrap=crust0_host_free $(BUILD)/libcrust0.a $(BUILD)/libcrust0_host.a $(LDFLAGS)'

check-llvm: all test-tools check-simd $(BUILD)/llvm-test-driver$(EXE) $(BUILD)/resource-backends$(EXE)
	python3 tests/llvm.py --build $(BUILD) $(if $(CRUST_LLVM_DIRECTORY),--llvm "$(CRUST_LLVM_DIRECTORY)")
	python3 tests/llvm_packages.py --build $(BUILD) $(if $(CRUST_LLVM_DIRECTORY),--llvm "$(CRUST_LLVM_DIRECTORY)")
ifeq ($(PROFILE),windows_x64)
	python3 tests/windows_backends.py --build $(BUILD) --backend llvm --llvm "$(CRUST_LLVM_DIRECTORY)"
endif

.PHONY: check-tutorials
check-tutorials: all test-tools
	python3 tests/tutorials.py --build $(BUILD) $(if $(CRUST_LLVM_DIRECTORY),--llvm "$(CRUST_LLVM_DIRECTORY)")

.PHONY: check-shader
check-shader: all test-tools
	python3 tests/prepare.py --build $(BUILD) --compile-package tests/shader_alloc_package.crs --output $(BUILD)/shader-alloc$(EXE) --cflags='$(CFLAGS)' --ldflags='$(BUILD)/libcrust0.a $(BUILD)/libcrust0_host.a $(LDFLAGS)'
	python3 tests/shader.py --profile $(PROFILE) --build $(BUILD) --cc '$(CC)' --llvm '$(LLVM_DIRECTORY)' --spirv-tools '$(SPIRV_TOOLS)' $(if $(CRUST_LLVM_DIRECTORY),--host-llvm '$(CRUST_LLVM_DIRECTORY)') $(if $(VULKAN_INCLUDE),--vulkan-include '$(VULKAN_INCLUDE)') $(if $(VULKAN_LIBRARY),--vulkan-library '$(VULKAN_LIBRARY)') $(if $(WGSL_VALIDATOR),--wgsl-validator '$(WGSL_VALIDATOR)')


ifeq ($(PROFILE),windows_x64)
check: $(BUILD)/windows_seed.exe $(BUILD)/windows_library.dll
check-native: $(BUILD)/windows_process.exe
check-cache: $(BUILD)/windows_process.exe $(BUILD)/windows_cache_fixture.exe $(BUILD)/windows_cache_fixture.dll
check-format check-asm check-llvm: $(BUILD)/windows_library.dll
endif

LEAN ?= lean
SCRIPT_LIBS = $(BUILD)/libcrust_script.a $(BUILD)/libcrust0.a
SCRIPT_TESTS = $(addprefix $(BUILD)/script-test-,$(addsuffix $(EXE),integration interleave adversarial failure values boundary fenv program snapshot))

$(BUILD)/script-stage.o: $(BUILD)/crust$(EXE) FORCE
	$(BUILD)/crust$(EXE) stages/build/emit.crs $(abspath stages/script/package.crs) $(abspath $(BUILD)/script-stage.c) $(abspath $(BUILD)/script-stage.symbols)
	$(CC) $(CFLAGS) -std=c99 -pedantic-errors -fPIC -c $(BUILD)/script-stage.c -o $(BUILD)/script-stage.input.o
	objcopy @$(BUILD)/script-stage.symbols $(BUILD)/script-stage.input.o $@

ifeq ($(PROFILE),linux_x64)
SCRIPT_OS = linux
SCRIPT_OBJECTS = $(BUILD)/script-library.o
SCRIPT_FAILURE = --wrap=mmap,--wrap=mprotect,--wrap=munmap,--wrap=open,--wrap=ioctl,--wrap=close
SCRIPT_TIMING = --wrap=personality,--wrap=mprotect

$(BUILD)/script-abi.o: stages/script/abi_linux.s | $(BUILD)
	$(AS) $(ASFLAGS) -o $@ $<

$(BUILD)/script-library.o: $(BUILD)/script-stage.o $(BUILD)/script-abi.o
	$(CC) -r -nostdlib $^ -Wl,-Bstatic -latomic -o $(BUILD)/script-linked.o
	objcopy -w -G 'crust_script_*' $(BUILD)/script-linked.o $@
else
SCRIPT_OS = windows
# Preserve COFF unwind relocations until the final link.
SCRIPT_OBJECTS = $(BUILD)/script-stage.o $(BUILD)/script-abi.o
SCRIPT_FAILURE = --wrap=GetWriteWatch,--wrap=VirtualAlloc,--wrap=VirtualProtect,--wrap=VirtualFree,--wrap=FlushInstructionCache,--wrap=RtlAddFunctionTable,--wrap=RtlDeleteFunctionTable
SCRIPT_TIMING = --wrap=VirtualAlloc,--wrap=RtlAddFunctionTable

$(BUILD)/script-abi.o: stages/script/abi_windows.s | $(BUILD)
	$(AS) $(ASFLAGS) -o $@ $<
endif

$(BUILD)/libcrust_script.a: $(SCRIPT_OBJECTS)
	rm -f $@
	$(AR) rcs $@ $^

$(BUILD)/script-test-program$(EXE): private override LDFLAGS += -Wl,--wrap=strcmp

$(BUILD)/script-test-%$(EXE): tests/script/%.c stages/script/script.h $(SCRIPT_LIBS)
	$(CC) $(CPPFLAGS) -Istages/script $(CFLAGS) $(STRICT) $(filter-out %.h,$^) $(LDFLAGS) -lm -pthread -o $@

$(BUILD)/script-test-failure$(EXE): tests/script/failure.c tests/script/failure_$(SCRIPT_OS).c tests/script/failure.h stages/script/script.h $(SCRIPT_LIBS)
	$(CC) $(CPPFLAGS) -Istages/script $(CFLAGS) $(STRICT) $(filter-out %.h,$^) $(LDFLAGS) -Wl,--wrap=malloc,--wrap=free,--wrap=calloc,$(SCRIPT_FAILURE) -o $@

$(BUILD)/script-integrate.o: tests/script/integrate.crs $(BUILD)/crust-c$(EXE)
	$(BUILD)/crust-c$(EXE) --object --library --export integrate --cflag=-O2 -o $@ $<

$(BUILD)/script-test-interleave$(EXE): tests/script/integration.h

$(BUILD)/script-test-integration$(EXE): tests/script/integration.c tests/script/timing_$(SCRIPT_OS).c tests/script/timing.h tests/script/integration.h stages/script/script.h $(BUILD)/script-integrate.o $(SCRIPT_LIBS)
	$(CC) $(CPPFLAGS) -Istages/script $(CFLAGS) $(STRICT) $(filter-out %.h,$^) $(LDFLAGS) -Wl,--wrap=crust_check_unit,$(SCRIPT_TIMING) -pthread -o $@

.PHONY: script check-script check-script-proof
script: $(SCRIPT_LIBS)

check-script: $(SCRIPT_TESTS) $(BUILD)/script-test-runner$(EXE)
	$(BUILD)/crust$(EXE) examples/script/main.crs $(abspath $(BUILD))
	$(BUILD)/script-host$(EXE)
	python3 tests/script_semantics.py $(BUILD)/script-test-runner$(EXE) $(SCRIPT_TESTS)

$(BUILD)/script-test-snapshot$(EXE): tests/script/snapshot.crs stages/script/api.crs $(BUILD)/crust-c$(EXE) $(SCRIPT_LIBS)
	$(BUILD)/crust-c$(EXE) -o $@ stages/script/api.crs $< $(addprefix --ldflag=,$(abspath $(SCRIPT_LIBS)))

$(BUILD)/script-test-trace$(EXE): tests/script/trace.crs $(BUILD)/crust-c$(EXE) $(SCRIPT_LIBS) $(BUILD)/libcrust0_host.a
	$(BUILD)/crust-c$(EXE) -o $@ $(API_ROOT)/api/crust0.crs $(API_ROOT)/api/crust0_host.crs stages/script/api.crs stages/script/model.crs $< $(addprefix --ldflag=,$(abspath $(SCRIPT_LIBS) $(BUILD)/libcrust0_host.a) $(HOST_LIBS))

check-script-proof: $(BUILD)/script-test-trace$(EXE)
	python3 tools/check_script_proof.py --lean "$(LEAN)" --build "$(BUILD)"

ifeq ($(PROFILE),linux_x64)
FUZZ_SEED ?= 236
FUZZ_ARGS = --build "$(BUILD)" --seed "$(FUZZ_SEED)"
.PHONY: check-fuzz check-fuzz-backends check-fuzz-proof

$(BUILD)/script-test-fuzz: tests/script/fuzz.crs tests/script/fuzz_state.crs stages/script/api.crs $(BUILD)/crust-c $(SCRIPT_LIBS) $(BUILD)/libcrust0_host.a
	$(BUILD)/crust-c -o $@ api/crust0.crs api/crust0_host.crs stages/script/api.crs $< tests/script/fuzz_state.crs $(addprefix --ldflag=,$(abspath $(SCRIPT_LIBS) $(BUILD)/libcrust0_host.a) $(HOST_LIBS))

check-fuzz: check-reader $(BUILD)/crust-ownership-generics-test $(BUILD)/crust-ownership-test $(BUILD)/script-test-runner $(BUILD)/script-test-fuzz
	python3 tests/fuzz_test.py --build "$(BUILD)"
	python3 tests/fuzz.py $(FUZZ_ARGS) --targets fast,mutation --count 32 --jobs 2
	python3 tests/fuzz.py $(FUZZ_ARGS) --targets coverage --count 8 --batch-size 4 --jobs 2

check-fuzz-backends: all $(BUILD)/crust0 $(BUILD)/crust-c $(BUILD)/llvm-test-driver
	python3 tests/fuzz.py $(FUZZ_ARGS) --targets backends --count 16 $(if $(CRUST_LLVM_DIRECTORY),--llvm "$(CRUST_LLVM_DIRECTORY)")

check-fuzz-proof: $(BUILD)/script-test-trace
	python3 tests/fuzz.py $(FUZZ_ARGS) --targets proof --lean "$(LEAN)" --count 32
	python3 tests/fuzz_test.py --build "$(BUILD)" --lean "$(LEAN)"
endif
