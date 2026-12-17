#!/bin/sh
# Atalho: testenv/cenario.sh <cenario> --engine <postgresql|mysql|mysql80>
exec uv run python -m testenv.carga "$@"
