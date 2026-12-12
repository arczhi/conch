BIN := target/release/conch

.PHONY: ci fmt lint test build edge smoke clean

# 与 CI 完全一致的一条命令
ci: fmt lint test build smoke edge

fmt:
	cargo fmt --all -- --check

lint:
	cargo clippy --all-targets -- -D warnings

test:
	cargo test

build:
	cargo build --release

# 用本地假服务跑完整 agent 循环,不需要 API key
smoke: build
	./tests/smoke.sh

# 真沙箱边界用例,需要 root + cgroup v2
edge: build
	sudo -E BIN=$(BIN) ./tests/edge.sh

clean:
	cargo clean
