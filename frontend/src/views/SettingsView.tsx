import React, { useEffect, useState } from 'react';
import {
  Check,
  CheckCircle2,
  Copy,
  Cpu,
  Disc,
  ExternalLink,
  Gauge,
  Lock,
  Mic,
  Moon,
  RefreshCw,
  Save,
  Smartphone,
  Sun,
  Tv,
  Volume2,
} from 'lucide-react';
import { AIProvidersCard } from '../components/AIProvidersCard';
import { QrCodeBox } from '../components/QrCodeBox';
import type { AIProviderState, ThemeMode, VoiceOption } from '../types/telemetry';

interface CompanionInfo {
  enabled: boolean;
  active: boolean;
  lan_ip: string;
  port: number;
  local_port: number;
  dash_url: string;
  focus_url: string;
  local_dash_url: string;
  local_focus_url: string;
  allow_controls: boolean;
  pin_required: boolean;
  pin?: string;
  error?: string;
}

interface AudioDev {
  index: number;
  name: string;
}

interface ControllerDev {
  id: string;
  backend: string;
  name: string;
  buttons: number;
}

const RULE_LABELS: Record<string, string> = {
  fuel_low: 'Combustível baixo',
  fuel_critical: 'Combustível crítico',
  best_lap: 'Melhor volta pessoal',
  incident_warning: 'Aumento de incidentes',
  incident_near_limit: 'Perto do limite de inc.',
  rain_starting: 'Início de chuva',
  track_wet: 'Pista molhada',
  track_drying: 'Pista secando',
  rival_ahead_pit: 'Rival da frente no box',
  rival_behind_pit: 'Rival de trás no box',
  abs_heavy: 'ABS excessivo',
  yellow_flag: 'Bandeira amarela',
  blue_flag: 'Bandeira azul',
  white_flag: 'Última volta',
  black_flag: 'Bandeira preta',
  pit_limiter_off: 'Limitador de box desligado',
  corner_coaching: 'Coach de curvas',
  rejoin_voice: 'Assistente de Rejoin',
};

export const SettingsView: React.FC<{
  theme: ThemeMode;
  onSetTheme: (theme: ThemeMode) => void;
  fontScale: number;
  onChangeFontScale: (next: number) => void;
  onPatchSettings: (patch: Record<string, unknown>) => Promise<any>;
  onOpenUrl: (url: string) => void;
  voices: VoiceOption[];
  onSelectVoice: (voiceId: string) => Promise<void>;
  selectingVoiceId: string | null;
}> = ({
  theme,
  onSetTheme,
  fontScale,
  onChangeFontScale,
  onPatchSettings,
  onOpenUrl,
  voices,
  onSelectVoice,
  selectingVoiceId,
}) => {
  const [cfg, setCfg] = useState<any>(null);
  const [inputs, setInputs] = useState<AudioDev[]>([]);
  const [outputs, setOutputs] = useState<AudioDev[]>([]);
  const [controllers, setControllers] = useState<ControllerDev[]>([]);
  const [pttFormatted, setPttFormatted] = useState('');
  const [aiPriority, setAiPriority] = useState<string[]>(['groq', 'gemini', 'openrouter', 'xai', 'openai', 'ollama']);
  const [aiNewKeys, setAiNewKeys] = useState<Record<string, string[]>>({});
  const [aiRemovedKeyIds, setAiRemovedKeyIds] = useState<Record<string, string[]>>({});
  const [aiModelDrafts, setAiModelDrafts] = useState<Record<string, string>>({});
  const [aiEnabledDrafts, setAiEnabledDrafts] = useState<Record<string, boolean>>({});
  const [aiBaseUrlDrafts, setAiBaseUrlDrafts] = useState<Record<string, string>>({});
  const [wakeText, setWakeText] = useState('apex, engenheiro');
  const [capturingPtt, setCapturingPtt] = useState(false);
  const [savedMsg, setSavedMsg] = useState('');
  const [aiSaveSeq, setAiSaveSeq] = useState(0);
  const [selectedVoiceId, setSelectedVoiceId] = useState<string>('piper:pt_BR-faber-medium');
  const [compInfo, setCompInfo] = useState<CompanionInfo | null>(null);
  const [qrTab, setQrTab] = useState<'dash' | 'focus'>('dash');
  const [copiedUrl, setCopiedUrl] = useState('');
  const [ecoBusy, setEcoBusy] = useState(false);
  const [pttMsg, setPttMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const [refreshingCtrls, setRefreshingCtrls] = useState(false);

  const refreshControllers = async () => {
    if (refreshingCtrls) return;
    setRefreshingCtrls(true);
    try {
      const res = await fetch('/api/devices');
      const data = await res.json();
      setControllers(data.controllers ?? []);
    } finally {
      setRefreshingCtrls(false);
    }
  };

  const toggleEconomyMode = async (next: boolean) => {
    if (ecoBusy) return;
    setEcoBusy(true);
    try {
      const res = await onPatchSettings({ performance: { economy_mode: next } });
      if (res?.settings) {
        setCfg(res.settings);
        hydrateAiDrafts(res.settings.ai);
        setWakeText((res.settings.voice?.wake_words ?? ['apex', 'engenheiro']).join(', '));
        setSelectedVoiceId(res.settings.audio?.active_voice_id || 'piper:pt_BR-faber-medium');
      }
      refreshCompanionInfo();
      setSavedMsg(
        next
          ? 'Modo Economia ativado — RAM reduzida e voz em nuvem leve.'
          : 'Modo Economia desativado — preferências anteriores restauradas.'
      );
      window.setTimeout(() => setSavedMsg(''), 3200);
    } finally {
      setEcoBusy(false);
    }
  };

  const refreshCompanionInfo = () => {
    fetch('/api/companion/info')
      .then((r) => r.json())
      .then((info) => setCompInfo(info as CompanionInfo))
      .catch(() => {});
  };

  const hydrateAiDrafts = (aiObj: any) => {
    const provList: AIProviderState[] = Array.isArray(aiObj?.providers) ? aiObj.providers : [];
    if (Array.isArray(aiObj?.provider_priority) && aiObj.provider_priority.length > 0) {
      setAiPriority(aiObj.provider_priority);
    }
    const nextModels: Record<string, string> = {};
    const nextEnabled: Record<string, boolean> = {};
    const nextUrls: Record<string, string> = {};
    for (const p of provList) {
      nextModels[p.id] = p.model;
      nextEnabled[p.id] = Boolean(p.enabled);
      nextUrls[p.id] = p.base_url || '';
    }
    setAiModelDrafts(nextModels);
    setAiEnabledDrafts(nextEnabled);
    setAiBaseUrlDrafts(nextUrls);
  };

  useEffect(() => {
    Promise.all([
      fetch('/api/settings').then((r) => r.json()),
      fetch('/api/devices').then((r) => r.json()),
      fetch('/api/companion/info').then((r) => r.json()).catch(() => null),
    ]).then(([s, d, c]) => {
      setCfg(s);
      hydrateAiDrafts(s.ai);
      setWakeText((s.voice?.wake_words ?? ['apex', 'engenheiro']).join(', '));
      setSelectedVoiceId(s.audio?.active_voice_id || 'piper:pt_BR-faber-medium');
      setInputs(d.inputs ?? []);
      setOutputs(d.outputs ?? []);
      setControllers(d.controllers ?? []);
      setPttFormatted(s.voice?.ptt_formatted || '');
      if (c) setCompInfo(c as CompanionInfo);
    });
  }, []);

  // Mantem ao vivo o estado das chaves (em uso / em espera) sem tocar no que esta sendo editado
  useEffect(() => {
    const timer = window.setInterval(() => {
      fetch('/api/settings')
        .then((r) => r.json())
        .then((s) => {
          if (s?.ai) setCfg((prev: any) => (prev ? { ...prev, ai: s.ai } : prev));
        })
        .catch(() => {});
    }, 5000);
    return () => window.clearInterval(timer);
  }, []);

  if (!cfg) {
    return (
      <div className="h-full flex items-center justify-center text-[13px] text-app-muted">
        Carregando configurações...
      </div>
    );
  }

  const updateSection = (section: string, patch: Record<string, unknown>) => {
    setCfg((prev: any) => ({
      ...prev,
      [section]: { ...(prev?.[section] ?? {}), ...patch },
    }));
  };

  const moveAiPriority = (pid: string, dir: -1 | 1) => {
    setAiPriority((prev) => {
      const idx = prev.indexOf(pid);
      if (idx < 0) return prev;
      const target = idx + dir;
      if (target < 0 || target >= prev.length) return prev;
      const next = [...prev];
      [next[idx], next[target]] = [next[target], next[idx]];
      return next;
    });
  };

  const toggleRemoveAiKey = (pid: string, keyId: string) => {
    setAiRemovedKeyIds((prev) => {
      const cur = prev[pid] ?? [];
      const next = cur.includes(keyId) ? cur.filter((id) => id !== keyId) : [...cur, keyId];
      return { ...prev, [pid]: next };
    });
  };

  const capturePtt = async () => {
    if (capturingPtt) return;
    setCapturingPtt(true);
    setPttMsg(null);
    try {
      const res = await fetch('/api/ptt/capture', { method: 'POST' });
      const data = await res.json();
      if (Array.isArray(data?.controllers)) {
        setControllers(data.controllers);
      }
      if (data?.binding) {
        const nextMode = cfg.voice.mode === 'wake_word' ? 'ptt' : cfg.voice.mode;
        const formatted = data.formatted || data.binding;
        updateSection('voice', {
          ptt_binding: data.binding,
          mode: nextMode,
        });
        setPttFormatted(formatted);
        const patchRes = await onPatchSettings({
          voice: { ptt_binding: data.binding, mode: nextMode },
          _silent: true,
        });
        if (patchRes?.settings) {
          setCfg(patchRes.settings);
          setPttFormatted(patchRes.settings.voice?.ptt_formatted || formatted);
        }
        const micNote = cfg.voice.enabled ? '' : ' (ative o microfone para usar)';
        setPttMsg({ ok: true, text: `Atalho gravado e aplicado: ${formatted}${micNote}` });
      } else {
        setPttMsg({
          ok: false,
          text: 'Nenhum botão detectado em 10s — clique em Gravar, aperte e solte o botão do volante ou tecla (ESC cancela).',
        });
      }
    } catch {
      setPttMsg({ ok: false, text: 'Erro ao gravar atalho Push-to-Talk.' });
    } finally {
      setCapturingPtt(false);
    }
  };

  const handleSave = async () => {
    const wakeWords = wakeText
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean);

    const payload: Record<string, unknown> = {
      voice: {
        enabled: Boolean(cfg.voice.enabled),
        mode: cfg.voice.mode,
        stt_provider: cfg.voice.stt_provider,
        groq_whisper_auto: Boolean(cfg.voice.groq_whisper_auto ?? true),
        ptt_binding: cfg.voice.ptt_binding,
        wake_words: wakeWords.length ? wakeWords : ['apex', 'engenheiro'],
        mic_device: cfg.voice.mic_device,
        energy_threshold: Number(cfg.voice.energy_threshold),
        silence_timeout_sec: Number(cfg.voice.silence_timeout_sec ?? 1.15),
      },
      audio: {
        radio_filter: Boolean(cfg.audio.radio_filter),
        volume: Number(cfg.audio.volume ?? 100),
        tts_provider: cfg.audio.tts_provider,
        piper_speed: Number(cfg.audio.piper_speed ?? 1.18),
        edge_rate: String(cfg.audio.edge_rate ?? '+40%').trim() || '+40%',
        output_device: cfg.audio.output_device,
      },
      auto_fuel: {
        enabled: Boolean(cfg.auto_fuel?.enabled),
        safety_margin_laps: Number(cfg.auto_fuel?.safety_margin_laps ?? 0.7),
        trigger_mode: cfg.auto_fuel?.trigger_mode ?? 'on_pit_entry',
      },
      ui: {
        theme,
        font_scale: fontScale,
        show_discord_card: Boolean(cfg.ui?.show_discord_card ?? true),
        minimize_to_tray: Boolean(cfg.ui?.minimize_to_tray ?? false),
        start_minimized_to_tray: Boolean(cfg.ui?.start_minimized_to_tray ?? false),
      },
      companion: {
        enabled: Boolean(cfg.companion?.enabled ?? false),
        port: Number(cfg.companion?.port ?? 4780),
        allow_controls: Boolean(cfg.companion?.allow_controls ?? false),
      },
      obs: {
        enabled: Boolean(cfg.obs?.enabled ?? false),
        port: Number(cfg.obs?.port ?? 4747),
      },
      alerts: {
        rules: cfg.alerts?.rules ?? {},
      },
    };
    const aiProvidersPayload: Record<string, Record<string, unknown>> = {};
    const provList: AIProviderState[] = Array.isArray(cfg.ai?.providers) ? cfg.ai.providers : [];
    for (const p of provList) {
      const entry: Record<string, unknown> = {
        enabled: aiEnabledDrafts[p.id] ?? p.enabled,
        model: (aiModelDrafts[p.id] ?? p.model).trim() || p.model,
      };
      if (p.id === 'ollama') {
        entry.base_url = (aiBaseUrlDrafts[p.id] ?? p.base_url).trim();
      }
      const addKeys = (aiNewKeys[p.id] ?? []).map((k) => k.trim()).filter(Boolean);
      const removeIds = aiRemovedKeyIds[p.id] ?? [];
      if (addKeys.length > 0) entry.add_keys = addKeys;
      if (removeIds.length > 0) entry.remove_key_ids = removeIds;
      aiProvidersPayload[p.id] = entry;
    }
    payload.ai = {
      provider_priority: aiPriority,
      providers: aiProvidersPayload,
    };

    const prevVoiceId = cfg.audio?.active_voice_id || '';
    const res = await onPatchSettings(payload);
    if (res?.settings) {
      setCfg(res.settings);
      hydrateAiDrafts(res.settings.ai);
      setWakeText((res.settings.voice?.wake_words ?? ['apex', 'engenheiro']).join(', '));
    }
    refreshCompanionInfo();
    if (selectedVoiceId && selectedVoiceId !== prevVoiceId) {
      await onSelectVoice(selectedVoiceId);
    }
    setAiNewKeys({});
    setAiRemovedKeyIds({});
    setAiSaveSeq((n) => n + 1);
    setSavedMsg('Configurações salvas e aplicadas ao vivo.');
    window.setTimeout(() => setSavedMsg(''), 2800);
  };

  return (
    <div className="h-full overflow-auto space-y-3.5 pr-1 pb-6">
      <div
        className="flex flex-wrap items-center justify-between gap-3 sticky top-0 z-20 py-2 border-b border-app"
        style={{ background: 'var(--bg-sticky)' }}
      >
        <div>
          <h2 className="text-[17px] font-semibold text-app-primary">Configurações</h2>
          <p className="text-[11.5px] text-app-muted">
            Todas as mudanças são salvas e aplicadas imediatamente sem reiniciar.
          </p>
        </div>
        <div className="flex items-center gap-3">
          {savedMsg && (
            <span className="text-[11.5px] font-medium flex items-center gap-1" style={{ color: 'var(--accent-good)' }}>
              <CheckCircle2 className="w-3.5 h-3.5" /> {savedMsg}
            </span>
          )}
          <button
            onClick={handleSave}
            className="h-9 px-4 rounded-xl bg-sky-500 hover:bg-sky-400 text-white font-semibold text-[12px] flex items-center gap-1.5 transition active:scale-95"
          >
            <Save className="w-3.5 h-3.5" /> Salvar e Aplicar
          </button>
        </div>
      </div>

      <section className="panel-card p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <div className="text-[13px] font-semibold text-app-primary">Aparência</div>
            <div className="text-[11.5px] text-app-muted">
              Escolha entre o modo escuro (ideal no simulador) ou claro (estúdio diurno).
            </div>
          </div>
          <div className="flex p-1 rounded-xl panel-inset gap-1">
            <button
              onClick={() => onSetTheme('dark')}
              className="h-8 px-3 rounded-lg text-[11.5px] font-semibold flex items-center gap-1.5 transition"
              style={
                theme === 'dark'
                  ? { background: 'var(--accent-sky-soft)', color: 'var(--accent-sky)' }
                  : { color: 'var(--text-muted)' }
              }
            >
              <Moon className="w-3.5 h-3.5" /> Escuro
            </button>
            <button
              onClick={() => onSetTheme('light')}
              className="h-8 px-3 rounded-lg text-[11.5px] font-semibold flex items-center gap-1.5 transition"
              style={
                theme === 'light'
                  ? { background: 'var(--accent-sky-soft)', color: 'var(--accent-sky)' }
                  : { color: 'var(--text-muted)' }
              }
            >
              <Sun className="w-3.5 h-3.5" /> Claro
            </button>
          </div>
        </div>

        <div className="pt-3 border-t border-app flex flex-wrap items-center justify-between gap-3">
          <div>
            <div className="text-[12.5px] font-semibold text-app-primary">Tamanho da Fonte ({fontScale}%)</div>
            <div className="text-[11px] text-app-muted">
              Ajuste a leitura global do painel para monitor/TV mais distante (85% a 135%).
            </div>
          </div>
          <div className="flex items-center gap-2">
            <button
              onClick={() => onChangeFontScale(Math.max(85, fontScale - 5))}
              className="h-8 px-2.5 rounded-lg action-tile text-xs font-bold"
            >
              A-
            </button>
            <input
              type="range"
              min={85}
              max={135}
              step={5}
              value={fontScale}
              onChange={(e) => onChangeFontScale(Number(e.target.value))}
              className="w-32 sm:w-44 accent-sky-500"
            />
            <button
              onClick={() => onChangeFontScale(Math.min(135, fontScale + 5))}
              className="h-8 px-2.5 rounded-lg action-tile text-xs font-bold"
            >
              A+
            </button>
            <button
              onClick={() => onChangeFontScale(100)}
              className="h-8 px-2.5 rounded-lg chip-btn text-[11px] font-semibold"
            >
              100%
            </button>
          </div>
        </div>
      </section>

      <section className="panel-card p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="space-y-0.5">
            <div className="flex items-center gap-2 text-[13px] font-semibold text-app-primary">
              <Cpu className="w-4 h-4" style={{ color: cfg.performance?.economy_mode ? 'var(--accent-good)' : 'var(--accent-sky)' }} />
              Desempenho & Modo Economia (PC Fraco)
            </div>
            <div className="text-[11.5px] text-app-muted">
              Ideal para notebooks ou PCs com 8 GB de RAM: reduz o uso de memória e CPU durante a corrida.
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            <span
              className="px-2.5 py-0.5 rounded-full text-[10px] font-semibold border"
              style={
                cfg.performance?.economy_mode
                  ? {
                      background: 'var(--accent-good-soft)',
                      borderColor: 'var(--accent-good-border)',
                      color: 'var(--accent-good)',
                    }
                  : {
                      background: 'var(--bg-tile)',
                      borderColor: 'var(--border-app)',
                      color: 'var(--text-muted)',
                    }
              }
            >
              {cfg.performance?.economy_mode ? 'ECONOMIA ATIVA · RAM REDUZIDA' : 'MODO PADRÃO · RESPOSTA MÁXIMA'}
            </span>
            <button
              onClick={() => toggleEconomyMode(!Boolean(cfg.performance?.economy_mode))}
              disabled={ecoBusy}
              className="h-9 px-3.5 rounded-xl border text-[12px] font-semibold flex items-center gap-2 transition active:scale-95 disabled:opacity-50"
              style={
                cfg.performance?.economy_mode
                  ? {
                      background: 'var(--accent-good-soft)',
                      borderColor: 'var(--accent-good-border)',
                      color: 'var(--accent-good)',
                    }
                  : {
                      background: 'var(--bg-tile)',
                      borderColor: 'var(--border-strong)',
                      color: 'var(--text-primary)',
                    }
              }
            >
              {cfg.performance?.economy_mode ? 'Desativar Modo Economia' : 'Ativar Modo Economia'}
            </button>
          </div>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5 text-[11.5px]">
          <div className="panel-inset p-3 space-y-1">
            <div className="font-semibold text-app-primary">O que é ajustado automaticamente</div>
            <div className="text-app-muted leading-relaxed">
              Troca Whisper e Piper locais por voz em nuvem leve (Google STT + Edge TTS), desativa overlays nativos,
              servidor OBS, Companion LAN e análise contínua de curvas 60 Hz, além de reduzir animações e taxa da UI
              (30 Hz → 10 Hz).
            </div>
          </div>
          <div
            className="p-3 rounded-xl border space-y-1"
            style={{
              background: 'var(--accent-warn-soft)',
              borderColor: 'var(--accent-warn-border)',
            }}
          >
            <div className="font-semibold" style={{ color: 'var(--accent-warn)' }}>
              Atenção ao tempo de resposta
            </div>
            <div className="text-app-secondary leading-relaxed">
              Como o reconhecimento e a voz passam a usar serviços online, as respostas do engenheiro podem ficar um
              pouco mais lentas (+0,8s a +1,5s) e dependem de internet. Ao desativar, suas preferências anteriores são
              restauradas automaticamente.
            </div>
          </div>
        </div>

        <div className="text-[11px] text-app-muted">
          Mesmo no modo padrão, o Apex AI já aplica otimizações automáticas: sessão ONNX do Piper enxuta, descarga de
          modelos após {Number(cfg.performance?.auto_unload_standby_sec ?? 45)}s em espera, imports sob demanda e
          overlays nativos abertos somente quando ativados.
        </div>
      </section>

      <section className="panel-card p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 text-[13px] font-semibold text-app-primary">
            <Smartphone className="w-4 h-4" style={{ color: 'var(--accent-sky)' }} />
            Companion Dash & Modo Foco IA (Celular / Tablet / Tela Auxiliar)
          </div>
          <span
            className="px-2.5 py-0.5 rounded-full text-[10px] font-semibold border"
            style={
              compInfo?.active
                ? {
                    background: 'var(--accent-good-soft)',
                    borderColor: 'var(--accent-good-border)',
                    color: 'var(--accent-good)',
                  }
                : {
                    background: 'var(--bg-tile)',
                    borderColor: 'var(--border-app)',
                    color: 'var(--text-muted)',
                  }
            }
          >
            {compInfo?.active
              ? `LAN ATIVA · ${compInfo.lan_ip}:${compInfo.port}`
              : 'DESATIVADO (APENAS ESTE PC)'}
          </span>
        </div>

        <p className="text-[11.5px] text-app-muted leading-relaxed">
          Use um celular, tablet ou monitor secundário como painel de corrida (<code>/dash</code>) ou tela limpa da orbe IA (<code>/focus</code>). Desativado por padrão por privacidade — quando ativado, aceita conexões apenas na sua rede local.
        </p>

        <div className="grid grid-cols-1 lg:grid-cols-[minmax(0,1fr)_auto] gap-4 items-start">
          <div className="space-y-3">
            <div className="flex flex-wrap items-center gap-4 text-[12px]">
              <label className="inline-flex items-center gap-2 font-semibold text-app-primary cursor-pointer">
                <input
                  type="checkbox"
                  checked={Boolean(cfg.companion?.enabled ?? false)}
                  onChange={async (e) => {
                    const next = e.target.checked;
                    updateSection('companion', { enabled: next });
                    const res = await onPatchSettings({
                      companion: { enabled: next, port: Number(cfg.companion?.port ?? 4780) },
                      _silent: true,
                    });
                    if (res?.settings) setCfg(res.settings);
                    refreshCompanionInfo();
                  }}
                  className="accent-sky-500 w-4 h-4"
                />
                Permitir acesso na rede local (LAN)
              </label>

              <label className="inline-flex items-center gap-1.5 text-app-muted">
                Porta:
                <input
                  type="number"
                  min={1024}
                  max={65535}
                  value={Number(cfg.companion?.port ?? 4780)}
                  onChange={(e) => updateSection('companion', { port: Number(e.target.value) })}
                  className="input-field w-24 h-8 px-2 rounded-lg tabular"
                />
              </label>
            </div>

            {compInfo?.error && (
              <div
                className="px-3 py-2 rounded-lg border text-[11.5px] font-medium"
                style={{
                  background: 'var(--accent-bad-soft)',
                  borderColor: 'var(--accent-bad-border)',
                  color: 'var(--accent-bad)',
                }}
              >
                {compInfo.error}
              </div>
            )}

            <div className="panel-inset p-3 space-y-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <label className="inline-flex items-center gap-2 text-[12px] font-semibold text-app-primary cursor-pointer">
                  <input
                    type="checkbox"
                    checked={Boolean(cfg.companion?.allow_controls ?? false)}
                    onChange={async (e) => {
                      const next = e.target.checked;
                      updateSection('companion', { allow_controls: next });
                      const res = await onPatchSettings({
                        companion: { allow_controls: next },
                        _silent: true,
                      });
                      if (res?.settings) setCfg(res.settings);
                      refreshCompanionInfo();
                    }}
                    className="accent-sky-500"
                  />
                  <Lock className="w-3.5 h-3.5 text-app-muted" />
                  Permitir comandos táteis pelo celular (Box/Chat protegido por PIN)
                </label>

                {Boolean(cfg.companion?.allow_controls) && (
                  <div className="flex items-center gap-2">
                    <span className="text-[11px] text-app-muted">PIN:</span>
                    <span className="px-2.5 py-1 rounded-lg bg-sky-500/15 border border-sky-500/30 text-sm font-bold tracking-[0.25em] tabular text-app-primary">
                      {compInfo?.pin || cfg.companion?.pin || '----'}
                    </span>
                    <button
                      onClick={async () => {
                        const r = await fetch('/api/companion/regenerate-pin', { method: 'POST' });
                        const d = await r.json().catch(() => null);
                        if (d) {
                          setCompInfo(d as CompanionInfo);
                          updateSection('companion', { pin: d.pin });
                        }
                      }}
                      className="h-8 px-2.5 rounded-lg action-tile text-[11px] font-semibold flex items-center gap-1"
                      title="Gerar novo PIN de 4 dígitos"
                    >
                      <RefreshCw className="w-3.5 h-3.5" /> Novo PIN
                    </button>
                  </div>
                )}
              </div>
              <div className="text-[11px] text-app-muted">
                {Boolean(cfg.companion?.allow_controls)
                  ? 'Configurações, chaves de API e downloads permanecem bloqueados (403) para dispositivos na LAN.'
                  : 'Modo somente leitura ativo: celulares podem visualizar telemetria em tempo real sem enviar comandos.'}
              </div>
            </div>

            <div className="space-y-2">
              {([
                {
                  id: 'dash' as const,
                  label: 'Companion Dash',
                  icon: Gauge,
                  lanUrl: compInfo?.dash_url || '',
                  localUrl: compInfo?.local_dash_url || '/dash',
                },
                {
                  id: 'focus' as const,
                  label: 'Modo Foco IA',
                  icon: Disc,
                  lanUrl: compInfo?.focus_url || '',
                  localUrl: compInfo?.local_focus_url || '/focus',
                },
              ]).map((item) => {
                const Icon = item.icon;
                const displayUrl = compInfo?.active ? item.lanUrl : item.localUrl;
                return (
                  <div
                    key={item.id}
                    className="panel-inset px-3 py-2 flex flex-wrap items-center justify-between gap-2 text-[11.5px]"
                  >
                    <div className="flex items-center gap-2 min-w-0">
                      <Icon className="w-4 h-4 shrink-0" style={{ color: 'var(--accent-sky)' }} />
                      <span className="font-semibold text-app-primary shrink-0">{item.label}:</span>
                      <code className="text-app-secondary truncate">{displayUrl}</code>
                    </div>
                    <div className="flex items-center gap-1.5 shrink-0">
                      <button
                        onClick={() => {
                          navigator.clipboard?.writeText(displayUrl).catch(() => {});
                          setCopiedUrl(item.id);
                          window.setTimeout(() => setCopiedUrl(''), 1800);
                        }}
                        className="h-7 px-2 rounded-md chip-btn text-[10.5px] font-semibold flex items-center gap-1"
                      >
                        {copiedUrl === item.id ? <Check className="w-3 h-3" /> : <Copy className="w-3 h-3" />}
                        {copiedUrl === item.id ? 'Copiado' : 'Copiar'}
                      </button>
                      <button
                        onClick={() => window.open(item.localUrl, '_blank', 'noopener')}
                        className="h-7 px-2 rounded-md action-tile text-[10.5px] font-semibold flex items-center gap-1"
                      >
                        <ExternalLink className="w-3 h-3" /> Preview
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          </div>

          <div className="panel-inset p-3 flex flex-col items-center gap-2 min-w-[200px]">
            <div className="flex p-0.5 rounded-lg bg-black/20 border border-app w-full">
              <button
                onClick={() => setQrTab('dash')}
                className="flex-1 py-1 rounded-md text-[10.5px] font-bold transition"
                style={
                  qrTab === 'dash'
                    ? { background: 'var(--accent-sky-soft)', color: 'var(--accent-sky)' }
                    : { color: 'var(--text-muted)' }
                }
              >
                Dash
              </button>
              <button
                onClick={() => setQrTab('focus')}
                className="flex-1 py-1 rounded-md text-[10.5px] font-bold transition"
                style={
                  qrTab === 'focus'
                    ? { background: 'var(--accent-sky-soft)', color: 'var(--accent-sky)' }
                    : { color: 'var(--text-muted)' }
                }
              >
                Foco IA
              </button>
            </div>
            <QrCodeBox
              value={
                compInfo?.active
                  ? qrTab === 'dash'
                    ? compInfo.dash_url
                    : compInfo.focus_url
                  : qrTab === 'dash'
                  ? compInfo?.local_dash_url || `${window.location.origin}/dash`
                  : compInfo?.local_focus_url || `${window.location.origin}/focus`
              }
              size={148}
              label={
                compInfo?.active
                  ? `Escaneie no celular (${qrTab === 'dash' ? '/dash' : '/focus'})`
                  : 'Ative a LAN acima para acessar do celular'
              }
            />
          </div>
        </div>
      </section>

      <AIProvidersCard
        providers={Array.isArray(cfg.ai?.providers) ? cfg.ai.providers : []}
        priority={aiPriority}
        activeLabel={String(cfg.ai?.active_provider_label || '')}
        configuredCount={Number(cfg.ai?.configured_count || 0)}
        newKeys={aiNewKeys}
        removedKeyIds={aiRemovedKeyIds}
        modelDrafts={aiModelDrafts}
        enabledDrafts={aiEnabledDrafts}
        baseUrlDrafts={aiBaseUrlDrafts}
        onMovePriority={moveAiPriority}
        onResetPriority={() => setAiPriority(['groq', 'gemini', 'openrouter', 'xai', 'openai', 'ollama'])}
        onToggleEnabled={(pid, en) => setAiEnabledDrafts((prev) => ({ ...prev, [pid]: en }))}
        onChangeModel={(pid, model) => setAiModelDrafts((prev) => ({ ...prev, [pid]: model }))}
        onChangeBaseUrl={(pid, url) => setAiBaseUrlDrafts((prev) => ({ ...prev, [pid]: url }))}
        onChangeNewKeys={(pid, keys) => setAiNewKeys((prev) => ({ ...prev, [pid]: keys }))}
        onToggleRemoveKey={toggleRemoveAiKey}
        onOpenUrl={onOpenUrl}
        saveSeq={aiSaveSeq}
      />

      <section className="panel-card p-4 space-y-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2 text-[13px] font-semibold text-app-primary">
            <Mic className="w-4 h-4" style={{ color: 'var(--accent-good)' }} /> Voz, Microfone & Push-to-Talk
          </div>
          <label className="inline-flex items-center gap-2 text-[12px] text-app-secondary cursor-pointer">
            <input
              type="checkbox"
              checked={Boolean(cfg.voice.enabled)}
              onChange={(e) => updateSection('voice', { enabled: e.target.checked })}
              className="accent-emerald-500"
            />
            Ativar microfone
          </label>
        </div>

        <div className="grid grid-cols-1 md:grid-cols-2 gap-3 text-[12px]">
          <label className="flex flex-col gap-1.5">
            <span className="text-[11px] text-app-muted">Modo de ativação</span>
            <select
              value={cfg.voice.mode}
              onChange={(e) => updateSection('voice', { mode: e.target.value })}
              className="input-field w-full rounded-lg"
            >
              <option value="wake_word">Wake Word (Apex / Engenheiro)</option>
              <option value="ptt">Push-to-Talk (volante ou teclado)</option>
              <option value="both">Híbrido (PTT + Wake Word)</option>
            </select>
          </label>
          <label className="flex flex-col gap-1.5">
            <span className="text-[11px] text-app-muted">Motor STT (Reconhecimento)</span>
            <select
              value={cfg.voice.stt_provider ?? 'whisper'}
              onChange={(e) => updateSection('voice', { stt_provider: e.target.value })}
              className="input-field w-full rounded-lg"
            >
              <option value="whisper">Whisper (Groq Turbo auto / Local offline)</option>
              <option value="google">Google Speech Online (Legacy)</option>
            </select>
          </label>
          {(cfg.voice.stt_provider ?? 'whisper') !== 'google' && (
            <label className="md:col-span-2 flex items-start gap-2.5 px-3 py-2.5 rounded-lg border border-app-border bg-app-surface/50 cursor-pointer">
              <input
                type="checkbox"
                checked={Boolean(cfg.voice.groq_whisper_auto ?? true)}
                onChange={(e) => updateSection('voice', { groq_whisper_auto: e.target.checked })}
                className="accent-emerald-500 mt-0.5 shrink-0"
              />
              <div className="min-w-0">
                <div className="text-[12px] font-medium text-app-primary leading-snug">
                  Usar Groq Whisper (whisper-large-v3-turbo) automaticamente quando houver chave Groq
                </div>
                <div className="text-[11px] text-app-muted leading-snug mt-0.5">
                  {Boolean(cfg.voice.groq_whisper_auto ?? true)
                    ? cfg.voice.groq_key_available
                      ? 'Ativo via Groq (grátis na mesma chave API, ~250ms) com fallback automático para Whisper local offline.'
                      : 'Nenhuma chave Groq configurada — operando com Whisper local offline até você cadastrar uma chave gratuita do Groq.'
                    : 'Forçando Whisper 100% local offline (zero envio de áudio para a nuvem).'}
                </div>
              </div>
            </label>
          )}
          <label className="flex flex-col gap-1.5">
            <span className="text-[11px] text-app-muted">Palavras Wake Word (vírgula)</span>
            <input
              type="text"
              value={wakeText}
              onChange={(e) => setWakeText(e.target.value)}
              className="input-field w-full h-9 px-3 rounded-lg"
            />
          </label>
          <label className="flex flex-col gap-1.5">
            <span className="text-[11px] text-app-muted">
              Sensibilidade ({Number(cfg.voice.energy_threshold ?? 0.015).toFixed(3)})
            </span>
            <input
              type="range"
              min={0.004}
              max={0.08}
              step={0.002}
              value={Number(cfg.voice.energy_threshold ?? 0.015)}
              onChange={(e) => updateSection('voice', { energy_threshold: Number(e.target.value) })}
              className="w-full h-9 accent-sky-500"
            />
          </label>
          <label className="flex flex-col gap-1.5">
            <span className="text-[11px] text-app-muted">
              Pausa antes de enviar ({Number(cfg.voice.silence_timeout_sec ?? 1.15).toFixed(2)}s)
            </span>
            <input
              type="range"
              min={0.6}
              max={2.2}
              step={0.05}
              value={Number(cfg.voice.silence_timeout_sec ?? 1.15)}
              onChange={(e) => updateSection('voice', { silence_timeout_sec: Number(e.target.value) })}
              className="w-full h-9 accent-sky-500"
            />
          </label>
          <label className="flex flex-col gap-1.5">
            <span className="text-[11px] text-app-muted">Microfone</span>
            <select
              value={cfg.voice.mic_device ?? ''}
              onChange={(e) =>
                updateSection('voice', { mic_device: e.target.value === '' ? null : Number(e.target.value) })
              }
              className="input-field w-full rounded-lg"
            >
              <option value="">Padrão do Windows</option>
              {inputs.map((d) => (
                <option key={d.index} value={d.index}>
                  [{d.index}] {d.name}
                </option>
              ))}
            </select>
          </label>
          <div className="flex flex-col gap-1.5">
            <span className="text-[11px] text-app-muted">Atalho Push-to-Talk (combo do volante ou tecla)</span>
            <div className="flex gap-2">
              <div
                className="flex-1 h-9 px-3 rounded-lg panel-inset flex items-center font-semibold text-[11.5px] truncate"
                style={{ color: 'var(--accent-sky)' }}
                title={cfg.voice.ptt_binding || ''}
              >
                {pttFormatted || cfg.voice.ptt_binding || 'Não configurado'}
              </div>
              <button
                onClick={capturePtt}
                disabled={capturingPtt}
                className="h-9 px-3 rounded-lg action-tile text-[11.5px] font-semibold shrink-0"
              >
                {capturingPtt ? 'Segure e solte...' : 'Gravar'}
              </button>
              <button
                onClick={async () => {
                  updateSection('voice', { ptt_binding: null });
                  setPttFormatted('');
                  setPttMsg({ ok: true, text: 'Atalho Push-to-Talk removido.' });
                  const patchRes = await onPatchSettings({
                    voice: { ptt_binding: null },
                    _silent: true,
                  });
                  if (patchRes?.settings) {
                    setCfg(patchRes.settings);
                  }
                }}
                className="h-9 px-2.5 rounded-lg action-tile text-[11px] shrink-0"
              >
                Limpar
              </button>
            </div>
            {pttMsg && (
              <span
                className="text-[10.5px] font-medium"
                style={{ color: pttMsg.ok ? 'var(--accent-good)' : 'var(--accent-warn)' }}
              >
                {pttMsg.text}
              </span>
            )}
            <div className="flex items-center gap-2 text-[10.5px] text-app-muted min-w-0">
              <span className="truncate flex-1">
                {controllers.length > 0
                  ? `Controles detectados (${controllers.length}): ${controllers.map((c) => `${c.name} [${c.backend}]`).join(', ')}`
                  : 'Nenhum volante detectado agora — conecte o volante (XInput, DirectInput ou HID) para gravar botões.'}
              </span>
              <button
                type="button"
                onClick={refreshControllers}
                disabled={refreshingCtrls}
                className="px-2 py-0.5 rounded-md chip-btn text-[10px] font-semibold shrink-0 flex items-center gap-1 disabled:opacity-50"
              >
                <RefreshCw className={`w-2.5 h-2.5 ${refreshingCtrls ? 'animate-spin' : ''}`} />
                Atualizar
              </button>
            </div>
          </div>
        </div>
      </section>

      <section className="panel-card p-4 space-y-3">
        <div className="flex items-center gap-2 text-[13px] font-semibold text-app-primary">
          <Volume2 className="w-4 h-4" style={{ color: 'var(--accent-sky)' }} /> Voz do Engenheiro & Áudio
        </div>
        <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-3 text-[12px]">
          <label className="flex flex-col gap-1.5">
            <span className="text-[11px] text-app-muted">Voz do Engenheiro</span>
            <select
              value={selectedVoiceId}
              disabled={Boolean(selectingVoiceId)}
              onChange={async (e) => {
                const vid = e.target.value;
                setSelectedVoiceId(vid);
                const picked = voices.find((v) => v.id === vid);
                if (picked) {
                  updateSection('audio', { tts_provider: picked.provider });
                }
              }}
              className="input-field w-full rounded-lg"
            >
              {voices.map((v) => (
                <option key={v.id} value={v.id}>
                  {v.label} · {v.mode === 'offline' ? (v.installed ? 'Instalada' : `Baixar ${v.size_mb}MB`) : 'Online'}
                </option>
              ))}
            </select>
          </label>
          <label className="flex flex-col gap-1.5">
            <span className="text-[11px] text-app-muted">
              Volume do Engenheiro ({Number(cfg.audio.volume ?? 100)}%)
            </span>
            <input
              type="range"
              min={0}
              max={100}
              step={1}
              value={Number(cfg.audio.volume ?? 100)}
              onChange={(e) => updateSection('audio', { volume: Number(e.target.value) })}
              className="w-full h-9 accent-sky-500"
            />
          </label>
          <label className="flex flex-col gap-1.5">
            <span className="text-[11px] text-app-muted">Motor TTS</span>
            <select
              value={cfg.audio.tts_provider ?? 'piper'}
              onChange={(e) => updateSection('audio', { tts_provider: e.target.value })}
              className="input-field w-full rounded-lg"
            >
              <option value="piper">Piper Local (~350 ms)</option>
              <option value="edge">Edge Online (Legacy)</option>
            </select>
          </label>
          <label className="flex flex-col gap-1.5">
            <span className="text-[11px] text-app-muted">
              Velocidade Piper ({Number(cfg.audio.piper_speed ?? 1.18).toFixed(2)}×)
            </span>
            <input
              type="range"
              min={0.8}
              max={1.6}
              step={0.05}
              value={Number(cfg.audio.piper_speed ?? 1.18)}
              onChange={(e) => updateSection('audio', { piper_speed: Number(e.target.value) })}
              className="w-full h-9 accent-sky-500"
            />
          </label>
          <label className="flex flex-col gap-1.5">
            <span className="text-[11px] text-app-muted">Velocidade Edge (ex: +40%)</span>
            <input
              type="text"
              value={cfg.audio.edge_rate ?? '+40%'}
              onChange={(e) => updateSection('audio', { edge_rate: e.target.value })}
              className="input-field w-full h-9 px-2.5 rounded-lg tabular"
            />
          </label>
          <label className="flex flex-col gap-1.5">
            <span className="text-[11px] text-app-muted">Saída de áudio</span>
            <select
              value={cfg.audio.output_device ?? ''}
              onChange={(e) =>
                updateSection('audio', { output_device: e.target.value === '' ? null : Number(e.target.value) })
              }
              className="input-field w-full rounded-lg"
            >
              <option value="">Padrão dinâmico do Windows</option>
              {outputs.map((d) => (
                <option key={d.index} value={d.index}>
                  [{d.index}] {d.name}
                </option>
              ))}
            </select>
          </label>
        </div>
        <label className="inline-flex items-center gap-2 text-[12px] text-app-secondary cursor-pointer">
          <input
            type="checkbox"
            checked={Boolean(cfg.audio.radio_filter)}
            onChange={(e) => updateSection('audio', { radio_filter: e.target.checked })}
            className="accent-sky-500"
          />
          Filtro de rádio de equipe (300–3400 Hz + squelch)
        </label>
      </section>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-3.5">
        <section className="panel-card p-4 space-y-3">
          <label className="inline-flex items-center gap-2.5 text-[13px] font-semibold text-app-primary cursor-pointer">
            <input
              type="checkbox"
              checked={Boolean(cfg.auto_fuel?.enabled)}
              onChange={(e) => updateSection('auto_fuel', { enabled: e.target.checked })}
              className="accent-emerald-500 w-4 h-4"
            />
            Auto-Fuel automático no box
          </label>
          <div className="grid grid-cols-2 gap-3 text-[12px]">
            <label className="flex flex-col gap-1.5">
              <span className="text-[11px] text-app-muted">Margem (voltas)</span>
              <input
                type="number"
                min={0.0}
                max={5.0}
                step={0.1}
                value={Number(cfg.auto_fuel?.safety_margin_laps ?? 0.7)}
                onChange={(e) => updateSection('auto_fuel', { safety_margin_laps: Number(e.target.value) })}
                className="input-field w-full h-9 px-2.5 rounded-lg tabular"
              />
            </label>
            <label className="flex flex-col gap-1.5">
              <span className="text-[11px] text-app-muted">Gatilho</span>
              <select
                value={cfg.auto_fuel?.trigger_mode ?? 'on_pit_entry'}
                onChange={(e) => updateSection('auto_fuel', { trigger_mode: e.target.value })}
                className="input-field w-full rounded-lg"
              >
                <option value="on_pit_entry">Ao entrar no pit</option>
                <option value="continuous">Contínuo (a cada volta)</option>
              </select>
            </label>
          </div>
        </section>

        <section className="panel-card p-4 space-y-2.5">
          <div className="flex items-center gap-2 text-[13px] font-semibold text-app-primary">
            <Tv className="w-4 h-4" style={{ color: 'var(--accent-sky)' }} /> OBS & Janela
          </div>
          <div className="flex flex-wrap items-center gap-3 text-[12px]">
            <label className="inline-flex items-center gap-2 text-app-secondary cursor-pointer">
              <input
                type="checkbox"
                checked={Boolean(cfg.obs?.enabled ?? false)}
                onChange={(e) => updateSection('obs', { enabled: e.target.checked })}
                className="accent-sky-500"
              />
              Servidor OBS ativo
            </label>
            <label className="inline-flex items-center gap-1.5 text-app-muted">
              Porta:
              <input
                type="number"
                min={1024}
                max={65535}
                value={Number(cfg.obs?.port ?? 4747)}
                onChange={(e) => updateSection('obs', { port: Number(e.target.value) })}
                className="input-field w-20 h-8 px-2 rounded-lg tabular"
              />
            </label>
          </div>
          <div className="space-y-1.5 text-[12px] text-app-secondary pt-1">
            <label className="flex items-center gap-2 cursor-pointer">
              <input
                type="checkbox"
                checked={Boolean(cfg.ui?.minimize_to_tray ?? false)}
                onChange={(e) => updateSection('ui', { minimize_to_tray: e.target.checked })}
                className="accent-sky-500"
              />
              Minimizar para a bandeja ao fechar
            </label>
            <label className="flex items-center gap-2 cursor-pointer">
              <input
                type="checkbox"
                checked={Boolean(cfg.ui?.start_minimized_to_tray ?? false)}
                onChange={(e) => updateSection('ui', { start_minimized_to_tray: e.target.checked })}
                className="accent-sky-500"
              />
              Iniciar direto na bandeja (modo 1 monitor)
            </label>
            <label className="flex items-center gap-2 cursor-pointer">
              <input
                type="checkbox"
                checked={Boolean(cfg.ui?.show_discord_card ?? true)}
                onChange={(e) => updateSection('ui', { show_discord_card: e.target.checked })}
                className="accent-sky-500"
              />
              Mostrar convite do Discord Paddock 47 ao abrir
            </label>
          </div>
        </section>
      </div>

      <section className="panel-card p-4 space-y-2.5">
        <div className="text-[13px] font-semibold text-app-primary">Alertas Automáticos de Rádio (18 regras)</div>
        <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 2xl:grid-cols-4 gap-2">
          {Object.entries(RULE_LABELS).map(([rid, lbl]) => {
            const on = Boolean(cfg.alerts?.rules?.[rid]);
            return (
              <label
                key={rid}
                className="flex items-center gap-2 panel-inset px-3 py-2 text-[11.5px] text-app-secondary cursor-pointer hover:border-[var(--border-strong)] transition-colors"
              >
                <input
                  type="checkbox"
                  checked={on}
                  onChange={(e) =>
                    setCfg((prev: any) => ({
                      ...prev,
                      alerts: {
                        ...prev.alerts,
                        rules: { ...(prev.alerts?.rules ?? {}), [rid]: e.target.checked },
                      },
                    }))
                  }
                  className="accent-sky-500"
                />
                <span className="truncate">{lbl}</span>
              </label>
            );
          })}
        </div>
      </section>
    </div>
  );
};
