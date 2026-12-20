.PHONY: all test lint format build build-release-assets run-cli sync tidy clean

# All build artifacts land in the shared root dist/ directory.
DIST := ../dist
RELEASE_DIR ?= $(DIST)/release
VERSION := $(shell cat ../VERSION)
VERSION_LDFLAGS := -X github.com/panjacek/PIM_Calculator/go/PIM_Calculator.Version=$(VERSION)
BIN := $(DIST)/pim_calc-go

all: build

test:
	go test -v -coverpkg=./... -coverprofile=coverage.out -bench . -benchmem ./...
	@go tool cover -func=coverage.out | tail -1

lint:
	golangci-lint run ./...
	test -z "$$(gofmt -s -l .)"
	go mod tidy -diff

format:
	gofmt -s -l -w .

build:
	mkdir -p $(DIST)
	go build -trimpath -ldflags "-s -w $(VERSION_LDFLAGS)" -o $(BIN) PIM_Calculator.go

build-release-assets:
	mkdir -p $(RELEASE_DIR)
	@for target in linux/amd64 linux/arm64 darwin/amd64 darwin/arm64 windows/amd64; do \
		os=$${target%/*}; \
		arch=$${target#*/}; \
		ext=""; \
		if [ "$$os" = "windows" ]; then ext=".exe"; fi; \
		out="$(RELEASE_DIR)/pim_calc-go-v$(VERSION)-$$os-$$arch$$ext"; \
		echo "building $$out"; \
		CGO_ENABLED=0 GOOS=$$os GOARCH=$$arch go build -trimpath \
			-ldflags "-s -w $(VERSION_LDFLAGS)" -o "$$out" PIM_Calculator.go || exit 1; \
	done

sync:
	go get -u ./...
	go mod tidy

tidy:
	go mod tidy

# Default for direct `make -C go run-cli`; root Makefile always forwards its own.
# Go needs explicit bands, no auto-expansion (length mismatch panics), and
# flags must precede the positional TX list (the go flag package stops
# parsing at the first non-flag argument).
CALC_ARGS ?= -rx_list 1752,1900 -rx_band 5,5 -tx_band 5,5 2152,1932

run-cli: build
	$(BIN) $(CALC_ARGS)

clean:
	rm -f $(BIN)
	rm -f go
