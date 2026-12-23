# Builds Oficiais — Apex AI

Esta pasta armazena os artefatos de build e os manifestos assinados (`release_manifest.json` + `SHA256SUMS.txt`) de cada versão lançada do **Apex AI**.

* Os executáveis instaladores (`ApexAI-Setup-<versao>.exe`) ficam gerados localmente em `builds/v<versao>/` e são publicados nos **GitHub Releases** oficiais (`https://github.com/ErikPervious/apex-ai/releases`), pois o Git não versiona binários grandes acima de 100 MB.
* Cada build oficial é assinada criptograficamente com **Ed25519 + SHA-256** (`release_manifest.json` e `build_integrity.json`), impedindo versões adulteradas de se passarem pelo Apex AI oficial.

## Como gerar uma nova build oficial

1. Atualize `__version__` em `src/version.py` (ex: `"1.1.0"`).
2. Execute:
   ```powershell
   .\.venv\Scripts\python.exe scripts\build_release.py
   ```
3. Publique no GitHub Releases anexando `ApexAI-Setup-<versao>.exe`, `release_manifest.json` e `SHA256SUMS.txt`:
   ```powershell
   gh release create v1.1.0 builds\v1.1.0\ApexAI-Setup-1.1.0.exe builds\v1.1.0\release_manifest.json builds\v1.1.0\SHA256SUMS.txt --title "Apex AI v1.1.0" --notes "Novidades desta versão..."
   ```
   Assim que a release for publicada no GitHub, todos os usuários com o Apex AI instalado receberão a notificação de atualização automática ao abrir o programa!
