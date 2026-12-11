import { useState } from 'react';
import { IonButton } from '@ionic/react';
import { deviceApi } from '../api/devices';
import { parseApiError } from '../utils/apiError';
import { isNiimbotPrintSupported, niimbotControllerName, printNiimbotFactoryLabel } from '../utils/niimbotPrint';

interface NiimbotLabelButtonProps {
  deviceId: string;
  deviceType?: string;
}

export function NiimbotLabelButton({ deviceId, deviceType }: NiimbotLabelButtonProps) {
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState('');
  const [error, setError] = useState('');

  if (!isNiimbotPrintSupported()) return null;

  const print = async () => {
    try {
      setBusy(true);
      setError('');
      const label = await deviceApi.getFactoryLabel(deviceId);
      await printNiimbotFactoryLabel(
        { qrUrl: label.qr_url, controllerName: niimbotControllerName(deviceId, deviceType), mac: label.mac },
        setStatus,
      );
    } catch (errorValue) {
      setStatus('');
      setError(parseApiError(errorValue));
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <IonButton size="small" fill="outline" disabled={busy} onClick={() => void print()}>
        Print label til Niimbot
      </IonButton>
      {status ? <p className="text-sm text-muted">{status}</p> : null}
      {error ? <p className="text-sm">{error}</p> : null}
    </>
  );
}
