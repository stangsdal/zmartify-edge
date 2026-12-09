import { useCallback, useEffect, useRef, useState } from 'react';
import { Capacitor } from '@capacitor/core';
import {
  CapacitorBarcodeScanner,
  CapacitorBarcodeScannerCameraDirection,
  CapacitorBarcodeScannerTypeHint,
} from '@capacitor/barcode-scanner';
import {
  EspProvisioning,
  ESPSecurity,
  ESPTransport,
  type ESPNetwork,
} from '@general-galactic/capacitor-esp-idf-provisioning';
import { IonAlert, IonButton, IonContent, IonIcon, IonInput, IonInputPasswordToggle, IonItem, IonLabel, IonLoading, IonPage, IonSelect, IonSelectOption, useIonViewWillLeave } from '@ionic/react';
import { bluetoothOutline, qrCodeOutline } from 'ionicons/icons';
import { useHistory } from 'react-router-dom';
import { AppHeader } from '../components/AppHeader';
import { deviceApi } from '../api/devices';
import { activeClaimToken, onboardingFlow } from '../utils/onboardingFlow';
import { parseApiError } from '../utils/apiError';
import { formatPairingCodeInput, inferControllerProductType, parseControllerIdentity, parseFactoryLabel } from '../utils/factoryLabel';
import { useAccess } from '../auth/AccessContext';

function generateClaimToken(): string {
  const value = new Uint32Array(1);
  window.crypto.getRandomValues(value);
  return String(value[0] % 1_000_000).padStart(6, '0');
}

type BleSession = { deviceName: string; abort: AbortController };

async function whileBleConnected<T>(session: BleSession, operation: () => Promise<T>): Promise<T> {
  const { signal } = session.abort;
  if (signal.aborted) throw new Error('Bluetooth session ended.');
  // The native bridge may never settle an in-flight GATT call after link loss.
  let onAbort: () => void = () => undefined;
  try {
    const disconnected = new Promise<never>((_, reject) => {
      onAbort = () => reject(new Error('Bluetooth session ended.'));
      signal.addEventListener('abort', onAbort, { once: true });
    });
    return await Promise.race([operation(), disconnected]);
  } finally {
    signal.removeEventListener('abort', onAbort);
  }
}

async function disconnectBleDevice(deviceName: string) {
  try {
    await EspProvisioning.disconnect({ deviceName });
  } catch {
    console.warn('Could not close the native BLE provisioning session.');
  }
}

export function OnboardingDiscoverPage() {
  const history = useHistory();
  const { context, isAdministrator } = useAccess();
  const flow = onboardingFlow.load();
  const [controllerIdentity, setControllerIdentity] = useState(flow.deviceId || flow.mac || '');
  const [pairingCode, setPairingCode] = useState('');
  const [claimToken] = useState(() => activeClaimToken(flow) ?? generateClaimToken());
  const [displayName, setDisplayName] = useState(flow.displayName || 'Zmartify controller');
  const [domainId, setDomainId] = useState<number | undefined>(flow.selectedDomainId);
  const [siteId, setSiteId] = useState<number | undefined>(flow.selectedSiteId);
  const [connectedDevice, setConnectedDevice] = useState('');
  const bleSessionRef = useRef<BleSession | null>(null);
  const viewGeneration = useRef(0);
  const [networks, setNetworks] = useState<ESPNetwork[]>([]);
  const [scanMessage, setScanMessage] = useState('');
  const [wifiSsid, setWifiSsid] = useState('');
  const [wifiPassword, setWifiPassword] = useState('');
  const [progressMessage, setProgressMessage] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const nativePlatform = Capacitor.isNativePlatform();

  const clearBleSession = useCallback(() => {
    const session = bleSessionRef.current;
    bleSessionRef.current = null;
    session?.abort.abort();
    setConnectedDevice('');
    setNetworks([]);
    setScanMessage('');
    setWifiSsid('');
    setWifiPassword('');
    return session;
  }, []);

  const closeBleSession = useCallback(async () => {
    const session = clearBleSession();
    if (session) await disconnectBleDevice(session.deviceName);
  }, [clearBleSession]);

  useIonViewWillLeave(() => {
    viewGeneration.current += 1;
    void closeBleSession();
  });

  useEffect(() => {
    if (!nativePlatform) return;
    let disposed = false;
    const listener = EspProvisioning.addListener('deviceDisconnected', (event: { deviceName?: string; peripheralName?: string }) => {
      const disconnectedDevice = event.deviceName || event.peripheralName;
      if (!disposed && disconnectedDevice && disconnectedDevice === bleSessionRef.current?.deviceName) {
        clearBleSession();
        setError('Bluetooth connection lost. Connect the controller again.');
      }
    });
    void listener.catch(() => console.warn('Could not subscribe to BLE disconnection events.'));
    return () => {
      disposed = true;
      viewGeneration.current += 1;
      void listener.then((handle) => handle.remove()).catch(() => undefined);
      void closeBleSession();
    };
  }, [clearBleSession, closeBleSession, nativePlatform]);

  const ownerSites = (context?.sites || []).filter((site) => isAdministrator || site.role === 'owner');
  const domains = Array.from(new Map(ownerSites.map((site) => [site.domain_id, {
    id: site.domain_id,
    name: site.domain_name,
  }])).values());
  const sites = ownerSites.filter((site) => site.domain_id === domainId);

  useEffect(() => {
    setDomainId((current) => domains.some((domain) => domain.id === current) ? current : domains[0]?.id);
  }, [context, isAdministrator]);

  useEffect(() => {
    setSiteId((current) => sites.some((site) => site.id === current) ? current : sites[0]?.id);
  }, [domainId, context, isAdministrator]);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const deviceId = params.get('device_id');
    const controllerName = params.get('controller_name');
    const pairingCode = params.get('pairing_code');
    if (deviceId && parseControllerIdentity(deviceId)) setControllerIdentity(deviceId);
    if (deviceId && controllerName && parseControllerIdentity(deviceId)) setDisplayName(`${controllerName} controller`);
    if (pairingCode && /^[A-Z2-7]{4}(?:-[A-Z2-7]{4}){3}$/i.test(pairingCode)) setPairingCode(pairingCode.toUpperCase());
  }, []);

  const validateForm = () => {
    const identity = parseControllerIdentity(controllerIdentity);
    if (!identity) throw new Error('Enter the controller MAC address or its full device ID.');
    if (nativePlatform && !/^[A-Z2-7]{4}(?:-[A-Z2-7]{4}){3}$/.test(pairingCode)) {
      throw new Error('Enter the pairing code printed on the controller label.');
    }
    if (!domainId || !siteId || !displayName.trim()) throw new Error('Display name, domain and site are required.');
    return identity;
  };

  const saveStagedFlow = (identity: { deviceId: string; mac: string }, result: Awaited<ReturnType<typeof deviceApi.stageBootstrap>>) => {
    onboardingFlow.save({
      baseUrl: '',
      deviceId: identity.deviceId,
      mac: identity.mac,
      claimToken,
      displayName: displayName.trim(),
      selectedDomainId: domainId,
      selectedSiteId: siteId,
      claimResult: result,
      stagedAt: new Date().toISOString(),
      expiresAt: result.expires_at,
    });
  };

  const scanFactoryLabel = async () => {
    try {
      setError('');
      const result = await CapacitorBarcodeScanner.scanBarcode({
        hint: CapacitorBarcodeScannerTypeHint.QR_CODE,
        cameraDirection: CapacitorBarcodeScannerCameraDirection.BACK,
        scanInstructions: 'Scan the QR code on the controller',
      });
      const label = parseFactoryLabel(result.ScanResult);
      if (!label) throw new Error('This is not a valid Zmartify controller label.');
      setControllerIdentity(label.deviceId);
      setPairingCode(label.pairingCode);
    } catch (e) {
      setError(parseApiError(e));
    }
  };

  const scanWifi = async (session: BleSession) => {
    setProgressMessage('Scanning Wi-Fi networks...');
    setNetworks([]);
    setScanMessage('');
    setWifiSsid('');
    setWifiPassword('');
    try {
      const scan = await whileBleConnected(session, () => EspProvisioning.scanWifiList({ deviceName: session.deviceName }));
      if (bleSessionRef.current !== session) return;
      const sortedNetworks = (scan.networks || []).filter((network) => network.ssid)
        .sort((left, right) => right.rssi - left.rssi);
      setNetworks(sortedNetworks);
      setWifiSsid(sortedNetworks[0]?.ssid || '');
      if (!sortedNetworks.length) setScanMessage('No Wi-Fi networks found. Scan again or enter the network name.');
    } catch (e) {
      if (bleSessionRef.current === session) {
        setScanMessage(`Wi-Fi scan failed. Scan again or enter the network name. ${parseApiError(e)}`);
      }
    }
  };

  const rescanWifi = async () => {
    const session = bleSessionRef.current;
    if (!session) return;
    setLoading(true);
    setError('');
    try {
      await scanWifi(session);
    } finally {
      setLoading(false);
      setProgressMessage('');
    }
  };

  const disconnectBle = async () => {
    setLoading(true);
    setProgressMessage('Disconnecting Bluetooth...');
    try {
      await closeBleSession();
    } finally {
      setLoading(false);
      setProgressMessage('');
    }
  };

  const connectBle = async () => {
    const generation = viewGeneration.current;
    let pendingDevice = '';
    try {
      setLoading(true);
      setError('');
      setProgressMessage('Looking for controller...');
      const identity = validateForm();
      if (!identity.mac) throw new Error('Enter the Bluetooth controller MAC address or its full HVAC device ID.');
      if (Capacitor.getPlatform() === 'ios') {
        await EspProvisioning.checkStatus();
      }
      const permissions = await EspProvisioning.requestPermissions();
      if (permissions.ble !== 'granted' || permissions.location === 'denied') {
        throw new Error('Bluetooth permission is required to connect the controller.');
      }
      const status = await EspProvisioning.checkStatus();
      if (!status.ble.supported || !status.ble.allowed || !status.ble.poweredOn) {
        throw new Error('Turn on Bluetooth and allow access for Zmartify HVAC.');
      }
      const expectedName = `ZMART_${identity.mac.replace(/:/g, '').slice(-6)}`;
      if (generation !== viewGeneration.current) return;
      const result = await EspProvisioning.searchESPDevices({
        devicePrefix: 'ZMART_',
        transport: ESPTransport.ble,
        security: ESPSecurity.secure,
      });
      if (generation !== viewGeneration.current) return;
      const device = result.devices?.find((candidate) => candidate.name.toUpperCase() === expectedName);
      if (!device) throw new Error(`${expectedName} was not found. Make sure the controller is powered on and in Bluetooth setup mode, then try again.`);
      pendingDevice = device.name;
      setProgressMessage('Connecting over Bluetooth...');
      const connection = await EspProvisioning.connect({ deviceName: device.name, proofOfPossession: pairingCode });
      if (generation !== viewGeneration.current) return;
      if (!connection.connected) throw new Error('Could not authenticate the controller. Check the pairing code.');
      const session = { deviceName: device.name, abort: new AbortController() };
      bleSessionRef.current = session;
      setConnectedDevice(device.name);
      pendingDevice = '';
      await scanWifi(session);
    } catch (e) {
      if (generation === viewGeneration.current) setError(parseApiError(e));
    } finally {
      if (pendingDevice) await disconnectBleDevice(pendingDevice);
      setLoading(false);
      setProgressMessage('');
    }
  };

  const stage = async () => {
    try {
      setLoading(true);
      setError('');
      const identity = validateForm();
      const result = await deviceApi.stageBootstrap({
        device_id: identity.deviceId,
        claim_token: claimToken,
        domain_id: domainId!,
        site_id: siteId!,
        display_name: displayName.trim(),
        mac: identity.mac || undefined,
        product_type: inferControllerProductType(identity.deviceId),
      });
      saveStagedFlow(identity, result);
      history.push('/app/onboarding/complete');
    } catch (e) {
      setError(parseApiError(e));
    } finally {
      setLoading(false);
    }
  };

  const provision = async () => {
    const session = bleSessionRef.current;
    if (!session || !wifiSsid) {
      setError('Connect the controller and select a Wi-Fi network first.');
      return;
    }
    const { deviceName } = session;
    if (new TextEncoder().encode(wifiSsid).length > 32) {
      setError('The Wi-Fi network name is too long.');
      return;
    }
    const generation = viewGeneration.current;
    let wifiConnected = false;
    try {
      setLoading(true);
      setError('');
      const identity = validateForm();
      setProgressMessage('Staging controller with Zmartify...');
      const result = await deviceApi.stageBootstrap({
        device_id: identity.deviceId,
        claim_token: claimToken,
        domain_id: domainId!,
        site_id: siteId!,
        display_name: displayName.trim(),
        mac: identity.mac || undefined,
        product_type: inferControllerProductType(identity.deviceId),
      });
      if (bleSessionRef.current !== session) return;
      saveStagedFlow(identity, result);
      setProgressMessage('Sending claim over Bluetooth...');
      const customData = await whileBleConnected(session, () => EspProvisioning.sendCustomDataString({
        deviceName,
        path: 'zmartify-claim',
        dataString: claimToken,
      }));
      if (bleSessionRef.current !== session) return;
      if (!customData.success || customData.returnString?.replace(/\0/g, '') !== 'SUCCESS') {
        throw new Error('The controller rejected the onboarding claim.');
      }
      setProgressMessage('Connecting controller to Wi-Fi...');
      const provisioned = await whileBleConnected(session, () => EspProvisioning.provision({
        deviceName,
        ssid: wifiSsid,
        passPhrase: wifiPassword,
      }));
      if (!provisioned.success) {
        throw new Error(`The controller could not connect to "${wifiSsid}". Check the Wi-Fi password and try again.`);
      }
      wifiConnected = true;
    } catch (e) {
      if (generation === viewGeneration.current && bleSessionRef.current === session) {
        setError(`${parseApiError(e)} Connect the controller again to retry.`);
      }
    } finally {
      if (bleSessionRef.current === session) await closeBleSession();
      setLoading(false);
      setProgressMessage('');
    }
    if (wifiConnected && generation === viewGeneration.current) {
      setError('');
      history.push('/app/onboarding/complete');
    }
  };

  return (
    <IonPage>
      <AppHeader title="Onboarding" subtitle="Connect Zmartify controller" />
      <IonContent className="ion-padding">
        <IonLoading isOpen={loading} message={progressMessage || 'Preparing...'} />
        <IonAlert
          isOpen={Boolean(error)}
          header="Onboarding failed"
          message={error}
          buttons={['OK']}
          onDidDismiss={() => setError('')}
        />
        <div className="space-y-4 pb-20 lg:pb-8">
          <section className="rounded-2xl app-surface p-4 shadow-soft border border-slate-100">
            <p className="text-sm text-muted">Step 1 of 2</p>
            <h2 className="text-lg font-semibold mt-1">Prepare controller</h2>
            <p className="text-sm text-muted mt-2">Scan the controller label and connect it directly to the local Wi-Fi network.</p>
            {nativePlatform ? (
              <IonButton className="mt-3" expand="block" fill="outline" onClick={() => void scanFactoryLabel()} disabled={loading || Boolean(connectedDevice)}>
                <IonIcon slot="start" icon={qrCodeOutline} />
                Scan controller label
              </IonButton>
            ) : null}
            <IonItem className="mt-3">
              <IonLabel position="stacked">Controller MAC or device ID</IonLabel>
              <IonInput
                value={controllerIdentity}
                disabled={loading || Boolean(connectedDevice)}
                onIonChange={(e) => setControllerIdentity(e.detail.value || '')}
                placeholder="AA:BB:CC:DD:EE:FF"
              />
            </IonItem>
            <IonItem>
              <IonLabel position="stacked">{nativePlatform ? 'Pairing code' : 'Claim code'}</IonLabel>
              <IonInput
                maxlength={19}
                value={nativePlatform ? pairingCode : claimToken}
                onIonChange={(e) => nativePlatform
                  ? setPairingCode(formatPairingCodeInput(e.detail.value || ''))
                  : undefined}
                readonly={!nativePlatform}
                disabled={loading || Boolean(connectedDevice)}
              />
            </IonItem>
            {!nativePlatform ? (
              <p className="text-sm text-muted mt-2">
                {activeClaimToken(flow)
                  ? `Staged code valid until ${new Date(flow.expiresAt!).toLocaleTimeString()}. Staging again keeps this code.`
                  : 'Stage the controller, then run ESPTouch with this code within 10 minutes.'}
              </p>
            ) : null}
            <IonItem>
              <IonLabel position="stacked">Display name</IonLabel>
              <IonInput value={displayName} onIonChange={(e) => setDisplayName(e.detail.value || '')} />
            </IonItem>
            <IonItem>
              <IonLabel position="stacked">Domain</IonLabel>
              <IonSelect value={domainId} onIonChange={(e) => setDomainId(Number(e.detail.value))}>
                {domains.map((domain) => <IonSelectOption key={domain.id} value={domain.id}>{domain.name}</IonSelectOption>)}
              </IonSelect>
            </IonItem>
            <IonItem>
              <IonLabel position="stacked">Site</IonLabel>
              <IonSelect value={siteId} onIonChange={(e) => setSiteId(Number(e.detail.value))}>
                {sites.map((site) => <IonSelectOption key={site.id} value={site.id}>{site.name}</IonSelectOption>)}
              </IonSelect>
            </IonItem>
            {nativePlatform && !connectedDevice ? (
              <IonButton className="mt-4" expand="block" onClick={() => void connectBle()} disabled={loading}>
                <IonIcon slot="start" icon={bluetoothOutline} />
                Connect controller
              </IonButton>
            ) : null}
            {nativePlatform && connectedDevice ? (
              <>
                <p className="text-sm mt-3">Bluetooth connected: {connectedDevice}</p>
                {scanMessage ? <p className="text-sm text-muted" role="status">{scanMessage}</p> : null}
                <div className="flex flex-wrap gap-2">
                  <IonButton fill="outline" onClick={() => void rescanWifi()} disabled={loading}>Scan Wi-Fi again</IonButton>
                  <IonButton fill="outline" onClick={() => void disconnectBle()} disabled={loading}>Disconnect Bluetooth</IonButton>
                </div>
                {networks.length ? (
                  <IonItem className="mt-3">
                    <IonLabel position="stacked">Wi-Fi network</IonLabel>
                    <IonSelect value={wifiSsid} onIonChange={(e) => {
                      setWifiSsid(String(e.detail.value || ''));
                      setWifiPassword('');
                    }}>
                      {networks.map((network) => <IonSelectOption key={network.ssid} value={network.ssid}>{network.ssid}</IonSelectOption>)}
                    </IonSelect>
                  </IonItem>
                ) : (
                  <IonItem className="mt-3">
                    <IonLabel position="stacked">Wi-Fi network name</IonLabel>
                    <IonInput value={wifiSsid} onIonChange={(e) => setWifiSsid(e.detail.value || '')} />
                  </IonItem>
                )}
                <IonItem>
                  <IonLabel position="stacked">Wi-Fi password</IonLabel>
                  <IonInput type="password" value={wifiPassword} onIonChange={(e) => setWifiPassword(e.detail.value || '')}>
                    <IonInputPasswordToggle slot="end" />
                  </IonInput>
                </IonItem>
                <IonButton className="mt-4" expand="block" onClick={() => void provision()} disabled={loading || !wifiSsid}>
                  Connect to Wi-Fi
                </IonButton>
              </>
            ) : null}
            {!nativePlatform ? (
              <IonButton className="mt-4" expand="block" onClick={() => void stage()} disabled={loading}>
                Stage for ESPTouch
              </IonButton>
            ) : null}
            <IonButton className="mt-2" expand="block" fill="outline" href="/app/firmware/index.html" target="_blank">
              USB recovery
            </IonButton>
          </section>
        </div>
      </IonContent>
    </IonPage>
  );
}
