export type ThemeMode = 'dark' | 'light';

export type LightThemeId = 'light-white' | 'light-blue';
export type DarkThemeId = 'dark-blue';
export type ThemePresetId = LightThemeId | DarkThemeId;

export const DEFAULT_LIGHT_THEME: LightThemeId = 'light-white';
export const DEFAULT_DARK_THEME: DarkThemeId = 'dark-blue';

export interface ThemePresetMeta {
  id: ThemePresetId;
  mode: ThemeMode;
  isDefault: boolean;
  labelKey: string;
  descKey: string;
  preview: {
    page: string;
    panel: string;
    border: string;
    accent: string;
  };
}

export const THEME_PRESETS: ThemePresetMeta[] = [
  {
    id: 'light-white',
    mode: 'light',
    isDefault: true,
    labelKey: 'settings.appearance.presets.lightWhite.label',
    descKey: 'settings.appearance.presets.lightWhite.desc',
    preview: {
      page: '#f2f2f2',
      panel: '#ffffff',
      border: '#e0e0e0',
      accent: '#2f6fb2',
    },
  },
  {
    id: 'light-blue',
    mode: 'light',
    isDefault: false,
    labelKey: 'settings.appearance.presets.lightBlue.label',
    descKey: 'settings.appearance.presets.lightBlue.desc',
    preview: {
      page: '#edf3fb',
      panel: '#ffffff',
      border: '#d6e1ee',
      accent: '#2f6fb2',
    },
  },
  {
    id: 'dark-blue',
    mode: 'dark',
    isDefault: true,
    labelKey: 'settings.appearance.presets.darkBlue.label',
    descKey: 'settings.appearance.presets.darkBlue.desc',
    preview: {
      page: '#08121e',
      panel: '#0d1b2a',
      border: '#244968',
      accent: '#78b8ee',
    },
  },
];

export function normalizeLightTheme(value?: string | null): LightThemeId {
  if (value === 'light-white' || value === 'light-blue') {
    return value;
  }
  return DEFAULT_LIGHT_THEME;
}

export function normalizeDarkTheme(value?: string | null): DarkThemeId {
  if (value === 'dark-blue') {
    return value;
  }
  return DEFAULT_DARK_THEME;
}

export function getPresetsByMode(mode: ThemeMode): ThemePresetMeta[] {
  return THEME_PRESETS.filter((preset) => preset.mode === mode);
}
