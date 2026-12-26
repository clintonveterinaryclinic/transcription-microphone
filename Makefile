# Run "make help" to see what it can do

# The virtual environment, if there is one
PYTHON ?= $(if $(wildcard .venv/bin/python),.venv/bin/python,python3)

# For run. The dev container forwards the port, so there it has to listen on all addresses.
RUN_ENV := MICROPHONE_GRPC_IP=127.0.0.1 MICROPHONE_GRPC_PORT=8082
ifneq ($(wildcard /.dockerenv),)
RUN_ENV := MICROPHONE_GRPC_PORT=50051
endif

.PHONY: build proto copy-protos run test help

build: | local-dev/proto ## Build dist/transcription-microphone, for this kind of computer. Only needs Docker.
	docker build --target binary --output dist .
	@echo "Built dist/transcription-microphone"

proto: | local-dev/proto ## Generate the Python code for the protos
	$(PYTHON) tool/apply_proto.py

copy-protos: | local-dev/proto ## Copy the protos for the build on GitHub, after updating local-dev
	$(PYTHON) tool/copy_protos.py

run: ## Start the server on port 8082 of this computer
	$(RUN_ENV) PYTHONPATH=src $(PYTHON) -m transcription_microphone

test: ## Run the tests
	$(PYTHON) -m pytest

help: ## Show this list
	@awk -F ':.*## ' '/^[a-z-]+:.*## / { printf "  make %-12s %s\n", $$1, $$2 }' $(MAKEFILE_LIST)

local-dev/proto:
	@echo "There are no protos. Run: git submodule update --init" >&2; exit 1
