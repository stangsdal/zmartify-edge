# Onboarding af Zmartify AHC9000-controller (app-brugerguide)

Denne guide er til dig, der tilslutter en controller til kundens Wi-Fi med Zmartify-iPhone-appen. Controlleren forbinder selv udgående til Zmartify. Der skal ikke åbnes firewall, findes en lokal IP-adresse eller forbindes til kundens LAN fra Zmartify.

Hvis du mangler et trin, der er markeret som administrator-opgave, så se [admin-manualen](admin-firmware-provisionering-da.md).

## Det du skal bruge

- Zmartify-iPhone-appen, logget ind med en bruger, der har adgang til installationen.
- Controllerens factory-pairingkode (`XXXX-XXXX-XXXX-XXXX`) fra labelen eller fra din administrator.
- Den sekscifrede claim-kode, som administratoren har oprettet i `app.zmartify.dk` under **Onboarding**. Den udløber efter 10 minutter og kan kun bruges én gang.
- Kundens Wi-Fi-navn og adgangskode. Controlleren understøtter kun 2,4 GHz.
- Telefonen skal være på kundens netværk, og Bluetooth skal være tændt for Zmartify.
- Controlleren skal have strøm og være tæt på telefonen.

## 1. Forberedelse

1. Bed administratoren oprette controlleren under **Onboarding** i `app.zmartify.dk` og give dig claim-koden. Start først, når du har koden, da den løber ud efter 10 minutter.
2. Tænd controlleren og vent et øjeblik, til den er klar.
3. Tillad Bluetooth for Zmartify, hvis iPhone spørger.

## 2. Forbind controlleren i appen (anbefalet)

1. Åbn Zmartify-appen og vælg den staged controller under **Onboarding**.
2. Indtast controllerens ID og factory-pairingkode, eller scan labelen. Tryk **Connect controller**. Appen leder efter `ZMART_` efterfulgt af de sidste seks tegn af controllerens MAC-adresse.
3. Vælg kundens 2,4 GHz Wi-Fi under **Connect controller to Wi-Fi**. Indtast adgangskoden.
4. Appen sender claim-koden og Wi-Fi-oplysningerne til controlleren og viser status, mens controlleren forbinder.
5. Når appen viser succes, er controlleren på Wi-Fi og henter selv sine MQTT-oplysninger. Tryk **Disconnect Bluetooth**.

Statusskærmen skifter fra **Connecting controller to Wi-Fi** til **Waiting for controller Wi-Fi and MQTT connection**. Det er normalt. Vent, og lad appen være åben.

## 3. Alternativ: ESPTouch V2

Brug kun denne metode, hvis Bluetooth ikke kan bruges.

1. Kontrollér, at telefonen er forbundet til kundens 2,4 GHz Wi-Fi.
2. Åbn Espressifs ESPTouch-app.
3. Vælg **ESPTouch V2**, ikke den ældre ESPTouch-protokol.
4. Kontrollér Wi-Fi-navnet og indtast Wi-Fi-adgangskoden.
5. Sæt antal enheder til `1`, hvis feltet vises.
6. Indtast claim-koden fra Zmartify i **Custom Data**.
7. Lad AES-nøglen være tom og kryptering være deaktiveret.
8. Start provisioning og vent på succesbeskeden. Det kan tage op til 90 sekunder.

Luk ikke Zmartify-appen eller -siden, før status er opdateret.

## 4. Kontrollér resultatet

Gå tilbage til Zmartify. Status opdateres automatisk.

Onboarding er gennemført, når følgende vises:

- **Online: Yes**
- **MQTT Connected: Yes**

Det kan tage 1-2 minutter efter succes, før controllerens data vises. En online controller uden zonedata er et Modbus/AHC9000-forhold og betyder ikke, at onboarding er fejlet. Det skal administratoren kigge på.

## Hvis det ikke virker

### Appen finder ikke controlleren

- Kontrollér, at controlleren har strøm, og at Bluetooth er tændt på telefonen.
- Hold telefonen tæt på controlleren.
- Hvis controlleren tidligere har haft Wi-Fi, starter den ikke nødvendigvis Bluetooth. Brug LAN-nulstilling (se nedenfor), hvis controlleren er på kundens netværk.

### Wi-Fi-listen er tom eller netværket findes ikke

- Vælg **Scan Wi-Fi again**.
- Indtast netværksnavnet manuelt, mens Bluetooth er forbundet.
- Kontrollér, at netværket er 2,4 GHz.

### Forbindelsen falder, eller Wi-Fi fejler

- Vælg **Connect controller** igen, og gentag Wi-Fi-trinnet. Det kræver ikke en ny firmwareinstallation.
- Kontrollér Wi-Fi-adgangskoden. Appen kan vise **authentication error**, hvis den er forkert.
- Hvis claim-koden er udløbet, skal administratoren oprette controlleren igen. Så får du en ny kode.

### Appen viser "Waiting for controller" i længere tid

- Vent mindst 90 sekunder og vælg **Refresh status**.
- Kontrollér, at netværket tillader DNS og udgående forbindelse til `api.zmartify.dk` (TCP 443) og `mqtt.zmartify.dk` (TCP 8883).
- Hvis det stadig ikke virker, så giv administratoren oplysningerne under **Til support** nedenfor.

### Controlleren skal flyttes til et andet Wi-Fi

Hvis controlleren er på kundens netværk, kan Wi-Fi nulstilles fra appen uden USB:

1. Åbn **Controllere → Tilføj controller** i iPhone-appen. Under **LAN recovery** vælges **Nulstil controller**.
2. Indtast controllerens IP-adresse (fx `192.168.1.32`) og factory-pairingkoden fra labelen.
3. Controlleren genstarter og åbner Bluetooth-onboarding i ca. 10 minutter. Følg derefter trin 2 for at vælge det nye Wi-Fi.

LAN-nulstilling kræver factory-pairingkoden og virker kun fra iPhone-appen på samme netværk.

Hvis controlleren mister Wi-Fi i 5 minutter, åbner den selv Bluetooth-onboarding og prøver Wi-Fi igen med jævne mellemrum. Der kræves ingen handling.

Hvis LAN ikke er tilgængeligt, eller pairingkoden er væk, skal administratoren bruge USB-genoprettelse. Det beskrives i [admin-manualen](admin-firmware-provisionering-da.md).

### Appen viser en gammel version

Appen bruger den installerede iPhone-version. Opdatering af webudgaven ændrer ikke den installerede app. Installer den nyeste TestFlight-build, hvis Bluetooth-flowet ser forkert ud.

## Til support

Notér følgende uden at sende Wi-Fi-adgangskode eller claim-kode:

- Controllerens MAC-adresse eller device-id.
- Valgt installation.
- Tidspunkt for forsøget.
- Hvilken metode du brugte (Bluetooth eller ESPTouch V2) og resultatet.
- Status for **Online** og **MQTT Connected**.

MQTT-adgangskoder, device-admin-tokens og andre credentials må aldrig kopieres fra controlleren eller fra serverens logs.
