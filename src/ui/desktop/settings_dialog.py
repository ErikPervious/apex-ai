from __future__ import annotations

import threading
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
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
    "corner_coaching": "Coach de curvas (só desvios/ganhos)",
    "rejoin_voice": "Assistente de retorno à pista (Rejoin voz)",
}


class SettingsDialog(QDialog):
    """Janela nativa de configuracoes do Apex AI (Voz, PTT, Audio, Overlays e Alertas)."""

    _ptt_captured = Signal(object)
    _ptt_progress = Signal(str)

    def __init__(self, app: RaceEngineerApp, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.app = app
        self._ptt_binding: str | None = None
        self._capturing_ptt = False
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
        )
        for idx, (oid, label) in enumerate(ov_specs):
            cb = QCheckBox(label)
            cb.setChecked(bool((ov_cfg.get(oid) or {}).get("enabled", False)))
            self._ov_checks[oid] = cb
            ov_grid.addWidget(cb, idx // 2, idx % 2)
        lay.addLayout(ov_grid)

        self.chk_ov_unlock = QCheckBox("Destravar Overlays para arrastar posição no Monitor 1 (quando travado é click-through)")
        self.chk_ov_unlock.setChecked(not bool(ov_cfg.get("locked", True)))
        lay.addWidget(self.chk_ov_unlock)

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

    def _save(self) -> None:
        wake_words = [w.strip() for w in self.ed_wake.text().split(",") if w.strip()]
        patch = {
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
                **{oid: {"enabled": cb.isChecked()} for oid, cb in self._ov_checks.items()},
            },
            "obs": {
                "enabled": self.chk_obs.isChecked(),
                "port": int(self.sp_obs_port.value()),
            },
        }
        self.app.apply_settings_update(patch)
        self.accept()
