BIN := target/release/conch

.PHONY: ci fmt lint test build edge smoke macos tasks eval-check eval clean install-macos

# exactly what CI runs, in one command
ci: fmt lint test build smoke edge

fmt:
	cargo fmt --all -- --check

lint:
	cargo clippy --all-targets -- -D warnings

test:
	cargo test

build:
	cargo build --release

# full agent loop against a local mock provider; no API key needed
smoke: build
	./tests/smoke.sh

# real sandbox edge cases; needs root + cgroup v2
edge: build
	sudo -E BIN=$(BIN) ./tests/edge.sh

# the macOS half of the same promises, on the host: no container, no root
macos: build
	BIN=$(BIN) ./tests/macos.sh

# regenerate the 16 eval tasks (10 Python + one per language)
tasks:
	python3 evals/tools/build_tasks_py.py
	python3 evals/tools/build_tasks_multi.py

# task self-check: patches apply, buggy code goes red, clean code goes green (no key)
eval-check: tasks
	python3 evals/tools/check_tasks.py

# run both agents head to head; needs DEEPSEEK_API_KEY
eval:
	python3 evals/runner.py --agent both --tasks all --jobs 6

# macOS: build the Linux binary in docker and put a `conch` launcher on PATH
install-macos:
	./scripts/install-macos

clean:
	cargo clean
