import { useState } from 'react';
import { useLocation } from 'react-router-dom';
import { Capacitor, CapacitorHttp } from '@capacitor/core';
import { IonButton, IonContent, IonInput, IonItem, IonLabel, IonLoading, IonPage } from '@ionic/react';
import { AppHeader } from '../components/AppHeader';
import { deviceClaimLinksApi } from '../api/deviceClaimLinks';

const CLAIMED_STATES = new Set(['claimed', 'mqtt_configured', 'online']);

function normalizeBaseUrl(value: string): string {
  const trimmed = value.trim().replace(/\/+$/, '');
  return /^https?:\/\//i.test(trimmed) ? trimmed : `http://${trimmed}`;
}

// The controller has no CORS headers, so the request must go through the native HTTP layer.
async function controllerRequest(method: 'GET' | 'POST', baseUrl: string, path: string, data?: unknown): Promise<any> {
  const options = { url: `${baseUrl}${path}`, headers: { 'Content-Type': 'application/json' }, connectTimeout: 10000, readTimeout: 15000, data };
  const response = method === 'GET' ? await CapacitorHttp.get(options) : await CapacitorHttp.post(options);
  if (response.status >= 400) {
    throw new Error(`Controller ${path} failed (HTTP ${response.status})`);
  }
  return typeof response.data === 'string' ? JSON.parse(response.data) : response.data;
}

async function waitForClaimed(baseUrl: string): Promise<string> {
  let state = '';
  for (let attempt = 0; attempt < 10; attempt += 1) {
    const status = await controllerRequest('GET', baseUrl, '/onboarding/status');
    state = String(status.state || '');
    if (CLAIMED_STATES.has(state)) return state;
    await new Promise((resolve) => setTimeout(resolve, 2000));
  }
  throw new Error(`Controller did not confirm the claim (state: ${state || 'unknown'})`);
}

export function DeviceClaimRedeemPage() {
  const location = useLocation();
  const token = (new URLSearchParams(location.search).get('device_claim_token') || '').trim();
  const isNative = Capacitor.isNativePlatform();
  const [baseUrl, setBaseUrl] = useState('http://192.168.1.');
  const [displayName, setDisplayName] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [claimedDeviceId, setClaimedDeviceId] = useState('');

  const submit = async () => {
    const base = normalizeBaseUrl(baseUrl);
    try {
      setBusy(true);
      setError('');
      const identity = await controllerRequest('GET', base, '/identity');
      const claim = await controllerRequest('GET', base, '/claim-token');
      const prepared = await deviceClaimLinksApi.prepare({
        token,
        device_id: identity.device_id,
        base_url: base,
        mac: identity.mac,
        firmware_version: identity.firmware_version,
        product_type: identity.product_type || 'hvac',
        claim_token: claim.claim_token,
        display_name: displayName.trim() || undefined,
      });
      await controllerRequest('POST', base, '/onboarding/configure', prepared.push_payload);
      await waitForClaimed(base);
      const confirmed = await deviceClaimLinksApi.confirm(token, prepared.device.device_id);
      setClaimedDeviceId(confirmed.device_id);
    } catch (redeemError) {
      setError(redeemError instanceof Error ? redeemError.message : String(redeemError));
    } finally {
      setBusy(false);
    }
  };

  return (
    <IonPage>
      <AppHeader title="Add controller" subtitle="Claim a controller you have flashed yourself" />
      <IonContent className="ion-padding">
        <IonLoading isOpen={busy} message="Adding controller..." />
        <div className="space-y-4 pb-20 lg:pb-8">
          {!token ? <p className="text-sm text-rose-600">This link is missing its claim token. Open the link from your invitation email again.</p> : null}
          {!isNative ? <p className="text-sm text-rose-600">Controllers are added from the Zmartify iPhone app on the same network as the controller. Open this link on your iPhone.</p> : null}
          {claimedDeviceId ? (
            <section className="rounded-2xl app-surface p-4 shadow-soft border border-slate-100">
              <p className="font-semibold">Controller added</p>
              <p className="text-sm text-muted">Device ID: {claimedDeviceId}</p>
              <p className="text-sm text-muted">It may take a minute to come online.</p>
            </section>
          ) : token && isNative ? (
            <section className="rounded-2xl app-surface p-4 shadow-soft border border-slate-100">
              <p className="text-sm text-muted">Connect to the controller on your Wi-Fi, then add it to your site.</p>
              {error ? <p className="text-sm text-rose-600">{error}</p> : null}
              <IonItem>
                <IonLabel position="stacked">Controller address</IonLabel>
                <IonInput value={baseUrl} placeholder="http://192.168.1.32" onIonChange={(event) => setBaseUrl(event.detail.value || '')} />
              </IonItem>
              <IonItem>
                <IonLabel position="stacked">Name (optional)</IonLabel>
                <IonInput value={displayName} onIonChange={(event) => setDisplayName(event.detail.value || '')} />
              </IonItem>
              <IonButton className="ion-margin-top" onClick={() => void submit()} disabled={busy || !baseUrl.trim()}>Add controller</IonButton>
            </section>
          ) : null}
        </div>
      </IonContent>
    </IonPage>
  );
}
