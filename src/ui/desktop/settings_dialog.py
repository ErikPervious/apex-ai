from __future__ import annotations

import threading
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from src.ai.env_config import GEMINI_STUDIO_URL
from src.audio.player import AudioPlayer
from src.audio.voice_listener import WakeWordVoiceListener
from src.input.ptt import capture_next_ptt_binding, format_ptt_binding
from src.obs.overlay_server import OBS_LOCAL_DIR, OBS_OVERLAY_SPECS
from src.ui.desktop.assets import FONT_FAMILY

if TYPE_CHECKING:
    from src.main import RaceEngineerApp


RULE_LABELS: dict[str, str] = {
    "fuel_low": "Combustível baixo",
    "fuel_critical": "Combustível crítico",
    "best_lap": "Melhor volta pessoal",
    "incident_warning": "Aumento de incidentes",
    "incident_near_limit": "Perto do limite de incidentes",
    "rain_starting": "Início de chuva",
    "track_wet": "Pista molhada",
    "track_drying": "Pista secando",
    "rival_ahead_pit": "Rival da frente nos boxes",
    "rival_behind_pit": "Rival de trás nos boxes",
    "abs_heavy": "ABS excessivo nas freadas",
    "yellow_flag": "Bandeira amarela",
    "blue_flag": "Bandeira azul (iRacing já fala)",
    "white_flag": "Última volta (iRacing já fala)",
    "black_flag": "Bandeira preta",
    "pit_limiter_off": "Limitador de box desligado",
    "corner_coaching": "Coach de curvas (só desvios/ganhos)",
    "rejoin_voice": "Assistente de retorno à pista (Rejoin voz)",
}


class SettingsDialog(QDialog):
    """Janela nativa de configuracoes do Apex AI (Voz, PTT, Audio, Overlays e Alertas)."""

    _ptt_captured = Signal(object)
    _ptt_progress = Signal(str)

    def __init__(
        self,
        app: RaceEngineerApp,
        parent: QWidget | None = None,
        *,
        focus_api_key: bool = False,
    ) -> None:
        super().__init__(parent)
        self.app = app
        self._ptt_binding: str | None = None
        self._capturing_ptt = False
        self._api_key_dirty = False
        self._api_key_cleared = False
        self._ptt_captured.connect(self._on_ptt_captured)
        self._ptt_progress.connect(self._on_ptt_progress)
        self.setWindowTitle("Configurações — Apex AI")
        self.setMinimumSize(620, 660)
        self.setStyleSheet(
            f"""
            QDialog {{ background: #101419; color: #eef3f8; font-family: '{FONT_FAMILY}'; }}
            QLabel.sec {{ color: #56c8ff; font-size: 11px; font-weight: 800; letter-spacing: 0.8px; margin-top: 8px; }}
            QLabel.lbl {{ color: #95a4b8; font-size: 11px; }}
            QLineEdit, QComboBox, QDoubleSpinBox, QSpinBox {{
                background: #18202a; color: #eef3f8; border: 1px solid #2c3847;
                border-radius: 6px; padding: 6px 8px; font-size: 12px;
            }}
            QCheckBox {{ color: #dce6f2; font-size: 12px; spacing: 8px; padding: 4px; }}
            QPushButton {{
                background: #1f2936; color: #eef3f8; border: 1px solid #324052;
                border-radius: 6px; padding: 8px 16px; font-weight: 700;
            }}
            QPushButton:hover {{ background: #293647; border-color: #56c8ff; }}
            QPushButton.primary {{ background: #13689c; border-color: #38bdf8; }}
            QPushButton.primary:hover {{ background: #197cb8; }}
            QScrollArea {{ border: none; background: transparent; }}
            """
        )

        cfg = app.get_public_settings()
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        body = QWidget()
        body.setStyleSheet("background: transparent;")
        lay = QVBoxLayout(body)
        lay.setContentsMargins(0, 0, 8, 0)
        lay.setSpacing(10)

        lay.addWidget(self._sec("INTELIGÊNCIA ARTIFICIAL (GEMINI API — OPCIONAL)"))
        ai_cfg = cfg.get("ai") or {}
        ai_configured = bool(ai_cfg.get("configured", False))
        ai_masked = str(ai_cfg.get("api_key_masked") or "")

        ai_box = QFrame()
        ai_box.setStyleSheet(
            "QFrame { background: #141b24; border: 1px solid #263242; border-radius: 8px; }"
        )
        ai_lay = QVBoxLayout(ai_box)
        ai_lay.setContentsMargins(12, 10, 12, 10)
        ai_lay.setSpacing(8)

        self.lbl_ai_status = QLabel()
        self.lbl_ai_status.setWordWrap(True)
        self.lbl_ai_status.setStyleSheet("border: none; background: transparent;")
        ai_lay.addWidget(self.lbl_ai_status)

        api_row = QHBoxLayout()
        api_row.setSpacing(6)
        self.ed_api_key = QLineEdit()
        self.ed_api_key.setEchoMode(QLineEdit.EchoMode.Password)
        self.ed_api_key.setPlaceholderText(
            f"Chave já configurada ({ai_masked}) — cole uma nova aqui para substituir"
            if ai_configured
            else "Cole sua chave do Google AI Studio aqui (ex: AIza...)"
        )
        self.ed_api_key.textEdited.connect(self._on_api_key_edited)
        api_row.addWidget(self.ed_api_key, 1)

        self.btn_api_toggle = QPushButton("Mostrar")
        self.btn_api_toggle.setFixedWidth(78)
        self.btn_api_toggle.clicked.connect(self._toggle_api_key_visibility)
        api_row.addWidget(self.btn_api_toggle)

        self.btn_api_paste = QPushButton("Colar")
        self.btn_api_paste.setFixedWidth(68)
        self.btn_api_paste.clicked.connect(self._paste_api_key)
        api_row.addWidget(self.btn_api_paste)

        self.btn_api_clear = QPushButton("Remover")
        self.btn_api_clear.setFixedWidth(84)
        self.btn_api_clear.setEnabled(ai_configured)
        self.btn_api_clear.clicked.connect(self._clear_api_key)
        api_row.addWidget(self.btn_api_clear)
        ai_lay.addLayout(api_row)

        ai_actions = QHBoxLayout()
        ai_actions.setSpacing(10)
        self.btn_open_studio = QPushButton("Abrir Google AI Studio (Criar chave grátis)")
        self.btn_open_studio.setStyleSheet(
            "background: #17364d; color: #7dd3fc; border: 1px solid #2b6a94; "
            "border-radius: 6px; padding: 6px 12px; font-size: 11px; font-weight: 700;"
        )
        self.btn_open_studio.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(GEMINI_STUDIO_URL)))
        ai_actions.addWidget(self.btn_open_studio)

        lbl_ai_hint = QLabel(
            "1. Crie/copie sua chave no site → 2. Clique em Colar → 3. Salvar e Aplicar (grava no .env sozinho)."
        )
        lbl_ai_hint.setWordWrap(True)
        lbl_ai_hint.setStyleSheet("color: #8fa0b5; font-size: 10.5px; border: none; background: transparent;")
        ai_actions.addWidget(lbl_ai_hint, 1)
        ai_lay.addLayout(ai_actions)
        lay.addWidget(ai_box)
        self._update_ai_status_label(ai_configured, ai_masked)

        lay.addWidget(self._sec("VOZ & PUSH-TO-TALK (VOLANTE OU TECLADO)"))
        self.chk_voice = QCheckBox("Ativar reconhecimento de voz no microfone")
        self.chk_voice.setChecked(bool(cfg["voice"]["enabled"]))
        lay.addWidget(self.chk_voice)

        lay.addWidget(self._lbl("Modo de ativação:"))
        self.cb_voice_mode = QComboBox()
        self.cb_voice_mode.addItem("Wake Word (chamar 'Apex' ou 'Engenheiro')", "wake_word")
        self.cb_voice_mode.addItem("Push-to-Talk (apertar e segurar no volante ou teclado)", "ptt")
        self.cb_voice_mode.addItem("Híbrido (Push-to-Talk + Wake Word)", "both")
        self._select_combo(self.cb_voice_mode, cfg["voice"].get("mode", "wake_word"))
        lay.addWidget(self.cb_voice_mode)

        lay.addWidget(self._lbl("Botão ou combinação Push-to-Talk (ex: RSB + A no volante ou tecla):"))
        self._ptt_binding = cfg["voice"].get("ptt_binding")
        ptt_row = QHBoxLayout()
        ptt_row.setSpacing(8)
        self.lbl_ptt_bind = QLabel(format_ptt_binding(self._ptt_binding))
        self.lbl_ptt_bind.setStyleSheet(
            "background: #18202a; color: #56c8ff; border: 1px solid #2c3847; "
            "border-radius: 6px; padding: 6px 10px; font-size: 12px; font-weight: 700;"
        )
        ptt_row.addWidget(self.lbl_ptt_bind, 1)

        self.btn_ptt_record = QPushButton("● Gravar Botão / Combo")
        self.btn_ptt_record.clicked.connect(self._start_ptt_capture)
        ptt_row.addWidget(self.btn_ptt_record)

        self.btn_ptt_clear = QPushButton("Limpar")
        self.btn_ptt_clear.clicked.connect(self._clear_ptt_binding)
        ptt_row.addWidget(self.btn_ptt_clear)
        lay.addLayout(ptt_row)

        lay.addWidget(self._lbl("Palavras de ativação Wake Word (separadas por vírgula):"))
        self.ed_wake = QLineEdit(", ".join(cfg["voice"]["wake_words"]))
        lay.addWidget(self.ed_wake)

        lay.addWidget(self._lbl("Microfone de entrada:"))
        self.cb_mic = QComboBox()
        self.cb_mic.addItem("Padrão do Windows", None)
        for dev in WakeWordVoiceListener.list_input_devices():
            self.cb_mic.addItem(f"[{dev['index']}] {dev['name']}", dev["index"])
        self._select_combo(self.cb_mic, cfg["voice"]["mic_device"])
        lay.addWidget(self.cb_mic)

        lay.addWidget(self._lbl("Sensibilidade do microfone (menor = mais sensível):"))
        self.sp_thresh = QDoubleSpinBox()
        self.sp_thresh.setRange(0.004, 0.08)
        self.sp_thresh.setSingleStep(0.002)
        self.sp_thresh.setDecimals(3)
        self.sp_thresh.setValue(float(cfg["voice"]["energy_threshold"]))
        lay.addWidget(self.sp_thresh)

        lay.addWidget(self._sec("ÁUDIO & RÁDIO"))
        self.chk_radio = QCheckBox("Filtro de Rádio de Equipe (300–3400 Hz + squelch)")
        self.chk_radio.setChecked(bool(cfg["audio"]["radio_filter"]))
        lay.addWidget(self.chk_radio)

        lay.addWidget(self._lbl("Velocidade da voz (ex: +30%, +40%):"))
        self.ed_rate = QLineEdit(str(cfg["audio"]["edge_rate"]))
        lay.addWidget(self.ed_rate)

        lay.addWidget(self._lbl("Dispositivo de saída de áudio:"))
        self.cb_out = QComboBox()
        self.cb_out.addItem("Padrão atual do Windows (dinâmico)", None)
        for dev in AudioPlayer.list_output_devices():
            self.cb_out.addItem(f"[{dev['index']}] {dev['name']}", dev["index"])
        self._select_combo(self.cb_out, cfg["audio"]["output_device"])
        lay.addWidget(self.cb_out)

        lay.addWidget(self._sec("OVERLAYS TRANSPARENTES — MONITOR 1 (IRACING EM BORDERLESS WINDOWED)"))
        ov_cfg = cfg.get("overlays") or {}
        ov_grid = QGridLayout()
        ov_grid.setSpacing(6)
        self._ov_checks: dict[str, QCheckBox] = {}
        ov_specs = (
            ("standings", "Standings BO2 (Grid + Bandeiras + ±iR)"),
            ("relative", "Relative BO2 (Cores de volta + SOF)"),
            ("spotter_rejoin", "Spotter Visual + Rejoin Helper (bo2)"),
            ("inputs", "Inputs Telemetry 60 Hz (Pedais + Volante)"),
            ("radar", "Radar de Proximidade (Centro · Forza Style)"),
            ("pit_lane", "Pit Lane Bar (Velocidade + Limite + Reparos)"),
            ("delta_bar", "Delta Bar F1 (Melhor + Ótimo)"),
            ("mini_fuel", "Mini Combustível (Tanque + Margem + Box)"),
            ("track_map", "Mapa da Pista + Pit Exit Ghost"),
        )
        for idx, (oid, label) in enumerate(ov_specs):
            cb = QCheckBox(label)
            cb.setChecked(bool((ov_cfg.get(oid) or {}).get("enabled", False)))
            self._ov_checks[oid] = cb
            ov_grid.addWidget(cb, idx // 2, idx % 2)
        lay.addLayout(ov_grid)

        # Customizador global dos overlays (escala, opacidade, linhas do grid/relative)
        cust_grid = QGridLayout()
        cust_grid.setSpacing(8)
        cust_grid.addWidget(self._lbl("Escala dos overlays (0.75× – 1.50×):"), 0, 0)
        self.sp_ov_scale = QDoubleSpinBox()
        self.sp_ov_scale.setRange(0.75, 1.50)
        self.sp_ov_scale.setSingleStep(0.05)
        self.sp_ov_scale.setDecimals(2)
        self.sp_ov_scale.setValue(float(ov_cfg.get("scale", 1.0)))
        cust_grid.addWidget(self.sp_ov_scale, 0, 1)

        cust_grid.addWidget(self._lbl("Opacidade geral (0.35 – 1.00):"), 0, 2)
        self.sp_ov_opacity = QDoubleSpinBox()
        self.sp_ov_opacity.setRange(0.35, 1.00)
        self.sp_ov_opacity.setSingleStep(0.05)
        self.sp_ov_opacity.setDecimals(2)
        self.sp_ov_opacity.setValue(float(ov_cfg.get("opacity", 0.95)))
        cust_grid.addWidget(self.sp_ov_opacity, 0, 3)

        cust_grid.addWidget(self._lbl("Linhas no Standings (6–20):"), 1, 0)
        self.sp_st_rows = QSpinBox()
        self.sp_st_rows.setRange(6, 20)
        self.sp_st_rows.setValue(int(ov_cfg.get("standings_rows", 10)))
        cust_grid.addWidget(self.sp_st_rows, 1, 1)

        cust_grid.addWidget(self._lbl("Carros por lado no Relative (2–6):"), 1, 2)
        self.sp_rel_side = QSpinBox()
        self.sp_rel_side.setRange(2, 6)
        self.sp_rel_side.setValue(int(ov_cfg.get("relative_each_side", 4)))
        cust_grid.addWidget(self.sp_rel_side, 1, 3)
        lay.addLayout(cust_grid)

        self.chk_ov_unlock = QCheckBox("Destravar Overlays para arrastar posição no Monitor 1 (quando travado é click-through)")
        self.chk_ov_unlock.setChecked(not bool(ov_cfg.get("locked", True)))
        lay.addWidget(self.chk_ov_unlock)

        lay.addWidget(self._sec("MODO 1 MONITOR / BANDEJA DO SISTEMA (SYSTEM TRAY)"))
        ui_cfg = cfg.get("ui") or {}
        self.chk_min_tray = QCheckBox("Minimizar para a bandeja ao fechar a janela (mantém voz e overlays ativos)")
        self.chk_min_tray.setChecked(bool(ui_cfg.get("minimize_to_tray", False)))
        lay.addWidget(self.chk_min_tray)

        self.chk_start_tray = QCheckBox("Iniciar direto na bandeja do sistema (ideal para quem usa apenas 1 monitor)")
        self.chk_start_tray.setChecked(bool(ui_cfg.get("start_minimized_to_tray", False)))
        lay.addWidget(self.chk_start_tray)

        lay.addWidget(self._sec("AUTO-FUEL INTELIGENTE (BOX AUTOMÁTICO PELA SDK OFICIAL)"))
        af_cfg = cfg.get("auto_fuel") or {}
        self.chk_af_enabled = QCheckBox("Calcular e enviar combustível automaticamente no box (pausa se você ajustar manualmente)")
        self.chk_af_enabled.setChecked(bool(af_cfg.get("enabled", False)))
        lay.addWidget(self.chk_af_enabled)

        af_row = QHBoxLayout()
        af_row.setSpacing(8)
        af_row.addWidget(self._lbl("Margem de segurança (voltas):"))
        self.sp_af_margin = QDoubleSpinBox()
        self.sp_af_margin.setRange(0.0, 5.0)
        self.sp_af_margin.setSingleStep(0.1)
        self.sp_af_margin.setDecimals(1)
        self.sp_af_margin.setValue(float(af_cfg.get("safety_margin_laps", 0.7)))
        af_row.addWidget(self.sp_af_margin)
        af_row.addWidget(self._lbl("Gatilho:"))
        self.cb_af_mode = QComboBox()
        self.cb_af_mode.addItem("Ao entrar no pit road (Recomendado)", "on_pit_entry")
        self.cb_af_mode.addItem("Contínuo (atualiza a cada volta)", "continuous")
        self._select_combo(self.cb_af_mode, af_cfg.get("trigger_mode", "on_pit_entry"))
        af_row.addWidget(self.cb_af_mode, 1)
        lay.addLayout(af_row)

        lay.addWidget(self._sec("OBS STUDIO — BROWSER SOURCE (OVERLAYS TRANSPARENTES NA LIVE)"))
        obs_cfg = cfg.get("obs") or {}
        obs_port = int(obs_cfg.get("port", 4747))
        obs_top = QHBoxLayout()
        obs_top.setSpacing(8)
        self.chk_obs = QCheckBox("Ativar servidor local para OBS (127.0.0.1)")
        self.chk_obs.setChecked(bool(obs_cfg.get("enabled", True)))
        obs_top.addWidget(self.chk_obs, 1)
        obs_top.addWidget(self._lbl("Porta:"))
        self.sp_obs_port = QSpinBox()
        self.sp_obs_port.setRange(1024, 65535)
        self.sp_obs_port.setValue(obs_port)
        self.sp_obs_port.setFixedWidth(84)
        self.sp_obs_port.valueChanged.connect(self._refresh_obs_targets)
        obs_top.addWidget(self.sp_obs_port)
        lay.addLayout(obs_top)

        obs_mode_row = QHBoxLayout()
        obs_mode_row.setSpacing(8)
        obs_mode_row.addWidget(self._lbl("Modo de origem:"))
        self.cb_obs_source = QComboBox()
        self.cb_obs_source.addItem("Arquivo local (Recomendado — auto-conecta sem atualizar cache)", "local")
        self.cb_obs_source.addItem("URL HTTP (127.0.0.1)", "url")
        self.cb_obs_source.currentIndexChanged.connect(lambda _: self._refresh_obs_targets())
        obs_mode_row.addWidget(self.cb_obs_source, 1)
        lay.addLayout(obs_mode_row)

        self.chk_obs_preview = QCheckBox(
            "Modo Preview no OBS (exibe dados de exemplo agora para posicionar com o iRacing fechado)"
        )
        self.chk_obs_preview.setChecked(bool(app.obs_server.preview_mode))
        self.chk_obs_preview.toggled.connect(app.obs_server.set_preview_mode)
        lay.addWidget(self.chk_obs_preview)

        self._obs_url_edits: dict[str, QLineEdit] = {}
        obs_grid = QGridLayout()
        obs_grid.setSpacing(6)
        obs_grid.setColumnStretch(1, 1)
        for row_idx, (oid, _label, w, h) in enumerate(OBS_OVERLAY_SPECS):
            short_lbl = QLabel(f"{oid.upper()} ({w}×{h})")
            short_lbl.setStyleSheet("color: #dce6f2; font-size: 11px; font-weight: 700;")
            ed_url = QLineEdit()
            ed_url.setReadOnly(True)
            ed_url.setStyleSheet(
                "background: #141b24; color: #7dd3fc; border: 1px solid #263242; "
                "border-radius: 5px; padding: 4px 8px; font-size: 11px;"
            )
            self._obs_url_edits[oid] = ed_url

            btn_copy = QPushButton("Copiar")
            btn_copy.setFixedWidth(74)
            btn_copy.setStyleSheet(
                "background: #1f2936; color: #eef3f8; border: 1px solid #324052; "
                "border-radius: 5px; padding: 4px 8px; font-size: 11px; font-weight: 700;"
            )
            btn_copy.clicked.connect(lambda _=False, k=oid, b=btn_copy: self._copy_obs_url(k, b))

            obs_grid.addWidget(short_lbl, row_idx, 0)
            obs_grid.addWidget(ed_url, row_idx, 1)
            obs_grid.addWidget(btn_copy, row_idx, 2)
        lay.addLayout(obs_grid)
        self._refresh_obs_targets()
        lay.addWidget(
            self._lbl(
                "No OBS: + → Navegador → marque 'Arquivo local', cole o caminho acima e use Largura × Altura indicadas. "
                "Aparece e some sozinho ao abrir/fechar o Apex AI."
            )
        )

        lay.addWidget(self._sec("ALERTAS AUTOMÁTICOS (DESLIGUE O QUE O IRACING JÁ FALA)"))
        rules_grid = QGridLayout()
        rules_grid.setSpacing(6)
        self._rule_checks: dict[str, QCheckBox] = {}
        cur_rules = cfg["alerts"]["rules"]
        for idx, (rule_id, label) in enumerate(RULE_LABELS.items()):
            cb = QCheckBox(label)
            cb.setChecked(bool(cur_rules.get(rule_id, False)))
            self._rule_checks[rule_id] = cb
            rules_grid.addWidget(cb, idx // 2, idx % 2)
        lay.addLayout(rules_grid)

        lay.addStretch()
        scroll.setWidget(body)
        root.addWidget(scroll)

        btns = QHBoxLayout()
        btns.addStretch()
        btn_cancel = QPushButton("Cancelar")
        btn_cancel.clicked.connect(self.reject)
        btn_save = QPushButton("Salvar e Aplicar")
        btn_save.setProperty("class", "primary")
        btn_save.setStyleSheet("background: #13689c; border-color: #38bdf8;")
        btn_save.clicked.connect(self._save)
        btns.addWidget(btn_cancel)
        btns.addWidget(btn_save)
        root.addLayout(btns)

        if focus_api_key:
            self.ed_api_key.setFocus()

    @staticmethod
    def _sec(text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setProperty("class", "sec")
        lbl.setStyleSheet("color: #56c8ff; font-size: 11px; font-weight: 800; letter-spacing: 0.8px; margin-top: 6px;")
        return lbl

    @staticmethod
    def _lbl(text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setStyleSheet("color: #95a4b8; font-size: 11px;")
        return lbl

    @staticmethod
    def _select_combo(combo: QComboBox, target) -> None:
        for i in range(combo.count()):
            if combo.itemData(i) == target:
                combo.setCurrentIndex(i)
                return

    def _start_ptt_capture(self) -> None:
        if self._capturing_ptt:
            return
        self._capturing_ptt = True
        self.btn_ptt_record.setEnabled(False)
        self.btn_ptt_record.setText("Segure e solte...")
        self.lbl_ptt_bind.setText("Segure 1 ou mais botões (ex: RSB + A) e solte · Esc cancela")

        def _worker() -> None:
            captured = capture_next_ptt_binding(
                timeout_sec=10.0,
                on_progress=lambda partial: self._ptt_progress.emit(partial),
            )
            self._ptt_captured.emit(captured)

        threading.Thread(target=_worker, name="PTTCapture", daemon=True).start()

    def _on_ptt_progress(self, partial_binding: str) -> None:
        if not self._capturing_ptt:
            return
        self.lbl_ptt_bind.setText(f"Segurando: {format_ptt_binding(partial_binding)} (solte para salvar)")

    def _on_ptt_captured(self, binding: object) -> None:
        self._capturing_ptt = False
        self.btn_ptt_record.setEnabled(True)
        self.btn_ptt_record.setText("● Gravar Botão / Combo")
        if isinstance(binding, str) and binding:
            self._ptt_binding = binding
            if self.cb_voice_mode.currentData() == "wake_word":
                self._select_combo(self.cb_voice_mode, "ptt")
        self.lbl_ptt_bind.setText(format_ptt_binding(self._ptt_binding))

    def _clear_ptt_binding(self) -> None:
        self._ptt_binding = None
        self.lbl_ptt_bind.setText(format_ptt_binding(None))

    def _refresh_obs_targets(self, *_args) -> None:
        mode = self.cb_obs_source.currentData()
        port = int(self.sp_obs_port.value())
        for oid, ed in self._obs_url_edits.items():
            if mode == "local":
                ed.setText(str((OBS_LOCAL_DIR / f"{oid}.html").resolve()))
            else:
                ed.setText(f"http://127.0.0.1:{port}/overlay/{oid}")

    def _copy_obs_url(self, oid: str, btn: QPushButton) -> None:
        ed = self._obs_url_edits.get(oid)
        if ed is None:
            return
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(ed.text())
        btn.setText("Copiado!")
        QTimer.singleShot(1400, lambda: btn.setText("Copiar"))

    def _update_ai_status_label(self, configured: bool, masked: str = "", pending_note: str = "") -> None:
        if pending_note:
            self.lbl_ai_status.setText(pending_note)
            self.lbl_ai_status.setStyleSheet(
                "color: #56c8ff; font-size: 11.5px; font-weight: 700; border: none; background: transparent;"
            )
            return
        if configured:
            suffix = f" ({masked})" if masked else ""
            self.lbl_ai_status.setText(
                f"● IA Gemini ATIVA{suffix} — engenheiro pronto para responder qualquer pergunta estratégica."
            )
            self.lbl_ai_status.setStyleSheet(
                "color: #2fd675; font-size: 11.5px; font-weight: 700; border: none; background: transparent;"
            )
        else:
            self.lbl_ai_status.setText(
                "○ Modo Offline (sem chave API) — box, overlays e alertas funcionam normalmente; "
                "cole uma chave gratuita do Google AI Studio para ativar a IA."
            )
            self.lbl_ai_status.setStyleSheet(
                "color: #f5b82e; font-size: 11.5px; font-weight: 700; border: none; background: transparent;"
            )

    def _on_api_key_edited(self, text: str) -> None:
        self._api_key_dirty = True
        self._api_key_cleared = not bool(text.strip())
        self.btn_api_clear.setEnabled(bool(text.strip()) or self.app.strategist.is_configured)
        if text.strip():
            self._update_ai_status_label(
                True,
                pending_note="● Nova chave digitada — clique em 'Salvar e Aplicar' para gravar no .env e ativar a IA.",
            )
        else:
            self._update_ai_status_label(
                False,
                pending_note="○ Campo vazio — clique em 'Salvar e Aplicar' para operar em modo offline.",
            )

    def _toggle_api_key_visibility(self) -> None:
        if self.ed_api_key.echoMode() == QLineEdit.EchoMode.Password:
            self.ed_api_key.setEchoMode(QLineEdit.EchoMode.Normal)
            self.btn_api_toggle.setText("Ocultar")
        else:
            self.ed_api_key.setEchoMode(QLineEdit.EchoMode.Password)
            self.btn_api_toggle.setText("Mostrar")

    def _paste_api_key(self) -> None:
        cb = QApplication.clipboard()
        pasted = cb.text().strip() if cb is not None else ""
        if not pasted:
            return
        self.ed_api_key.setText(pasted)
        self._on_api_key_edited(pasted)

    def _clear_api_key(self) -> None:
        self.ed_api_key.clear()
        self._api_key_dirty = True
        self._api_key_cleared = True
        self.btn_api_clear.setEnabled(False)
        self._update_ai_status_label(
            False,
            pending_note="○ Chave será removida ao salvar — o Apex AI passará a operar em modo offline.",
        )

    def _save(self) -> None:
        wake_words = [w.strip() for w in self.ed_wake.text().split(",") if w.strip()]
        patch: dict[str, object] = {
            "voice": {
                "enabled": self.chk_voice.isChecked(),
                "mode": self.cb_voice_mode.currentData(),
                "ptt_binding": self._ptt_binding,
                "wake_words": wake_words or ["apex", "engenheiro"],
                "mic_device": self.cb_mic.currentData(),
                "energy_threshold": round(self.sp_thresh.value(), 3),
            },
            "audio": {
                "radio_filter": self.chk_radio.isChecked(),
                "edge_rate": self.ed_rate.text().strip() or "+40%",
                "output_device": self.cb_out.currentData(),
            },
            "alerts": {
                "rules": {rid: cb.isChecked() for rid, cb in self._rule_checks.items()},
            },
            "overlays": {
                "locked": not self.chk_ov_unlock.isChecked(),
                "scale": round(self.sp_ov_scale.value(), 2),
                "opacity": round(self.sp_ov_opacity.value(), 2),
                "standings_rows": int(self.sp_st_rows.value()),
                "relative_each_side": int(self.sp_rel_side.value()),
                **{oid: {"enabled": cb.isChecked()} for oid, cb in self._ov_checks.items()},
            },
            "ui": {
                "minimize_to_tray": self.chk_min_tray.isChecked(),
                "start_minimized_to_tray": self.chk_start_tray.isChecked(),
            },
            "auto_fuel": {
                "enabled": self.chk_af_enabled.isChecked(),
                "safety_margin_laps": round(self.sp_af_margin.value(), 1),
                "trigger_mode": self.cb_af_mode.currentData(),
            },
            "obs": {
                "enabled": self.chk_obs.isChecked(),
                "port": int(self.sp_obs_port.value()),
            },
        }
        if self._api_key_dirty:
            new_key = "" if self._api_key_cleared else self.ed_api_key.text().strip()
            patch["ai"] = {"api_key": new_key}
        self.app.apply_settings_update(patch)
        self.accept()
