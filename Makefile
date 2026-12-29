# Run "make help" to see what it can do

# The virtual environment, if there is one
PYTHON ?= $(if $(wildcard .venv/bin/python),.venv/bin/python,python3)

# For run. The dev container forwards the port, so there it has to listen on all addresses.
RUN_ENV := MICROPHONE_GRPC_IP=127.0.0.1 MICROPHONE_GRPC_PORT=8082
ifneq ($(wildcard /.dockerenv),)
RUN_ENV := MICROPHONE_GRPC_PORT=50051
endif

NAME := transcription-microphone
# The service looks for its settings here
ENV_FILE := $(DESTDIR)/etc/transcription/$(NAME).env

.PHONY: build install uninstall proto copy-protos run test help

build: | local-dev/proto ## Build dist/transcription-microphone, for this kind of computer. Only needs Docker.
	docker build --target binary --output dist .
	@echo "Built dist/transcription-microphone"

install: | dist/transcription-microphone ## Install or update the service, after make build. Needs sudo.
	install -D -m 755 dist/$(NAME) $(DESTDIR)/usr/local/bin/$(NAME)
	install -D -m 644 deploy/$(NAME).service $(DESTDIR)/etc/systemd/system/$(NAME).service
	install -d -m 755 $(dir $(ENV_FILE))
# Older versions had the settings directly in /etc
	[ -e $(ENV_FILE) ] || [ ! -e $(DESTDIR)/etc/$(NAME).env ] || mv $(DESTDIR)/etc/$(NAME).env $(ENV_FILE)
	[ -e $(ENV_FILE) ] || install -m 644 deploy/$(NAME).env $(ENV_FILE)
# With DESTDIR, the files only go in that directory and the service isn't touched
ifndef DESTDIR
	systemctl daemon-reload
	systemctl enable $(NAME)
	systemctl try-restart $(NAME)
	@systemctl is-active --quiet $(NAME) || echo "Check $(ENV_FILE), then run: sudo systemctl start $(NAME)"
endif

uninstall: ## Remove the service, but keep the settings. Needs sudo.
ifndef DESTDIR
	-systemctl disable --now $(NAME)
endif
	rm -f $(DESTDIR)/usr/local/bin/$(NAME) $(DESTDIR)/etc/systemd/system/$(NAME).service
ifndef DESTDIR
	systemctl daemon-reload
endif
	@echo "Kept $(ENV_FILE) and $(DESTDIR)/var/lib/$(NAME)"

proto: | local-dev/proto ## Generate the Python code for the protos
	$(PYTHON) tool/apply_proto.py

copy-protos: | local-dev/proto ## Copy the protos for the build on GitHub, after updating local-dev
	$(PYTHON) tool/copy_protos.py

run: ## Start the server on port 8082 of this computer
	$(RUN_ENV) PYTHONPATH=src $(PYTHON) -m transcription_microphone

test: ## Run the tests
	$(PYTHON) -m pytest

help: ## Show this list
	@awk -F ':.*## ' '/^[a-z-]+:.*## / { printf "  make %-15s %s\n", $$1, $$2 }' $(MAKEFILE_LIST)

local-dev/proto:
	@echo "There are no protos. Run: git submodule update --init" >&2; exit 1

dist/transcription-microphone:
	@echo "It isn't built yet. Run: make build" >&2; exit 1
