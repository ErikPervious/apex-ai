# Apex AI

Engenheiro de Corrida desktop nativo em Python (`PySide6`) para **iRacing** no Windows: leitura de telemetria a 60 Hz pela SDK oficial, comandos de pit stop e chat por voz em pt-BR (chame por **"Apex"** ou **"Engenheiro"**), painel de Pit Wall para segundo monitor, overlays transparentes *click-through* para o monitor principal e estratégia sob demanda com Gemini.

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
├── src/
│   ├── actions/            # PitController (BroadcastMsg) e CommandRouter (pt-BR)
│   ├── ai/                 # RaceStrategist (Gemini + fallback local)
│   ├── audio/              # AudioPlayer (fila com prioridade), Edge/Gemini TTS, rádio FX e wake word
│   ├── input/              # Push-to-Talk (volante/teclado, botão único ou combo) e atalhos opcionais
│   ├── rules/              # Motor determinístico de alertas e Rejoin por voz
│   ├── telemetry/          # IRacingClient, MockTelemetryClient, Elo/SOF, LapCornerAnalyzer, SessionStore
│   ├── ui/desktop/         # PitWallWindow, overlays transparentes, widgets e configurações
│   └── main.py             # Orquestrador principal
├── tests/                  # Testes automatizados (pytest)
├── abrir_engenheiro.bat    # Atalho direto para Windows (modo iRacing)
└── requirements.txt
```

## Instalação (Windows 10/11)

1. Crie e ative um ambiente virtual Python 3.11+:
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\activate
   pip install -r requirements.txt
   ```
2. Copie `.env.example` para `.env` e adicione sua chave do Google AI Studio (opcional — sem chave o app opera com roteador local e fallback determinístico):
   ```powershell
   copy .env.example .env
   ```

## Como Usar

* **Com o iRacing aberto:** dê duplo clique em `abrir_engenheiro.bat` ou execute:
  ```powershell
  .\.venv\Scripts\python.exe -m src.main --mode iracing
  ```
* **Sem o iRacing (simulador mock integrado):**
  ```powershell
  .\.venv\Scripts\python.exe -m src.main --mode mock
  ```
* **Overlays no Monitor 1:** clique em **Overlays** no topo do painel (ou em Configurações) para ativar individualmente cada overlay, destravar para posicionar sobre o jogo e travar novamente em modo *click-through*.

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
