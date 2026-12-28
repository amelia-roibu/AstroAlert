# AstroAlert
### Platformă cloud pentru monitorizarea evenimentelor astronomice

**Disciplina:** Cloud Computing cu Microsoft Azure  
**Repository:** [GitHub – AstroAlert](https://github.com/amelia-roibu/AstroAlert)  
**Domeniu:** Cloud Computing · Astronomie · Software Engineering

**Rulare locală:** [Pornire locală (Quick Start)](#pornire-locală-quick-start)

## 1. Descrierea proiectului

AstroAlert este o platformă software destinată monitorizării și afișării evenimentelor astronomice, utilizând date furnizate de surse publice, în special NASA.

Platforma centralizează informații despre diferite fenomene astronomice. Utilizatorii pot consulta și filtra evenimentele prin API. Utilizatorii autentificați își pot defini abonamente, iar în etapele următoare vor primi alerte pe baza lor, de exemplu „anunță-mă când un asteroid potențial periculos trece la mai puțin de 1.000.000 km de Pământ”.

**Stadiul proiectului.** Documentul descrie atât ce funcționează acum, cât și ce urmează, cu aceste etichete:

| Etichetă | Ce cuprinde |
|---|---|
| **Implementat local** | importul celor cinci categorii de evenimente prin joburi rulate manual sau programate de un worker local, evidența rulărilor (`ingestion_runs`), scrierea evenimentelor noi NEO și DONKI în `outbox`, baza de date cu migrări, API-ul de consultare cu filtre, `/health` și `/health/ready`, validarea token-urilor JWT, tabela `users`, furnizorul local de identitate (doar pentru dezvoltare), `GET /api/me`, endpoint-urile de admin pentru importuri, abonamentele (`/api/subscriptions`), linkul semnat de dezabonare, regulile de potrivire dintre evenimente și abonamente, șabloanele de email și scrierea lor ca fișiere `.eml`, notificările la apariție (procesarea mesajelor din `outbox`), reamintirile zilnice, istoricul notificărilor (`GET /api/me/notifications`), evenimentele viitoare potrivite unui abonament, interfața web cu login și paginile de evenimente, abonamente, notificări, administrare și dezabonare (`web/`), testele |
| **Planificat local** | logurile JSON, reîncercarea automată |
| **Țintă Azure** | găzduirea și serviciile din secțiunea 3.2; nicio resursă Azure nu este creată încă |

## Pornire locală (Quick Start)

Aplicația rulează complet local, cu SQLite. Nu este nevoie de cont Azure sau de Docker.

**Cerințe:** Python 3.13 (versiunea cu care este testat proiectul), Git și acces la internet pentru instalare și pentru importurile din surse externe.

### 1. Clonare și instalare

Windows PowerShell:

```powershell
git clone https://github.com/amelia-roibu/AstroAlert.git
cd AstroAlert
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
Copy-Item .env.example .env
```

Dacă PowerShell blochează scriptul de activare, rulează întâi `Set-ExecutionPolicy -Scope Process RemoteSigned`, valabil doar pentru fereastra curentă.

Linux/macOS:

```bash
git clone https://github.com/amelia-roibu/AstroAlert.git
cd AstroAlert
python3.13 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
cp .env.example .env
```

`requirements-dev.txt` include și dependențele de test. Pentru a rula doar aplicația este suficient `requirements.txt`. Comenzile următoare sunt aceleași pe toate sistemele și se rulează din folderul proiectului, cu mediul virtual activat.

### 2. Configurare

API-ul, joburile și Alembic citesc aceeași configurare din fișierul `.env`. Variabilele setate deja în terminal au prioritate. `.env` este ignorat de Git și nu trebuie publicat.

| Variabilă | Implicit | Rol |
|---|---|---|
| `DATABASE_URL` | `astroalert.db` în folderul proiectului | alt fișier SQLite, cu cale absolută, de exemplu `sqlite:///C:/date/astroalert.db` (Windows) sau `sqlite:////home/user/astroalert.db` (Linux/macOS) |
| `DONKI_BASE_URL` | serverul CCMC | adresa NASA DONKI; nu cere cheie |
| `DONKI_LOOKBACK_DAYS` | `30` | câte zile importă `solar-flares` și `cmes` (1–60) |
| `AUTH_ISSUER`, `AUTH_AUDIENCE`, `AUTH_JWKS_URL` | goale | validarea token-urilor JWT (secțiunea 5.1); nu sunt secrete și nu sunt necesare pentru endpoint-urile publice |
| `WEB_ORIGIN` | goală | adresa interfeței web, de exemplu `http://127.0.0.1:5173`; fără ea browserul nu lasă interfața să citească răspunsurile API-ului (pasul 7) |
| `EMAIL_SENDER` | `local` | cum se trimit emailurile; deocamdată există doar `local`, care scrie fișiere `.eml` și nu trimite nimic în rețea |
| `EMAIL_OUTPUT_DIR` | `.emails` în folderul proiectului | folderul fișierelor `.eml`; o cale relativă se calculează față de proiect |
| `EMAIL_FROM` | `alerts@astroalert.example` | adresa expeditorului, fără nume |
| `UNSUBSCRIBE_URL` | `http://127.0.0.1:8000/unsubscribe` | adresa paginii de dezabonare; implicit pagina simplă a API-ului, pe portul lui. Pentru pagina din interfața web: `http://127.0.0.1:5173/unsubscribe` (pasul 7) |
| `UNSUBSCRIBE_SECRET` | goală | cheia secretă care semnează linkul de dezabonare, cel puțin 32 de caractere, aceeași pentru worker și API |
| `APP_ENV` | goală | doar valoarea exactă `development` activează furnizorul local de identitate (pasul 5); nu se setează niciodată pe un server public |
| `DEV_IDENTITY_PASSWORD` | goală | parola comună a utilizatorilor locali predefiniți; fără ea login-ul local răspunde `503` |

**Emailurile au nevoie de `UNSUBSCRIBE_SECRET`.** Fără ea, worker-ul importă date, dar nu trimite niciun email, iar motivul apare în log la fiecare verificare la care există un mesaj deschis în `outbox` sau o reamintire de trimis. Mesajele din `outbox` așteaptă, dar pot expira între timp, iar reamintirile unei zile se pierd dacă valoarea nu este adăugată până la sfârșitul zilei UTC. Comanda de mai jos generează o valoare, care se scrie în `.env` pe linia `UNSUBSCRIBE_SECRET=`:

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

### 3. Crearea bazei de date

```bash
alembic upgrade head
```

Comanda creează baza SQLite și toate tabelele. Aceeași comandă actualizează o bază existentă după o versiune nouă. Schema se creează doar prin migrări.

### 4. Importul datelor

API-ul citește doar date deja salvate, deci pe o bază nouă endpoint-urile întorc liste goale până la rularea joburilor:

```bash
python -m app.jobs ingest neo
python -m app.jobs ingest eclipses
python -m app.jobs ingest meteor-showers
python -m app.jobs ingest solar-flares
python -m app.jobs ingest cmes
```

| Job | Ce importă | Internet |
|---|---|:-:|
| `neo` | apropierile de Pământ sub 0,05 au (7,5 milioane km), din ultimele 7 zile și următoarele 60 | da |
| `eclipses` | toate eclipsele din 2011–2050 | da |
| `meteor-showers` | cele nouă ploi principale, 2011–2050 | nu (set de date local) |
| `solar-flares` | ultimele `DONKI_LOOKBACK_DAYS` zile | da |
| `cmes` | ultimele `DONKI_LOOKBACK_DAYS` zile | da |

Nicio sursă nu cere o cheie API. Un job se termină cu codul 0 la succes și 1 la eșec. Poate fi rulat din nou oricând: evenimentele existente sunt actualizate, nu duplicate.

**Importuri programate.** În locul comenzilor de mai sus se poate porni worker-ul local, într-un terminal separat de API:

```bash
python -m app.worker
```

| Sursă | Program (UTC) |
|---|---|
| `neo` | la 00:00, 06:00, 12:00 și 18:00 |
| `solar-flares` | la 00:15, 06:15, 12:15 și 18:15 |
| `cmes` | la 00:30, 06:30, 12:30 și 18:30 |
| `eclipses` | pe 1 ale lunii, la 05:00 |
| `meteor-showers` | pe 1 ianuarie, la 04:00 |

La pornire, worker-ul rulează o dată fiecare sursă care nu are încă un import reușit în perioada curentă (intervalul de 6 ore, luna sau anul, în UTC). Contează și importurile făcute din linia de comandă. La fiecare 30 de secunde preia și cererile cu starea `requested` din `ingestion_runs`, apoi trimite notificările pentru evenimentele noi, ca fișiere `.eml` în `.emails/`. La prima verificare din fiecare zi UTC trimite și reamintirile zilei (secțiunea 3.3). Importurile rulează pe rând, iar unul eșuat este înregistrat și nu oprește worker-ul. Oprirea se face cu Ctrl+C, după ce se termină importul în curs. Este suficient un singur worker: doi porniți simultan ar repeta importurile programate. Datele nu se dublează, cu o excepție rară: dacă JPL corectează momentul unei apropieri chiar între două importuri `neo` simultane, ea poate apărea de două ori.

**Demonstrație fără internet.** După ce joburile au rulat o dată, API-ul funcționează fără internet, din baza salvată. Pe o bază nouă, fără internet, se poate importa `meteor-showers`.

### 5. Pornirea API-ului

```bash
uvicorn app.main:app --reload
```

Documentația interactivă (Swagger) este la <http://127.0.0.1:8000/docs>, iar `http://127.0.0.1:8000/health/ready` confirmă că API-ul a pornit și că are acces la baza de date. Exemple care pot fi deschise direct în browser:

| Endpoint | Exemplu |
|---|---|
| NEO | <http://127.0.0.1:8000/api/neo?min_diameter_km=0.1> |
| Eclipse solare | <http://127.0.0.1:8000/api/eclipses/solar?year=2026&eclipse_subtype=total> |
| Eclipse lunare | <http://127.0.0.1:8000/api/eclipses/lunar?year=2026> |
| Ploi de meteoriți | <http://127.0.0.1:8000/api/meteor-showers?year=2026&min_zhr=100> |
| Explozii solare | <http://127.0.0.1:8000/api/solar-flares?min_class=M> |
| CME | <http://127.0.0.1:8000/api/cmes?min_speed_km_s=500> |

Fără `start_date` și `end_date`, NEO afișează ziua curentă și următoarele 7 zile, iar exploziile solare și CME ultimele 30 de zile. Dacă importul a fost făcut cu mai multe zile în urmă, rulează din nou joburile sau trimite explicit intervalul, de exemplu `/api/cmes?start_date=2026-12-01&end_date=2026-12-20`.

**Login local (opțional).** Doar `GET /api/me`, abonamentele și endpoint-urile de admin cer autentificare. Pentru a le încerca fără Entra, adaugă în `.env` aceste linii (sunt comentate la finalul `.env.example`) și alege o parolă:

```
APP_ENV=development
DEV_IDENTITY_PASSWORD=<o parolă aleasă de tine>
AUTH_ISSUER=http://127.0.0.1:8000/dev/identity
AUTH_AUDIENCE=astroalert-api
AUTH_JWKS_URL=http://127.0.0.1:8000/dev/identity/jwks
```

Portul din adrese trebuie să fie cel pe care rulează API-ul. Dacă în terminal este setat `HTTP_PROXY`, adaugă `NO_PROXY=127.0.0.1,localhost`, pentru că API-ul își descarcă singur cheile de la această adresă. După repornirea API-ului, în Swagger: `POST /dev/identity/login` cu utilizatorul `user`, `user2` sau `admin`, apoi copiază `access_token` în **Authorize** și apelează `GET /api/me`. Token-ul este valabil o oră. Detaliile și limitele sunt în secțiunea 5.1.

**Importuri cerute din API (rolul `Admin`).** Cu un token al utilizatorului `admin`:

| Endpoint | Rol |
|---|---|
| `POST /api/admin/ingestion/{source}/run` | cere un import pentru `neo`, `eclipses`, `meteor-showers`, `solar-flares` sau `cmes`; răspunde `202` cu id-ul rulării |
| `GET /api/admin/ingestion/runs` | rulările, cele mai noi primele; filtre `source` și `status`, paginare cu `limit` (1–200, implicit 50) și `offset` |
| `GET /api/admin/ingestion/runs/{run_id}` | o rulare, inclusiv mesajul erorii |

`POST` nu execută importul, doar înregistrează cererea. Ea rămâne `requested` până când o preia worker-ul (`python -m app.worker`), care trebuie pornit separat. Un worker liber o preia în cel mult 30 de secunde; dacă rulează alt import, cererea își așteaptă rândul. API-ul nu știe dacă worker-ul este pornit.

**Abonamente (orice utilizator autentificat).** Un abonament este o regulă de alertă. Cât timp rulează worker-ul, un eveniment nou NEO, explozie solară sau CME care se potrivește (secțiunea 4.2) produce un email local (secțiunea 4.4). Pentru eclipse și ploi de meteoriți, emailul este o reamintire trimisă cu `remind_days_before` zile înainte.

| Endpoint | Rol |
|---|---|
| `POST /api/subscriptions` | creează un abonament activ; răspunde `201`, cu adresa lui în `Location` |
| `GET /api/subscriptions` | abonamentele proprii, cele mai noi primele; filtre `event_type` și `is_active`, paginare cu `limit` (1–200, implicit 50) și `offset` |
| `GET /api/subscriptions/{id}` | un abonament propriu |
| `GET /api/subscriptions/{id}/matching-events` | evenimentele viitoare care se potrivesc deja abonamentului; doar citire, paginare cu `limit` și `offset` |
| `PATCH /api/subscriptions/{id}` | modifică criteriile, `remind_days_before` sau `is_active` |
| `DELETE /api/subscriptions/{id}` | îl șterge definitiv, împreună cu istoricul notificărilor lui; răspunde `204` |
| `GET /api/admin/subscriptions` | doar `Admin`, doar citire: abonamentele tuturor, fără email; în plus, filtrul `user_id` |
| `GET /api/me/notifications` | notificările abonamentelor proprii, cele mai noi primele; paginare cu `limit` și `offset` |

Dezabonarea din email nu cere autentificare: linkul deschide pagina `/unsubscribe`, iar butonul ei apelează `POST /api/unsubscribe` (secțiunea 4.4). API-ul trebuie să fie pornit.

Exemplu de corp pentru `POST /api/subscriptions`: `{"event_type": "NEO", "hazardous_only": true, "max_distance_km": 1000000}`. Criteriile și regulile sunt în secțiunea 4.2.

**Istoricul notificărilor și evenimentele potrivite.** Ambele endpoint-uri cer un token și primesc `limit` (1–200, implicit 50) și `offset` (implicit 0). O valoare în afara limitelor dă `422`. Exemple, cu token-ul în variabila `TOKEN`:

```bash
curl -H "Authorization: Bearer $TOKEN" "http://127.0.0.1:8000/api/me/notifications?limit=20"
curl -H "Authorization: Bearer $TOKEN" "http://127.0.0.1:8000/api/subscriptions/1/matching-events?limit=20&offset=20"
```

Câmpurile și regulile sunt în secțiunea 4.5.

### 6. Testele

```bash
pytest -q -W error
pytest -m network
```

Prima comandă rulează suita obișnuită, cu sursele externe simulate și pe baze de date temporare, fără să atingă `astroalert.db`. A doua rulează separat testele marcate `network`, care contactează serverele NASA reale și au nevoie de internet.

**Integritatea testelor.** Înaintea unui PR se verifică dacă modificările slăbesc suita:

```bash
git fetch origin
python tools/verification/check_test_integrity.py --base origin/main
```

Scriptul compară fișierele din folderul de lucru, inclusiv cele fără commit, cu punctul în care branch-ul s-a desprins din `origin/main`. Are nevoie de istoricul Git complet. Citește testele fără să le ruleze, deci nu înlocuiește `pytest`.

| Cod de ieșire | Semnificație |
|---|---|
| `0` | nicio încălcare nejustificată; pot exista avertismente, care trebuie citite |
| `1` | încălcări nejustificate: teste șterse, excluderi noi (`skip`, `xfail`, `network`), setări pytest schimbate, comenzi de test scoase din CI sau teste care nu mai pot fi citite |
| `2` | verificarea nu s-a putut face, deci nu este un rezultat bun |

O încălcare intenționată se justifică în `tools/verification/integrity_exceptions.toml`, cu fișierul, regula și motivul. Excepția este valabilă doar în PR-ul care o adaugă. Scriptul rulează și în GitHub Actions, la fiecare PR. Nu detectează orice slăbire, de exemplu o toleranță mai mare sau o valoare așteptată schimbată, deci recenzia rămâne necesară.

### 7. Interfața web

Interfața din `web/` este o aplicație separată, care apelează API-ul din browser. Are login și câte o pagină pentru fiecare tip de eveniment, care nu cere login. După login apar paginile de abonamente și notificări. Adminul are în plus pagina importurilor, iar pagina de dezabonare nu cere login. Are nevoie de [Node.js](https://nodejs.org/) 22.12 sau mai nou (ori 20.19+ din seria 20).

1. În `.env`-ul API-ului, adaugă adresa interfeței, apoi repornește API-ul:

   ```
   WEB_ORIGIN=http://127.0.0.1:5173
   ```

   Pentru login sunt necesare și cele cinci linii de la „Login local” (pasul 5).
2. Într-un terminal separat de API:

   ```bash
   cd web
   npm ci
   npm run dev
   ```

3. Deschide <http://127.0.0.1:5173> și intră ca `user`, `user2` sau `admin`, cu parola din `DEV_IDENTITY_PASSWORD`.

- **Adresa trebuie să fie exact cea din `WEB_ORIGIN`.** Pentru browser, `localhost` și `127.0.0.1` sunt adrese diferite. O valoare scrisă greșit (`*`, o cale, `/` la final, `http` în afara calculatorului propriu) oprește pornirea API-ului, cu un mesaj care explică formatul. Dacă portul 5173 este ocupat, interfața nu pornește pe altul.
- **Altă adresă a API-ului** se setează în `web/.env`, după modelul `web/.env.example`: `VITE_API_URL=http://127.0.0.1:8001`. Valorile `VITE_*` ajung în codul trimis browserului, deci nu pot fi secrete.
- **Token-ul** este păstrat în `sessionStorage`: rezistă la reîncărcarea paginii și dispare la închiderea tabului (redeschiderea unui tab închis îl poate readuce). Când API-ul îl refuză, este șters și se cere un login nou. Un script străin ajuns în pagină l-ar putea citi, dar token-ul este valabil cel mult o oră.
- **Paginile de evenimente** arată cele șase liste (asteroizi, eclipse solare, eclipse lunare, ploi de meteoriți, explozii solare, CME), cu filtrele din API. Filtrarea o face API-ul. Un clic pe un eveniment îi deschide detaliile în aceeași pagină.
  - Filtrele și evenimentul deschis sunt în adresa paginii, deci pot fi trimise ca link. Dacă filtrele din link nu mai includ evenimentul, pagina arată acest lucru.
  - Orele apar în fusul browserului, cu ora UTC alături. Zilele nu sunt convertite: pentru asteroizi API-ul trimite doar data, iar o conversie ar putea arăta ziua greșită.
  - Ora eclipselor este în TD, cu puțin peste un minut înaintea UTC. Pagina arată ora TD din catalog, iar orele locală și UTC sunt marcate cu ≈, pentru că ignoră această diferență.
- **Paginile de abonamente și notificări** cer login.
  - Formularul arată doar criteriile tipului ales. Tipul nu se poate schimba după creare.
  - Regulile le verifică API-ul, iar mesajele lui de validare apar lângă câmpuri.
  - Pagina unui abonament arată evenimentele viitoare potrivite, imediat după creare și oricând după aceea. Pentru explozii solare și CME lista este de obicei goală, pentru că NASA le publică după ce au început.
  - Ștergerea unui abonament îi șterge și notificările, deci cere o confirmare.
  - Dacă sesiunea expiră, pagina cere din nou login-ul și apoi revine unde era. Ce era scris într-un formular nesalvat se pierde.
- **Pagina importurilor** (`/admin/runs`) apare doar pentru rolul `Admin`. Arată rulările și erorile lor și poate cere un import. Cererea este doar înregistrată: o execută worker-ul, când este pornit. Cât timp lista afișată are o rulare în așteptare sau în curs, se actualizează singură la 5 secunde.
- **Pagina de dezabonare** (`/unsubscribe`) dezactivează abonamentul din link doar după apăsarea butonului. Linkurile din emailuri duc implicit la pagina simplă a API-ului, care merge și fără interfața web. Pentru pagina din interfață, setează `UNSUBSCRIBE_URL=http://127.0.0.1:5173/unsubscribe` și repornește worker-ul. Linkurile trimise deja rămân valabile.
- **Rolurile afișate sunt doar informative.** Accesul este decis de API la fiecare cerere.
- `npm run build` verifică tipurile și creează versiunea finală în `web/dist/`. Rulează și în CI. Interfața nu are teste automate; paginile se verifică manual.

## 2. Funcționalități

Platforma integrează cinci categorii de evenimente astronomice, toate implementate local, și abonamente cu notificări prin email:

- **Near-Earth Objects (NEO)** *(implementat)*: asteroizii care se apropie de Pământ, cu distanța, viteza, dimensiunea și potențialul periculos (sursa: NASA JPL).
- **Eclipse solare și lunare** *(implementat)*: evenimentele din cataloagele NASA, cu tipul eclipsei, magnitudinea, seria Saros, durata și regiunile de vizibilitate.
- **Ploi de meteoriți** *(implementat)*: cele nouă ploi principale din calendarul IMO (International Meteor Organization), cu perioada de activitate, maximul nominal prezis și rata orară (ZHR) (sursa: set de date fix în `app/data/meteor_showers.json`).
- **Explozii solare (solar flares)** *(implementat)*: clasa (A, B, C, M, X), începutul, maximul, sfârșitul și regiunea activă (sursa: NASA DONKI).
- **Ejecții coronale de masă (CME)** *(implementat)*: momentul începerii, viteza, unghiul, tipul de viteză și impactul cu Pământul estimat de modelul WSA-ENLIL (sursa: NASA DONKI).
- **Abonamente și notificări** *(implementate local: abonamentele, potrivirea lor cu evenimentele, notificările la apariție și reamintirile)*: utilizatorul autentificat își definește reguli de alertă. Primește un email când apare un eveniment nou care le respectă (NEO, DONKI) sau o reamintire cu câteva zile înaintea unui eveniment previzibil (eclipse, ploi de meteoriți).

**Sursa datelor NEO.** Apropierile vin din JPL [Close-Approach Data](https://ssd-api.jpl.nasa.gov/doc/cad.html) (CAD), iar clasificarea ca potențial periculos din [Small-Body Database](https://ssd-api.jpl.nasa.gov/doc/sbdb_query.html) (SBDB). Inițial s-a folosit NASA NeoWs. O comparație pentru 2 noiembrie 2026 – 10 ianuarie 2027, făcută pe 28 decembrie 2026, a arătat că îi lipsesc aproape toate apropierile mici:

| Distanța maximă | Apropieri în CAD | Găsite și în NeoWs |
|---|---|---|
| 1 milion km | 85 | 0 |
| 0,05 au (7,5 milioane km) | 360 | 9 |
| 0,5 au | 1102 | 293 |

Potrivirea s-a făcut după desemnare și dată, deci câteva perechi pot lipsi din ultima coloană.

**Limitări cunoscute ale datelor NEO:**

- Se importă doar apropierile de Pământ sub 0,05 au. Un abonament cu `max_distance_km` mai mare primește tot numai aceste apropieri.
- Mulți asteroizi mici sunt descoperiți târziu. Din 83 de apropieri trecute, sub 1 milion km, 38 au fost observate prima dată după trecere, deci nicio alertă nu putea ajunge la timp.
- Diametrul este o estimare: limita superioară calculată din magnitudinea absolută H, pentru o suprafață întunecată (albedo 0,05), ca în NeoWs. Mărimea reală poate fi mult mai mică.
- O apropiere al cărei asteroid nu are încă H sau clasificarea în SBDB este sărită, cu un avertisment în log, și reîncercată la importul următor.
- Data apropierii este în scala de timp TDB, cu aproximativ un minut înaintea UTC.
- Când JPL corectează momentul unei apropieri cu cel mult 10 zile, evenimentul existent este actualizat. Identificatorul folosește desemnarea provizorie, care se păstrează când asteroidul primește un număr. Dacă JPL schimbă chiar desemnarea sau mută apropierea cu mai mult de 10 zile, apare un eveniment nou.
- O apropiere pe care JPL o retrage sau o recalculează peste 0,05 au rămâne în baza de date cu ultimele valori importate.

**Limitări cunoscute ale sursei DONKI pentru explozii solare** (verificate în decembrie 2026):

- DONKI este o bază de date de cercetare a NASA (Moon to Mars Space Weather Analysis Office și CCMC), nu un catalog complet al tuturor exploziilor solare. Sursa oficială a guvernului SUA pentru vremea spațială este NOAA Space Weather Prediction Center (SWPC).
- O cerere DONKI acoperă cel mult 60 de zile. Jobul importă ultimele 30 de zile, inclusiv ziua curentă UTC (configurabil prin `DONKI_LOOKBACK_DAYS`, între 1 și 60). Corecțiile făcute de DONKI pentru zile mai vechi decât fereastra nu mai sunt preluate.
- Sfârșitul exploziei (`end_time`) și regiunea activă (`active_region`) pot lipsi. Aplicația le păstrează atunci goale.

**Ejecții coronale de masă (CME) din DONKI: ce se păstrează și cum** (date verificate în decembrie 2026):

- **Limitări.** Aceleași ca la exploziile solare: DONKI este o bază de date de cercetare, nu sursa oficială, iar jobul `cmes` importă doar ultimele 30 de zile (`DONKI_LOOKBACK_DAYS`, între 1 și 60). DONKI își revizuiește analizele și simulările, deci valorile unui CME se pot schimba de la un import la altul. Rezultatele WSA-ENLIL din DONKI sunt estimări de model, produse de cercetare preliminare publicate de NASA prin CCMC și Moon to Mars Space Weather Analysis Office, nu prognoze operaționale garantate. Sursa oficială a guvernului SUA pentru prognozele de vreme spațială este NOAA Space Weather Prediction Center (SWPC).
- **Tipul de viteză (SCORE).** `cme_type` este valoarea `type` din analiza DONKI aleasă, păstrată exact. Aplicația nu o recalculează din viteză. Semnificațiile claselor, după FAQ-ul CCMC (Evans et al., 2013, *Space Weather* 11, 333–334):

  | Tip | Nume | Viteză |
  |---|---|---|
  | S | – | sub 500 km/s |
  | C | Common | 500–999 km/s |
  | O | Occasional | 1000–1999 km/s |
  | R | Rare | 2000–2999 km/s |
  | ER | Extremely Rare | peste 3000 km/s |

  Pentru orice viteză, inclusiv una aflată la limita dintre clase, tipul trimis de DONKI rămâne cel valabil.
- **Analiza reprezentativă** (regulă internă AstroAlert). Un CME poate avea mai multe analize. Contează doar cele care au un link numeric `/CMEAnalysis/{n}/` și un moment de trimitere valid. Analizele identice care apar de mai multe ori se păstrează o dată. Un ID care apare cu conținut diferit este exclus complet și se scrie în log `DONKI duplicate conflict: CME <id> CMEAnalysis <n> excluded`, fără ca importul să se oprească. Dintre analizele rămase se alege, în această ordine: cea marcată *most accurate*, apoi cea pentru marginea frontală (`LE`), apoi cea trimisă cel mai recent, apoi ID-ul cel mai mare. Viteza, unghiul, tipul, `analysis_feature_code` și `analysis_submission_time` vin din această analiză. Fără nicio analiză validă, aceste câmpuri rămân goale.
- **Simularea WSA-ENLIL folosită pentru Pământ** (regulă internă AstroAlert, bazată pe datele observate; nu este o convenție CCMC). Se iau simulările din toate analizele rămase, deduplicate la fel. O simulare poate fi aleasă doar dacă este completă: are momentul finalizării, un ID numeric, valoarea `au` numerică, indicatorii `isEarthGB` și `isEarthMinorImpact` și câmpul `estimatedShockArrivalTime` (gol sau un moment valid). Câmpul `au` are în datele observate valorile 2.0 și 5.5. Fiecare CME modelat avea o simulare cu 2.0, iar simulările cu 5.5 dădeau același rezultat pentru Pământ. De aceea au prioritate simulările complete cu `au` = 2.0. Fără ele se ia `au` cel mai mic. În ambele cazuri se alege apoi simularea finalizată cel mai recent, apoi ID-ul cel mai mare.
- **Starea impactului cu Pământul** (`earth_impact`) și valoarea derivată `earth_impact_predicted`, care nu este salvată în baza de date:

  | `earth_impact` | Când | `earth_impact_predicted` |
  |---|---|---|
  | `not_modeled` | nicio analiză nu are simulări | `null` |
  | `incomplete` | există simulări, dar niciuna completă | `null` |
  | `none_or_little` | simulare completă, fără sosire estimată și fără indicatori | `false` |
  | `glancing_blow` | `isEarthGB` adevărat (are prioritate) | `true` |
  | `minor_impact` | `isEarthMinorImpact` adevărat | `true` |
  | `impact` | sosire estimată, fără indicatori | `true` |

  `none_or_little` este o etichetă internă AstroAlert, nu o valoare DONKI. `null` înseamnă că nu există o predicție utilizabilă, nu că impactul este exclus. Cu simularea aleasă se salvează și proveniența ei: `earth_arrival_time`, `earth_impact_model_completion_time`, `earth_impact_simulation_id`, `earth_impact_simulation_au` și `earth_impact_feature_code`.

## 3. Arhitectura

### 3.1 Stadiul actual (implementat local)

Backend-ul este scris în **Python / FastAPI** și are o structură pe straturi:

| Strat | Rol | Module |
|---|---|---|
| API | endpoint-uri REST, validarea parametrilor, coduri de eroare | `app/routers/` |
| Joburi | importul fiecărei surse, pornit din linia de comandă | `app/jobs/` |
| Autentificare | validarea token-urilor JWT, cheile publice (JWKS), utilizatorul curent și rolurile; folosită de `GET /api/me`, de `/api/subscriptions` și de endpoint-urile de admin, iar endpoint-urile de evenimente rămân publice | `app/auth/` |
| Servicii | apelarea NASA, parsare/normalizare, filtrare, potrivirea cu abonamentele, persistență | `app/services/` |
| Emailuri | șabloanele și interfața de trimitere; local, fișiere `.eml` | `app/mail/` |
| Date | modele SQLAlchemy și migrări Alembic | `app/models/`, `migrations/` |
| Contracte | scheme Pydantic pentru request/response | `app/schemas/` |

Modelul de date are o tabelă centrală `astronomical_events`. Detaliile specifice fiecărui tip de eveniment sunt în tabele 1:1 (`neo_approaches`, `eclipse_details`, `meteor_shower_details`, `solar_flare_details`, `cme_details`), așa că un tip nou de eveniment se adaugă fără să modifice structura existentă. Local se folosește SQLite, iar testarea se face cu pytest, cu apelurile către NASA simulate (mock).

În prezent importul este făcut de joburi rulate manual (`python -m app.jobs ingest <sursă>`) sau de worker-ul local (`python -m app.worker`), după program ori la cererea adminului, iar API-ul citește evenimentele doar din baza de date. Arhitectura țintă de mai jos rulează aceleași joburi tot **periodic și separat de API**, în Azure Functions. Astfel, timpul de răspuns al API-ului nu mai depinde de NASA, iar notificările pot fi trimise fără ca vreun utilizator să facă o cerere.

### 3.2 Arhitectura țintă în Azure

> **Stadiu: țintă Azure.** Diagrama și tabelul descriu forma finală a proiectului. Local funcționează deja API-ul, joburile de import și modelul de date al evenimentelor. Celelalte componente nu există încă.

```mermaid
flowchart LR
    user(["Utilizator<br/>(browser / client API)"])
    nasa[("NASA APIs<br/>JPL · DONKI · cataloage eclipse")]

    subgraph azure["Microsoft Azure"]
        entra["Microsoft Entra External ID<br/>(autentificare, emitere JWT)"]

        subgraph vnet["Azure Virtual Network"]
            api["Azure App Service<br/>FastAPI – AstroAlert API"]
            ingest["Azure Functions<br/>Ingestion (Timer trigger)"]
            notify["Azure Functions<br/>Notifier (Service Bus trigger)"]
            sql[("Azure SQL Database<br/>(Private Endpoint)<br/>evenimente + outbox")]
            outboxproc["Procesarea outbox<br/>(mecanism stabilit în M6)"]
        end

        bus{{"Azure Service Bus<br/>topic: new-events<br/>+ dead-letter queue"}}
        kv["Azure Key Vault<br/>(ACS)"]
        acs["Azure Communication Services<br/>Email"]
        ai["Application Insights<br/>+ Log Analytics"]
    end

    user -- "1. login" --> entra
    user -- "2. HTTPS + Bearer JWT" --> api
    api -. "validează semnătura JWT (JWKS)" .-> entra
    api -- "citire evenimente,<br/>CRUD abonamente" --> sql

    ingest -- "fetch periodic" --> nasa
    ingest -- "upsert evenimente + rânduri outbox<br/>(aceeași tranzacție), ingestion_runs" --> sql
    sql -- "rânduri outbox,<br/>după commit" --> outboxproc
    outboxproc -- "event_id pentru<br/>evenimentele noi" --> bus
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
| Interfață web | **Azure Static Web Apps** | Interfața web minimală (`web/`, React + Vite + TypeScript), în engleză. |
| Import date | **Azure Functions**, Timer trigger | Câte o funcție pe sursă de date. Preia, normalizează și salvează evenimentele. Pentru evenimentele noi scrie rânduri în tabela `outbox`, în aceeași tranzacție. Nu publică direct pe Service Bus. Refolosește serviciile existente din `app/services/`. |
| Mesagerie | **Azure Service Bus** (topic `new-events`) | Primește mesajele obținute din `outbox` după commit și decuplează importul de notificare. Mecanismul care procesează `outbox` și publică mesajele se stabilește în etapa Azure (M6). Mesajele care eșuează repetat ajung în dead-letter queue, nu se pierd. |
| Notificări | **Azure Functions**, Service Bus trigger | Găsește abonamentele care se potrivesc evenimentului și trimite emailurile. |
| Email | **Azure Communication Services – Email** | Livrarea efectivă a notificărilor. |
| Date | **Azure SQL Database** | Evenimente, utilizatori, abonamente, istoric de notificări și de rulări ale importului. Accesibilă doar din VNet, prin Private Endpoint. |
| Identitate | **Microsoft Entra External ID** | Conturile utilizatorilor, login și emiterea token-urilor JWT. |
| Secrete | **Azure Key Vault** | Configurația ACS; sursele de date nu cer chei. Serviciile o citesc cu Managed Identity, fără secrete în cod sau în variabile de mediu. |
| Observabilitate | **Application Insights + Log Analytics + Azure Monitor Alerts** | Loguri, trace-uri distribuite, metrici, alerte (vezi secțiunea 6). |
| Infrastructură | **Terraform** (+ Azure CLI) | Toate resursele de mai sus sunt definite ca Infrastructure as Code. |

Tabele adăugate modelului inițial. Toate sunt implementate: `ingestion_runs`, `meteor_shower_details`, `outbox`, `users`, `subscriptions` și `notifications`.

- `users`: id-ul intern, plus `entra_object_id` (claim-ul `oid` din token, unic) și emailul, care este opțional și poate să nu fie unic. Rândul se creează la prima cerere autentificată. Rolurile nu se salvează: se citesc din token la fiecare cerere.
- `subscriptions`: regulile de alertă: `user_id`, `event_type`, `trigger`, `remind_days_before`, `is_active` și câte o coloană pentru fiecare criteriu (secțiunea 4.2). Criteriile nesetate sau care nu țin de tipul ales sunt goale.
- `notifications`: istoricul trimiterilor: `subscription_id`, `event_id`, `status` (`pending`, `sent`, `failed`), `created_at`, `sent_at`. Are constrângerea `UNIQUE(subscription_id, event_id)`, ca să nu se trimită aceeași alertă de două ori. Istoricul nu este permanent: ștergerea unui abonament șterge definitiv și notificările lui, pentru că fiecare notificare depinde de abonamentul ei, iar SQLite poate refolosi id-ul lui. Dezactivarea le păstrează. `GET /api/me/notifications` arată deci doar notificările abonamentelor care încă există.
- `ingestion_runs`: o înregistrare pentru fiecare rulare a importului (vezi secțiunea 6).
- `outbox`: mesajele pentru evenimentele noi NEO și DONKI (`event_id`, `event_type`, `created_at`, `processed_at`), scrise în aceeași tranzacție cu evenimentul. Are constrângerea `UNIQUE(event_id)`, deci un eveniment are cel mult un mesaj. `processed_at` gol înseamnă mesaj neprocesat.
- `meteor_shower_details`: detaliile ploilor de meteoriți (1:1 cu `astronomical_events`).

### 3.3 Decizii pentru etapa locală

> **Stadiu: parțial implementat.** Funcționează joburile, worker-ul care le programează, `.env`, sursele de date, contractul API, scrierea în `outbox`, validarea token-urilor JWT, furnizorul local de identitate, abonamentele, potrivirea lor cu evenimentele, emailurile scrise local, notificările la apariție și reamintirile. Din interfața web funcționează login-ul și paginile de evenimente, abonamente, notificări, administrare și dezabonare.

- **Fiecare serviciu Azure va sta în spatele unei interfețe mici, cu o implementare locală**, înlocuită de cea Azure în etapa finală:

  | Azure | Echivalent local | Stadiu |
  |---|---|---|
  | Functions (codul importului) | joburi `python -m app.jobs ingest <sursă>`, rulate manual | implementat local |
  | Functions (Timer trigger) | un worker local care programează joburile (`python -m app.worker`, APScheduler) | implementat local |
  | Service Bus | tabela `outbox`, citită de notifier | implementat local |
  | Communication Services Email | emailuri scrise ca fișiere `.eml` într-un folder configurabil | implementat local (secțiunea 4.4) |
  | Entra External ID | un furnizor de identitate de dezvoltare, care emite token-uri JWT locale | implementat local |
  | Key Vault | fișierul `.env` | implementat local |

- **Outbox tranzacțional** *(implementat local)*. Un eveniment nou NEO sau DONKI și mesajul lui se scriu în aceeași tranzacție, deci evenimentul nu poate fi salvat fără mesajul de notificare. Evenimentele care existau în baza de date înainte de introducerea tabelei nu primesc mesaje. Service Bus este doar mijlocul de transport.
- **Data canonică a evenimentului.** `astronomical_events.start_date` este data după care se filtrează, se sortează și se trimit reamintirile: data apropierii (NEO), data eclipsei, data maximului (ploi de meteoriți) sau data începerii, în UTC (explozii solare și CME).
- **Două tipuri de notificări** *(implementate local)*:
  - la apariție, pentru NEO și DONKI: doar aceste tipuri primesc rânduri în `outbox`;
  - reamintire cu N zile înainte de data canonică (implicit 7), pentru eclipse și ploi de meteoriți, care sunt cunoscute cu ani înainte. Ele nu primesc rânduri în `outbox`.
- **Reamintirile se verifică o dată pe zi** *(implementat local)*, la prima verificare a worker-ului din ziua UTC respectivă. O eroare de configurare sau a bazei de date reia verificarea după 30 de secunde, în aceeași zi.
  - Se trimit doar în ziua aflată cu exact `remind_days_before` zile calendaristice înaintea datei canonice. O zi ratată nu se recuperează: un abonament creat după data reamintirii nu primește email pentru acel eveniment, iar dacă nicio verificare nu are loc în ziua respectivă, reamintirea se pierde. Așa se întâmplă când worker-ul este oprit toată ziua sau când este pornit chiar înainte de miezul nopții (UTC), iar importurile de la pornire se termină după. Un abonament sau un eveniment adăugat chiar în ziua reamintirii, după verificare, este luat în calcul doar dacă worker-ul este repornit în aceeași zi.
  - Fiecare abonament primește cel mult o reamintire pentru un eveniment, chiar dacă `remind_days_before` se schimbă ulterior. Excepție: identificatorul unei eclipse conține data ei, deci o dată corectată de NASA ar apărea ca un eveniment nou, cu altă reamintire.
  - Stările din tabela `notifications` și regula „cel mult un email” sunt cele din secțiunea 4.1. Diferența este că, după o oprire sau o eroare, reamintirile netrimise se reiau doar până la sfârșitul aceleiași zile UTC.
  - Data eclipselor este în TD, cu aproximativ un minut înaintea UTC. Diferența nu schimbă ziua la nicio eclipsă din setul 2011–2050: orele maximului sunt între 00:26 și 23:56 TD.
- **Doar evenimentele noi declanșează alerte** *(implementat local)*. Actualizarea unui eveniment existent nu creează un mesaj în `outbox` și nu trimite email (limitare asumată). Un email la apariție pleacă numai pentru evenimentele apărute după crearea abonamentului; cele viitoare, deja existente, se pot vedea cu `GET /api/subscriptions/{id}/matching-events`, fără email (secțiunea 4.5).
- **Un CME așteaptă simularea** *(implementat local)*. Mesajul lui se procesează când există o simulare completă sau, cel târziu, la 24 de ore de la începutul CME-ului, ca emailul să conțină efectul estimat asupra Pământului. O predicție schimbată după trimiterea emailului nu se mai anunță.
- **Mesajele prea vechi se închid fără email** *(implementat local)*: un NEO a cărui dată de apropiere a trecut, o explozie solară sau un CME început cu peste 72 de ore în urmă. Astfel, o bază nouă sau o pauză lungă a worker-ului nu produce emailuri despre evenimente depășite. Numărul lor apare în log.
- **Importuri cerute de admin** *(implementat local)*. Endpoint-ul de admin creează o cerere de rulare (`requested`, răspuns `202 Accepted`). Procesul de import o preia; API-ul nu apelează niciodată sursele externe și nici nu încarcă codul care o face. Dacă pentru aceeași sursă există deja o cerere care așteaptă, răspunsul conține id-ul ei, ca apăsările repetate să nu adune importuri identice. Verificarea și inserarea nu sunt atomice: cererile simultane pentru aceeași sursă pot crea mai multe rulări `requested`. Worker-ul le execută pe toate, pe rând, iar o cerere ulterioară o primește pe cea mai veche dintre cele care încă așteaptă. Importurile sunt idempotente, deci evenimentele nu se dublează, dar rulările în plus repetă munca și cererile către sursă.
- **Surse de date:**
  - NEO: NASA JPL (CAD și SBDB), fără cheie;
  - eclipse: toate cataloagele NASA pentru 2011–2050, reîmprospătate la fiecare rulare a jobului, programată lunar;
  - DONKI: explozii solare (FLR) și ejecții coronale (CME). Datele vin de pe serverul CCMC (`https://ccmc.gsfc.nasa.gov/DONKI-API/get`, configurabil prin `DONKI_BASE_URL`), care nu cere cheie API. Exploziile solare sunt importate de jobul `solar-flares`, iar CME de jobul `cmes`;
  - ploi de meteoriți: un set de date fix, bazat pe *IMO Meteor Shower Calendar 2026* (tabelul 5). Maximul anual este calculat din longitudinea solară publicată și este un maxim nominal prezis; ZHR este rata tipică la maxim. Ani suportați: 2011–2050, ca la eclipse.
- **Contractul API:**
  - `GET /api/neo` primește `start_date` și `end_date` și citește doar din baza de date (secțiunea 4.3);
  - eclipsele și ploile de meteoriți acceptă anii 2011–2050;
  - `GET /api/solar-flares` și `GET /api/cmes` primesc un interval de date între 2010-01-01 și 2100-12-31 (secțiunea 4.3);
  - răspunsurile păstrează formatul `total_events` / `matched_events` / `events`.
- **Interfața web** *(implementată local)* este minimală, în `web/` (React + Vite + TypeScript). În Azure va fi găzduită în Static Web Apps. Interfața și emailurile sunt în engleză.

## 4. Fluxuri principale de date

### 4.1 Import periodic → salvare → notificarea abonaților

> **Stadiu: parțial implementat.** Local funcționează pașii 1–8: worker-ul pornește jobul la ora programată, iar jobul descarcă, validează și salvează datele împreună cu mesajele din `outbox`, apoi își înregistrează rularea. Tot worker-ul citește direct tabela `outbox`, fără Service Bus (pașii 9 și 11), alege abonamentele și scrie emailurile ca fișiere `.eml` (pașii 13–15 și 17). Functions, Service Bus și ACS Email sunt țintă Azure.

Exemplu pentru NEO, în forma finală. Funcția rulează la 6 ore, iar celelalte surse au propriul program: cataloagele de eclipse se reîmprospătează lunar, iar CME de patru ori pe zi.

```mermaid
sequenceDiagram
    autonumber
    participant T as Timer (la 6 ore, UTC)
    participant F as Function: ingest-neo
    participant N as NASA JPL
    participant DB as Azure SQL
    participant O as Procesarea outbox (M6)
    participant SB as Service Bus (new-events)
    participant NF as Function: notifier
    participant E as ACS Email
    participant U as Utilizator abonat

    T->>F: declanșare
    F->>DB: INSERT ingestion_runs (status = running)
    F->>N: GET /cad.api, apoi /sbdb_query.api
    N-->>F: apropierile sub 0,05 au și clasificarea asteroizilor
    F->>F: transformare + validare Pydantic
    F->>DB: upsert asteroids / astronomical_events / neo_approaches
    Note over F,DB: cheia de unicitate (source, external_id)<br/>face importul idempotent
    F->>DB: INSERT outbox { event_id, event_type } per eveniment NOU
    Note over F,DB: evenimentul și mesajul din outbox<br/>sunt salvate în aceeași tranzacție
    F->>DB: UPDATE ingestion_runs (succeeded, fetched, inserted, updated)

    O->>DB: citește rândurile outbox neprocesate (după commit)
    O->>SB: publică un mesaj { event_id, event_type } per rând
    O->>DB: UPDATE outbox (processed_at)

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

- *(Implementat local)* **Importul este idempotent.** Upsert-ul după `(source, external_id)` face ca rularea repetată (retry sau rulare manuală) să actualizeze evenimentele existente în loc să creeze duplicate. Logica există deja în `app/services/persistence.py`.
- *(Implementat local; publicarea pe Service Bus este planificată)* **Doar evenimentele noi primesc un mesaj**, nu toate cele reîmprospătate, și mesajul conține doar `event_id` și `event_type`. Mesajul se scrie în `outbox` în aceeași tranzacție cu evenimentul, doar pentru NEO și DONKI. După commit, rândurile din `outbox` sunt procesate și publicate pe Service Bus; funcția de import nu publică direct. Mecanismul de procesare se stabilește în etapa Azure (M6). Notifier-ul citește datele actuale din baza de date.
- *(Implementat local)* **Notificarea se trimite cel mult o dată.** Rândul din `notifications` se scrie înainte de trimitere, iar constrângerea unică oprește dublurile atunci când Service Bus livrează același mesaj de mai multe ori (*at-least-once delivery*). Doi workeri simultani pot parcurge același mesaj, dar trimit un singur email per abonament și eveniment. Prețul acestei reguli este că o alertă se poate pierde, dar nu se dublează:

  | Ce se întâmplă | Starea notificării | Emailul |
  |---|---|---|
  | procesul se oprește după salvarea rândului, înainte de email | rămâne `pending` | pierdut, nu se retrimite |
  | procesul se oprește (sau baza dă eroare) după email, înainte de salvarea stării | rămâne `pending` | trimis o dată |
  | trimiterea eșuează sau utilizatorul nu are adresă de email | `failed` | pierdut, nu se reîncearcă |
  | procesul se oprește (sau baza dă eroare) după un eșec, înainte de salvarea stării | rămâne `pending` | pierdut, nu se retrimite |
  | evenimentul nu are detalii sau are un tip necunoscut | nu există rând, doar o eroare în log | nu se trimite |

  Deci `pending` nu arată dacă emailul a plecat. O oprire nu blochează mesajul din `outbox`: la următoarea pornire, abonații rămași sunt notificați, iar mesajul se închide. O configurare greșită (`EMAIL_SENDER`, `EMAIL_FROM`, `EMAIL_OUTPUT_DIR`, `UNSUBSCRIBE_URL`, `UNSUBSCRIBE_SECRET`) oprește trimiterea înainte de orice modificare, iar mesajele așteaptă corectarea ei; cele care depășesc între timp limitele de vechime se închid fără email. Un mesaj rămâne deschis pe termen nelimitat doar dacă evenimentul lui nu poate fi citit, de exemplu din cauza unor valori corupte manual în baza de date; eroarea apare în log la fiecare verificare, iar celelalte mesaje sunt procesate.

### 4.2 Crearea unui abonament (utilizator autentificat)

> **Stadiu: implementat local**, cu login prin furnizorul de dezvoltare. Autentificarea prin Entra External ID este țintă Azure.

```mermaid
sequenceDiagram
    autonumber
    participant U as Utilizator
    participant ID as Entra External ID
    participant API as App Service (FastAPI)
    participant DB as Azure SQL

    U->>ID: login (email + parolă / cont social)
    ID-->>U: access token JWT (oid, opțional email și roles)
    U->>API: POST /api/subscriptions + Authorization: Bearer JWT
    API->>API: validează semnătura, issuer, audience, expirarea
    API->>DB: găsește sau creează users după oid
    API->>API: validează criteriile (Pydantic)
    API->>DB: blochează rândul utilizatorului și numără abonamentele active
    API->>DB: INSERT subscriptions (user_id = utilizatorul din token)
    API-->>U: 201 Created
```

**Tipuri și criterii.** Toate criteriile sunt opționale. Un abonament fără criterii acoperă toate evenimentele de tipul ales. Limitele sunt inclusive, ca la filtrele API-ului.

| `event_type` | `trigger` | Criterii |
|---|---|---|
| `NEO` | `on_appearance` | `hazardous_only`, `max_distance_km` (> 0), `min_diameter_km` (> 0) |
| `SOLAR_FLARE` | `on_appearance` | `min_flare_class`, de exemplu `M` sau `X1.5` |
| `CME` | `on_appearance` | `min_cme_speed_km_s` (≥ 0) |
| `ECLIPSE` | `reminder` | `eclipse_type` (`solar` sau `lunar`; gol înseamnă ambele), `eclipse_subtype`, `visibility_region` (1–100 de caractere, fără spații la capete și fără caractere de control sau invizibile), `min_magnitude` (poate fi negativă, ca la eclipsele penumbrale) |
| `METEOR_SHOWER` | `reminder` | `min_zhr` (≥ 0) |

- `trigger` rezultă din tip și poate lipsi. Dacă este trimis, trebuie să se potrivească.
- `remind_days_before` există doar la `reminder`: între 1 și 60 de zile, implicit 7.
- Validarea este strictă. Un câmp necunoscut, un criteriu al altui tip, un număr trimis ca text, `NaN` sau o combinație imposibilă, cum este o eclipsă de Lună inelară, primesc `422`. Un corp care nu este JSON valid primește `422` chiar și fără token, pentru că este citit înaintea autentificării; nu se salvează nimic.
- `hazardous_only: false` înseamnă același lucru cu lipsa criteriului, ca la filtrul din `GET /api/neo`.
- `PATCH` schimbă doar câmpurile trimise, iar `null` șterge un criteriu. Se validează rezultatul final. `event_type` și `trigger` nu se pot modifica: pentru alt tip se creează alt abonament.
- **Cel mult 20 de abonamente active pentru un utilizator.** Crearea sau reactivarea peste limită primește `409`. Dezactivarea și ștergerea eliberează un loc. Abonamentele inactive nu sunt limitate, deci tabela poate crește prin creări și dezactivări repetate.
- **Cereri simultane.** Fiecare scriere începe cu un `UPDATE` care nu schimbă nimic pe rândul utilizatorului. El ține blocajul până la commit, deci a doua cerere numără abonamentele abia după ce prima s-a terminat. În SQLite blocajul cuprinde toată baza: dacă nu se eliberează în 5 secunde, de exemplu în timpul unei scrieri lungi, cererea primește `500` și nu salvează nimic. Comportamentul pe SQL Server se verifică în #41.

**Potrivirea cu evenimentele** *(implementat local, în `app/services/matching.py`)*. Pentru un eveniment, `find_matching_subscriptions` întoarce abonamentele active potrivite, ale tuturor utilizatorilor.

- Baza de date alege doar abonamentele active de tipul evenimentului, iar criteriile sunt verificate în Python, cu aceleași filtre ca în API. Un eveniment și un prag dau deci același rezultat în ambele locuri. Costul este că se încarcă toate abonamentele active de acel tip.
- Trebuie respectate toate criteriile setate. Un eveniment căruia îi lipsește valoarea cerută, de exemplu un CME fără viteză, nu trece de pragul respectiv, dar se potrivește unui abonament fără acel criteriu.
- `visibility_region` este căutat ca fragment de text, fără diferență între litere mari și mici: `Asia` găsește și „e Asia”, iar un text foarte scurt se potrivește aproape oricărei eclipse.
- Un eveniment inexistent, fără detalii sau de tip necunoscut produce o eroare, nu o listă goală.

### 4.3 Consultarea evenimentelor

> **Stadiu: implementat local.**

`GET /api/neo`, `GET /api/eclipses/{solar|lunar}`, `GET /api/meteor-showers`, `GET /api/solar-flares` și `GET /api/cmes` citesc din baza de date (local SQLite, în Azure va fi Azure SQL) și aplică filtrele existente (`app/services/filtering.py`). Aceste endpoint-uri nu mai apelează sursele externe, deci timpul de răspuns nu depinde de disponibilitatea lor.

**Contractul `GET /api/neo`, înainte și după trecerea la citirea din baza de date (issue #18):**

| | Înainte | Acum (read-only) |
|---|---|---|
| Sursa datelor | apel NeoWs la fiecare cerere, apoi salvare în baza de date | doar baza de date, populată de jobul de import NEO (din decembrie 2026, din JPL) |
| Parametri de perioadă | `start_date` (1900–2200); NeoWs întoarce `start_date` și următoarele 7 zile | `start_date` și `end_date`; implicit ziua curentă (UTC) și următoarele 7 zile |
| Filtre și format | `hazardous_only`, `max_distance_km`, `min_diameter_km`, `min_velocity_km_h`; `total_events` / `matched_events` / `events` | aceleași; răspunsul are în plus `end_date` |

Limitările datelor NEO sunt în secțiunea 2.

**Contractul `GET /api/solar-flares`:**

- `start_date` și `end_date` sunt zile UTC, ambele incluse, între 2010-01-01 și 2100-12-31. Fără parametri, intervalul este format din ultimele 30 de zile, inclusiv ziua curentă. Dacă lipsește doar una dintre date, intervalul are tot 30 de zile, socotite de la data primită. `end_date` înainte de `start_date` dă 422.
- Intervalul nu este limitat la 60 de zile. Limita de 60 de zile se aplică doar cererilor către DONKI, la import.
- `min_class` păstrează exploziile cel puțin la fel de puternice ca pragul dat, inclusiv pragul. Valoarea este o literă (A, B, C, M, X) urmată, opțional, de o magnitudine pozitivă: `M`, `M1` și `M1.0` sunt echivalente, iar literele mici sunt acceptate. Clasele se compară după flux: fiecare literă este de 10 ori mai puternică decât precedenta, deci M10.0 este egal cu X1.0, iar `min_class=X` include și o explozie M10.0. Orice altă valoare dă 422.
- Exploziile sunt ordonate după momentul începerii. Răspunsul are formatul `start_date` / `end_date` / `total_events` / `matched_events` / `events`.

**Contractul `GET /api/cmes`:**

- Citește doar CME deja salvate în baza de date de jobul `cmes`. Nu contactează DONKI.
- `start_date` și `end_date` au exact regulile de la `GET /api/solar-flares`: zile UTC incluse, între 2010-01-01 și 2100-12-31, implicit ultimele 30 de zile, fără limita de 60 de zile a importului. `end_date` înainte de `start_date` sau o dată în afara limitelor dă 422.
- `min_speed_km_s` (≥ 0, inclusiv) păstrează CME cu viteza cel puțin egală cu pragul. Viteza este cea din analiza reprezentativă. CME fără viteză apar doar când filtrul lipsește. O valoare negativă sau nenumerică dă 422.
- Fiecare eveniment are câmpurile comune (`id`, `name`, `event_date`, `source`), toate coloanele din `cme_details` (`start_time`, `speed_km_s`, `half_angle_deg`, `cme_type`, `analysis_feature_code`, `analysis_submission_time`, `earth_impact`, `earth_arrival_time`, `earth_impact_model_completion_time`, `earth_impact_simulation_id`, `earth_impact_simulation_au`, `earth_impact_feature_code`) și `earth_impact_predicted` (secțiunea 2). Câmpurile necunoscute sunt `null`.
- CME sunt ordonate după `start_time`, apoi după `id`. `total_events` numără CME din interval înainte de filtru, iar `matched_events` pe cele rămase după filtru.

### 4.4 Emailurile

> **Stadiu: parțial implementat.** Emailurile la apariție și reamintirile sunt scrise local de worker, iar linkul de dezabonare funcționează. Trimiterea reală, prin Azure Communication Services, este țintă Azure (#50).

- **Interfața.** `EmailSender.send(message)` trimite un email sau ridică `EmailSendError`. Implementarea se alege cu `EMAIL_SENDER`. O valoare necunoscută produce o eroare la crearea sender-ului, iar API-ul pornește normal.
- **Implementarea locală** scrie fiecare email ca fișier `.eml` standard, care poate fi deschis cu un client de email. Într-un editor de text, linkul lung de dezabonare apare codificat și împărțit pe mai multe rânduri, deci nu poate fi copiat direct. Numele conține momentul UTC și un id unic, nu și adresa. Fișierul apare la calea finală abia după ce este scris complet. O oprire bruscă poate lăsa un fișier `.tmp`, care poate fi șters.
- **Fișierele conțin adrese de email.** `.emails/` și `*.eml` sunt ignorate de Git. Adresa, linkul de dezabonare și conținutul nu apar în loguri.
- **Destinatarul** trebuie să fie o singură adresă, fără nume și doar cu caractere ASCII. Un rând nou în adresă sau în subiect este refuzat, ca să nu se poată adăuga alte antete.
- **Șabloanele** sunt șase, în engleză, doar text simplu: NEO, explozie solară și CME (la apariție), eclipsă solară, eclipsă lunară și ploaie de meteoriți (reamintire). Toate cer un link de dezabonare. O valoare lipsă apare ca `Unknown`. Două rânduri sunt omise când nu se aplică: durata, la eclipsele parțiale de Soare și la cele penumbrale de Lună, și sosirea estimată, la un CME fără impact prezis.
- **Linkul de dezabonare** are forma `UNSUBSCRIBE_URL#token=...` și este diferit pentru fiecare abonament.
  - Tokenul este un JWT semnat cu `UNSUBSCRIBE_SECRET` (HS256), valabil 90 de zile de la trimitere. Conține id-ul și momentul creării abonamentului, fără email. Este semnat, nu criptat.
  - Partea de după `#` nu este trimisă serverului la deschiderea paginii, deci tokenul nu ajunge în logurile de acces.
  - Deschiderea linkului nu schimbă nimic, pentru că unele programe de email deschid singure linkurile. Dezactivarea se face cu butonul din pagină, care are nevoie de JavaScript.
  - Dezabonarea dezactivează abonamentul (`is_active = false`), nu îl șterge. Folosirea repetată și linkul unui abonament șters primesc același răspuns, `200`. Un token invalid primește `400`, unul expirat `410`, iar lipsa cheii `503`.
  - Momentul creării este verificat pentru că SQLite poate refolosi id-ul unui abonament șters: un link vechi nu dezactivează abonamentul nou.
  - Un abonament reactivat poate fi dezactivat din nou cu un link vechi, cât timp acesta este valabil. Oricine are emailul poate folosi linkul. Schimbarea cheii invalidează toate linkurile deja trimise.
- **Precizări incluse în text:**
  - diametrul NEO este limita superioară a estimării;
  - ora maximului unei eclipse este în TD, nu în UTC;
  - maximul unei ploi de meteoriți este cel nominal prezis;
  - impactul unui CME este o estimare WSA-ENLIL, nu o prognoză oficială, iar lipsa modelării nu exclude impactul.

### 4.5 Istoricul notificărilor și evenimentele potrivite

> **Stadiu: implementat local**, împreună cu paginile web care le afișează.

**`GET /api/me/notifications`** întoarce notificările abonamentelor utilizatorului autentificat.

- Răspunsul are `total_notifications`, `limit`, `offset` și `notifications`. Totalul numără doar notificările proprii, înainte de paginare.
- Fiecare notificare are `id`, `subscription_id`, `status`, `created_at`, `sent_at` (ambele în UTC) și `event`, cu `event_type`, `name` și `event_date`. Numele și data sunt cele actuale ale evenimentului. Adresa de email nu apare.
- Ordinea este după `created_at`, cele mai noi primele, apoi după `id` descrescător.
- Dezactivarea unui abonament păstrează istoricul lui. Ștergerea îl elimină definitiv.

| `status` | Ce înseamnă |
|---|---|
| `sent` | emailul a fost trimis (local: scris ca fișier `.eml`), la momentul `sent_at` |
| `failed` | trimiterea a eșuat; emailul nu se reîncearcă |
| `pending` | rezultatul nu a fost înregistrat: trimiterea este în curs, worker-ul s-a oprit sau baza de date a dat eroare între timp. Emailul poate să fi plecat sau nu (secțiunea 4.1) |

**`GET /api/subscriptions/{id}/matching-events`** întoarce evenimentele viitoare care respectă criteriile unui abonament propriu.

- Un eveniment este viitor dacă data lui canonică este ziua curentă (UTC) sau una ulterioară. Regula este aceeași pentru toate tipurile. Exploziile solare și CME sunt publicate după ce au început, deci pentru ele pot apărea doar evenimentele de azi, iar lista este de obicei goală.
- Criteriile sunt verificate cu funcția `matches`, folosită și pentru emailuri (secțiunea 4.2).
- Răspunsul are `event_type` (tipul abonamentului), `total_events`, `limit`, `offset` și `events`. Evenimentele au aceleași câmpuri ca în listele publice ale tipului respectiv. `total_events` numără evenimentele potrivite, înainte de paginare.
- Ordinea este după data evenimentului, apoi după id-ul intern din baza de date, care nu apare în răspuns.
- Funcționează și pentru un abonament inactiv.
- Doar citește: nu trimite emailuri și nu scrie în `notifications` sau în `outbox`. Un eveniment din listă nu va produce neapărat un email: abonamentul trebuie să fie activ, iar un eveniment deja notificat nu se retrimite. În plus, la NEO, exploziile solare și CME contează și dacă evenimentul a apărut după crearea abonamentului, iar la reamintiri ziua trimiterii (secțiunea 3.3).
- Un abonament inexistent și unul al altui utilizator primesc același `404`, inclusiv pentru `Admin`.

## 5. Autentificare și autorizare

> **Stadiu: parțial implementat.** Validarea token-urilor, tabela `users`, verificarea rolului `Admin` și furnizorul local de identitate sunt implementate local. `GET /api/me`, `GET /api/me/notifications` și `/api/subscriptions` cer autentificare, iar endpoint-urile de admin cer rolul `Admin`. Entra External ID, Managed Identity și rețeaua privată sunt țintă Azure.

### 5.1 Autentificare

- **Utilizatori:** **Microsoft Entra External ID** (CIAM), cu login prin email/parolă sau conturi sociale. Aplicația nu stochează parole. API-ul primește un **access token JWT** și verifică semnătura (cheile publice JWKS ale tenantului), `iss`, `aud` și `exp`, folosind o dependență FastAPI (`get_current_user`). Utilizatorul este identificat prin claim-ul `oid`, care nu se schimbă, spre deosebire de email.
- **Validarea token-ului** *(implementat local, în `app/auth/`)*. Nu depinde de furnizor: pentru furnizorul local (#25) sau pentru Entra (#49) se schimbă doar cele trei variabile `AUTH_*`.
  - Este acceptat doar algoritmul RS256. `oid` trebuie să fie un GUID, iar token-urile emise pentru aplicații (`idtyp = app`) sunt respinse. Pentru `exp` și `nbf` există o toleranță de 60 de secunde.
  - `AUTH_ISSUER` este valoarea exactă a claim-ului `iss`. Pentru Entra se copiază din documentul de metadate al tenantului. API-ul acceptă un singur issuer, pentru că `oid` este unic doar în interiorul unui tenant.
  - Emailul din token este doar o adresă de contact: poate lipsi sau se poate schimba și nu este folosit pentru identificare sau pentru drepturi.
- **Cheile publice (JWKS)** *(implementat local)* sunt păstrate în memorie și reîmprospătate după o oră. Pentru o cheie necunoscută, lista se descarcă din nou, cel mult o dată la 5 minute. Dacă serverul de chei nu răspunde, cele deja descărcate se folosesc cel mult 24 de ore, cu o nouă încercare la 30 de secunde. Cel mult 5 cereri așteaptă simultan descărcarea cheilor, iar celelalte primesc `503`, ca endpoint-urile publice să nu fie blocate.
- **Furnizorul local de identitate** *(implementat local, în `app/dev_identity/`)* înlocuiește Entra doar pe calculatorul dezvoltatorului. Token-urile lui trec prin aceeași validare, iar `app/auth/` nu depinde de el.
  - Este încărcat doar când `APP_ENV` este exact `development`. În rest, rutele `/dev/identity/*` nu există. Dacă `AUTH_ISSUER` și `AUTH_JWKS_URL` nu indică propriile adrese locale, de exemplu lângă setările Entra, răspunde `503` și nu emite token-uri.
  - Acceptă cereri doar de pe același calculator (`127.0.0.1` și `::1`), chiar dacă serverul ascultă pe `0.0.0.0`; login-ul și cheile răspund altfel cu `403`. Refuză și cererile cu antete de proxy sau trimise către alt nume decât `localhost`. Un proxy local care nu adaugă aceste antete ar ascunde însă adresa reală, deci API-ul nu se publică prin proxy sau tunel cât timp modul de dezvoltare este activ.
  - **Parola este comună** pentru `user`, `user2` și `admin`. Cine o știe poate intra ca oricare dintre ei, inclusiv ca `Admin`. Utilizatorii separă identitățile pentru teste, nu protejează conturi. Nu există înregistrare, revocare sau limită de încercări.
  - Cheia de semnare (RSA, 2048 de biți) este creată la prima folosire în `.dev-identity/signing-key.pem`, ignorat de Git, și păstrată între reporniri. Cine o poate citi poate crea token-uri pentru orice utilizator local. O cheie invalidă nu este înlocuită automat: login-ul răspunde `503`, iar logul arată fișierul. Pentru o cheie nouă se șterge fișierul și se repornește API-ul, iar token-urile vechi devin invalide.
  - Pe Linux și macOS cheia este refuzată dacă o pot accesa și alți utilizatori (`chmod 600` rezolvă). Pe Windows folderul este creat cu acces doar pentru utilizatorul curent, administratori și sistem. Permisiunile nu sunt reverificate ulterior, iar un folder creat manual le păstrează pe ale lui.
  - Nu demonstrează comportamentul Entra. Token-urile locale conțin `scp`, dar API-ul nu îl cere. Dacă un token real emis pentru o aplicație nu are `idtyp`, el ar fi acceptat ca utilizator; verificarea cu un tenant real rămâne în #49.
- **Accesul din browser (CORS)** *(implementat local, în `app/core/cors.py`)*. Doar adresa din `WEB_ORIGIN` poate citi răspunsurile API-ului dintr-o pagină web; fără ea, niciuna. Cookie-urile nu sunt folosite, iar token-ul este trimis explicit în antetul `Authorization`. CORS nu înlocuiește autentificarea: programele care nu sunt browsere nu îl aplică. O eroare neprevăzută a API-ului ajunge la browser fără aceste antete, deci interfața o arată ca lipsă de răspuns.
- **Răspunsuri:**

  | Situație | Cod |
  |---|---|
  | token lipsă, expirat sau invalid | `401`, cu antetul `WWW-Authenticate` |
  | token valid, fără rolul cerut | `403` |
  | cheile publice nu pot fi obținute sau autentificarea nu este configurată | `503` |
  | eroare de bază de date la găsirea utilizatorului | `500` |

- **Servicii:** App Service și cele două Function Apps folosesc **Managed Identity**. Prin ea se autentifică la Key Vault, la Azure SQL (autentificare Entra, fără parolă SQL) și la Service Bus. În aplicație nu există connection string-uri cu secrete.
- **Rețea:** Azure SQL nu are acces public și este accesibilă doar prin Private Endpoint din VNet. App Service și Functions folosesc VNet Integration.

### 5.2 Roluri și reguli de autorizare

Rolurile vor fi definite ca *App Roles* în Entra și vor ajunge în token în claim-ul `roles`. Coloana `User` înseamnă orice utilizator autentificat, chiar dacă token-ul nu are claim-ul `roles`, pentru că un cont nou creat nu primește automat un rol. Doar rolul `Admin` este verificat explicit, cu `require_role("Admin")`. Tabelul arată regulile țintă; coloana „Stadiu” arată ce există acum.

| Acțiune | Anonim | `User` | `Admin` | Identități de serviciu | Stadiu |
|---|:-:|:-:|:-:|:-:|---|
| `GET /`, `GET /health`, `GET /health/ready`, documentația API (`/docs`) | ✅ | ✅ | ✅ | – | implementat local |
| Citire evenimente (`GET /api/neo`, `/api/eclipses/solar`, `/api/eclipses/lunar`, `/api/meteor-showers`, `/api/solar-flares`, `/api/cmes`) | ✅ *(rate limiting planificat, #38)* | ✅ | ✅ | – | implementat local |
| Propriul email și propriile roluri (`GET /api/me`) | ❌ | ✅ | ✅ | – | implementat local |
| Creare / citire / modificare / ștergere abonamente **proprii** și evenimentele potrivite lor (`/api/subscriptions`) | ❌ | ✅ | ✅ | – | implementat local |
| Abonamentele **altor** utilizatori (`GET /api/admin/subscriptions`) | ❌ | ❌ | ✅ citire | – | implementat local |
| Dezactivarea unui abonament cu linkul din email (`GET /unsubscribe`, `POST /api/unsubscribe`) | ✅ cu token semnat *(rate limiting planificat, #38)* | ✅ | ✅ | – | implementat local |
| Istoricul propriilor notificări (`GET /api/me/notifications`) | ❌ | ✅ | ✅ doar ale sale | – | implementat local |
| Rulări de import, declanșare manuală (`/api/admin/ingestion/...`) | ❌ | ❌ | ✅ | – | implementat local |
| Scriere evenimente în baza de date | ❌ | ❌ | ❌ | ✅ doar Function `ingest-*` | local: doar joburile; identitățile: țintă Azure |
| Citire abonamente + scriere notificări | ❌ | ❌ | ❌ | ✅ doar Function `notifier` | implementat local, în worker; identitățile: țintă Azure |

Reguli de autorizare (regulile 1 și 2, iar din regula 4 limita de abonamente și linkul de dezabonare, sunt implementate local; restul sunt planificate):

1. **Ownership.** Orice operație pe `/api/subscriptions/{id}` filtrează după `user_id` luat din token, niciodată din body sau din URL. Dacă abonamentul aparține altcuiva, răspunsul este `404 Not Found`, nu `403`, ca să nu se poată afla ce id-uri există. Regula este valabilă și pentru `Admin`, care vede abonamentele altora doar prin `GET /api/admin/subscriptions`.
2. **Evenimentele sunt read-only prin API.** Niciun endpoint public nu modifică evenimentele astronomice. Ele sunt scrise doar de funcțiile de import.
3. **Least privilege în baza de date.** Fiecare Managed Identity are un utilizator SQL propriu, cu drepturi minime:
   - API-ul: citire pe evenimente și pe `notifications`, scriere doar pe `users`, `subscriptions`, `ingestion_runs` (doar cererile de import) și ștergere din `notifications`, odată cu abonamentul;
   - funcțiile de import: scriere pe tabelele de evenimente, pe `outbox` și pe `ingestion_runs`;
   - notifier-ul: citire pe tabelele de evenimente, `users`, `subscriptions` și `outbox`, scriere pe `notifications` și actualizarea `outbox.processed_at`.
4. **Limitări anti-abuz:**
   - cel mult 20 de abonamente active per utilizator *(implementat local)*;
   - emailurile se trimit doar la o adresă verificată; claim-ul `email` din token nu garantează acest lucru, deci metoda de verificare trebuie stabilită înainte de trimiterea emailurilor reale (#50);
   - fiecare email conține un link de dezabonare cu token semnat și cu termen de expirare, care funcționează fără login *(implementat local, secțiunea 4.4)*;
   - rate limiting pe endpoint-urile anonime.

## 6. Observabilitate

> **Stadiu: parțial implementat.** Local există tabela `ingestion_runs`, clasificarea erorilor, `/health` și `/health/ready`. Telemetria, metricile și alertele sunt țintă Azure.

În Azure, toate componentele (API și Functions) vor trimite telemetria în **Application Insights**, prin OpenTelemetry / Azure Monitor. Un `operation_id` comun va lega rularea importului, mesajul din Service Bus și trimiterea emailului într-un singur trace end-to-end.

### 6.1 Ce se înregistrează

- **Tabela `ingestion_runs`** *(implementat local)*: o înregistrare pentru fiecare rulare, cu:
  - `source`, `requested_at`, `started_at`, `finished_at`;
  - `status` (`requested` / `running` / `succeeded` / `failed`);
  - `records_fetched`, `records_inserted`, `records_updated` („actualizate” înseamnă doar evenimentele ale căror valori s-au schimbat efectiv);
  - `error_type`, `error_message`.

  O rulare eșuată rămâne înregistrată chiar dacă importul a fost anulat (rollback). Adminul vede rulările din `GET /api/admin/ingestion/runs`; `error_message` apare doar în detaliile unei rulări, pentru că la erorile de bază de date poate conține SQL. Rulările cu starea `requested`, create din API, sunt preluate de worker-ul local.
- **Loguri structurate JSON** *(planificat local, #39)*, cu câmpurile `source`, `run_id`, `http_status` și `duration_ms`. Acum joburile scriu loguri text obișnuite.
- **Clasificarea erorilor** *(implementat local)*. Coloana `error_type` din `ingestion_runs` arată direct cauza unui eșec:
  - `nasa_unavailable`: timeout sau 5xx de la NASA;
  - `nasa_rate_limited`: 429;
  - `configuration_error`: configurare invalidă sau cerere respinsă de sursă (401/403);
  - `parse_error`: formatul datelor s-a schimbat (de exemplu tabelul HTML de eclipse) sau setul de date local este invalid;
  - `db_error`;
  - `unexpected_error`: orice altă eroare.
- **Metrici custom** *(țintă Azure)*: `ingestion.duration`, `ingestion.records_inserted`, `notifications.sent`, `notifications.failed`.
- **Dependency tracking automat** *(țintă Azure)* pentru apelurile HTTP către NASA și pentru interogările SQL: durată, cod de răspuns, eșecuri.

### 6.2 Cum se detectează un import eșuat

> **Stadiu: țintă Azure.** Local, un import eșuat se vede din codul de ieșire al comenzii (1), din mesajul afișat și din rândul `failed` din `ingestion_runs`, vizibil adminului prin `GET /api/admin/ingestion/runs?status=failed`. Nu există alerte automate.

| Situație | Semnal | Alertă Azure Monitor |
|---|---|---|
| Importul aruncă o excepție | `ingestion_runs.status = failed` + excepție în App Insights | orice eșec al funcției `ingest-*` |
| Importul **nu mai rulează deloc** (funcție oprită, deploy greșit) | nu există rulări `succeeded` recente | *heartbeat*: nicio rulare reușită pentru o sursă în ultimele 26 h |
| Importul „reușește”, dar nu aduce date (API schimbat, parser stricat) | `records_fetched = 0` | 0 înregistrări de 2 ori consecutiv |
| Notificările eșuează | mesaje în dead-letter queue | `DeadLetteredMessages > 0` pe topic |
| API-ul nu răspunde | availability test pe `/health` | 2 eșecuri consecutive din 2 regiuni |

Alertele vor trimite email administratorului printr-un *Action Group*.

### 6.3 Diagnosticare și recuperare

> **Stadiu: parțial implementat.** Local, după remedierea cauzei, adminul cere o nouă rulare din API (cu worker-ul pornit) sau se rulează din nou `python -m app.jobs ingest <sursă>`; rularea suplimentară este sigură, pentru că importul este idempotent. Pașii de mai jos descriu forma finală: reîncercarea automată (#40) este planificată local, cererea de la admin și `/health/ready` sunt implementate local, iar alertele și Application Insights sunt țintă Azure.

1. Alerta indică sursa și `run_id`.
2. Din `ingestion_runs` se vede tipul erorii. În Application Insights, trace-ul rulării arată apelul către NASA: URL, cod de răspuns, durată.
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
4. **Recuperare.** Erorile temporare (`nasa_unavailable`, `nasa_rate_limited`) vor fi reîncercate automat cu exponential backoff. După remedierea unei erori permanente, adminul cere o nouă rulare din `POST /api/admin/ingestion/{source}/run` (răspuns `202 Accepted`; rularea este preluată de procesul de import). Rularea suplimentară este sigură, pentru că importul este idempotent. Mesajele din dead-letter queue pot fi retrimise după remediere.
   - **Rulare rămasă `running`.** Dacă worker-ul este oprit brusc în timpul unui import, rularea rămâne `running` și nu este reluată sau închisă automat. Ea nu blochează sursa: adminul poate cere o rulare nouă.
   - **Frecvența cererilor nu este limitată.** După ce un import a început, se poate cere imediat altul pentru aceeași sursă. Dacă o sursă limitează cererile, rularea eșuează cu `nasa_rate_limited`.
5. **Health check-uri.** Ambele sunt implementate local. `/health` (liveness) verifică doar că API-ul pornește. `/health/ready` (readiness) face și o interogare simplă în baza de date: răspunde cu 200 dacă reușește și cu 503 dacă nu, iar detaliile erorii apar doar în log.

## 7. Tehnologii

**Folosite acum:**

- **Backend:** Python 3.13, FastAPI, Pydantic, SQLAlchemy, Alembic, httpx, PyJWT, BeautifulSoup
- **Bază de date locală:** SQLite
- **Programarea importurilor:** APScheduler (worker-ul local)
- **Interfață web:** React, Vite, TypeScript
- **Testare:** pytest (cu mock pentru sursele externe)

**Planificate:**

- **Azure:**
  - compute: App Service, Functions, Static Web Apps;
  - date: Azure SQL Database;
  - mesagerie și email: Service Bus, Communication Services Email;
  - identitate și secrete: Entra External ID, Key Vault, Managed Identity;
  - rețea: Virtual Network, Private Endpoint;
  - observabilitate: Application Insights, Log Analytics, Azure Monitor.
- **Infrastructure as Code:** Terraform, Azure CLI

## 8. Obiectivul final

Rezultatul urmărit este o platformă cloud modulară, care centralizează informații despre evenimente astronomice din surse publice, permite utilizatorilor să le consulte și să le filtreze și îi notifică automat când apar evenimentele care îi interesează.

AstroAlert demonstrează astfel integrarea componentelor de compute, storage, networking, securitate, identitate, messaging, serverless și observabilitate din Microsoft Azure într-o aplicație cu un domeniu de utilizare concret. Proiectul este totodată o bază tehnică pentru dezvoltări ulterioare în domeniul software-ului astronomic și al aplicațiilor Space Tech.
