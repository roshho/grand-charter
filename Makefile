.DEFAULT_GOAL := help

explorer_python := .venv/bin/python
workspace_dir := part2/performant-filesystem
workspace_python := .venv/bin/python
fixture_compose := docker compose -f part1/test/compose.yaml

.PHONY: help setup env explorer fixture workspace workspace-local indexer-local test

help:
	@printf '%s\n' \
	  'make setup            Create .env and install Node and Python dependencies' \
	  'make explorer         Start the PostgreSQL Schema Explorer' \
	  'make fixture          Start the sample PostgreSQL database in Docker' \
	  'make workspace        Start the file workspace in Docker' \
	  'make workspace-local  Start the file workspace with SQLite' \
	  'make indexer-local    Start the SQLite workspace indexer' \
	  'make test             Run the explorer and Django test suites locally'

setup: env
	npm --prefix part1 ci
	cd part1 && ($(explorer_python) -m pip --version >/dev/null 2>&1 || python3 -m venv .venv)
	cd part1 && $(explorer_python) -m pip install -r requirements.txt
	cd $(workspace_dir) && ($(workspace_python) -m pip --version >/dev/null 2>&1 || python3 -m venv .venv)
	cd $(workspace_dir) && $(workspace_python) -m pip install -r requirements.txt

env:
	@if [ ! -e .env ] && [ ! -L .env ]; then (umask 077 && set -C && cat .env.example > .env); fi

explorer:
	npm --prefix part1 start

fixture:
	$(fixture_compose) up -d --wait

workspace:
	docker compose up -d --build --wait

workspace-local:
	cd $(workspace_dir) && $(workspace_python) manage.py migrate --noinput
	cd $(workspace_dir) && $(workspace_python) manage.py seed_demo
	cd $(workspace_dir) && DJANGO_DEBUG=1 $(workspace_python) manage.py runserver 127.0.0.1:8000

indexer-local:
	cd $(workspace_dir) && $(workspace_python) manage.py index_files

test:
	npm --prefix part1 test
	cd $(workspace_dir) && $(workspace_python) manage.py test
