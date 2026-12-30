# Orbital

## Linux
    python3 -m venv venv
    venv/bin/pip install "pywebview[qt]"
    venv/bin/python orbital.py

## Windows
    py -m pip install pywebview
    py orbital.py

## macOS
    python3 -m venv venv
    venv/bin/pip install pywebview
    venv/bin/python orbital.py

## Formato do JSON
Veja `exemplo.json` (a url dele é fictícia, troque por uma real).
Campos obrigatórios: `nome` e `url` (link direto para o arquivo).
Opcionais: `capa`, `descricao`, `sistema` e `sha256`.

Os downloads ficam em `~/.orbital`.
