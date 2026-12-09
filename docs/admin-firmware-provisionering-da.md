# Firmware-provisionering af Zmartify-controllere (admin-manual)

Denne manual er til administratorer. Den beskriver, hvordan controllere får identitet, firmware og onboarding-oplysninger, før en app-bruger tilslutter dem til kundens Wi-Fi. Den gælder både AHC9000- og NILAN-controllere, som deler samme onboarding- og OTA-kode. Forskelle er markeret med **NILAN:**. App-brugerens trin står i [onboarding-app-bruger-da.md](onboarding-app-bruger-da.md).

Controlleren forbinder selv udgående til Zmartify. Der kræves ingen indgående firewallregel, lokal controller-URL eller forbindelse mellem Zmartify Edge og kundens LAN.

## Forudsætninger

- Global administrator for fabriksdata og labels. Site owner eller administrator for onboarding på den valgte installation.
- Adgang til `https://app.zmartify.dk`.
- Firmware-repositorierne `zmartify-hvac-ahc9000` og/eller `zmartify-hvac-nilan` samt ESP-IDF, hvis du skal bygge eller generere factory-data.
- Serverens `.env` skal indeholde `ZMART_EDGE_FACTORY_PAIRING_KEY` (mindst 32 tegn). Nøglen skal være den samme, som factory-NVS blev genereret med.
- En computer med Chrome eller Edge og et USB-datakabel til USB-aflæsning og recovery.

## 1. Fabriksdata og labels

Hver controller flashes med factory-NVS, som indeholder dens identitet og pairingkode.

1. Generér factory-NVS med `scripts/generate_factory_nvs.py` i firmware-repositoriet (`zmartify-hvac-ahc9000` eller `zmartify-hvac-nilan`). Scriptet læser `ZMART_EDGE_FACTORY_PAIRING_KEY`.
2. Flash factory-NVS sammen med firmwaren. Controlleren skal have factory-NVS, ellers kan Bluetooth-onboarding ikke starte.
3. Hent `labels.csv` under **Controllers → Fleet** som global administrator. Filen indeholder MAC-adresse og factory-pairingkode for hver controller.
4. Udskriv labels til controllerne, så app-brugeren kan scanne dem.

Hvis labels-download giver `503: factory pairing export is not configured`, mangler `ZMART_EDGE_FACTORY_PAIRING_KEY` i serverens `.env`. Ret ikke nøglen uden at tale med udvikleren. Allerede flashede controllere kan så ikke bruge deres pairingkoder.

## 2. Læs controllerens identitet via USB

Start fra **Controllers → Add controller** (kun for fleet managers) og vælg NILAN eller AHC9000. USB-installationen åbnes da med den rigtige controllertype valgt. Vælg LAN-onboarding for en controller, der allerede findes på netværket.

1. Åbn `https://app.zmartify.dk/app/firmware/ahc9000/index.html` i Chrome eller Edge.
2. Afbryd controllerens eksterne strøm. USB og terminalforsyning må ikke være tilsluttet samtidigt.
3. Forbind controllerens USB-C-port direkte til computeren med et USB-datakabel.
4. Vælg **Læs controller-ID**, vælg controllerens USB-port og klik **Connect**.
5. Kopiér den viste MAC-adresse eller det fulde enheds-ID.
6. Fjern USB-kablet, og tilslut controllerens normale strømforsyning.

**Læs controller-ID** aflæser den permanente MAC-adresse fra ESP32-S3 og frigiver USB-porten bagefter. Handlingen installerer ikke firmware og sletter ingen konfiguration. Hvis controlleren har en tydelig mærkat med MAC-adressen, kan den bruges i stedet.

## 3. Opret onboarding og staging af claim-kode

1. Log ind på `https://app.zmartify.dk`.
2. Åbn **Onboarding**.
3. Indsæt MAC-adressen eller det fulde enheds-ID. Eksempel: `AA:BB:CC:DD:EE:FF`.
4. Kontrollér eller ret controllerens navn.
5. Vælg domæne og installation.
6. Notér den viste sekscifrede claim-kode, og giv den til app-brugeren.
7. Vælg **Stage controller**.

Staging gemmer enheds-ID, MAC og den afledte identitet. Claim-koden gemmes kun som SHA-256-hash, er bundet til enheds-ID'et, udløber efter 10 minutter og slettes, når controlleren har fået sine credentials.

Hvis controlleren er staged, men app-brugeren ikke når at fuldføre, skal du oprette en ny staging. Den gamle kode kan ikke genbruges, efter den er udløbet.

Efter succesfuld onboarding kan den nye controller ses på **Controllers**. Det kan tage flere minutter, før controlleren vises som online. Den første `state/reported` kan komme senere end identitetsindlæsningen.

## 4. Firmware-opdatering (OTA)

Den offentlige firmwarekatalog er den eneste kilde til OTA og USB-recovery. Udgivelsesflowet er beskrevet i [zmartify-admin/public/firmware/README.md](../zmartify-admin/public/firmware/README.md).

Kort fortalt:

1. Opdatér `CONFIG_APP_PROJECT_VER` i firmware-repositoriet og kør `./ops/build_firmware_release.sh`.
2. Publicér udgivelsen i `zmartify-admin/public/firmware/ahc9000/` (eller `nilan/`). Et allerede publiceret versionsnummer afvises.
3. Kør `npm run firmware:validate` og `npm run build` i `zmartify-admin`.
4. Stage den præcise version på controlleren fra admin-appen. Serveren bruger katalog-id og version, ikke en rå firmwareupload.

Controlleren henter selv firmwaren via sin egen OTA-poll. Serveren sender ikke en upload-URL til den.

## 5. USB-recovery

Brug USB-recovery, hvis LAN-nulstilling ikke er mulig, eller hvis factory-pairingkoden er væk.

1. Åbn firmwarebiblioteket på `https://app.zmartify.dk/app/firmware/index.html` i Chrome eller Edge, og vælg Zmartify AHC9000 eller NILAN.
2. Afbryd controllerens eksterne strøm. USB og terminalforsyning må ikke være tilsluttet samtidigt.
3. Forbind controlleren til computeren med et USB-datakabel.
4. Vælg **Læs controller-ID**, vælg controllerens USB-port, og kopiér MAC-adressen eller enheds-ID'et.
5. Vælg **Installer recovery-firmware**, vælg den samme USB-port igen, og bekræft sletning/installering.
6. Fjern USB efter installationen, tilslut normal strøm, og start onboarding forfra med det kopierede ID (afsnit 3).

Recovery-installationen sletter Wi-Fi, MQTT-oplysninger og onboarding fra NVS. En normal OTA-opdatering bevarer disse oplysninger. Derfor skal factory-NVS og labels være på plads igen, før controlleren kan onboardes.

Hvis USB-porten ikke vises, hold **BOOT** inde, tryk kort på **RESET**, slip RESET og slip derefter BOOT. Prøv installationen igen. På macOS kan Waveshares CH34x-driver være nødvendig.

## 6. Verifikation

Gennemført onboarding kræver, at controlleren viser:

- **Online: Yes**
- **MQTT Connected: Yes**

Hvis controlleren er online, men mangler zonedata, så tjek AHC9000/Modbus-forbindelsen (eller NILAN-enheden for NILAN-controllere).

**NILAN:** Device-id'et er `zmartify-hvac-nilan-<6 hex>` med tre MAC-bytes. Skrivende endpoints kræver Bearer-token og er kun aktive i udviklingsbuilds. Dev-diagnostik er slået fra i produktionsfirmwaren, og nulstillingsendpointet findes derfor ikke der. Det er ikke et onboarding-problem. Verificér data i denne rækkefølge: `/health`, `/debug/elements`, `/zones?extended=1` og seneste retained `state/reported`.

## Fejlfinding

| Symptom | Kontrol |
| --- | --- |
| Labels-download giver 503 | `ZMART_EDGE_FACTORY_PAIRING_KEY` mangler i `.env`. |
| Claim-koden virker ikke | Koden er udløbet (10 minutter) eller brugt. Opret ny staging. |
| Controlleren bliver ved med at være offline | Kontrollér netværkets DNS og TCP 443 til `api.zmartify.dk` og TCP 8883 til `mqtt.zmartify.dk`. |
| Controller vises ikke i listen | Opdatér siden med hard reload. Kontrollér backend-data for enhedens ID. |
| Forkert installation eller controller-id | Start ny onboarding med korrekt MAC/enheds-ID og installation. En eksisterende controller kræver owner-rettighed på både den nuværende og den nye installation. |

## Til support

Notér følgende uden at sende Wi-Fi-adgangskoder, claim-koder, MQTT-adgangskoder eller device-admin-tokens:

- Controllerens MAC-adresse og device-id.
- Valgt installation og firmwareversion.
- Tidspunkt for forsøget.
- Status for **Online** og **MQTT Connected**.
- Om netværket tillader TCP 443 og 8883 til Zmartifys offentlige endpoints.
