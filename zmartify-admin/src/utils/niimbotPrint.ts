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
const TEXT_X_PX = QR_SIZE_PX + QR_MARGIN_PX * 2;
const TITLE_FONT = 'bold 30px sans-serif';
const MAC_FONT = '18px sans-serif';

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

/**
 * Prints a controller label (QR code, name and MAC) to a Bluetooth-connected Niimbot printer.
 * Web Bluetooth only: the browser shows a device picker, so this must run from a click handler.
 */
export const printNiimbotFactoryLabel = async (
  label: NiimbotFactoryLabel,
  onStatus: (message: string) => void,
): Promise<void> => {
  const client = new NiimbotBluetoothClient();
  try {
    onStatus('Vælg printeren i Bluetooth-dialogen');
    await client.connect();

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
