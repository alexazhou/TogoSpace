import { computed } from 'vue';
import { useI18n } from 'vue-i18n';
import type { SettingsNavItemId } from './sections';

export interface SettingsNavItem {
  id: SettingsNavItemId;
  label: string;
  note: string;
  groupLabel?: string;
}

export function useSettingsNavItems() {
  const { t } = useI18n();

  return computed<SettingsNavItem[]>(() => [
    { id: 'teams', label: t('settings.nav.teams'), note: t('settings.nav.teamsNote') },
    { id: 'roles', label: t('settings.nav.roles'), note: t('settings.nav.rolesNote') },
    { id: 'models', label: t('settings.nav.models'), note: t('settings.nav.modelsNote') },
    {
      id: 'thirdPartyServices',
      label: t('settings.nav.thirdPartyServices'),
      note: t('settings.nav.thirdPartyServicesNote'),
    },
    { id: 'skills', label: t('settings.nav.skills'), note: t('settings.nav.skillsNote') },
    { id: 'mcpServers', label: t('settings.nav.mcpServers'), note: t('settings.nav.mcpServersNote') },
    { id: 'resources', label: t('settings.nav.resources'), note: t('settings.nav.resourcesNote') },
    { id: 'tokenUsage', label: t('settings.nav.tokenUsage'), note: t('settings.nav.tokenUsageNote') },
    { id: 'appearance', label: t('settings.nav.appearance'), note: t('settings.nav.appearanceNote') },
    { id: 'maintenance', label: t('settings.nav.maintenance'), note: t('settings.nav.maintenanceNote') },
    { id: 'advanced', label: t('settings.nav.advanced'), note: t('settings.nav.advancedNote') },
    { id: 'quickInit', label: t('settings.nav.quickInit'), note: t('settings.nav.quickInitNote') },
  ]);
}
