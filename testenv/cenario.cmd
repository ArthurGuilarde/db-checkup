@echo off
rem Atalho para o Windows: testenv\cenario <cenario> --engine <postgresql|mysql|mysql80>
uv run python -m testenv.carga %*
