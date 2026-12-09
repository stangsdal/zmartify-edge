# Onboarding af Zmartify AHC9000-controller

Denne manual beskriver installation uden lokal IP-adresse, port forwarding eller adgang fra Zmartify Edge til kundens LAN. Controlleren får Wi-Fi-oplysninger og en sekscifret engangskode enten via Bluetooth i Zmartify-iPhone-appen (anbefalet) eller via ESPTouch V2 (alternativ). Resten udføres i `app.zmartify.dk`.

## Forudsætninger

- En Zmartify AHC9000-controller med firmware, der understøtter ESPTouch V2 og outbound bootstrap.
- En computer med Chrome eller Edge og et USB-datakabel til at aflæse controllerens identitet.
- En telefon på kundens 2,4 GHz Wi-Fi.
- Wi-Fi-navn og adgangskode.
- Zmartify-iPhone-appen til Bluetooth-onboarding, eller Espressifs ESPTouch-app med **ESPTouch V2** og feltet **Custom Data** som alternativ.
- Controllerens factory-pairingkode (`XXXX-XXXX-XXXX-XXXX`) fra `labels.csv`. Global administrator kan hente filen under **Controllers → Fleet**. Controlleren skal være flashet med factory-NVS genereret fra samme fil (`scripts/generate_factory_nvs.py` i firmware-repositoryet), ellers kan Bluetooth-onboarding ikke starte.
- Adgang til `https://app.zmartify.dk` som minimum site-owner på den valgte installation.
- Kundens netværk tillader DNS samt udgående HTTPS til `api.zmartify.dk` på TCP 443 og MQTT over TLS til `mqtt.zmartify.dk` på TCP 8883.

Der kræves ingen indgående firewallregel, offentlig IP-adresse, lokal controller-URL eller forbindelse mellem Zmartify Edge og kundens LAN.

## 1. Aflæs controllerens identitet via USB

1. Åbn `https://app.zmartify.dk/app/firmware/ahc9000/index.html` i Chrome eller Edge på en computer.
2. Afbryd controllerens eksterne strøm. USB og terminalforsyning må ikke være tilsluttet samtidigt.
3. Forbind controllerens USB-C-port direkte til computeren med et USB-datakabel.
4. Vælg **Læs controller-ID**, vælg controllerens USB-port og klik **Connect**.
5. Kopiér den viste MAC-adresse eller det fulde enheds-ID til onboarding.
6. Fjern USB-kablet, og tilslut controllerens normale strømforsyning.

**Læs controller-ID** aflæser den permanente MAC-adresse fra ESP32-S3 og frigiver USB-porten bagefter. Handlingen installerer ikke firmware og sletter ingen konfiguration. Hvis controlleren har en tydelig mærkat med MAC-adressen, kan den bruges i stedet.

## 2. Klargør controlleren i Zmartify

1. Tænd controlleren.
2. Åbn `https://app.zmartify.dk` og log ind.
3. Åbn **Onboarding**.
4. Indsæt controllerens aflæste MAC-adresse, for eksempel `AA:BB:CC:DD:EE:FF`. Det fulde enheds-ID kan også bruges.
5. Kontrollér eller ret controllerens navn.
6. Vælg domæne og installation.
7. Notér den viste sekscifrede claim-kode.
8. Vælg **Stage controller**.

Koden er knyttet til controlleren og installationen, udløber efter 10 minutter og kan kun indløses én gang. Fortsæt straks med ESPTouch.

## 3. Forbind controlleren via Bluetooth (anbefalet)

1. Tænd controlleren og hold den tæt på telefonen.
2. Åbn Zmartify-iPhone-appen og vælg den staged controller under **Onboarding**.
3. Indtast controllerens ID og factory-pairingkode, eller scan dens label. Tryk **Connect controller**. Appen leder efter `ZMART_` efterfulgt af de sidste seks tegn af MAC-adressen.
4. Vælg kundens 2,4 GHz Wi-Fi og indtast adgangskoden.
5. Vent på succesbeskeden. Appen sender claim-koden og Wi-Fi-oplysningerne til controlleren og afslutter herefter forbindelsen.

Når appen viser succes, er controlleren på Wi-Fi og henter selv sine MQTT-oplysninger. Gå videre til afsnit 4.

## 3a. Alternativ: forbind controlleren med ESPTouch V2

1. Kontrollér, at telefonen er forbundet til kundens 2,4 GHz Wi-Fi.
2. Åbn Espressifs ESPTouch-app.
3. Vælg **ESPTouch V2**, ikke den ældre ESPTouch-protokol.
4. Kontrollér Wi-Fi-navnet og indtast Wi-Fi-adgangskoden.
5. Sæt antal enheder til `1`, hvis feltet vises.
6. Indtast claim-koden fra Zmartify i **Custom Data**.
7. Lad AES-nøglen være tom og kryptering være deaktiveret.
8. Start provisioning og vent på succesbeskeden. Det kan tage op til 90 sekunder.

Luk ikke Zmartify-siden. Controlleren forbinder nu selv udgående til Zmartify, henter individuelle MQTT-oplysninger via HTTPS og forbinder til MQTT med TLS.

## 4. Kontrollér resultatet

Gå tilbage til Zmartify-siden. Status opdateres automatisk.

Onboarding er gennemført, når siden viser:

- **Online: Yes**
- **MQTT Connected: Yes**

Det kan tage 1-2 minutter efter ESPTouch-succes, før controller- og AHC9000-data er synlige. En online controller uden zonedata er et separat Modbus/AHC9000-problem og betyder ikke, at onboarding er fejlet.

## Genforsøg

### ESPTouch finder ikke controlleren

- Kontrollér, at **ESPTouch V2** er valgt.
- Kontrollér, at telefonen bruger 2,4 GHz Wi-Fi. Deaktivér midlertidigt mobildata eller VPN, hvis provisioning ikke starter.
- Bliv tæt på controlleren og access pointet.
- Kontrollér Wi-Fi-adgangskoden.
- Start ESPTouch igen med præcis samme sekscifrede kode, mens staging stadig er gyldig.

### ESPTouch lykkes, men Zmartify venter fortsat

- Kontrollér, at **Custom Data** indeholdt præcis de seks cifre fra Zmartify.
- Kontrollér controllerens MAC/device-id i Zmartify.
- Vent mindst 90 sekunder og vælg derefter **Refresh status**.
- Kontrollér, at netværket tillader DNS, TCP 443 til `api.zmartify.dk` og TCP 8883 til `mqtt.zmartify.dk`.
- Hvis koden er udløbet, start onboarding igen i Zmartify og brug den nye kode i ESPTouch V2.

### Labels-download giver 503: factory pairing export is not configured

Serveren mangler `ZMART_EDGE_FACTORY_PAIRING_KEY` i `.env`. Nøglen skal være mindst 32 tegn og er den samme, som factory-NVS blev genereret med. Kontakt udvikleren, før nøglen ændres, fordi allerede flashede controllere ellers ikke kan bruge deres pairingkoder.

### Bluetooth-onboarding finder ikke controlleren eller fejler under Wi-Fi

- Hvis appen ikke finder `ZMART_…`, skal controlleren være i Bluetooth-opsætningstilstand, ikke blot tændt. Med gemt Wi-Fi slås Bluetooth normalt ikke til ved opstart. Se LAN recovery og den automatiske Bluetooth-recovery nedenfor.
- Hvis Wi-Fi-listen er tom, vælg **Scan Wi-Fi again** eller indtast netværksnavnet manuelt, mens Bluetooth er forbundet.
- Hvis Bluetooth-forbindelsen afbrydes eller Wi-Fi-forbindelsen fejler, vælg **Connect controller** igen og gentag Wi-Fi-trinnet. Det kræver ikke en firmwareinstallation.
- Appens Bluetooth-flow følger den installerede iPhone-version; en opdatering af websiden opdaterer ikke den installerede app.

### Forkert installation eller controller-id

Start en ny onboarding i Zmartify med korrekt MAC/enheds-ID og installation. En eksisterende controller kræver owner-rettighed på både den nuværende og den nye installation.

### Controlleren skal flyttes til et andet Wi-Fi

Hvis controlleren er på LAN, kan Wi-Fi og onboarding nulstilles fra appen uden USB:

1. Åbn **Controllere → Tilføj controller** i iPhone-appen. Under **LAN recovery** vælges **Nulstil controller**.
2. Indtast controllerens IP-adresse (fx `192.168.1.32`) og fabrikskoden fra labelen (`XXXX-XXXX-XXXX-XXXX`).
3. Controlleren genstarter og åbner Bluetooth-onboarding i ca. 10 minutter. Følg derefter trin 3 for at vælge det nye Wi-Fi.

Nulstilling fra LAN kræver fabrikskoden og er kun tilgængelig fra iPhone-appen på samme netværk.

Hvis controlleren mister Wi-Fi i 5 minutter, åbner den selv Bluetooth-onboarding og prøver Wi-Fi igen med jævne mellemrum. Det kræver ingen handling.

Hvis LAN ikke er tilgængeligt, eller fabrikskoden er væk, brug **AHC9000 USB Recovery**:

1. Åbn firmwarebiblioteket på `https://app.zmartify.dk/app/firmware/index.html` i Chrome eller Edge på en computer, og vælg Zmartify AHC9000.
2. Afbryd controllerens eksterne strøm. USB og terminalforsyning må ikke være tilsluttet samtidigt.
3. Forbind controlleren til computeren med et USB-datakabel.
4. Vælg **Læs controller-ID**, vælg controllerens USB-port, og kopiér MAC-adressen eller enheds-ID'et.
5. Vælg **Installer recovery-firmware**, vælg den samme USB-port igen, og bekræft sletning/installering.
6. Fjern USB efter installationen, tilslut normal strøm og begynd onboarding forfra med det kopierede ID.

Recovery-installationen sletter Wi-Fi, MQTT-oplysninger og onboarding fra NVS. En normal OTA-opdatering bevarer disse oplysninger.

Hvis USB-porten ikke vises, hold **BOOT** inde, tryk kort på **RESET**, slip RESET og slip derefter BOOT. Prøv installationen igen. På macOS kan Waveshares CH34x-driver være nødvendig.

## Oplysninger til support

Notér følgende uden at sende Wi-Fi-adgangskode eller claim-kode:

- Controllerens MAC-adresse og device-id.
- Valgt installation.
- Tidspunkt for forsøget.
- ESPTouch-resultatet.
- Status for **Online** og **MQTT Connected**.
- Om netværket tillader TCP 443 og 8883 til Zmartifys offentlige endpoints.

MQTT-adgangskode, device-admin-token og andre credentials må aldrig kopieres fra controlleren eller backendens logs.
