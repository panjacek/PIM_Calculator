MODULAR_DEBUG=stack-trace-on-error
VERSION := $(shell cat ../VERSION)

.PHONY: test lint format build build-release-assets run-mojo-cli run-mojo-py-cli clean

test:
	PYTHONPATH=../python uv run mojo run -I . -D version=$(VERSION) test_pim_calc_py.mojo
	uv run mojo run -I . -D version=$(VERSION) test_pim_calc.mojo

lint:
	uv run mblack --check *.mojo

format:
	uv run mblack *.mojo

# All build artifacts land in the shared root dist/ directory.
DIST := ../dist
RELEASE_DIR ?= $(DIST)/release
BIN := $(DIST)/pim_calc-mojo-pure
SRC := cli.mojo pim_calc.mojo

build: $(BIN)

$(BIN): $(SRC) ../VERSION Makefile
	mkdir -p $(DIST)
	uv run --project .. mojo build -I . -D version=$(VERSION) \
		-Xlinker -rpath -Xlinker '$$ORIGIN' cli.mojo -o $@

# mojo build bakes an absolute RUNPATH pointing at the venv that built the
# binary; resolve the lib dir per machine (LD_LIBRARY_PATH beats RUNPATH) so
# the binary still loads after checkout/venv moves.
MOJO_LIB = $(shell uv run --project .. python -c "import sysconfig; print(sysconfig.get_paths()['purelib'])")/modular/lib
MOJO_RUNTIME_LIBS = libKGENCompilerRTShared.so libAsyncRTRuntimeGlobals.so libMSupportGlobals.so libLLVMSupport.so
MOJO_ASSET := pim_calc-mojo-pure-v$(VERSION)-linux-amd64
MOJO_STAGE := $(DIST)/mojo-release/$(MOJO_ASSET)

build-release-assets: $(BIN)
	rm -rf $(DIST)/mojo-release
	mkdir -p $(MOJO_STAGE) $(RELEASE_DIR)
	cp $(BIN) $(MOJO_STAGE)/$(MOJO_ASSET)
	for lib in $(MOJO_RUNTIME_LIBS); do \
		cp "$(MOJO_LIB)/$$lib" $(MOJO_STAGE)/ || exit 1; \
	done
	tar -czf $(RELEASE_DIR)/$(MOJO_ASSET).tar.gz -C $(DIST)/mojo-release $(MOJO_ASSET)
	rm -rf $(DIST)/mojo-release

run-mojo-cli: $(BIN)
	LD_LIBRARY_PATH="$(MOJO_LIB):$$LD_LIBRARY_PATH" $(BIN) $(CALC_ARGS)

run-mojo-py-cli:
	export MODULAR_DEBUG=$(MODULAR_DEBUG) \
		&& uv run mojo run -D version=$(VERSION) pim_calc_py.mojo $(CALC_ARGS)

clean:
	rm -rf build $(BIN)
