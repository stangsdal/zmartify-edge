import QRCode from 'qrcode';
import {
  ImageEncoder,
  LabelType,
  NiimbotBluetoothClient,
  PageColorType,
  type PrintOptions,
  type PrintTaskName,
} from '@mmote/niimbluelib';

// D1 is not in niimbluelib's model list yet. Fall back to the D110 protocol, the closest known family.
const FALLBACK_PRINT_TASK: PrintTaskName = 'D110';
// 40 x 12 mm at 203 dpi. The canvas is label-length wide and printhead-height tall; the encoder rotates it for printDirection "left".
const LABEL_WIDTH_PX = 320;
const LABEL_HEIGHT_PX = 96;
const QR_SIZE_PX = 88;
const QR_MARGIN_PX = 4;
const QR_TEXT_GAP_PX = 12;
const TEXT_X_PX = QR_MARGIN_PX + QR_SIZE_PX + QR_TEXT_GAP_PX;
const TITLE_FONT = 'bold 30px sans-serif';
const MAC_FONT = '20px sans-serif';

export const isNiimbotPrintSupported = (): boolean =>
  typeof navigator !== 'undefined' && 'bluetooth' in navigator;

export const niimbotControllerName = (deviceId: string, deviceType?: string): string => {
  const haystack = `${deviceType ?? ''} ${deviceId}`.toLowerCase();
  if (haystack.includes('nilan')) return 'NILAN';
  if (haystack.includes('ahc')) return 'AHC9000';
  return deviceId;
};

export interface NiimbotFactoryLabel {
  qrUrl: string;
  controllerName: string;
  mac: string;
}

const renderLabelCanvas = async ({ qrUrl, controllerName, mac }: NiimbotFactoryLabel): Promise<HTMLCanvasElement> => {
  const qrCanvas = document.createElement('canvas');
  await QRCode.toCanvas(qrCanvas, qrUrl, {
    width: QR_SIZE_PX,
    margin: 0,
    errorCorrectionLevel: 'L',
  });

  const canvas = document.createElement('canvas');
  canvas.width = LABEL_WIDTH_PX;
  canvas.height = LABEL_HEIGHT_PX;
  const context = canvas.getContext('2d');
  if (!context) {
    throw new Error('Canvas er ikke tilgængeligt i denne browser');
  }
  context.fillStyle = '#ffffff';
  context.fillRect(0, 0, canvas.width, canvas.height);
  context.drawImage(qrCanvas, QR_MARGIN_PX, QR_MARGIN_PX);

  context.fillStyle = '#000000';
  context.textBaseline = 'alphabetic';
  context.font = TITLE_FONT;
  context.fillText(controllerName, TEXT_X_PX, 42, LABEL_WIDTH_PX - TEXT_X_PX - QR_MARGIN_PX);
  context.font = MAC_FONT;
  context.fillText(mac, TEXT_X_PX, 78, LABEL_WIDTH_PX - TEXT_X_PX - QR_MARGIN_PX);
  return canvas;
};

const findAuthorizedNiimbotDevice = async (): Promise<BluetoothDevice | undefined> => {
  const bluetooth = (navigator as Navigator & { bluetooth?: { getDevices?: () => Promise<BluetoothDevice[]> } })
    .bluetooth;
  if (!bluetooth?.getDevices) return undefined;
  const devices = await bluetooth.getDevices();
  return devices.find((device) => /^D11/i.test(device.name ?? ''));
};

// Kept for the page session so later prints skip the picker. Chrome on macOS does not expose getDevices().
let rememberedNiimbotDevice: BluetoothDevice | undefined;

const NIIMBOT_SERVICE_UUID = 'e7810a71-73ae-499d-8c15-faa9aef0c3f2';

const requestNiimbotDevice = (): Promise<BluetoothDevice> =>
  navigator.bluetooth.requestDevice({
    filters: [{ namePrefix: 'D' }],
    optionalServices: [NIIMBOT_SERVICE_UUID],
  });

/**
 * Prints a controller label (QR code, name and MAC) to a Bluetooth-connected Niimbot printer.
 * Reuses the printer from earlier in this page session, or a browser-authorized D11/D110, before showing the picker.
 * Web Bluetooth only: the picker requires a user gesture, so this must run from a click handler.
 */
export const printNiimbotFactoryLabel = async (
  label: NiimbotFactoryLabel,
  onStatus: (message: string) => void,
): Promise<void> => {
  const client = new NiimbotBluetoothClient();
  try {
    let device = rememberedNiimbotDevice ?? (await findAuthorizedNiimbotDevice());
    if (device) {
      onStatus(`Bruger tidligere godkendt printer (${device.name})...`);
      try {
        await client.connect({ authorizedDevice: device });
      } catch {
        rememberedNiimbotDevice = undefined;
        device = undefined;
      }
    }
    if (!device) {
      onStatus('Vælg printeren i Bluetooth-dialogen');
      device = await requestNiimbotDevice();
      await client.connect({ authorizedDevice: device });
    }
    rememberedNiimbotDevice = device;

    const detectedTask = client.getPrintTaskType();
    const printTaskName = detectedTask ?? FALLBACK_PRINT_TASK;
    const meta = client.getModelMetadata();
    const modelName = meta?.model ?? `modelId ${client.getPrinterInfo().modelId ?? 'ukendt'}`;
    onStatus(
      detectedTask
        ? `Printer fundet (${modelName}), printer...`
        : `Printer fundet (${modelName}) uden kendt protokol, prøver ${FALLBACK_PRINT_TASK}...`,
    );

    const options: Partial<PrintOptions> = {
      totalPages: 1,
      density: 3,
      labelType: LabelType.WithGaps,
      pageColor: PageColorType.SingleColor,
      statusPollIntervalMs: 100,
      statusTimeoutMs: 8_000,
    };
    const printTask = client.protocol.newPrintTask(printTaskName, options);

    try {
      const canvas = await renderLabelCanvas(label);
      const encoded = ImageEncoder.encodeCanvas(canvas, PageColorType.SingleColor, meta?.printDirection ?? 'top');
      await printTask.printInit();
      await printTask.printPage(encoded, 1);
      await printTask.waitForPageFinished();
      await printTask.waitForFinished();
      onStatus('Label printet');
    } finally {
      await client.protocol.printEnd();
    }
  } finally {
    await client.disconnect();
  }
};
