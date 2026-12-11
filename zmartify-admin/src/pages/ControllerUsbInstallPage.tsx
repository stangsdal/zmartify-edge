import { useState } from 'react';
import { useHistory, useLocation, useParams } from 'react-router-dom';
import { IonButton, IonContent, IonPage, IonSelect, IonSelectOption } from '@ionic/react';
import { ESPLoader, Transport } from 'esptool-js';
import { AppHeader } from '../components/AppHeader';
import { deviceApi } from '../api/devices';
import type { FactoryNvsExport } from '../types/api';
import {
  arrayBufferToBinaryString,
  base64ToBinaryString,
  classifyBootLog,
  type FirmwareFamily,
  type FirmwareReleaseEntry,
  firmwareFamilyFromDeviceId,
  latestRecoveryRelease,
  macAddressesMatch,
  readBootLog,
  resetDeviceToRun,
  sha256Hex,
} from '../utils/usbInstall';

const FACTORY_NVS_ADDRESS = 0x9000;
const RECOVERY_ADDRESS = 0x0;
const FLASH_BAUDRATE = 115200;
const ROM_BAUDRATE = 115200;
const BOOT_CHECK_MS = 5000;

async function loadRecoveryImage(family: FirmwareFamily): Promise<{ data: string; sha256: string; version: string }> {
  const releasesResponse = await fetch(`${import.meta.env.BASE_URL}firmware/${family}/releases.json`, { cache: 'no-store' });
  if (!releasesResponse.ok) {
    throw new Error('Kunne ikke hente firmware-listen.');
  }
  const releases = (await releasesResponse.json()) as { releases: FirmwareReleaseEntry[] };
  const release = latestRecoveryRelease(releases.releases);
  const imageResponse = await fetch(`${import.meta.env.BASE_URL}firmware/${family}/${release.recovery.path}`, { cache: 'no-store' });
  if (!imageResponse.ok) {
    throw new Error(`Kunne ikke hente recovery-firmware ${release.version}.`);
  }
  const data = arrayBufferToBinaryString(await imageResponse.arrayBuffer());
  const digest = await sha256Hex(data);
  if (digest !== release.recovery.sha256) {
    throw new Error('Recovery-firmware fejlede checksum-kontrollen. Installationen er afbrudt.');
  }
  return { data, sha256: digest, version: release.version };
}

async function verifyFactoryNvs(nvs: FactoryNvsExport): Promise<string> {
  const data = base64ToBinaryString(nvs.nvs_base64);
  if (data.length !== nvs.size || (await sha256Hex(data)) !== nvs.sha256) {
    throw new Error('Label-data fra serveren fejlede checksum-kontrollen.');
  }
  return data;
}

export function ControllerUsbInstallPage() {
  const { id } = useParams<{ id: string }>();
  const history = useHistory();
  const location = useLocation();
  const deviceId = decodeURIComponent(id);
  const isNewController = deviceId === 'new';
  const [family, setFamily] = useState<FirmwareFamily>(() => (new URLSearchParams(location.search).get('family') === 'nilan' ? 'nilan' : 'ahc9000'));
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState('');
  const [error, setError] = useState('');
  const [progress, setProgress] = useState<number | null>(null);

  const install = async () => {
    const installFamily = isNewController ? family : firmwareFamilyFromDeviceId(deviceId);
    setBusy(true);
    setError('');
    setProgress(null);
    let transport: Transport | null = null;
    try {
      if (!('serial' in navigator)) {
        throw new Error('Browseren understøtter ikke USB-installation. Brug Chrome eller Edge på en computer.');
      }
      // Must run directly from the click, before any await, so the browser port picker opens.
      const port = await navigator.serial.requestPort();
      setStatus(isNewController ? 'Henter recovery-firmware...' : 'Henter label-data og recovery-firmware...');
      const existingNvs = isNewController ? null : await deviceApi.getFactoryNvs(deviceId);
      const existingNvsData = existingNvs ? await verifyFactoryNvs(existingNvs) : null;
      const recovery = await loadRecoveryImage(installFamily);

      transport = new Transport(port);
      const loader = new ESPLoader({ transport, baudrate: FLASH_BAUDRATE, romBaudrate: ROM_BAUDRATE });
      setStatus('Forbinder til controlleren...');
      const chip = await loader.main();
      if (!chip.includes('ESP32-S3')) {
        throw new Error(`Forkert chip (${chip}). Vælg controllerens USB-port.`);
      }

      const mac = await loader.chip.readMac(loader);
      let nvs: FactoryNvsExport;
      let nvsData: string;
      if (existingNvs && existingNvsData) {
        if (!macAddressesMatch(mac, existingNvs.mac)) {
          throw new Error(`MAC-adressen på porten (${mac}) matcher ikke controlleren (${existingNvs.mac}). Installationen er afbrudt.`);
        }
        nvs = existingNvs;
        nvsData = existingNvsData;
      } else {
        setStatus('Registrerer controlleren på serveren...');
        nvs = await deviceApi.provisionFactoryDevice(mac, installFamily);
        nvsData = await verifyFactoryNvs(nvs);
        if (!macAddressesMatch(mac, nvs.mac)) {
          throw new Error(`MAC-adressen på porten (${mac}) matcher ikke serverens registrering (${nvs.mac}). Installationen er afbrudt.`);
        }
      }

      setStatus('Installerer recovery-firmware og label-data. Hold USB-kablet tilsluttet.');
      await loader.writeFlash({
        fileArray: [
          { data: recovery.data, address: RECOVERY_ADDRESS },
          { data: nvsData, address: FACTORY_NVS_ADDRESS },
        ],
        flashSize: 'keep',
        flashMode: 'keep',
        flashFreq: 'keep',
        eraseAll: false,
        compress: true,
        reportProgress: (_fileIndex, written, total) => setProgress(Math.round((written / total) * 100)),
      });

      setStatus('Starter controlleren igen...');
      await resetDeviceToRun(transport, loader);
      setStatus('Verificerer opstart...');
      const bootCheck = classifyBootLog(await readBootLog(transport, BOOT_CHECK_MS));
      if (bootCheck === 'download') {
        throw new Error('Controlleren startede i download-mode i stedet for firmwaren. Tag USB-kablet ud, tilslut det igen og kør installationen igen.');
      }
      if (bootCheck === 'silent') {
        throw new Error('Controlleren svarede ikke efter genstart. Label-data er skrevet, men opstarten er ikke bekræftet. Tag USB-kablet ud, tilslut det igen og kør installationen igen.');
      }
      try {
        await deviceApi.markFactoryLabelInstalled(nvs.device_id, nvs.sha256, recovery.version);
      } catch (recordError) {
        const reason = recordError instanceof Error ? recordError.message : String(recordError);
        throw new Error(`Label-data er skrevet til controlleren, men kunne ikke registreres på serveren: ${reason}`);
      }
      setStatus('Installation færdig. Controlleren er startet og opstart er bekræftet. Onboarding er nu klar.');
    } catch (errorValue) {
      const message = errorValue instanceof Error ? errorValue.message : String(errorValue);
      setError(message);
      setStatus('');
    } finally {
      if (transport) {
        await transport.disconnect().catch(() => undefined);
      }
      setBusy(false);
    }
  };

  return (
    <IonPage>
      <AppHeader
        title={isNewController ? 'Add controller' : 'USB installation'}
        subtitle={isNewController ? 'Register a new controller and install its label code over USB' : deviceId}
      />
      <IonContent className="ion-padding">
        <div className="controllers-workspace">
          <section className="controller-setup-primary">
            <p className="controller-eyebrow">{isNewController ? 'Ny controller' : 'Recovery'}</p>
            <h2>{isNewController ? 'Install a new controller' : deviceId}</h2>
            <p className="controller-muted">
              {isNewController
                ? 'Læser controllerens MAC-adresse, registrerer den og installerer recovery-firmware med label-kode i ét forløb.'
                : 'Installerer den seneste recovery-firmware og controllerens label-kode i ét forløb.'}
              {' '}Alle lokale data på controlleren (Wi-Fi og onboarding) slettes.
            </p>
            {isNewController && (
              <IonSelect
                label="Controllertype"
                labelPlacement="stacked"
                fill="outline"
                interface="popover"
                value={family}
                disabled={busy}
                onIonChange={(event) => setFamily(String(event.detail.value) as FirmwareFamily)}
              >
                <IonSelectOption value="ahc9000">AHC9000 (gulvvarme)</IonSelectOption>
                <IonSelectOption value="nilan">NILAN (ventilation)</IonSelectOption>
              </IonSelect>
            )}
            <p className="controller-muted">Tilslut controlleren direkte via USB-C, og afbryd den eksterne strøm først.</p>
            <div className="controller-actions">
              <IonButton color="danger" disabled={busy} onClick={() => { void install(); }}>
                {busy ? 'Installerer...' : 'Start USB-installation'}
              </IonButton>
              <IonButton fill="outline" disabled={busy} onClick={() => history.push('/app/more/controllers')}>
                Færdig – tilbage til controllere
              </IonButton>
            </div>
            {progress !== null && <p className="controller-muted">Skriver: {progress}%</p>}
            {status && <p className="controller-message controller-message--success">{status}</p>}
            {error && <p className="controller-message controller-message--error">{error}</p>}
          </section>
        </div>
      </IonContent>
    </IonPage>
  );
}
