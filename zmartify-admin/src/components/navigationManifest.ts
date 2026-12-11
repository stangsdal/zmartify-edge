import {
  alertCircleOutline,
  analyticsOutline,
  hardwareChipOutline,
  homeOutline,
  layersOutline,
  peopleOutline,
  personCircleOutline,
  settingsOutline,
  waterOutline,
} from 'ionicons/icons';

export type NavigationLayout = 'mobile' | 'desktop';

export type NavigationContext = {
  appBase: string;
  siteBase: string;
  isAdministrator: boolean;
  hasHvac: boolean;
  hasIrrigation: boolean;
};

export type NavigationItem = {
  id: string;
  label: string;
  icon: string;
  layouts: NavigationLayout[];
  route: (context: NavigationContext) => string;
  visibleWhen: (context: NavigationContext) => boolean;
  /** Additional routes that keep this item highlighted, e.g. hub sub-pages. */
  activePaths?: (context: NavigationContext) => string[];
};

const hasMultipleProducts = (context: NavigationContext) => context.hasHvac && context.hasIrrigation;
const hasSingleProduct = (context: NavigationContext) => (context.hasHvac ? 1 : 0) + (context.hasIrrigation ? 1 : 0) === 1;

export const navigationManifest: NavigationItem[] = [
  {
    id: 'hvac', label: 'Home', icon: homeOutline, layouts: ['mobile', 'desktop'], route: (context) => `${context.siteBase}/hvac`, visibleWhen: (context) => context.hasHvac,
  },
  {
    id: 'irrigation', label: 'Irrigation', icon: waterOutline, layouts: ['desktop'], route: (context) => `${context.siteBase}/irrigation`, visibleWhen: (context) => context.hasIrrigation,
  },
  {
    id: 'single-irrigation', label: 'Irrigation', icon: waterOutline, layouts: ['mobile'], route: (context) => `${context.siteBase}/irrigation`, visibleWhen: (context) => hasSingleProduct(context) && context.hasIrrigation,
  },
  {
    id: 'systems', label: 'Systems', icon: hardwareChipOutline, layouts: ['mobile'], route: (context) => `${context.siteBase}/systems`, visibleWhen: hasMultipleProducts,
  },
  {
    id: 'insights', label: 'Insights', icon: analyticsOutline, layouts: ['mobile', 'desktop'], route: (context) => `${context.appBase}/insights/water`, visibleWhen: (context) => context.isAdministrator || hasMultipleProducts(context),
  },
  {
    id: 'alerts', label: 'Alerts', icon: alertCircleOutline, layouts: ['mobile', 'desktop'], route: (context) => `${context.siteBase}/alerts`, visibleWhen: () => true,
  },
  {
    id: 'sites', label: 'Sites', icon: layersOutline, layouts: ['desktop'], route: (context) => `${context.appBase}/admin/sites`, visibleWhen: (context) => context.isAdministrator,
  },
  {
    id: 'platform-systems', label: 'Systems', icon: hardwareChipOutline, layouts: ['desktop'], route: (context) => `${context.appBase}/systems`, visibleWhen: (context) => context.isAdministrator,
    activePaths: (context) => [
      `${context.appBase}/more/controllers`,
      `${context.appBase}/more/firmware`,
      `${context.appBase}/integrations`,
      `${context.appBase}/more/integrations`,
      `${context.appBase}/admin/system`,
      `${context.appBase}/more/system`,
      `${context.appBase}/admin/audit-log`,
    ],
  },
  {
    id: 'users', label: 'Users', icon: peopleOutline, layouts: ['desktop'], route: (context) => `${context.appBase}/admin/users`, visibleWhen: (context) => context.isAdministrator,
  },
  {
    id: 'profile', label: 'Profile', icon: personCircleOutline, layouts: ['desktop'], route: (context) => `${context.appBase}/more/profile`, visibleWhen: () => true,
  },
  {
    id: 'more', label: 'More', icon: settingsOutline, layouts: ['mobile', 'desktop'], route: (context) => `${context.appBase}/more`, visibleWhen: () => true,
  },
];

export type ResolvedNavigationItem = Pick<NavigationItem, 'id'> & { path: string; activePaths?: string[] };

export function navigationForLayout(context: NavigationContext, layout: NavigationLayout): Array<Omit<NavigationItem, 'activePaths'> & ResolvedNavigationItem> {
  return navigationManifest
    .filter((item) => item.layouts.includes(layout) && item.visibleWhen(context))
    .map((item) => ({
      ...item,
      path: item.route(context),
      activePaths: item.activePaths?.(context),
    }));
}

export function isNavigationItemActive(pathname: string, item: ResolvedNavigationItem): boolean {
  return [item.path, ...(item.activePaths ?? [])].some((path) => pathname === path || pathname.startsWith(`${path}/`));
}

export function activeNavigationItemId(pathname: string, items: ResolvedNavigationItem[]): string | undefined {
  return items
    .filter((item) => isNavigationItemActive(pathname, item))
    .sort((left, right) => right.path.length - left.path.length)[0]?.id;
}