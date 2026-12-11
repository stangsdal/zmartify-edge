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
4. Udskriv labels til controllerne, så app-brugeren kan scanne dem. Labels kan også udskrives direkte fra admin-siden med **Print til Niimbot** (se afsnit 2b).

Hvis labels-download giver `503: factory pairing export is not configured`, mangler `ZMART_EDGE_FACTORY_PAIRING_KEY` i serverens `.env`. Ret ikke nøglen uden at tale med udvikleren. Allerede flashede controllere kan så ikke bruge deres pairingkoder.

## 2. Installer controlleren via USB (Add controller)

Start fra **Controllers → Add controller** (kun for fleet managers) og vælg **NILAN (USB installation)** eller **AHC9000 (USB installation)**. Vælg LAN-onboarding for en controller, der allerede findes på netværket.

1. Afbryd controllerens eksterne strøm. USB og terminalforsyning må ikke være tilsluttet samtidigt.
2. Forbind controllerens USB-C-port direkte til computeren med et USB-datakabel.
3. Åbn `https://app.zmartify.dk/app/` i Chrome eller Edge, og vælg **Start USB-installation**.
4. Vælg controllerens USB-port i browserens liste.

Installationen registrerer controlleren og henter dens label-data. Derefter skrives recovery-firmware og label-data til controlleren, og controlleren genstarter automatisk. Strømmen skal ikke tages ud og sættes i igen.

Installationen læser controllerens log i 5 sekunder for at bekræfte opstarten. Controlleren er først klar, når siden viser **Installation færdig. Controlleren er startet og opstart er bekræftet.** Tag derefter USB-kablet ud, og tilslut normal strøm. Controlleren er klar til onboarding.

Hvis siden viser en fejl, må controlleren ikke sendes ud:

- **Controlleren startede i download-mode**: Tag USB-kablet ud, tilslut det igen, og kør installationen igen.
- **Controlleren svarede ikke efter genstart**: Label-data er skrevet, men opstarten er ikke bekræftet. Kør installationen igen. Hvis den fejler igen, skal controlleren undersøges, før den sendes ud.
- **MAC-adressen matcher ikke**: Porten tilhører en anden controller. Vælg den rigtige USB-port.

Hvis controlleren har en tydelig mærkat med MAC-adressen, kan den bruges i stedet for det ID, installationen viser.

## 2b. Vis QR-kode, hvis controlleren ikke har label

Hvis controlleren mangler en fysisk label, kan app-brugeren stadig onboarde den med en QR-kode, som vises på skærmen i admin-siden. Det kræver admin-adgang.

1. Åbn **Controllers** og vælg controlleren i listen. Panelet til højre viser controllerens status, MAC-adresse og label-data.
2. Klik på **Vis QR-kode**.
3. QR-koden vises med **Label-kode** under sig.

![Controllers-listen med knapperne Add controller, Vis QR-kode og USB-installation](images/admin-controller-qr/controllers-list.png)

Ved **Print til Niimbot** udskrives en 40×12 mm label med QR-koden, controllerens navn og MAC-adressen. Det kræver en Niimbot D110_M og Bluetooth i browseren. Browseren kan først bede om at parre printeren. Derefter bruger den samme forbindelse ved næste udskrift, så printeren ikke skal parres igen. Hvis printeren ikke findes, vises en liste over printere, du kan vælge.

![QR-kode og knappen Print til Niimbot i controllerens panel](images/admin-controller-qr/qr-and-print.png)

Når controlleren er tilføjet, kan du også oprette den nye controller med **Add controller** og **Start USB-installation** (afsnit 2). Vælg controllertypen først, og klik derefter på **Start USB-installation**.

![Add controller med valg af controllertype og knapperne Start USB-installation og Færdig](images/admin-controller-qr/add-controller.png)

## 3. Opret onboarding og staging af claim-kode

1. Log ind på `https://app.zmartify.dk`.
2. Åbn **Onboarding**.
3. Indsæt MAC-adressen eller det fulde enheds-ID. Eksempel: `AA:BB:CC:DD:EE:FF`.
4. Kontrollér eller ret controllerens navn.
5. Vælg domæne og installation.
6. Notér den viste sekscifrede claim-kode, og giv den til app-brugeren. App-brugeren kan også scanne controllerens QR-kode fra admin-skærmen (afsnit 2b) i stedet for at taste koden.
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

USB-recovery bruger samme flow som USB-installationen i afsnit 2. Der er ingen separat knap til recovery.

1. Start fra **Controllers → Add controller** og vælg den relevante controllertype (NILAN eller AHC9000 USB installation).
2. Følg trinene i afsnit 2, og vælg **Start USB-installation**.
3. Vent på bekræftelsen om, at controlleren er startet. Tag derefter USB-kablet ud, og tilslut normal strøm.
4. Start onboarding forfra med det enheds-ID, installationen registrerede (afsnit 3).

Recovery-installationen erstatter firmwaren og label-data. En normal OTA-opdatering bevarer controllerens konfiguration. Derfor skal factory-NVS og labels være på plads igen, før controlleren kan onboardes.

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
