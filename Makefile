.PHONY: hooks check check-all sync test-diagen

hooks:
	scripts/dev/install-hooks.sh

check:
	scripts/checks/run.sh --staged

check-all:
	scripts/checks/run.sh --all

sync:
	scripts/provision/dev_pc/toolchain.sh dev

test-diagen:
	cd vendor/diagen && python3 -m unittest discover tests
	.venv/bin/pytest tests/harness/test_diagen_vendor.py -q
