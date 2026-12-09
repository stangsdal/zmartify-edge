import { Children, isValidElement, type ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { OnboardingDiscoverPage } from './OnboardingDiscoverPage';

const mocks = vi.hoisted(() => ({
  ble: {
    checkStatus: vi.fn(),
    requestPermissions: vi.fn(),
    searchESPDevices: vi.fn(),
    connect: vi.fn(),
    scanWifiList: vi.fn(),
    provision: vi.fn(),
    sendCustomDataString: vi.fn(),
    disconnect: vi.fn(),
    addListener: vi.fn(),
  },
  push: vi.fn(),
  stageBootstrap: vi.fn(),
  useState: vi.fn(),
  useRef: vi.fn(),
  useEffect: vi.fn(),
}));

vi.mock('react', async (importOriginal) => ({
  ...await importOriginal<typeof import('react')>(),
  useState: mocks.useState,
  useRef: mocks.useRef,
  useEffect: mocks.useEffect,
  useCallback: <T,>(callback: T) => callback,
}));
vi.mock('@ionic/react', () => ({
  IonAlert: 'ion-alert', IonButton: 'ion-button', IonContent: 'ion-content',
  IonIcon: 'ion-icon', IonInput: 'ion-input', IonInputPasswordToggle: 'ion-input-password-toggle',
  IonItem: 'ion-item', IonLabel: 'ion-label', IonLoading: 'ion-loading', IonPage: 'ion-page',
  IonSelect: 'ion-select', IonSelectOption: 'ion-select-option',
  useIonViewWillLeave: vi.fn(),
}));
vi.mock('@capacitor/core', () => ({
  Capacitor: { isNativePlatform: () => true, getPlatform: () => 'ios' },
}));
vi.mock('@capacitor/barcode-scanner', () => ({}));
vi.mock('@general-galactic/capacitor-esp-idf-provisioning', () => ({
  EspProvisioning: mocks.ble, ESPSecurity: { secure: 'secure' }, ESPTransport: { ble: 'ble' },
}));
vi.mock('react-router-dom', () => ({ useHistory: () => ({ push: mocks.push }) }));
vi.mock('../components/AppHeader', () => ({ AppHeader: 'app-header' }));
vi.mock('../api/devices', () => ({ deviceApi: { stageBootstrap: mocks.stageBootstrap } }));
vi.mock('../utils/onboardingFlow', () => ({
  activeClaimToken: () => undefined,
  onboardingFlow: { load: () => ({ selectedDomainId: 1, selectedSiteId: 1 }), save: vi.fn() },
}));
vi.mock('../auth/AccessContext', () => ({
  useAccess: () => ({
    isAdministrator: true,
    context: { sites: [{ id: 1, domain_id: 1, domain_name: 'Test' }] },
  }),
}));

type Props = {
  children?: ReactNode;
  onClick?: () => void;
  disabled?: boolean;
  isOpen?: boolean;
  message?: string;
};

function findProps(tree: ReactNode, predicate: (type: unknown, props: Props) => boolean): Props | undefined {
  let match: Props | undefined;
  Children.forEach(tree, (child) => {
    if (match || !isValidElement<Props>(child)) return;
    match = predicate(child.type, child.props) ? child.props : findProps(child.props.children, predicate);
  });
  return match;
}

// Re-render the real page handlers with in-memory hooks and a fake native bridge.
function mountPage() {
  const slots = new Map<number, unknown>();
  const effects: Array<() => void> = [];
  let cursor = 0;
  let mounted = false;
  mocks.useState.mockImplementation((initial: unknown) => {
    const slot = cursor++;
    if (!slots.has(slot)) slots.set(slot, typeof initial === 'function' ? initial() : initial);
    return [slots.get(slot), (next: unknown) => {
      slots.set(slot, typeof next === 'function' ? next(slots.get(slot)) : next);
    }];
  });
  mocks.useRef.mockImplementation((initial: unknown) => {
    const slot = cursor++;
    if (!slots.has(slot)) slots.set(slot, { current: initial });
    return slots.get(slot);
  });
  mocks.useEffect.mockImplementation((effect: () => void) => {
    if (!mounted) effects.push(effect);
  });
  const render = () => {
    cursor = 0;
    const tree = OnboardingDiscoverPage();
    mounted = true;
    effects.splice(0).forEach((effect) => effect());
    return tree;
  };
  render();
  const button = (label: string) => findProps(render(), (type, props) =>
    type === 'ion-button' && Children.toArray(props.children).includes(label));
  const click = (label: string) => {
    const control = button(label);
    expect(control?.disabled).toBe(false);
    control?.onClick?.();
  };
  const waitUntilIdle = () => vi.waitFor(() => {
    expect(findProps(render(), (type) => type === 'ion-loading')?.isOpen).toBe(false);
  });
  return { button, click, waitUntilIdle };
}

const deviceName = 'ZMART_DDEEFF';
const testNetwork = { ssid: 'test-2g', rssi: -30 };

beforeEach(() => {
  vi.resetAllMocks();
  const params = new URLSearchParams({
    device_id: 'zmartify-hvac-ahc9000-aabbccddeeff',
    pairing_code: 'AAAA-BBBB-CCCC-DDDD',
  });
  vi.stubGlobal('window', { crypto: globalThis.crypto, location: { search: `?${params}` } });
  mocks.ble.checkStatus.mockResolvedValue({ ble: { supported: true, allowed: true, poweredOn: true } });
  mocks.ble.requestPermissions.mockResolvedValue({ ble: 'granted' });
  mocks.ble.searchESPDevices.mockResolvedValue({ devices: [{ name: deviceName }] });
  mocks.ble.connect.mockResolvedValue({ connected: true });
  mocks.ble.addListener.mockResolvedValue({ remove: vi.fn() });
  mocks.ble.scanWifiList.mockResolvedValue({ networks: [testNetwork] });
  mocks.ble.sendCustomDataString.mockResolvedValue({ success: true, returnString: 'SUCCESS' });
  mocks.ble.provision.mockResolvedValue({ success: true });
  mocks.stageBootstrap.mockResolvedValue({ expires_at: '2099-01-01T00:00:00Z' });
});

afterEach(() => vi.unstubAllGlobals());

describe('Bluetooth onboarding recovery', () => {
  it('can scan again on the same connection after a scan error', async () => {
    mocks.ble.scanWifiList.mockRejectedValueOnce(new Error('No scan results [2]'));
    const page = mountPage();
    page.click('Connect controller');
    await page.waitUntilIdle();
    expect(page.button('Connect to Wi-Fi')?.disabled).toBe(true);

    page.click('Scan Wi-Fi again');
    await page.waitUntilIdle();
    expect(page.button('Connect to Wi-Fi')?.disabled).toBe(false);
    expect(mocks.ble.connect).toHaveBeenCalledTimes(1);
    expect(mocks.ble.disconnect).not.toHaveBeenCalled();
  });

  it('opens a fresh BLE session for retry after a Wi-Fi error', async () => {
    mocks.ble.provision.mockRejectedValueOnce(new Error('Wi-Fi authentication error [35]'));
    const page = mountPage();
    page.click('Connect controller');
    await page.waitUntilIdle();
    page.click('Connect to Wi-Fi');
    await page.waitUntilIdle();
    expect(mocks.ble.disconnect).toHaveBeenCalledWith({ deviceName });
    expect(page.button('Connect to Wi-Fi')).toBeUndefined();
    expect(mocks.push).not.toHaveBeenCalled();

    page.click('Connect controller');
    await page.waitUntilIdle();
    page.click('Connect to Wi-Fi');
    await page.waitUntilIdle();
    expect(mocks.ble.connect).toHaveBeenCalledTimes(2);
    expect(mocks.push).toHaveBeenCalledWith('/app/onboarding/complete');
  });

  it('offers reconnect if the link drops while the native scan is still pending', async () => {
    mocks.ble.scanWifiList.mockImplementationOnce(() => new Promise(() => {}));
    const page = mountPage();
    page.click('Connect controller');
    await vi.waitFor(() => expect(mocks.ble.scanWifiList).toHaveBeenCalled());
    const onDisconnect = mocks.ble.addListener.mock.calls[0][1];
    onDisconnect({ deviceName });
    await page.waitUntilIdle();
    expect(page.button('Connect controller')?.disabled).toBe(false);
  });
});
