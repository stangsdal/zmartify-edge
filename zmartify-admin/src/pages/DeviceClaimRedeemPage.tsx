import { useState } from 'react';
import { useLocation } from 'react-router-dom';
import { IonButton, IonContent, IonInput, IonItem, IonLabel, IonLoading, IonPage } from '@ionic/react';
import { AppHeader } from '../components/AppHeader';
import { deviceClaimLinksApi } from '../api/deviceClaimLinks';

export function DeviceClaimRedeemPage() {
  const location = useLocation();
  const token = (new URLSearchParams(location.search).get('device_claim_token') || '').trim();
  const [baseUrl, setBaseUrl] = useState('http://192.168.1.');
  const [claimCode, setClaimCode] = useState('');
  const [displayName, setDisplayName] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [claimedDeviceId, setClaimedDeviceId] = useState('');

  const submit = async () => {
    try {
      setBusy(true);
      setError('');
      const device = await deviceClaimLinksApi.redeem({
        token,
        base_url: baseUrl.trim(),
        claim_token: claimCode.trim(),
        display_name: displayName.trim() || undefined,
      });
      setClaimedDeviceId(device.device.device_id);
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
          {claimedDeviceId ? (
            <section className="rounded-2xl app-surface p-4 shadow-soft border border-slate-100">
              <p className="font-semibold">Controller added</p>
              <p className="text-sm text-muted">Device ID: {claimedDeviceId}</p>
              <p className="text-sm text-muted">It may take a minute to come online.</p>
            </section>
          ) : token ? (
            <section className="rounded-2xl app-surface p-4 shadow-soft border border-slate-100">
              <p className="text-sm text-muted">Enter the controller's address on your network and the claim code printed on its label.</p>
              {error ? <p className="text-sm text-rose-600">{error}</p> : null}
              <IonItem>
                <IonLabel position="stacked">Controller address</IonLabel>
                <IonInput value={baseUrl} placeholder="http://192.168.1.32" onIonChange={(event) => setBaseUrl(event.detail.value || '')} />
              </IonItem>
              <IonItem>
                <IonLabel position="stacked">Claim code</IonLabel>
                <IonInput value={claimCode} inputmode="numeric" onIonChange={(event) => setClaimCode(event.detail.value || '')} />
              </IonItem>
              <IonItem>
                <IonLabel position="stacked">Name (optional)</IonLabel>
                <IonInput value={displayName} onIonChange={(event) => setDisplayName(event.detail.value || '')} />
              </IonItem>
              <IonButton className="ion-margin-top" onClick={() => void submit()} disabled={busy || !baseUrl.trim() || !claimCode.trim()}>Add controller</IonButton>
            </section>
          ) : null}
        </div>
      </IonContent>
    </IonPage>
  );
}
