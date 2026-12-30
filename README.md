<p align="center">
  <img src="assets/branding/apex_ai_banner.png" alt="Apex AI — iRacing Race Engineer" width="820">
</p>

# Apex AI

Engenheiro de Corrida desktop nativo para **iRacing** no Windows: interface **v2 em React + Edge WebView2** (temas Escuro e Claro, escala de fonte `A-`/`A+` e Orbe de Voz animada), leitura de telemetria a **60 Hz** pela SDK oficial, comandos de pit stop e chat por voz em pt-BR (**100% offline** com Piper + Whisper + Silero VAD), **Push-to-Talk** com botão único ou combinação no volante (ex.: `RSB + A`), **IA Multi-Provedor com Failover Automático**, **Companion Dash Mobile** via QR Code, **9 overlays transparentes** *click-through* para o Monitor 1, **10 fontes OBS Studio** e atualizador automático assinado (**Ed25519 + SHA-256**).

![Painel de Pit Wall v2 — Tema Escuro](docs/images/pitwall_hud.png)

<details>
<summary><b>Ver Tema Claro (Pit Wall v2)</b></summary>
<br>
<p align="center">
  <img src="docs/images/pitwall_light.png" alt="Painel de Pit Wall v2 — Tema Claro" width="900">
</p>
</details>

## Novidades da Interface v2 (`feat/ui-redesign-v2`)

* **App Desktop Nativo (React + WebView2):** sidebar limpa com navegação entre *Pit Wall*, *Grid & Mapa*, *Telemetria*, *Overlays & OBS*, *Discord · Paddock 47*, *Ajuda* (com exemplos em áudio) e *Configurações*.
* **Tema Escuro & Claro + Acessibilidade:** alternância imediata na sidebar e ajuste de escala de fonte (`A-` / `A+`) na barra superior para monitores de notebook até TVs 27"+.
* **Orbe de Voz Persistente:** acompanha o RMS real do microfone e da fala do engenheiro em todas as telas, com seletor rápido de voz e controle de volume.
* **Guia de Boas-Vindas & Vídeo de Lançamento:** modal opcional na primeira abertura da v2 e convite da comunidade **Paddock 47** (com opção de não exibir novamente).
* **Fallback PySide6 Preservado:** o cliente nativo Qt continua disponível via `--ui legacy` caso necessário.

## IA Multi-Provedor & Failover Automático

Configure uma ou mais chaves diretamente em **Configurações → Inteligência Artificial · Multi-Provedor & Failover** (ou via `.env`, veja [`.env.example`](.env.example)) e defina a ordem de prioridade com as setas:

* **6 provedores suportados:** `Google Gemini`, `Groq`, `OpenRouter`, `xAI Grok`, `OpenAI` e **`Ollama (Local)`** (loopback).
* **Failover & Circuit Breaker:** se um provedor atingir limite (`429`), oscilar (`503`) ou der timeout, o `RaceStrategist` alterna automaticamente para o próximo da fila e coloca o provedor instável em cooldown.
* **Várias chaves por provedor:** use **Adicionar chave** para cadastrar quantas quiser. No limite (`429`), o app espera o tempo informado pelo provedor e segue a fila: outros modelos da mesma chave (Groq), próxima chave e, por fim, próximo provedor. Chaves da mesma conta dividem o mesmo limite; confira os termos do provedor antes de usar mais de uma conta.
* **Validação Estruturada (Pydantic v2):** parsing rígido de JSON com *whitelist* estrita de ações (`pit`, `chat`, `overlays`, `navegação` e `volume`) e fallback local determinístico em caso de falha ou modo offline.
* **Segurança:** chaves de API são gravadas **exclusivamente** no `.env` local (nunca em `config/settings.yaml`) e mascaradas nos relatórios de crash e na interface.

![Configurações — IA Multi-Provedor & Failover](docs/images/settings_multi_ai.png)

## Voz 100% Offline & Push-to-Talk no Volante

* **Motor Local Integrado:** reconhecimento com **Whisper base INT8** + **Silero VAD v6** e síntese com **Piper Neural pt-BR** (8 vozes no catálogo, sem gastar internet nem cota).
* **Push-to-Talk + Wake Word:** chame por **"Apex"** / **"Engenheiro"**, segure um botão/combinação no volante ou teclado (ex.: **`Volante #1 · Botão 11 + Botão 1`**, suporte XInput / DirectInput / HID / teclado) ou use modo híbrido.
* **Respostas em milissegundos:** comandos de box, chat e consultas factuais diretas rodam localmente em 0 ms sem consumir tokens de IA.

![Configurações — Voz, Push-to-Talk e Áudio](docs/images/settings_ptt.png)

## Companion Dash Mobile & Modo Foco IA

Use um celular, tablet ou monitor secundário pela rede local (LAN) através do QR Code em **Configurações → Companion Dash**, com opção de **controle tátil protegido por PIN**:

| Modo Foco IA (`/focus` · Orbe + Cards Contextuais) | Companion Dash Mobile (`/dash` · iOS / Android) |
| :---: | :---: |
| ![Modo Foco IA](docs/images/focus_mode.png) | <img src="docs/images/companion_dash.png" alt="Companion Dash Mobile" width="260"> |

## Interface & Overlays Transparentes (Monitor 1)

Os 9 overlays flutuam diretamente sobre o iRacing (*Borderless Windowed*), ficam *click-through* quando travados e salvam sua posição automaticamente:

| Standings BO2 (Grid, Bandeiras, Montadoras e ±iR) | Relative BO2 (Cores por Volta, Pista e SOF) |
| :---: | :---: |
| ![Overlay Standings BO2](docs/images/overlay_standings.png) | ![Overlay Relative BO2](docs/images/overlay_relative.png) |

| Telemetria de Inputs 60 Hz (Pedais, ABS, RPM e Volante) | Spotter Visual + Rejoin Helper (`HOLD` / `Caution` / `Clear`) |
| :---: | :---: |
| ![Overlay Inputs 60 Hz](docs/images/overlay_inputs.png) | ![Overlay Spotter e Rejoin](docs/images/overlay_rejoin.png) |

## Conformidade com o iRacing Sporting Code / EAC

* **Permitido e utilizado:** leitura exclusiva da memória compartilhada oficial da SDK (`pyirsdk`) e envio de comandos oficiais via `irsdk_BroadcastMsg` (`PitCommand` e `ChatCommand`).
* **Não utilizado:** nenhuma leitura/escrita de memória privada de processo, injeção de DLL ou automação de controles de pilotagem (acelerador, freio ou volante).

## Recursos Principais

* **Motor Determinístico Local (0 ms, sem custo de API):**
  * Monitoramento a **60 Hz** de posições ao vivo na pista, gaps em tempo real (`CarIdxEstTime`), combustível, autonomia, ritmo, incidentes, bandeiras, clima (vento e borracha), temperaturas de água/óleo, brake bias, TC/TC2/ABS, ERS, DRS, P2P e diagnósticos reais da SDK.
  * Fila de áudio com prioridade, cooldown e filtro opcional de rádio de equipe (passa-banda 300–3400 Hz + squelch).
  * Comandos locais imediatos por voz ou clique: combustível exato ou automático até o fim, troca individual/completa de pneus, exclusividade (*"apenas abastecer 50"* desmarca o restante antes), para-brisa, Fast Repair, controle dos overlays, navegação de telas, volume da IA e macros oficiais `[Autochat Messages]` (`#1..#6`, incluindo `Sorry!` / `Thanks!`).
  * **Auto-Fuel Inteligente:** em corrida, calcula e programa automaticamente o combustível exato de chegada no Black Box (respeitando qualquer edição manual do piloto no F4) e alerta se o limitador de pit estiver desligado (`pit_limiter_off`).
  * **Rejoin Helper (Visual + Voz):** detecta carro fora da pista ou parado e informa o intervalo exato até o próximo carro (`HOLD` / `Caution` / `Clear`).
  * **Coach Instantâneo de Curvas & Pós-Corrida:** mapeia curvas a 60 Hz com feedback ao sair da curva e cataloga sessões separadas por carro, pista e ambiente (`online_official`, `online_unofficial`, `offline`), com **Debriefing IA** em 4 tópicos e fallback offline determinístico.
* **Monitor 1 (9 Overlays Transparentes + Customizador):** `Standings BO2`, `Relative BO2`, `Spotter + Rejoin`, `Inputs 60 Hz`, `Radar de Proximidade (estilo Forza Motorsport)`, `Pit Lane Bar`, `Delta Bar F1`, `Mini Combustível` e `Mapa da Pista + Pit Exit Ghost` — todos *click-through* quando travados, com ajuste individual de escala, opacidade, linhas do grid e carros no relative (requer iRacing em *Borderless Windowed*).

## Estrutura do Projeto

```text
├── assets/
│   ├── branding/           # Logos (.png/.ico) e banners oficiais
│   ├── car_logos/          # Logos PNG de montadoras
│   └── fonts/              # Google Sans (SIL OFL)
├── config/
│   ├── settings.default.yaml # Configuração padrão limpa versionada
│   └── settings.yaml       # Preferências locais (nunca armazena chaves de API)
├── docs/images/            # Screenshots da UI v2 e overlays
├── frontend/               # Interface desktop v2 + Companion Dash (React + TypeScript + Vite + Tailwind)
│   └── src/
│       ├── components/     # AIProvidersCard, CarSilhouette, InputsCanvas, Sidebar, TopBar, VoiceOrbDock...
│       ├── hooks/          # useApexBridge (WebSocket 30 Hz fora do state React)
│       ├── types/          # Contratos TypeScript de telemetria e IA
│       └── views/          # PitWall, GridMap, Telemetry, OverlaysObs, Discord, Help, Settings, FocusMode, CompanionDash
├── obs/                    # 10 arquivos HTML locais para OBS Studio (auto-conectam sem limpar cache)
├── scripts/                # build_release.py, installer_gui.py e fetch_models.py
├── src/
│   ├── actions/            # PitController, AutoFuelController e CommandRouter (pt-BR)
│   ├── ai/                 # env_config, providers (6 provedores + Pydantic v2) e RaceStrategist
│   ├── audio/              # AudioPlayer, Piper/Edge TTS, radio_fx, Whisper STT e wake word
│   ├── diagnostics/        # Captura global de erros (redação de chaves) e instância única
│   ├── input/              # Push-to-Talk (XInput/DirectInput/HID/teclado, botão único ou combo)
│   ├── obs/                # Micro-servidor local (127.0.0.1:4747) para 10 fontes OBS Browser Source
│   ├── rules/              # Motor determinístico de alertas e Rejoin por voz
│   ├── telemetry/          # IRacingClient (60 Hz), MockTelemetryClient, Elo/SOF, TrackMap, LapCornerAnalyzer, SessionStore
│   ├── ui/
│   │   ├── desktop_v2.py   # Host desktop nativo React + Edge WebView2
│   │   ├── web_bridge.py   # API REST + WebSocket (localhost + Companion Dash LAN com PIN)
│   │   ├── overlay_host.py # Host dos overlays transparentes no Monitor 1
│   │   └── desktop/        # Widgets nativos de overlay e UI legado PySide6 (--ui legacy)
│   ├── preflight.py        # Checagem de Python 3.11+ e dependências
│   ├── version.py          # Metadados de versão e paths (dev / frozen)
│   └── main.py             # Orquestrador principal
├── tests/                  # Suíte automatizada (pytest)
├── .env.example            # Modelo de variáveis opcionais das chaves de IA
├── abrir_engenheiro.bat      # Atalho Windows com verificação de ambiente (modo iRacing)
├── abrir_engenheiro_mock.bat # Atalho Windows com verificação de ambiente (modo Mock)
├── pyproject.toml
└── requirements.txt
```

## Instalação Rápida (Windows 10/11)

### Opção 1 — Instalador Oficial (Recomendado · 1 clique)

1. Baixe **`ApexAI-Setup-*.exe`** em **[GitHub Releases](https://github.com/ErikPervious/apex-ai/releases/latest)**.
2. Execute o instalador: Python, bibliotecas, modelos offline de voz e ícones são configurados automaticamente, preservando suas preferências nas atualizações.
3. **Atualizações assinadas:** o app verifica novas releases e valida assinatura **Ed25519 + SHA-256** antes de atualizar.
4. **IA opcional:** sem chave, o app abre em **Modo Offline** (box, overlays, telemetria e alertas locais ativos). Para habilitar IA estratégica, abra **Configurações → Inteligência Artificial** e cadastre uma ou mais chaves (Gemini, Groq, OpenRouter, xAI, OpenAI ou Ollama local).

<details>
<summary><b>Opção 2 — Rodar direto pelo código-fonte (.bat automático ou PowerShell)</b></summary>

1. Clone o repositório (ou baixe o ZIP).
2. Dê 2 cliques em `abrir_engenheiro.bat` (verifica Python 3.11+, cria `.venv` e instala dependências automaticamente).
3. Ou manualmente via PowerShell:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\activate
   pip install -r requirements.txt
   cd frontend
   npm install
   npm run build
   ```
4. Opcional: copie `.env.example` para `.env` e preencha apenas as chaves de IA que desejar (ou cole direto na tela de **Configurações**).

</details>

## Como Usar

* **Com o iRacing aberto:** duplo clique em `abrir_engenheiro.bat` ou:
  ```powershell
  .\.venv\Scripts\python.exe -m src.main --mode iracing
  ```
* **Sem o iRacing (simulador mock integrado):** duplo clique em `abrir_engenheiro_mock.bat` ou:
  ```powershell
  .\.venv\Scripts\python.exe -m src.main --mode mock
  ```
* **Desenvolvimento da UI v2 (hot reload):** rode `npm run dev` em `frontend/` e abra o app com `--ui-dev http://localhost:5173`.
* **OBS Studio (10 Browser Sources transparentes sobre Captura de Jogo):** adicione uma fonte **Navegador**, marque **Arquivo local** e aponte para os arquivos em `obs/` (copie os caminhos e ative o **Modo Preview** em **Overlays & OBS**):
  * **Standings BO2** (`650 × 318`): `obs/standings.html`
  * **Relative BO2** (`530 × 276`): `obs/relative.html`
  * **Inputs 60 Hz** (`540 × 116`): `obs/inputs.html`
  * **Spotter + Rejoin** (`480 × 78`): `obs/spotter.html`
  * **Radar Forza** (`260 × 260`): `obs/radar.html`
  * **Pit Lane Bar** (`460 × 88`): `obs/pit_lane.html`
  * **Delta Bar F1** (`360 × 74`): `obs/delta_bar.html`
  * **Mini Combustível** (`300 × 84`): `obs/mini_fuel.html`
  * **Mapa da Pista + Pit Exit Ghost** (`320 × 260`): `obs/track_map.html`
  * **Apex AI Live (Orbe Animada + Voz + Comandos)** (`460 × 138`): `obs/apex_ai.html`

## Testes e Verificação

```powershell
# Backend (Python)
.\.venv\Scripts\python.exe -m src.preflight
.\.venv\Scripts\python.exe -m pytest -q

# Frontend (TypeScript + Vite)
Set-Location frontend; npx tsc --noEmit --noUnusedLocals --noUnusedParameters; npm run build
```

## Comunidade — Paddock 47

Projeto mantido pela comunidade brasileira de simulação e corridas **Paddock 47**:
* **Discord:** [discord.gg/dFawEuKMbr](https://discord.gg/dFawEuKMbr)
* **YouTube:** [@PerviousEight47](https://www.youtube.com/@PerviousEight47)

## Créditos e Licenças

* **Créditos da Comunidade:**
  * **Fernando Neto** — feedback de corrida na versão estável que originou a correção do cálculo oficial de combustível (corridas por voltas e por tempo com regra do líder), silêncio na volta de resfriamento, normalização fonética pt-BR no TTS, conversa livre/curiosidades e sugestão do dashboard All-in-One para tela superior.
  * **@derikdasb** — sugestão do overlay de direção e força do vento.
  * **Thiago Trindade (`@thiago.trindade`)** — reporte do falso positivo heurístico no Kaspersky Plus e validação da nova build nativa em Inno Setup 6 (`v2.0.1`, `0/60` no VirusTotal).
* **Car Logos:** inspirados e obtidos da coleção open-source [bo2-official-overlays](https://github.com/fixfactory/bo2-official-overlays) (`benofficial2`).
* **Tipografia:** [Google Sans](https://fonts.google.com/specimen/Google+Sans) sob licença SIL Open Font License (OFL).
* **Código do projeto:** licença [MIT](LICENSE).
