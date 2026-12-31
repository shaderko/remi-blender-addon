.DEFAULT_GOAL := help

ifeq ($(OS),Windows_NT)
PYTHON ?= python
NATIVE_PYTHON ?= python
else
PYTHON ?= python3
NATIVE_PYTHON ?= python3.13
endif
BLENDER ?=
OUT_DIR ?= dist
BLENDER_ARG = $(if $(BLENDER),--blender "$(BLENDER)",)

.PHONY: help build build-install test native

help:
	@echo "make build   Package and validate the host-platform ZIP in dist/"
	@echo "make build-install  Find Blender, build, install, and enable Remi"
	@echo "make test    Run regressions, build, and test a temporary installation"
	@echo "make native  Rebuild native modules with CPython 3.13, CMake and Cargo"
	@echo "Overrides: BLENDER, PYTHON, NATIVE_PYTHON, OUT_DIR"

build:
	"$(PYTHON)" scripts/release.py build $(BLENDER_ARG) --output-dir "$(OUT_DIR)"

build-install:
	"$(PYTHON)" scripts/release.py build-install $(BLENDER_ARG) --output-dir "$(OUT_DIR)"

test:
	"$(PYTHON)" scripts/release.py check $(BLENDER_ARG) --output-dir "$(OUT_DIR)"

native:
	"$(NATIVE_PYTHON)" scripts/release.py native
