.PHONY: test example check-ichor fixtures bench ichor-rc

RC_DIR ?= build/ichor-rc

test:
	python3 -m unittest discover -s tests -v

example:
	./talos build examples/escape -o build/escape
	@printf 'Blood in. Machine code out.' | build/escape
	@printf '\n'

check-ichor:
	@test -n "$(ICHOR)" || { echo 'Set ICHOR=/path/to/ichor'; exit 1; }
	python3 tests/check_ichor.py "$(ICHOR)"

fixtures:
	python3 bench/fetch.py

bench:
	@test -n "$(ICHOR)" || { echo 'Set ICHOR=/path/to/ichor'; exit 1; }
	python3 bench/compare.py --ichor "$(ICHOR)"
	python3 bench/library.py "$(ICHOR)"

# Use serial measurements. Each stage consumes the previous stage's hashes.
ichor-rc:
	@test -n "$(ICHOR)" || { echo 'Set ICHOR=/path/to/ichor'; exit 1; }
	@test ! -e "$(RC_DIR)" || { echo 'Choose a fresh RC_DIR for this build'; exit 1; }
	$(MAKE) test
	$(MAKE) check-ichor
	python3 bench/library.py "$(ICHOR)"
	python3 bench/library.py "$(ICHOR)" --repeat build/library.json --runs 21 --output build/library-repeat.json
	python3 bench/compare.py --ichor "$(ICHOR)" --app ichor
	python3 bench/recheck.py --ichor "$(ICHOR)" --runs 21
	python3 bench/pressure.py "$(ICHOR)"
	python3 bench/ichor_rc.py "$(ICHOR)" --output "$(RC_DIR)"
