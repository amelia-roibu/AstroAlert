# AstroAlert
### Platformă cloud pentru monitorizarea evenimentelor astronomice

**Disciplina:** Cloud Computing cu Microsoft Azure  
**Repository:** [GitHub – AstroAlert](https://github.com/amelia-roibu/AstroAlert)  
**Domeniu:** Cloud Computing · Astronomie · Software Engineering

## 1. Descrierea proiectului

AstroAlert este o platformă software destinată monitorizării și afișării evenimentelor astronomice, utilizând date furnizate de surse publice, în special NASA.

Platforma centralizează informații despre diferite fenomene astronomice. Utilizatorii pot consulta și filtra evenimentele prin API și se pot abona la alerte personalizate, de exemplu „anunță-mă când un asteroid potențial periculos trece la mai puțin de 1.000.000 km de Pământ”.

## 2. Funcționalități

Platforma integrează următoarele categorii de evenimente astronomice:

- **Near-Earth Objects (NEO)** *(implementat)*: asteroizii care se apropie de Pământ, cu distanța, viteza, dimensiunea și potențialul periculos (sursa: NASA NeoWs API).
- **Eclipse solare și lunare** *(implementat)*: evenimentele din cataloagele NASA, cu tipul eclipsei, magnitudinea, seria Saros, durata și regiunile de vizibilitate.
- **Ploi de meteoriți** *(planificat)*: principalele fenomene de tip meteor shower.
- **Explozii solare și ejecții coronale (CME)** *(planificat)*: fenomene solare preluate din NASA DONKI.
- **Abonamente și notificări** *(planificat)*: utilizatorul autentificat își definește reguli de alertă și primește un email atunci când apare un eveniment care le respectă.

**Limitări cunoscute ale sursei NeoWs** (verificate prin comparație cu JPL Close-Approach Data, decembrie 2026):

- O cerere întoarce apropierile din `start_date` și din următoarele 7 zile, adică 8 zile în total. Datele acoperă anii 1900–2200, deci `start_date` este acceptat doar în acest interval.
- NeoWs nu conține toate apropierile cunoscute. Pentru 1–8 decembrie 2026, JPL avea 43 de apropieri care lipseau din NeoWs, majoritatea ale unor asteroizi descoperiți recent.
- NeoWs listează uneori același asteroid de două ori: o dată cu numărul definitiv și o dată doar cu desemnarea provizorie (de exemplu „662203 (2005 WR2)” și „(2005 WR2)”). Aplicația păstrează datele exact ca în sursă.

## 3. Arhitectura

### 3.1 Stadiul actual

Backend-ul este scris în **Python / FastAPI** și are o structură pe straturi:

| Strat | Rol | Module |
|---|---|---|
| API | endpoint-uri REST, validarea parametrilor, coduri de eroare | `app/routers/` |
| Servicii | apelarea NASA, parsare/normalizare, filtrare, persistență | `app/services/` |
| Date | modele SQLAlchemy și migrări Alembic | `app/models/`, `migrations/` |
| Contracte | scheme Pydantic pentru request/response | `app/schemas/` |

Modelul de date are o tabelă centrală `astronomical_events`. Detaliile specifice fiecărui tip de eveniment sunt în tabele 1:1 (`neo_approaches`, `eclipse_details`), așa că un tip nou de eveniment se adaugă fără să modifice structura existentă. Local se folosește SQLite, iar testarea se face cu pytest, cu apelurile către NASA simulate (mock).

În prezent datele sunt preluate **la cerere**: la un apel `GET /api/neo`, API-ul interoghează NASA. Pentru eclipse există deja un cache pe decenii de catalog, în tabela `eclipse_syncs`. Arhitectura țintă de mai jos mută importul într-un proces **periodic și separat de API**. Astfel, timpul de răspuns al API-ului nu mai depinde de NASA, iar notificările pot fi trimise fără ca vreun utilizator să facă o cerere.

### 3.2 Arhitectura țintă în Azure

```mermaid
flowchart LR
    user(["Utilizator<br/>(browser / client API)"])
    nasa[("NASA APIs<br/>NeoWs · DONKI · cataloage eclipse")]

    subgraph azure["Microsoft Azure"]
        entra["Microsoft Entra External ID<br/>(autentificare, emitere JWT)"]

        subgraph vnet["Azure Virtual Network"]
            api["Azure App Service<br/>FastAPI – AstroAlert API"]
            ingest["Azure Functions<br/>Ingestion (Timer trigger)"]
            notify["Azure Functions<br/>Notifier (Service Bus trigger)"]
            sql[("Azure SQL Database<br/>(Private Endpoint)")]
        end

        bus{{"Azure Service Bus<br/>topic: new-events<br/>+ dead-letter queue"}}
        kv["Azure Key Vault<br/>(NASA API key, ACS)"]
        acs["Azure Communication Services<br/>Email"]
        ai["Application Insights<br/>+ Log Analytics"]
    end

    user -- "1. login" --> entra
    user -- "2. HTTPS + Bearer JWT" --> api
    api -. "validează semnătura JWT (JWKS)" .-> entra
    api -- "citire evenimente,<br/>CRUD abonamente" --> sql

    ingest -- "fetch periodic" --> nasa
    ingest -- "upsert evenimente,<br/>ingestion_runs" --> sql
    ingest -- "event_id pentru<br/>evenimentele noi" --> bus
    bus --> notify
    notify -- "abonamente potrivite,<br/>istoric notificări" --> sql
    notify -- "trimite email" --> acs
    acs --> user

    api & ingest & notify -. "Managed Identity" .-> kv
    api & ingest & notify -. "loguri, trace-uri, metrici" .-> ai
```

| Componentă | Serviciu Azure | Responsabilitate |
|---|---|---|
| API | **Azure App Service** (Linux, Python) | Expune endpoint-urile REST, validează token-urile și aplică regulile de autorizare. Doar citește evenimentele și nu mai apelează direct NASA. |
| Import date | **Azure Functions**, Timer trigger | Câte o funcție pe sursă de date. Preia, normalizează și salvează evenimentele, apoi publică evenimentele noi pe Service Bus. Refolosește serviciile existente din `app/services/`. |
| Mesagerie | **Azure Service Bus** (topic `new-events`) | Decuplează importul de notificare. Mesajele care eșuează repetat ajung în dead-letter queue, nu se pierd. |
| Notificări | **Azure Functions**, Service Bus trigger | Găsește abonamentele care se potrivesc evenimentului și trimite emailurile. |
| Email | **Azure Communication Services – Email** | Livrarea efectivă a notificărilor. |
| Date | **Azure SQL Database** | Evenimente, utilizatori, abonamente, istoric de notificări și de rulări ale importului. Accesibilă doar din VNet, prin Private Endpoint. |
| Identitate | **Microsoft Entra External ID** | Conturile utilizatorilor, login și emiterea token-urilor JWT. |
| Secrete | **Azure Key Vault** | Cheia NASA și configurația ACS. Serviciile le citesc cu Managed Identity, fără secrete în cod sau în variabile de mediu. |
| Observabilitate | **Application Insights + Log Analytics + Azure Monitor Alerts** | Loguri, trace-uri distribuite, metrici, alerte (vezi secțiunea 6). |
| Infrastructură | **Terraform** (+ Azure CLI) | Toate resursele de mai sus sunt definite ca Infrastructure as Code. |

Tabele noi față de modelul actual:

- `users`: id-ul intern, plus `entra_object_id` (claim-ul `oid` din token) și emailul.
- `subscriptions`: regulile de alertă: `user_id`, `event_type`, criterii (`hazardous_only`, `max_distance_km`, `min_diameter_km`, `eclipse_subtype`, `visibility_region` …) și `is_active`.
- `notifications`: istoricul trimiterilor: `subscription_id`, `event_id`, `status`, `sent_at`. Are constrângerea `UNIQUE(subscription_id, event_id)`, ca să nu se trimită aceeași alertă de două ori.
- `ingestion_runs`: o înregistrare pentru fiecare rulare a importului (vezi secțiunea 6).

## 4. Fluxuri principale de date

### 4.1 Import periodic → salvare → notificarea abonaților

Exemplu pentru NEO. Funcția rulează zilnic, iar celelalte surse au propriul program: cataloagele de eclipse se reîmprospătează lunar, iar CME de câteva ori pe zi.

```mermaid
sequenceDiagram
    autonumber
    participant T as Timer (zilnic, 06:00 UTC)
    participant F as Function: ingest-neo
    participant KV as Key Vault
    participant N as NASA NeoWs
    participant DB as Azure SQL
    participant SB as Service Bus (new-events)
    participant NF as Function: notifier
    participant E as ACS Email
    participant U as Utilizator abonat

    T->>F: declanșare
    F->>DB: INSERT ingestion_runs (status = running)
    F->>KV: citește NASA_API_KEY (Managed Identity)
    F->>N: GET /neo/rest/v1/feed?start_date&end_date
    N-->>F: JSON cu apropierile din următoarele 7 zile
    F->>F: normalize_neo_feed() + validare Pydantic
    F->>DB: upsert asteroids / astronomical_events / neo_approaches
    Note over F,DB: cheia de unicitate (source, external_id)<br/>face importul idempotent
    F->>SB: un mesaj { event_id, event_type } per eveniment NOU
    F->>DB: UPDATE ingestion_runs (succeeded, fetched, inserted, updated)

    SB->>NF: mesaj new-events
    NF->>DB: SELECT abonamente active care se potrivesc evenimentului
    loop pentru fiecare abonament potrivit
        NF->>DB: INSERT notifications (status = pending)
        Note over NF,DB: UNIQUE(subscription_id, event_id)<br/>blochează trimiterile duble la reprocesare
        NF->>E: trimite email
        E-->>U: „Asteroidul X trece la 750.000 km pe 12.03”
        NF->>DB: UPDATE notifications (status = sent)
    end
    Note over SB,NF: dacă procesarea eșuează de 5 ori,<br/>mesajul ajunge în dead-letter queue
```

Decizii de design:

- **Importul este idempotent.** Upsert-ul după `(source, external_id)` face ca rularea repetată (retry sau rulare manuală) să actualizeze evenimentele existente în loc să creeze duplicate. Logica există deja în `app/services/persistence.py`.
- **Pe Service Bus se publică doar evenimentele noi**, nu toate cele reîmprospătate, și mesajul conține doar `event_id`. Notifier-ul citește datele actuale din baza de date.
- **Notificarea se trimite cel mult o dată.** Rândul din `notifications` se scrie înainte de trimitere, iar constrângerea unică oprește dublurile atunci când Service Bus livrează același mesaj de mai multe ori (*at-least-once delivery*).

### 4.2 Crearea unui abonament (utilizator autentificat)

```mermaid
sequenceDiagram
    autonumber
    participant U as Utilizator
    participant ID as Entra External ID
    participant API as App Service (FastAPI)
    participant DB as Azure SQL

    U->>ID: login (email + parolă / cont social)
    ID-->>U: access token JWT (oid, email, roles)
    U->>API: POST /api/subscriptions + Authorization: Bearer JWT
    API->>API: validează semnătura, issuer, audience, expirarea
    API->>DB: găsește sau creează users după oid
    API->>API: validează criteriile (Pydantic)
    API->>DB: INSERT subscriptions (user_id = utilizatorul din token)
    API-->>U: 201 Created
```

### 4.3 Consultarea evenimentelor

`GET /api/neo` și `GET /api/eclipses/{solar|lunar}` citesc din Azure SQL și aplică filtrele existente (`app/services/filtering.py`). Aceste endpoint-uri nu mai apelează NASA, deci timpul de răspuns nu depinde de disponibilitatea surselor externe.

## 5. Autentificare și autorizare

### 5.1 Autentificare

- **Utilizatori:** **Microsoft Entra External ID** (CIAM), cu login prin email/parolă sau conturi sociale. Aplicația nu stochează parole. API-ul primește un **access token JWT** și verifică semnătura (cheile publice JWKS ale tenantului), `iss`, `aud` și `exp`, folosind o dependență FastAPI (`get_current_user`). Utilizatorul este identificat prin claim-ul `oid`, care nu se schimbă, spre deosebire de email.
- **Servicii:** App Service și cele două Function Apps folosesc **Managed Identity**. Prin ea se autentifică la Key Vault, la Azure SQL (autentificare Entra, fără parolă SQL) și la Service Bus. În aplicație nu există connection string-uri cu secrete.
- **Rețea:** Azure SQL nu are acces public și este accesibilă doar prin Private Endpoint din VNet. App Service și Functions folosesc VNet Integration.

### 5.2 Roluri și reguli de autorizare

Rolurile sunt definite ca *App Roles* în Entra și ajung în token în claim-ul `roles`.

| Acțiune | Anonim | `User` | `Admin` | Identități de serviciu |
|---|:-:|:-:|:-:|:-:|
| `GET /health`, documentația API | ✅ | ✅ | ✅ | – |
| Citire evenimente (`GET /api/neo`, `/api/eclipses/...`) | ✅ *(rate limited)* | ✅ | ✅ | – |
| Creare / citire / modificare / ștergere abonamente **proprii** (`/api/subscriptions`) | ❌ | ✅ | ✅ | – |
| Abonamentele **altor** utilizatori | ❌ | ❌ | ✅ citire | – |
| Istoricul propriilor notificări (`GET /api/me/notifications`) | ❌ | ✅ | ✅ | – |
| Rulări de import, declanșare manuală (`/api/admin/ingestion/...`) | ❌ | ❌ | ✅ | – |
| Scriere evenimente în baza de date | ❌ | ❌ | ❌ | ✅ doar Function `ingest-*` |
| Citire abonamente + scriere notificări | ❌ | ❌ | ❌ | ✅ doar Function `notifier` |

Reguli aplicate în cod:

1. **Ownership.** Orice operație pe `/api/subscriptions/{id}` filtrează după `user_id` luat din token, niciodată din body sau din URL. Dacă abonamentul aparține altcuiva, răspunsul este `404 Not Found`, nu `403`, ca să nu se poată afla ce id-uri există.
2. **Evenimentele sunt read-only prin API.** Niciun endpoint public nu modifică evenimentele astronomice. Ele sunt scrise doar de funcțiile de import.
3. **Least privilege în baza de date.** Fiecare Managed Identity are un utilizator SQL propriu, cu drepturi minime:
   - API-ul: citire pe evenimente și scriere doar pe `users` / `subscriptions`;
   - funcțiile de import: scriere pe tabelele de evenimente și pe `ingestion_runs`;
   - notifier-ul: citire pe `subscriptions` și scriere pe `notifications`.
4. **Limitări anti-abuz:**
   - număr maxim de abonamente active per utilizator (de exemplu 20);
   - emailul este cel verificat de Entra;
   - fiecare email conține un link de dezabonare cu token semnat și cu termen de expirare, care funcționează fără login;
   - rate limiting pe endpoint-urile anonime.

## 6. Observabilitate

Toate componentele (API și Functions) trimit telemetria în **Application Insights**, prin OpenTelemetry / Azure Monitor. Un `operation_id` comun leagă rularea importului, mesajul din Service Bus și trimiterea emailului într-un singur trace end-to-end.

### 6.1 Ce se înregistrează

- **Tabela `ingestion_runs`**: o înregistrare pentru fiecare rulare, cu:
  - `source`, `started_at`, `finished_at`;
  - `status` (`running` / `succeeded` / `failed`);
  - `records_fetched`, `records_inserted`, `records_updated`;
  - `error_type`, `error_message`.

  Este vizibilă și din API, pentru admin.
- **Loguri structurate**, cu câmpurile `source`, `run_id`, `http_status` și `duration_ms`. Erorile sunt clasificate, astfel încât din log se vede direct cauza:
  - `nasa_unavailable`: timeout sau 5xx de la NASA;
  - `nasa_rate_limited`: 429;
  - `parse_error`: formatul datelor NASA s-a schimbat (de exemplu tabelul HTML de eclipse);
  - `db_error`.
- **Metrici custom**: `ingestion.duration`, `ingestion.records_inserted`, `notifications.sent`, `notifications.failed`.
- **Dependency tracking automat** pentru apelurile HTTP către NASA și pentru interogările SQL: durată, cod de răspuns, eșecuri.

### 6.2 Cum se detectează un import eșuat

| Situație | Semnal | Alertă Azure Monitor |
|---|---|---|
| Importul aruncă o excepție | `ingestion_runs.status = failed` + excepție în App Insights | orice eșec al funcției `ingest-*` |
| Importul **nu mai rulează deloc** (funcție oprită, deploy greșit) | nu există rulări `succeeded` recente | *heartbeat*: nicio rulare reușită pentru o sursă în ultimele 26 h |
| Importul „reușește”, dar nu aduce date (API schimbat, parser stricat) | `records_fetched = 0` | 0 înregistrări de 2 ori consecutiv |
| Notificările eșuează | mesaje în dead-letter queue | `DeadLetteredMessages > 0` pe topic |
| API-ul nu răspunde | availability test pe `/health` | 2 eșecuri consecutive din 2 regiuni |

Alertele trimit email administratorului printr-un *Action Group*.

### 6.3 Diagnosticare și recuperare

1. Alerta indică sursa și `run_id`.
2. Din `ingestion_runs` se vede tipul erorii. În Application Insights, trace-ul rulării arată apelul către NASA: URL fără cheie, cod de răspuns, durată.
3. Exemplu de interogare KQL pentru ultimele eșecuri:

   ```kusto
   traces
   | where customDimensions.component == "ingestion"
   | where severityLevel >= 3
   | project timestamp, source = tostring(customDimensions.source),
             run_id = tostring(customDimensions.run_id),
             error_type = tostring(customDimensions.error_type), message
   | order by timestamp desc
   ```
4. **Recuperare.** Erorile temporare (`nasa_unavailable`, `nasa_rate_limited`) sunt reîncercate automat cu exponential backoff. După remedierea unei erori permanente, adminul poate reporni importul din `POST /api/admin/ingestion/{source}/run`. Rularea suplimentară este sigură, pentru că importul este idempotent. Mesajele din dead-letter queue pot fi retrimise după remediere.
5. **Health check-uri.** `/health` (liveness) verifică doar că API-ul pornește. `/health/ready` (readiness) verifică și conexiunea la baza de date.

## 7. Tehnologii

- **Backend:** Python 3.13, FastAPI, Pydantic, SQLAlchemy, Alembic, httpx, BeautifulSoup
- **Testare:** pytest (cu mock pentru sursele externe)
- **Azure:**
  - compute: App Service, Functions;
  - date: Azure SQL Database;
  - mesagerie și email: Service Bus, Communication Services Email;
  - identitate și secrete: Entra External ID, Key Vault, Managed Identity;
  - rețea: Virtual Network, Private Endpoint;
  - observabilitate: Application Insights, Log Analytics, Azure Monitor.
- **Infrastructure as Code:** Terraform, Azure CLI

## 8. Obiectivul final

Rezultatul urmărit este o platformă cloud modulară, care centralizează informații despre evenimente astronomice din surse publice, permite utilizatorilor să le consulte și să le filtreze și îi notifică automat când apar evenimentele care îi interesează.

AstroAlert demonstrează astfel integrarea componentelor de compute, storage, networking, securitate, identitate, messaging, serverless și observabilitate din Microsoft Azure într-o aplicație cu un domeniu de utilizare concret. Proiectul este totodată o bază tehnică pentru dezvoltări ulterioare în domeniul software-ului astronomic și al aplicațiilor Space Tech.
