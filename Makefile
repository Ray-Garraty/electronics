.PHONY: hooks check check-all sync

hooks:
	scripts/dev/install-hooks.sh

check:
	scripts/checks/run.sh --staged

check-all:
	scripts/checks/run.sh --all

sync:
	scripts/provision/dev_pc/toolchain.sh dev
