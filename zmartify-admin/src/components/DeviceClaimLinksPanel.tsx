import { useEffect, useState } from 'react';
import { IonButton, IonInput, IonItem, IonLabel } from '@ionic/react';
import { SiteDeviceQuota, deviceClaimLinksApi } from '../api/deviceClaimLinks';

type DeviceClaimLinksPanelProps = {
  siteId: number;
  isAdministrator: boolean;
};

export function DeviceClaimLinksPanel({ siteId, isAdministrator }: DeviceClaimLinksPanelProps) {
  const [quota, setQuota] = useState<SiteDeviceQuota | null>(null);
  const [quotaInput, setQuotaInput] = useState('');
  const [recipientEmail, setRecipientEmail] = useState('');
  const [maxDevices, setMaxDevices] = useState('1');
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const load = async () => {
    try {
      const result = await deviceClaimLinksApi.quota(siteId);
      setQuota(result);
      setQuotaInput(String(result.max_devices));
      setError('');
    } catch (loadError) {
      setQuota(null);
      setError(loadError instanceof Error ? loadError.message : String(loadError));
    }
  };

  useEffect(() => {
    setMessage('');
    void load();
  }, [siteId]);

  const saveQuota = async () => {
    const value = Number(quotaInput);
    if (!Number.isInteger(value) || value < 0) {
      setError('Quota must be a whole number of 0 or more.');
      return;
    }
    try {
      setBusy(true);
      setQuota(await deviceClaimLinksApi.setQuota(siteId, value));
      setError('');
      setMessage('Controller quota saved.');
    } catch (saveError) {
      setError(saveError instanceof Error ? saveError.message : String(saveError));
    } finally {
      setBusy(false);
    }
  };

  const sendLink = async () => {
    const seats = Number(maxDevices);
    try {
      setBusy(true);
      const link = await deviceClaimLinksApi.createLink(siteId, recipientEmail.trim(), seats);
      setRecipientEmail('');
      setMaxDevices('1');
      setError('');
      setMessage(`Link sent to ${link.recipient_email}. It expires ${new Date(link.expires_at).toLocaleString()}.`);
      await load();
    } catch (sendError) {
      setError(sendError instanceof Error ? sendError.message : String(sendError));
    } finally {
      setBusy(false);
    }
  };

  return (
    <section className="rounded-2xl app-surface p-4 shadow-soft border border-slate-100">
      <h2 className="text-lg font-semibold">Add controller</h2>
      {quota ? (
        <p className="text-sm text-muted">
          {quota.device_count} of {quota.max_devices} controllers in use
          {quota.reserved_slots > 0 ? `, ${quota.reserved_slots} reserved by open links` : ''}
          {quota.max_devices > 0 ? `, ${quota.available_slots} available` : ', self-service is off for this site'}
        </p>
      ) : null}
      {error ? <p className="text-sm text-rose-600">{error}</p> : null}
      {message ? <p className="text-sm text-emerald-700">{message}</p> : null}

      {isAdministrator ? (
        <>
          <IonItem>
            <IonLabel position="stacked">Controller quota for this site</IonLabel>
            <IonInput type="number" min="0" value={quotaInput} onIonChange={(event) => setQuotaInput(event.detail.value || '')} />
          </IonItem>
          <IonButton className="ion-margin-top" onClick={() => void saveQuota()} disabled={busy}>Save quota</IonButton>
        </>
      ) : null}

      {quota && quota.available_slots > 0 ? (
        <>
          <p className="text-sm text-muted mt-4">Send a one-time link so the site owner can claim a controller they have flashed themselves.</p>
          <IonItem>
            <IonLabel position="stacked">Recipient email</IonLabel>
            <IonInput type="email" placeholder="name@example.com" value={recipientEmail} onIonChange={(event) => setRecipientEmail(event.detail.value || '')} />
          </IonItem>
          <IonItem>
            <IonLabel position="stacked">Controllers this link may add</IonLabel>
            <IonInput type="number" min="1" max={String(quota.available_slots)} value={maxDevices} onIonChange={(event) => setMaxDevices(event.detail.value || '')} />
          </IonItem>
          <IonButton className="ion-margin-top" onClick={() => void sendLink()} disabled={busy || !recipientEmail.trim()}>Send link</IonButton>
        </>
      ) : null}
    </section>
  );
}
