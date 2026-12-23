<p align="center">
  <img src="assets/branding/apex_ai_banner.png" alt="Apex AI — iRacing Race Engineer" width="820">
</p>

# Apex AI

Engenheiro de Corrida desktop nativo para **iRacing** no Windows: leitura de telemetria a 60 Hz pela SDK oficial, comandos de pit stop e chat por voz em pt-BR (chame por **"Apex"** ou **"Engenheiro"**, ou use **Push-to-Talk** com botão único ou combinação no volante), painel de Pit Wall para segundo monitor, overlays transparentes *click-through* para o monitor principal, atualizador automático assinado (Ed25519 + SHA-256) e estratégia sob demanda com Gemini.

![Painel de Pit Wall — Apex AI](docs/images/pitwall_hud.png)

## Interface & Overlays Transparentes (Monitor 1)

Os overlays flutuam diretamente sobre o iRacing (*Borderless Windowed*), ficam *click-through* quando travados e salvam sua posição automaticamente:

| Standings BO2 (Grid, Bandeiras, Montadoras e ±iR) | Relative BO2 (Cores por Volta, Pista e SOF) |
| :---: | :---: |
| ![Overlay Standings BO2](docs/images/overlay_standings.png) | ![Overlay Relative BO2](docs/images/overlay_relative.png) |

| Telemetria de Inputs 60 Hz (Pedais, ABS, RPM e Volante) | Spotter Visual + Rejoin Helper (`HOLD` / `Caution` / `Clear`) |
| :---: | :---: |
| ![Overlay Inputs 60 Hz](docs/images/overlay_inputs.png) | ![Overlay Spotter e Rejoin](docs/images/overlay_rejoin.png) |

<details>
<summary><b>Configurações — Voz, Push-to-Talk (combos como RSB + A), Áudio, Overlays e Alertas</b></summary>
<br>
<p align="center">
  <img src="docs/images/settings_ptt.png" alt="Configurações Apex AI — Voz e Push-to-Talk" width="540">
</p>
</details>

## Conformidade com o iRacing Sporting Code / EAC

* **Permitido e utilizado:** leitura exclusiva da memória compartilhada oficial da SDK (`pyirsdk`) e envio de comandos oficiais via `irsdk_BroadcastMsg` (`PitCommand` e `ChatCommand`).
* **Não utilizado:** nenhuma leitura/escrita de memória privada de processo, injeção de DLL ou automação de controles de pilotagem (acelerador, freio ou volante).

## Recursos Principais

* **Motor Determinístico Local (0 ms, sem custo de API):**
  * Monitoramento a 60 Hz de combustível, autonomia, ritmo, incidentes, bandeiras, clima, temperaturas de água/óleo, brake bias e diagnósticos reais da SDK.
  * Fila de áudio com prioridade, cooldown e filtro opcional de rádio de equipe (passa-banda 300–3400 Hz + squelch).
  * Comandos locais imediatos por voz (**Push-to-Talk no volante/teclado com botão único ou combinação, ex: `RSB + A`** ou *wake word* contínua **"Apex"** / **"Engenheiro"**) ou clique: combustível exato ou automático até o fim, troca individual/completa de pneus, exclusividade (*"apenas abastecer 50"* desmarca o restante antes), para-brisa, Fast Repair e macros de chat.
  * **Rejoin Helper (Visual + Voz):** detecta quando o carro está fora da pista ou parado e informa o intervalo exato até o próximo carro se aproximando (`HOLD` / `Caution` / `Clear`).
  * **Análise de Curvas (60 Hz) e Histórico de Carreira:** detecta curvas automaticamente, envia dicas pontuais apenas em grandes desvios/ganhos e armazena sessões separadas por carro, pista e ambiente (`online_official`, `online_unofficial`, `offline`).
* **Estrategista IA Sob Demanda (Gemini):**
  * Envia snapshot enxuto da telemetria real (incluindo SOF, projeção de `±iR`, líder/Top 3, rivais, programação atual do Black Box de pit, resumo de curvas e histórico de carreira).
  * Validação estrita de ações (*whitelist* + limite da capacidade do tanque) e fallback local automático quando a API não estiver configurada ou indisponível.
* **Interface Nativa PySide6 (baixo consumo de RAM):**
  * **Monitor 2 (Pit Wall):** painel completo responsivo (`1366×768` até `2560×1600`), grid com bandeiras, logos oficiais de montadoras, licenças e projeção `±iR` ao vivo, telemetria de pedais 60 Hz e rádio transcrito.
  * **Monitor 1 (Overlays Transparentes):** `Standings`, `Relative`, `Spotter + Rejoin Helper` e `Inputs 60 Hz` como janelas flutuantes *click-through* (requer iRacing em modo *Borderless Windowed*).

## Estrutura do Projeto

```text
├── assets/
│   ├── car_logos/          # Logos PNG de montadoras
│   └── fonts/              # Google Sans (SIL OFL)
├── config/
│   └── settings.yaml       # Preferências de telemetria, áudio, voz, regras e overlays
├── obs/                    # Arquivos HTML locais para OBS Studio (auto-conectam sem atualizar cache)
├── src/
│   ├── actions/            # PitController (BroadcastMsg) e CommandRouter (pt-BR)
│   ├── ai/                 # RaceStrategist (Gemini + fallback local)
│   ├── audio/              # AudioPlayer (fila com prioridade), Edge/Gemini TTS, rádio FX e wake word
│   ├── diagnostics/        # Captura global de erros e abertura automática de Issue no GitHub
│   ├── input/              # Push-to-Talk (volante/teclado, botão único ou combo) e atalhos opcionais
│   ├── obs/                # Micro-servidor local (127.0.0.1:4747) para OBS Browser Source
│   ├── rules/              # Motor determinístico de alertas e Rejoin por voz
│   ├── telemetry/          # IRacingClient, MockTelemetryClient, Elo/SOF, LapCornerAnalyzer, SessionStore
│   ├── ui/desktop/         # PitWallWindow, overlays transparentes, widgets e configurações
│   └── main.py             # Orquestrador principal
├── tests/                  # Testes automatizados (pytest)
├── abrir_engenheiro.bat      # Atalho Windows com verificação de ambiente (modo iRacing)
├── abrir_engenheiro_mock.bat # Atalho Windows com verificação de ambiente (modo Mock)
└── requirements.txt
```

## Instalação Rápida (Windows 10/11 — Sem precisar saber programar)

### Opção 1 — Instalador Automático (Recomendado · 1 clique, não precisa instalar Python!)

1. Baixe o instalador oficial **`ApexAI-Setup-*.exe`** em **[GitHub Releases](https://github.com/ErikPervious/apex-ai/releases/latest)**.
2. Execute o instalador: ele instala tudo automaticamente (Python + bibliotecas já vêm embutidos), cria o ícone do **Apex AI** na Área de Trabalho e no Menu Iniciar e preserva suas configurações nas atualizações.
3. **Atualizações automáticas e seguras:** sempre que sair uma versão nova, o Apex AI avisa o que há de novo e baixa/verifica a assinatura criptográfica (**Ed25519 + SHA-256**) antes de atualizar sozinho.
4. **IA Gemini (opcional — gratuito):** sem chave, o app já abre em **Modo Offline** (box, overlays, telemetria e alertas funcionam 100%). Para ativar o estrategista IA, clique em **Configurar Chave API** no topo do app, gere sua chave gratuita no Google AI Studio e cole direto nas Configurações (sem precisar editar `.env`).

<details>
<summary><b>Opção 2 — Rodar direto pelo código-fonte (.bat automático ou PowerShell)</b></summary>

1. Baixe o ZIP do repositório (**Code → Download ZIP**) e extraia a pasta.
2. Dê 2 cliques em `abrir_engenheiro.bat` (se faltar Python 3.11+, ele abre o site oficial com o aviso de marcar `[x] Add python.exe to PATH`; na 1ª execução cria `.venv` e instala tudo sozinho).
3. Ou via PowerShell:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\activate
   pip install -r requirements.txt
   ```

</details>

## Como Usar

* **Com o iRacing aberto:** dê duplo clique em `abrir_engenheiro.bat` (verifica Python 3.11+, `.venv` e dependências automaticamente, oferecendo criar/instalar se faltar algo) ou execute:
  ```powershell
  .\.venv\Scripts\python.exe -m src.main --mode iracing
  ```
* **Sem o iRacing (simulador mock integrado):** dê duplo clique em `abrir_engenheiro_mock.bat` ou execute:
  ```powershell
  .\.venv\Scripts\python.exe -m src.main --mode mock
  ```
* **Overlays no Monitor 1:** clique em **Overlays** no topo do painel (ou em Configurações) para ativar individualmente cada overlay, destravar para posicionar sobre o jogo e travar novamente em modo *click-through*.
* **OBS Studio (Browser Source transparente sobre Captura de Jogo):** adicione uma fonte **Navegador**, marque **Arquivo local** e aponte para os arquivos em `obs/` (você pode copiar os caminhos e ativar o **Modo Preview no OBS** em **Configurações → OBS Studio**). Usando **Arquivo local**, o OBS carrega mesmo com o Apex AI fechado e os overlays aparecem/somem automaticamente em menos de 0,5 s sem nunca precisar atualizar o cache:
  * **Standings BO2** (`650 × 318`): `obs/standings.html` (ou `http://127.0.0.1:4747/overlay/standings`)
  * **Relative BO2** (`530 × 276`): `obs/relative.html` (ou `http://127.0.0.1:4747/overlay/relative`)
  * **Inputs 60 Hz** (`540 × 116`): `obs/inputs.html` (ou `http://127.0.0.1:4747/overlay/inputs`)
  * **Spotter + Rejoin** (`480 × 78`): `obs/spotter.html` (ou `http://127.0.0.1:4747/overlay/spotter`)

## Testes

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

## Comunidade — Paddock 47

Projeto mantido pela comunidade brasileira de simulação e corridas **Paddock 47**:
* **Discord:** [discord.gg/dFawEuKMbr](https://discord.gg/dFawEuKMbr)
* **YouTube:** [@PerviousEight47](https://www.youtube.com/@PerviousEight47)

## Créditos e Licenças

* **Car Logos:** inspirados e obtidos da coleção open-source [bo2-official-overlays](https://github.com/fixfactory/bo2-official-overlays) (`benofficial2`).
* **Tipografia:** [Google Sans](https://fonts.google.com/specimen/Google+Sans) sob licença SIL Open Font License (OFL).
* **Código do projeto:** licença [MIT](LICENSE).
