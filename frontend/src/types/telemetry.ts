export type TabId = 'pitwall' | 'grid' | 'telemetry' | 'overlays' | 'discord' | 'help' | 'settings' | 'credits' | 'allinone';
export type ThemeMode = 'dark' | 'light';
export type CarCategory = 'formula' | 'gt' | 'prototype' | 'rally' | 'stock';

export type AllInOnePresetId =
  | 'oled_hc'
  | 'f1_telemetry'
  | 'gt3_amber'
  | 'night_red'
  | 'paddock_green'
  | 'daylight_hc'
  | 'custom';

export interface AllInOnePalette {
  bg: string;
  surface: string;
  surface_alt: string;
  border: string;
  text: string;
  muted: string;
  accent: string;
  good: string;
  warn: string;
  bad: string;
  purple: string;
  player_bg: string;
}

export interface AllInOneThemeConfig {
  preset?: AllInOnePresetId;
  font_scale?: number;
  density?: 'normal' | 'compact';
  colors?: Partial<AllInOnePalette>;
}

export interface VoiceOption {
  id: string;
  provider: 'piper' | 'edge' | string;
  voice: string;
  label: string;
  lang: string;
  mode: 'offline' | 'online' | string;
  gender: string;
  size_mb: number;
  installed: boolean;
}

export interface FastTelemetry {
  type: 'fast';
  connected: boolean;
  is_on_track: boolean;
  speed_kph: number;
  gear: number;
  rpm: number;
  rpm_shift: number;
  rpm_redline: number;
  rpm_pct?: number;
  car_left_right?: number;
  throttle: number;
  brake: number;
  clutch: number;
  steering_rad: number;
  abs_active: boolean;
  delta_best_sec: number | null;
  delta_opt_sec: number | null;
  current_lap_time_sec?: number;
  lap_dist_pct: number;
  track_cars?: Array<[number, number]>;
  pit_exit_pct?: number | null;
  voice_rms: number;
  output_rms: number;
  voice_status: string;
  is_speaking: boolean;
  economy_mode?: boolean;
}

export interface RivalRow {
  car_idx?: number;
  pos: number;
  pos_delta: number;
  num: string;
  name: string;
  cc: string;
  logo: string | null;
  lic_letter: string;
  lic_str: string;
  ir_k: string;
  ir_delta: number | null;
  gap_leader: number | null;
  gap_player: number | null;
  last: string;
  last_sec: number | null;
  best?: string;
  best_sec?: number | null;
  class_id?: number;
  class_pos?: number;
  tire: string;
  stint: number;
  lap: number;
  in_pit: boolean;
  towing: boolean;
  meatball: boolean;
  out_lap?: boolean;
  is_player: boolean;
  lap_rel: number;
  dist_pct: number;
  class_color: string;
  class_name: string;
}

export interface TireCorner {
  cold_pressure_bar: number | null;
  last_pit_temp_c: number | null;
  last_pit_wear_pct: number | null;
}

export interface FeedItem {
  kind: 'pilot' | 'radio' | 'pit' | string;
  tag: string;
  text: string;
  time: string;
}

export interface RaceControlItem {
  text: string;
  time: string;
}

export interface ObsSpec {
  id: string;
  label: string;
  width: number;
  height: number;
  url: string;
  local_file: string;
}

export interface PitExitProjection {
  exit_lap_dist_pct?: number;
  projected_position?: number;
  gap_ahead_sec?: number | null;
  gap_behind_sec?: number | null;
  in_traffic?: boolean;
}

export interface AIProviderKeyState {
  id: string;
  masked: string;
  status: 'ready' | 'cooldown' | 'error';
  cooldown_remaining_sec: number;
  error: string | null;
  active_model: string | null;
  models: {
    model: string;
    status: 'ready' | 'cooldown' | 'error';
    cooldown_remaining_sec: number;
    error: string | null;
  }[];
}

export interface AIProviderState {
  id: string;
  name: string;
  badge: string;
  billing_tier?: 'free' | 'freemium' | 'paid' | 'local' | string;
  billing_note?: string;
  env_var: string;
  protocol: string;
  requires_api_key: boolean;
  enabled: boolean;
  configured: boolean;
  has_key: boolean;
  key_masked: string;
  keys?: AIProviderKeyState[];
  rotates_models?: boolean;
  shared_rate_limit?: boolean;
  model: string;
  suggested_models: string[];
  base_url: string;
  console_url: string;
  placeholder: string;
  status: 'ready' | 'ok' | 'cooldown' | 'error' | 'unconfigured' | 'disabled' | string;
  error: string | null;
  cooldown_remaining_sec: number;
  last_latency_ms: number | null;
}

export interface ApexState {
  type: 'state';
  version: string;
  integrity: {
    verified: boolean;
    status: string;
    detail: string;
  };
  session: {
    connected: boolean;
    is_on_track: boolean;
    source: string;
    session_type: string;
    environment: string;
    track_name: string;
    car_name: string;
    car_category?: CarCategory;
    position: number;
    total_cars: number;
    car_number?: string;
    class_position?: number;
    class_total?: number;
    class_name?: string;
    lap: number;
    laps_remain: number | null;
    laps_total: number | null;
    time_str: string;
    sof: number;
    sof_k: string;
    player_irating: number | null;
    player_irating_delta: number | null;
    active_flags: string[];
    rejoin_status: string;
    rejoin_gap_sec: number | null;
    car_left_right: number;
    incidents: number;
    incident_limit: number | null;
  };
  weather: {
    track_temp_c: number;
    air_temp_c: number;
    wetness: string;
    precipitation_pct: number;
    wind_vel_kph?: number | null;
    wind_dir_deg?: number | null;
    track_rubber?: string | null;
    skies: string | null;
  };
  banner: {
    level: 'idle' | 'clear' | 'info' | 'warning' | 'critical' | string;
    text: string;
    sub: string;
  };
  diagnostics: {
    water_temp_c: number | null;
    oil_temp_c: number | null;
    brake_bias_pct: number | null;
    tc_level: number | null;
    abs_level: number | null;
    ers_battery_pct: number | null;
    pit_repair_left_sec: number;
    pit_opt_repair_left_sec: number;
    engine_warnings: string[];
  };
  tires: {
    compound: string;
    stint_laps: number;
    wear_level: string;
    estimated_wear_pct?: number;
    has_pit_measurement?: boolean;
    pace_drop_sec: number;
    fl: TireCorner;
    fr: TireCorner;
    rl: TireCorner;
    rr: TireCorner;
  };
  fuel: {
    level_l: number;
    max_capacity_l: number;
    avg_per_lap_l: number | null;
    last_lap_used_l?: number | null;
    laps_remaining: number | null;
    margin_laps: number | null;
    race_laps_remaining_est?: number | null;
    fuel_needed_total_l?: number | null;
    fuel_to_add_l?: number | null;
    can_finish_without_pit?: boolean | null;
    fuel_margin_laps?: number | null;
    fuel_time_sec?: number | null;
    pit_sv_fuel_l: number;
    history: Array<{ lap: number; fuel_l: number }>;
    auto_fuel: {
      enabled?: boolean;
      safety_margin_laps?: number;
      trigger_mode?: string;
      manual_override?: boolean;
    };
  };
  timing: {
    current_lap_sec?: number;
    last_lap_sec: number | null;
    best_lap_sec: number | null;
    last_lap_str: string;
    best_lap_str: string;
    predicted_lap_sec?: number | null;
    predicted_lap_str?: string;
    session_best_sec?: number | null;
    session_best_str?: string;
    class_best_sec?: number | null;
    class_best_str?: string;
    delta_best_sec: number | null;
    delta_opt_sec: number | null;
    recent_laps: number[];
  };
  pit: {
    on_pit_road: boolean;
    in_pit_stall: boolean;
    pit_limiter_on: boolean;
    pit_speed_limit_kph: number | null;
    fast_repairs_remaining: number;
    pit_stops_count?: number;
    stint_laps?: number;
    last_pit_duration_sec?: number | null;
    scheduled: {
      has_any_service: boolean;
      fuel_enabled: boolean;
      fuel_liters: number;
      tires: string[];
      tires_summary: string;
      tire_compound?: string | null;
      windshield_tearoff: boolean;
      fast_repair: boolean;
    };
    exit_projection: PitExitProjection | null;
  };
  standings: RivalRow[];
  relative: RivalRow[];
  track_map_points: Array<[number, number]> | null;
  track_map_progress?: number;
  feed: FeedItem[];
  race_control: RaceControlItem[];
  voice: {
    enabled: boolean;
    mode: string;
    status: string;
    stt_provider: string;
    groq_whisper_auto?: boolean;
    active_stt_engine?: string;
    groq_key_available?: boolean;
    ptt_binding: string | null;
    ptt_formatted: string;
    last_heard: string;
    is_speaking: boolean;
    tts_provider: string;
    piper_voice?: string;
    edge_voice?: string;
    active_voice_id?: string;
    volume?: number;
    silence_timeout_sec?: number;
    downloading_voice?: string | null;
  };
  ai: {
    configured: boolean;
    model: string;
    api_key_masked: string;
    last_api_error: string | null;
    active_provider?: string | null;
    active_provider_label?: string;
    last_provider_used?: string | null;
    configured_count?: number;
    provider_priority?: string[];
    providers?: AIProviderState[];
  };
  ui?: {
    theme?: ThemeMode;
    font_scale?: number;
    v2_video_watched?: boolean;
    v2_tour_completed?: boolean;
    show_discord_card?: boolean;
    minimize_to_tray?: boolean;
    start_minimized_to_tray?: boolean;
    all_in_one?: AllInOneThemeConfig;
  };
  performance?: {
    economy_mode: boolean;
    auto_unload_standby_sec?: number;
  };
  companion?: {
    enabled: boolean;
    allow_controls: boolean;
    port: number;
  };
  ui_nav?: {
    seq: number;
    tab: TabId;
    sub_view?: string | null;
  };
  overlays: Record<string, any>;
  wheel_info?: {
    detected: {
      model_id: string;
      label: string;
      device_name: string;
      detected: boolean;
    };
    active_model: string;
    catalog: Array<{ id: string; label: string; brand: string; style: string }>;
  };
  obs: {
    enabled?: boolean;
    running?: boolean;
    port?: number;
    preview_mode?: boolean;
    specs: ObsSpec[];
  };
}

export interface SessionListItem {
  id: string;
  car: string;
  track: string;
  date: string | null;
  session_type: string;
  environment: string;
  best_lap_sec: number | null;
  laps_completed: number;
  incidents: number;
  final_position: number;
  total_cars: number;
}

export interface SessionDetail {
  id: string;
  car: string;
  track: string;
  kpis: {
    total_laps: number;
    clean_laps: number;
    best_lap_sec: number | null;
    avg_clean_lap_sec: number | null;
    consistency_sigma_sec: number | null;
    incidents: number;
    final_position: number;
    total_cars: number;
    potential_gain_total_sec: number;
    pressure_delta_sec: number | null;
  };
  laps: Array<{
    lap?: number;
    lap_time_sec?: number | null;
    clean?: boolean;
    incidents?: number;
  }>;
  corner_summary: Array<{
    corner_id?: number;
    best_time_sec?: number | null;
    median_time_sec?: number | null;
    potential_gain_sec?: number | null;
    best_apex?: { apex_kph?: number | null };
    best_exit?: { exit_kph?: number | null };
  }>;
  radio: Array<Record<string, any>>;
}

export interface HelpDemo {
  id: string;
  category: 'intro' | 'offline' | 'ai' | string;
  title: string;
  prompt: string;
  url: string;
  available: boolean;
}
