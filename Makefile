PYTHON ?= python3

.PHONY: test test-opt demo verify-sha

test:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -I -B -m unittest discover -s tests -p "test_*.py" -v

test-opt:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -O -I -B -m unittest discover -s tests -p "test_*.py" -v

demo:
	PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -I -B ./bin/mek-lean-hygiene self-test --json

verify-sha:
	@if command -v shasum >/dev/null 2>&1; then shasum -a 256 -c SHA256SUMS.txt; else sha256sum -c SHA256SUMS.txt; fi
