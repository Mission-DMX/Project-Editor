.PHONY: build package clean check-doc test

DIST_DIR := bin/MissionDMX-Editor.dist

PROJECT_ROOT := $(abspath $(dir $(firstword $(MAKEFILE_LIST))))
VENV_PY      := $(PROJECT_ROOT)/.venv/bin/python
VENV_RUFF    := $(PROJECT_ROOT)/.venv/bin/ruff
PYTHON       ?= $(if $(wildcard $(VENV_PY)),$(VENV_PY),python3)
RUFF         ?= $(if $(wildcard $(VENV_RUFF)),$(VENV_RUFF),ruff)

build: bin/MissionDMX-Editor.dist/editor

bin/MissionDMX-Editor.dist/editor: $(wildcard src/**/*.py) pyproject.toml
	pyside6-deploy -c pysidedeploy.spec && \
	cp -rL src/resources "$(DIST_DIR)/" && \
	cp -rL src/configs "$(DIST_DIR)/" && \
	mv "$(DIST_DIR)/main.bin" "$(DIST_DIR)/editor"

package: $(wildcard build_files/*) submodules/resources/logo.png bin/MissionDMX-Editor.dist/editor
	python3 build_files/build_deb.py

clean:
	rm -rf ./bin

check-doc:
	ruff check --select D --ignore D203 --ignore D213 --ignore D401 --ignore D415

# Run all unit tests.
#
# The tests import ``from model...`` (needs ``src`` on sys.path) and call
# ``resource_path("resources/...")`` which resolves relative to the current
# working directory -- so we chdir to ``src`` before launching pytest.
#
# ``-n auto`` fans the suite out via pytest-xdist; each fish-dependent test
# spawns its own fish on a per-run random Unix socket (see
# ``test/unittests/utilities.py``), so workers do not collide.
# Override the degree of parallelism with ``make test PYTEST_WORKERS=4``.
PYTEST_WORKERS ?= auto

test:
	$(RUFF) check
	cd $(PROJECT_ROOT)/src && \
	    PYTHONPATH=$(PROJECT_ROOT)/src:$(PROJECT_ROOT) \
	    $(PYTHON) -m pytest $(PROJECT_ROOT)/test/unittests \
	        -n $(PYTEST_WORKERS) \
	        --cov=$(PROJECT_ROOT)/src --cov-report=term-missing