import React, { useEffect, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  ClipboardPaste,
  ExternalLink,
  Eye,
  EyeOff,
  KeyRound,
  Loader2,
  Plus,
  RotateCcw,
  Trash2,
} from 'lucide-react';
import type { AIProviderState } from '../types/telemetry';

interface TestResult {
  ok: boolean;
  latency_ms?: number;
  reply_preview?: string;
  error?: string;
}

const DEFAULT_ORDER = ['groq', 'gemini', 'openrouter', 'xai', 'openai', 'ollama'];

export interface AIProvidersCardProps {
  providers: AIProviderState[];
  priority: string[];
  activeLabel: string;
  configuredCount: number;
  /** Chaves digitadas e ainda nao salvas, por provedor. */
  newKeys: Record<string, string[]>;
  /** Chaves salvas marcadas para remocao, por provedor. */
  removedKeyIds: Record<string, string[]>;
  modelDrafts: Record<string, string>;
  enabledDrafts: Record<string, boolean>;
  baseUrlDrafts: Record<string, string>;
  onMovePriority: (providerId: string, dir: -1 | 1) => void;
  onResetPriority: () => void;
  onToggleEnabled: (providerId: string, enabled: boolean) => void;
  onChangeModel: (providerId: string, model: string) => void;
  onChangeBaseUrl: (providerId: string, baseUrl: string) => void;
  onChangeNewKeys: (providerId: string, keys: string[]) => void;
  onToggleRemoveKey: (providerId: string, keyId: string) => void;
  onOpenUrl: (url: string) => void;
  saveSeq?: number;
}

function getBillingBadgeStyle(tier?: string): React.CSSProperties {
  if (tier === 'free' || tier === 'local') {
    return {
      background: 'var(--accent-good-soft)',
      borderColor: 'var(--accent-good-border)',
      color: 'var(--accent-good)',
    };
  }
  if (tier === 'freemium') {
    return {
      background: 'var(--accent-sky-soft)',
      borderColor: 'var(--accent-sky-border)',
      color: 'var(--accent-sky)',
    };
  }
  if (tier === 'paid') {
    return {
      background: 'var(--accent-warn-soft)',
      borderColor: 'var(--accent-warn-border)',
      color: 'var(--accent-warn)',
    };
  }
  return { color: 'var(--text-muted)' };
}

function getStatusPillStyle(status: string): { label: string; style: React.CSSProperties } {
  switch (status) {
    case 'ok':
      return {
        label: 'Conectado',
        style: {
          background: 'var(--accent-good-soft)',
          borderColor: 'var(--accent-good-border)',
          color: 'var(--accent-good)',
        },
      };
    case 'ready':
      return {
        label: 'Pronto',
        style: {
          background: 'var(--accent-sky-soft)',
          borderColor: 'var(--accent-sky-border)',
          color: 'var(--accent-sky)',
        },
      };
    case 'cooldown':
      return {
        label: 'Cooldown',
        style: {
          background: 'var(--accent-warn-soft)',
          borderColor: 'var(--accent-warn-border)',
          color: 'var(--accent-warn)',
        },
      };
    case 'error':
      return {
        label: 'Erro',
        style: {
          background: 'var(--accent-bad-soft)',
          borderColor: 'var(--accent-bad-border)',
          color: 'var(--accent-bad)',
        },
      };
    case 'disabled':
      return {
        label: 'Desativado',
        style: {
          background: 'var(--bg-tile)',
          borderColor: 'var(--border-app)',
          color: 'var(--text-muted)',
        },
      };
    default:
      return {
        label: 'Sem chave',
        style: {
          background: 'var(--bg-tile)',
          borderColor: 'var(--border-app)',
          color: 'var(--text-muted)',
        },
      };
  }
}

function formatWait(sec: number): string {
  if (sec < 60) return `${sec}s`;
  if (sec < 3600) return `${Math.ceil(sec / 60)} min`;
  return '1 h';
}

export const AIProvidersCard: React.FC<AIProvidersCardProps> = ({
  providers,
  priority,
  activeLabel,
  configuredCount,
  newKeys,
  removedKeyIds,
  modelDrafts,
  enabledDrafts,
  baseUrlDrafts,
  onMovePriority,
  onResetPriority,
  onToggleEnabled,
  onChangeModel,
  onChangeBaseUrl,
  onChangeNewKeys,
  onToggleRemoveKey,
  onOpenUrl,
  saveSeq = 0,
}) => {
  const [expandedIds, setExpandedIds] = useState<Record<string, boolean>>({});
  const [showKeyIds, setShowKeyIds] = useState<Record<string, boolean>>({});
  const [customModelIds, setCustomModelIds] = useState<Record<string, boolean>>({});
  const [testingId, setTestingId] = useState<string | null>(null);
  const [testResults, setTestResults] = useState<Record<string, TestResult>>({});

  useEffect(() => {
    if (saveSeq > 0) {
      setTestResults({});
    }
  }, [saveSeq]);

  // Resultados ficam por linha: "groq", "groq:<id da chave>" ou "groq:new-0"
  const clearTestResult = (pid: string) => {
    setTestResults((prev) =>
      Object.fromEntries(Object.entries(prev).filter(([id]) => id !== pid && !id.startsWith(`${pid}:`)))
    );
  };

  const byId = new Map<string, AIProviderState>();
  for (const p of providers) byId.set(p.id, p);
  const ordered = priority.map((pid) => byId.get(pid)).filter(Boolean) as AIProviderState[];

  const toggleExpand = (pid: string) => {
    setExpandedIds((prev) => ({ ...prev, [pid]: !prev[pid] }));
  };

  const pasteKey = async (apply: (value: string) => void) => {
    try {
      const txt = await navigator.clipboard.readText();
      if (txt.trim()) apply(txt.trim());
    } catch {
      // Clipboard bloqueado pelo SO
    }
  };

  const runTest = async (p: AIProviderState, rowId: string, keyFields: Record<string, string> = {}) => {
    if (testingId) return;
    setTestingId(rowId);
    setTestResults((prev) => {
      const next = { ...prev };
      delete next[rowId];
      return next;
    });
    try {
      const body: Record<string, unknown> = {
        provider_id: p.id,
        model: modelDrafts[p.id] ?? p.model,
        ...keyFields,
      };
      if (p.id === 'ollama') {
        body.base_url = (baseUrlDrafts[p.id] ?? p.base_url).trim();
      }
      const res = await fetch('/api/ai/test', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      const data = await res.json();
      setTestResults((prev) => ({
        ...prev,
        [rowId]: {
          ok: Boolean(data?.ok),
          latency_ms: typeof data?.latency_ms === 'number' ? data.latency_ms : undefined,
          reply_preview: data?.reply_preview,
          error: data?.error,
        },
      }));
    } catch {
      setTestResults((prev) => ({
        ...prev,
        [rowId]: { ok: false, error: 'Não foi possível contatar o servidor local.' },
      }));
    } finally {
      setTestingId(null);
    }
  };

  const renderTestButton = (rowId: string, onClick: () => void, disabled = false) => (
    <button
      type="button"
      onClick={onClick}
      disabled={testingId !== null || disabled}
      className="h-9 px-2.5 rounded-lg chip-btn text-[11.5px] font-medium flex items-center gap-1 disabled:opacity-50 shrink-0"
    >
      {testingId === rowId ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Activity className="w-3.5 h-3.5" />}
      {testingId === rowId ? 'Testando...' : 'Testar'}
    </button>
  );

  const renderTestResult = (rowId: string) => {
    const tr = testResults[rowId];
    if (!tr) return null;
    return (
      <div
        className="text-[11px] font-medium flex items-center gap-1 break-words min-w-0"
        style={{ color: tr.ok ? 'var(--accent-good)' : 'var(--accent-bad)' }}
      >
        {tr.ok ? (
          <>
            <CheckCircle2 className="w-3.5 h-3.5 shrink-0" />
            OK · {tr.latency_ms} ms
            {tr.reply_preview ? ` — “${tr.reply_preview}”` : ''}
          </>
        ) : (
          <>
            <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
            {tr.error || 'Falha no teste'}
          </>
        )}
      </div>
    );
  };

  const isDefaultOrder =
    priority.length === DEFAULT_ORDER.length && priority.every((pid, idx) => pid === DEFAULT_ORDER[idx]);

  return (
    <section className="panel-card p-4 space-y-3.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 text-[13px] font-semibold text-app-primary">
          <KeyRound className="w-4 h-4 shrink-0" style={{ color: 'var(--accent-sky)' }} />
          Inteligência Artificial · Multi-Provedor & Failover
        </div>
        <span
          className="px-2.5 py-0.5 rounded-full text-[10.5px] font-semibold border whitespace-nowrap"
          style={
            configuredCount > 0
              ? {
                  background: 'var(--accent-good-soft)',
                  borderColor: 'var(--accent-good-border)',
                  color: 'var(--accent-good)',
                }
              : {
                  background: 'var(--accent-warn-soft)',
                  borderColor: 'var(--accent-warn-border)',
                  color: 'var(--accent-warn)',
                }
          }
        >
          {configuredCount > 0
            ? `${configuredCount} provedor${configuredCount > 1 ? 'es' : ''} · 1º ${activeLabel}`
            : 'Modo Offline'}
        </span>
      </div>

      <p className="text-[11.5px] text-app-muted leading-relaxed">
        Cadastre uma ou mais chaves por provedor (salvas exclusivamente no arquivo <code>.env</code> local) e defina a ordem de prioridade com as setas. Quando uma chave atinge o limite, o app passa para a próxima e, depois da última, para o provedor seguinte. Para usar <strong>100% grátis</strong>, priorize <strong>Groq</strong> (funciona em US$ 0 e é o mais rápido), <strong>Google Gemini</strong> e <strong>OpenRouter</strong> (usando <code>openrouter/free</code> ou modelos <code>:free</code>) — <strong>xAI Grok</strong> e <strong>OpenAI</strong> são pagos e exigem créditos pré-pagos.
      </p>

      <div className="space-y-2">
        {ordered.map((p, idx) => {
          const isOpen = Boolean(expandedIds[p.id]);
          const isEnabled = enabledDrafts[p.id] ?? p.enabled;
          const curModel = modelDrafts[p.id] ?? p.model;
          const isModelSuggested = p.suggested_models.includes(curModel);
          const showCustomModel = Boolean(customModelIds[p.id]) || !isModelSuggested;
          const savedKeys = p.keys ?? [];
          const removedIds = removedKeyIds[p.id] ?? [];
          // Sem nenhuma chave, ja mostra um campo vazio pronto para colar
          const draftKeys = newKeys[p.id] ?? (savedKeys.length === 0 ? [''] : []);
          const keptKeys = savedKeys.filter((k) => !removedIds.includes(k.id));
          const pendingClear =
            savedKeys.length > 0 && keptKeys.length === 0 && !draftKeys.some((k) => k.trim());
          const setDraft = (i: number, value: string) => {
            clearTestResult(p.id);
            onChangeNewKeys(p.id, draftKeys.map((k, j) => (j === i ? value : k)));
          };

          let effStatus = p.status;
          if (!isEnabled) effStatus = 'disabled';
          else if (pendingClear) effStatus = 'unconfigured';
          const pill = getStatusPillStyle(effStatus);
          const statusLabel =
            effStatus === 'ok' && p.last_latency_ms != null
              ? `OK · ${p.last_latency_ms} ms`
              : effStatus === 'cooldown' && p.cooldown_remaining_sec > 0
              ? `Cooldown ${formatWait(p.cooldown_remaining_sec)}`
              : pill.label;

          return (
            <div key={p.id} className="panel-inset rounded-xl overflow-hidden border border-app">
              <div className="px-3 py-2.5 flex flex-wrap items-center gap-2 min-w-0">
                <div className="flex items-center gap-1 shrink-0">
                  <span
                    className="w-7 text-center text-[11px] font-bold tabular rounded-md py-0.5 border border-app"
                    style={{ color: idx === 0 && isEnabled ? 'var(--accent-sky)' : 'var(--text-muted)' }}
                  >
                    #{idx + 1}
                  </span>
                  <button
                    type="button"
                    onClick={() => onMovePriority(p.id, -1)}
                    disabled={idx === 0}
                    aria-label={`Subir prioridade de ${p.name}`}
                    title="Subir prioridade"
                    className="w-7 h-7 rounded-md action-tile flex items-center justify-center disabled:opacity-35"
                  >
                    <ChevronUp className="w-3.5 h-3.5" />
                  </button>
                  <button
                    type="button"
                    onClick={() => onMovePriority(p.id, 1)}
                    disabled={idx === ordered.length - 1}
                    aria-label={`Descer prioridade de ${p.name}`}
                    title="Descer prioridade"
                    className="w-7 h-7 rounded-md action-tile flex items-center justify-center disabled:opacity-35"
                  >
                    <ChevronDown className="w-3.5 h-3.5" />
                  </button>
                </div>

                <label className="inline-flex items-center gap-1.5 text-[11.5px] text-app-secondary cursor-pointer shrink-0 ml-1">
                  <input
                    type="checkbox"
                    checked={isEnabled}
                    onChange={(e) => onToggleEnabled(p.id, e.target.checked)}
                    className="accent-sky-500 w-3.5 h-3.5"
                  />
                  <span className="hidden sm:inline">Ativo</span>
                </label>

                <button
                  type="button"
                  onClick={() => toggleExpand(p.id)}
                  className="flex-1 min-w-[140px] flex flex-wrap items-center justify-between gap-2 text-left py-0.5"
                >
                  <div className="flex flex-wrap items-center gap-2 min-w-0">
                    <span className="text-[12.5px] font-semibold text-app-primary truncate">{p.name}</span>
                    <span
                      className="px-2 py-0.5 rounded-md text-[10px] font-semibold border whitespace-nowrap"
                      style={getBillingBadgeStyle(p.billing_tier)}
                    >
                      {p.badge}
                    </span>
                    {keptKeys.length > 0 && (
                      <span className="text-[10.5px] font-mono text-app-muted hidden md:inline">
                        {keptKeys[0].masked}
                        {keptKeys.length > 1 ? ` +${keptKeys.length - 1}` : ''}
                      </span>
                    )}
                    {pendingClear && (
                      <span className="text-[10.5px] font-semibold" style={{ color: 'var(--accent-warn)' }}>
                        Remoção pendente
                      </span>
                    )}
                  </div>
                  <div className="flex items-center gap-2 shrink-0">
                    <span
                      className="px-2 py-0.5 rounded-full text-[10px] font-semibold border whitespace-nowrap"
                      style={pill.style}
                    >
                      {statusLabel}
                    </span>
                    {isOpen ? (
                      <ChevronUp className="w-4 h-4 text-app-muted" />
                    ) : (
                      <ChevronDown className="w-4 h-4 text-app-muted" />
                    )}
                  </div>
                </button>
              </div>

              {isOpen && (
                <div className="px-3 pb-3 pt-2 border-t border-app space-y-2.5">
                  {p.billing_note && (
                    p.billing_tier === 'paid' ? (
                      <div
                        className="px-2.5 py-2 rounded-lg border text-[11px] flex items-start gap-2 leading-relaxed"
                        style={{
                          background: 'var(--accent-warn-soft)',
                          borderColor: 'var(--accent-warn-border)',
                          color: 'var(--accent-warn)',
                        }}
                      >
                        <AlertTriangle className="w-3.5 h-3.5 shrink-0 mt-0.5" />
                        <span>
                          <strong>Aviso de cobrança:</strong> {p.billing_note}
                        </span>
                      </div>
                    ) : (
                      <div className="panel-inset px-2.5 py-1.5 rounded-lg border border-app text-[11px] text-app-secondary leading-relaxed">
                        {p.billing_note}
                      </div>
                    )
                  )}
                  {p.error && (effStatus === 'error' || effStatus === 'cooldown') && (
                    <div
                      className="px-2.5 py-1.5 rounded-lg border text-[11px] flex items-center gap-1.5"
                      style={{
                        background:
                          effStatus === 'error' ? 'var(--accent-bad-soft)' : 'var(--accent-warn-soft)',
                        borderColor:
                          effStatus === 'error' ? 'var(--accent-bad-border)' : 'var(--accent-warn-border)',
                        color: effStatus === 'error' ? 'var(--accent-bad)' : 'var(--accent-warn)',
                      }}
                    >
                      <AlertTriangle className="w-3.5 h-3.5 shrink-0" />
                      <span className="break-words">{p.error}</span>
                    </div>
                  )}

                  <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5 text-[12px]">
                    <label className="flex flex-col gap-1">
                      <span className="text-[10.5px] text-app-muted">Modelo</span>
                      <select
                        value={showCustomModel ? '__custom__' : curModel}
                        onChange={(e) => {
                          if (e.target.value === '__custom__') {
                            setCustomModelIds((prev) => ({ ...prev, [p.id]: true }));
                          } else {
                            setCustomModelIds((prev) => ({ ...prev, [p.id]: false }));
                            clearTestResult(p.id);
                            onChangeModel(p.id, e.target.value);
                          }
                        }}
                        className="input-field w-full h-9 px-2.5 rounded-lg text-[12px]"
                      >
                        {p.suggested_models.map((m) => (
                          <option key={m} value={m}>
                            {m}
                          </option>
                        ))}
                        <option value="__custom__">Modelo personalizado...</option>
                      </select>
                    </label>

                    {showCustomModel ? (
                      <label className="flex flex-col gap-1">
                        <span className="text-[10.5px] text-app-muted">ID do modelo personalizado</span>
                        <input
                          type="text"
                          value={curModel}
                          onChange={(e) => {
                            clearTestResult(p.id);
                            onChangeModel(p.id, e.target.value);
                          }}
                          placeholder="ex.: nvidia/nemotron-3.5-lightning:free"
                          className="input-field w-full h-9 px-2.5 rounded-lg text-[12px]"
                        />
                      </label>
                    ) : p.id === 'ollama' ? (
                      <label className="flex flex-col gap-1">
                        <span className="text-[10.5px] text-app-muted">Base URL local (loopback)</span>
                        <input
                          type="text"
                          value={baseUrlDrafts[p.id] ?? p.base_url}
                          onChange={(e) => {
                            clearTestResult(p.id);
                            onChangeBaseUrl(p.id, e.target.value);
                          }}
                          placeholder="http://127.0.0.1:11434/v1"
                          className="input-field w-full h-9 px-2.5 rounded-lg text-[12px]"
                        />
                      </label>
                    ) : (
                      <div className="flex flex-col justify-end text-[11px] text-app-muted pb-1">
                        <span>
                          Variável no <code>.env</code>: <code>{p.env_var}</code> (extras: <code>_2</code>, <code>_3</code>...)
                        </span>
                      </div>
                    )}
                  </div>

                  {p.id === 'ollama' && showCustomModel && (
                    <label className="flex flex-col gap-1 text-[12px]">
                      <span className="text-[10.5px] text-app-muted">Base URL local (loopback)</span>
                      <input
                        type="text"
                        value={baseUrlDrafts[p.id] ?? p.base_url}
                        onChange={(e) => onChangeBaseUrl(p.id, e.target.value)}
                        placeholder="http://127.0.0.1:11434/v1"
                        className="input-field w-full h-9 px-2.5 rounded-lg text-[12px]"
                      />
                    </label>
                  )}

                  {p.requires_api_key && (
                    <div className="space-y-2">
                      {savedKeys.map((k, i) => {
                        const rowId = `${p.id}:${k.id}`;
                        const removed = removedIds.includes(k.id);
                        const keyPill = getStatusPillStyle(k.status);
                        const label =
                          k.status === 'cooldown'
                            ? `Em espera · ${formatWait(k.cooldown_remaining_sec)}`
                            : k.status === 'ready' && k.active_model
                            ? 'Última em uso'
                            : keyPill.label;
                        return (
                          <div key={k.id} className="panel-inset rounded-lg border border-app px-2.5 py-2 space-y-1.5">
                            <div className="flex flex-wrap items-center gap-2">
                              <span className="text-[11px] font-semibold text-app-secondary shrink-0">Chave {i + 1}</span>
                              <span
                                className={`text-[11px] font-mono text-app-muted ${removed ? 'line-through' : ''}`}
                              >
                                {k.masked}
                              </span>
                              {removed ? (
                                <span className="text-[10.5px] font-semibold" style={{ color: 'var(--accent-warn)' }}>
                                  Será removida ao salvar
                                </span>
                              ) : (
                                <span
                                  className="px-2 py-0.5 rounded-full text-[10px] font-semibold border whitespace-nowrap"
                                  style={keyPill.style}
                                  title={k.error ?? undefined}
                                >
                                  {label}
                                </span>
                              )}
                              <div className="flex items-center gap-2 ml-auto">
                                {!removed && renderTestButton(rowId, () => runTest(p, rowId, { key_id: k.id }))}
                                <button
                                  type="button"
                                  onClick={() => onToggleRemoveKey(p.id, k.id)}
                                  aria-label={`${removed ? 'Manter' : 'Remover'} chave ${i + 1} de ${p.name}`}
                                  className="h-9 px-2.5 rounded-lg action-tile text-[11.5px] font-medium flex items-center gap-1"
                                >
                                  {removed ? <RotateCcw className="w-3.5 h-3.5" /> : <Trash2 className="w-3.5 h-3.5" />}
                                  {removed ? 'Desfazer' : 'Remover'}
                                </button>
                              </div>
                            </div>
                            {!removed && k.models.length > 1 && (
                              <div className="flex flex-wrap gap-x-3 gap-y-0.5 text-[10.5px] text-app-muted">
                                {k.models.map((m) => (
                                  <span
                                    key={m.model}
                                    title={m.error ?? undefined}
                                    style={m.status === 'ready' ? undefined : { color: getStatusPillStyle(m.status).style.color }}
                                  >
                                    {m.model}
                                    {m.status !== 'ready'
                                      ? ` · ${m.status === 'cooldown' ? 'espera' : 'erro'} ${formatWait(m.cooldown_remaining_sec)}`
                                      : k.active_model === m.model
                                      ? ' · em uso'
                                      : ''}
                                  </span>
                                ))}
                              </div>
                            )}
                            {!removed && renderTestResult(rowId)}
                          </div>
                        );
                      })}

                      {draftKeys.map((value, i) => {
                        const rowId = `${p.id}:new-${i}`;
                        return (
                          <div key={rowId} className="space-y-1.5">
                            <div className="flex flex-wrap sm:flex-nowrap gap-2">
                              <input
                                type={showKeyIds[p.id] ? 'text' : 'password'}
                                value={value}
                                onChange={(e) => setDraft(i, e.target.value)}
                                placeholder={p.placeholder || `Cole sua chave ${p.name}`}
                                aria-label={`Nova chave ${savedKeys.length + i + 1} de ${p.name}`}
                                autoComplete="off"
                                className="input-field flex-1 min-w-[180px] h-9 px-3 rounded-lg text-[12px]"
                              />
                              <button
                                type="button"
                                onClick={() => setShowKeyIds((prev) => ({ ...prev, [p.id]: !prev[p.id] }))}
                                className="h-9 px-2.5 rounded-lg action-tile text-[11.5px] flex items-center gap-1"
                                title="Mostrar / ocultar"
                              >
                                {showKeyIds[p.id] ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
                              </button>
                              <button
                                type="button"
                                onClick={() => pasteKey((txt) => setDraft(i, txt))}
                                className="h-9 px-2.5 rounded-lg action-tile text-[11.5px] font-medium flex items-center gap-1"
                              >
                                <ClipboardPaste className="w-3.5 h-3.5" /> Colar
                              </button>
                              {renderTestButton(rowId, () => runTest(p, rowId, { api_key: value.trim() }), !value.trim())}
                              <button
                                type="button"
                                onClick={() => {
                                  clearTestResult(p.id);
                                  onChangeNewKeys(p.id, draftKeys.filter((_, j) => j !== i));
                                }}
                                disabled={savedKeys.length === 0 && draftKeys.length === 1 && !value}
                                aria-label={`Descartar nova chave ${savedKeys.length + i + 1} de ${p.name}`}
                                className="h-9 px-2.5 rounded-lg action-tile disabled:opacity-40 text-[11.5px] font-medium flex items-center gap-1"
                              >
                                <Trash2 className="w-3.5 h-3.5" /> Remover
                              </button>
                            </div>
                            {renderTestResult(rowId)}
                          </div>
                        );
                      })}

                      <button
                        type="button"
                        onClick={() => onChangeNewKeys(p.id, [...draftKeys, ''])}
                        className="h-8 px-3 rounded-lg chip-btn text-[11px] font-semibold flex items-center gap-1.5"
                      >
                        <Plus className="w-3.5 h-3.5" /> Adicionar chave
                      </button>

                      <p className="text-[10.5px] text-app-muted leading-relaxed">
                        {p.rotates_models &&
                          'Ao atingir o limite de um modelo, o app usa os outros modelos da mesma chave antes de passar para a próxima. '}
                        {p.shared_rate_limit
                          ? `No ${p.name} o limite não muda com chaves ou contas extras: outra chave só entra se a atual for recusada ou ficar sem créditos.`
                          : 'Chaves da mesma conta dividem o mesmo limite.'}{' '}
                        Confira os termos do provedor antes de usar mais de uma conta.
                      </p>
                    </div>
                  )}

                  <div className="flex flex-wrap items-center justify-between gap-2 pt-0.5">
                    <div className="flex flex-wrap items-center gap-2 min-w-0">
                      {!p.requires_api_key && (
                        <>
                          {renderTestButton(p.id, () => runTest(p, p.id))}
                          {renderTestResult(p.id)}
                        </>
                      )}
                    </div>

                    <button
                      type="button"
                      onClick={() => onOpenUrl(p.console_url)}
                      className="text-[11px] font-semibold flex items-center gap-1 hover:underline shrink-0"
                      style={{ color: 'var(--accent-sky)' }}
                    >
                      <ExternalLink className="w-3 h-3" />
                      {p.id === 'ollama' ? 'Baixar Ollama' : `Criar chave ${p.name}`}
                    </button>
                  </div>
                </div>
              )}
            </div>
          );
        })}
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2 text-[11px] text-app-muted pt-1">
        <span>Clique em <strong>Salvar e Aplicar</strong> no topo após colar chaves ou alterar a prioridade.</span>
        {!isDefaultOrder && (
          <button
            type="button"
            onClick={onResetPriority}
            className="font-semibold flex items-center gap-1 hover:underline"
            style={{ color: 'var(--accent-sky)' }}
          >
            <RotateCcw className="w-3 h-3" /> Restaurar ordem padrão
          </button>
        )}
      </div>
    </section>
  );
};
