#!/usr/bin/env bash
# ───────────────────────────────────────────────────────────
# GitHub Pages (modo MOCK, estático) é publicado pelo workflow
# .github/workflows/pages.yml depois que a CI passa em cada push na main.
# Este script só força uma publicação fora desse ciclo (workflow_dispatch).
# Publica em https://adrianofratelli-glitch.github.io/mongodb-ops-manager-demo/
# ───────────────────────────────────────────────────────────
set -euo pipefail
gh workflow run pages.yml --ref main
echo "Publicação disparada; acompanhe com: gh run list --workflow pages.yml --limit 1"
