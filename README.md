# MangaSub — English Manga PDF ko Hinglish me Badlo

MangaSub ek asal working web app hai. English manga PDF upload karo, app page-by-page
Gemini Vision se dialogue padhta hai, Hinglish (Roman Hindi) me translate karta hai,
purana English text saaf karke usi bubble me Hinglish likh deta hai. Drawing, panel
aur bubble ki jagah waisi hi rehti hai. Fir editor me galti sudhar sakte ho aur
translated PDF / PNG / ZIP export kar sakte ho.

## Structure

```
mangasub/
├── frontend/     React + TypeScript + Vite + Tailwind (dark theme, mobile responsive)
│   └── src/      components/, pages/, editor/, services/, App.tsx
├── backend/      Python FastAPI
│   ├── main.py
│   ├── api/      health/settings, keys, projects routes
│   ├── services/ pdf_processor, manga_ocr, translator, image_cleaner,
│   │             typesetter, pdf_exporter, processing, storage
│   └── models/   schemas
├── storage/      projects, settings, keys (server-side, private)
├── tests/        backend tests (synthetic sample PDF ke saath)
├── start.bat     Windows laptop mode (double-click)
├── start.sh      Mac/Linux laptop mode (ek command)
├── docker-compose.yml  Docker laptop mode
└── README.md
```

## Laptop par chalao (sabse aasan tareeka)

Pehle ye do cheezein laptop par lagi honi chahiye: **Python 3.11+**
(https://www.python.org/downloads/ — Windows par lagate waqt
"Add python.exe to PATH" par tick karna) aur **Node.js LTS**
(https://nodejs.org/). Uske baad:

- **Windows:** `start.bat` par double-click karo.
- **Mac/Linux:** terminal me `./start.sh` chalao (pehli baar `chmod +x start.sh`).
- **Docker ho to:** `docker compose up --build` chalao.

Teeno me pehli baar venv/`npm install` khud ho jata hai (kuch minute lag sakte
hain), backend (port 8000) + frontend (port 5173) ek saath chalte hain aur
browser khud khul jata hai: **http://localhost:5173**

Band karna: Windows par dono window band kar do; Mac/Linux par Ctrl+C;
Docker par Ctrl+C fir `docker compose down`. Project/key/setting `storage/`
folder me rehte hain, band karne se nahi mitte.

**Login nahi hai** — ye jaan-bujh kar hai (apne laptop ke liye). Isi liye
laptop wala app internet par aise hi mat kholo; jo bhi link kholega, wo tumhari
key se kaam kar sakega.

### Haath se chalana ho to (manual)

Backend (ek terminal me):

```bash
cd ~/workspace/mangasub
python3 -m venv .venv
.venv/bin/pip install -r backend/requirements.txt
cd backend && ../.venv/bin/python -m uvicorn main:app --port 8000
```

Frontend (dusre terminal me):

```bash
cd ~/workspace/mangasub/frontend
npm install
npm run dev
```

Fir browser me kholo: **http://localhost:5173**
Backend health check: http://localhost:8000/api/health

## Gemini API Key kahan dalni hai

1. App me **API Settings** page kholo.
2. 5 key slots hain. Apni Gemini API key kisi slot me dalo aur **Save** karo.
   Key sirf server par save hoti hai (file permission band rakhi hai), browser ko
   kabhi wapas nahi bheji jati — screen par sirf aakhri 4 akshar dikhte hain.
3. **"Test Karo — Models Lao"** button dabao. App tumhari key se Gemini ke saare
   models ki list layega (sirf wo jo text/image generate kar sakte hain).
4. List se apna **model chuno** — wahi model OCR aur translation me chalega.
5. Jis slot ko use karna hai use **"Active Karo"** dabao. Ek time par ek hi key
   active rehti hai, aur active key tum khud chunte ho.

Key Google AI Studio se milti hai: https://aistudio.google.com/apikey
Key chat me kisi ko mat bhejo, seedha app ke API Settings me dalo.

### Model kaun sa chunu (guide)

- **Flash-Lite — roz ka best.** Tez chalta hai, zyada page ek saath ho jate
  hain, limit bhi der se lagti hai. Aam chapter ke liye yahi rakho.
- **3.8 Flash — quality / mushkil page ke liye.** Chhota text, ghana dialogue
  ya mushkil page ho to ye zyada sahi padhta hai, par thoda slow pad sakta hai.
- **Paid likha model** free key par nahi chalega.

Model badalna ho to API Settings me "Test Karo — Models Lao" se list laakar
naya model chun lo. Badge (nishaan) backend jo bheje wahi screen par dikhta hai.

## Limit (429) aaye to kya hoga

Agar active key ki limit khatam ho jaye to app **khud dusri key par shift nahi
karega**. Job wahi ruk jayega, saaf error dikhega, aur jo pages ho gaye hain wo
save rahenge. Fir tum khud API Settings me dusri key **Active** karke project me
**Process** dobara dabao — kaam wahi se aage badhega jahan ruka tha (resume),
ho gaye pages dobara nahi honge.

Ye jaan-bujh kar aisa rakha hai: limit se bachne ke liye key badal-badal kar
chalana Google ke niyam ke khilaf hai. 5 slots isliye hain taaki tum apni
alag-alag authorized keys rakh sako aur khud chun sako kaun si chalegi.

## Kaam kaise karein

1. **Translate Manga** page par English PDF upload karo (page ginti dikhegi).
2. Saare pages ya chune hue pages select karke **Process** dabao.
   Har page ka status dikhega: pending / chal raha hai / ho gaya / fail (wajah ke saath).
   **Page 1–3 priority par pehle taiyaar hote hain** ("★ Pehle ye page" nishaan),
   taaki padhna turant shuru ho jaye; taiyaar page bina intezaar kiye wahi
   dikh jata hai ("Naya taiyaar" nishaan). Jo page pehle se taiyaar rakha tha,
   us par **"Cache se — turant aaya"** nishaan aayega (dobara Gemini call nahi hui).
3. Page par click karke **Editor** kholo: original aur translated dekho, region
   select karke Hinglish sudharo, text ki jagah/size badlo, undo/redo, Save karo.
   Editor me **"Naam / Shabd Badlo"** bhi hai: ek naam poore chapter ke saare
   page me ek baar me badlo, kitni jagah badla gin kar dikhega, galti ho to
   **Find-Replace Undo** se wapas ho jayega. **Glossary** me naam
   `English = Hinglish` line me likh do, agli baar process me naam ek jaise rahenge.
4. **Export**: translated PDF (naam `..._Hinglish.pdf`), PNG pages, ZIP, ya
   original+translated side-by-side tasveer.

### Settings — best default khud set hai

**Sab setting best default par khud set hai, tumhe kuch set karne ki zaroorat
nahi.** Preferences page sirf tab kholo jab kuch badalna chaaho. Galti se kuch
badal jaye to wahan "Speed Settings Best Default Par Wapas Karo" button hai
(key/model ko haath nahi lagta).

Preferences me hai: translation style (Natural / Simple / Casual / Anime),
font, font size, rang, DPI (200–300), sound-effect (SFX) original rakhna hai
ya nahi, manual review mode. Nayi speed/quality settings (default ke saath):

- **Ek call me kitne page** (`pages_per_call`): default **0 = Auto** (app khud
  sahi ginti chunta hai). Zyada = tez par galti/limit ka chance zyada.
- **Rate pacing** (`rate_pacing`): default **on** — Gemini call ke beech halka
  rukna, taaki limit (429) kam lage.
- **Gemini ko bheji image ka size** (`gemini_image_px`): default **1280px** —
  roz ka best balance. Bada = chhota text saaf, par slow.
- **JPEG quality** (`jpeg_quality`): default **80**. Kam = tez par dhundhli.
- **Bubble detector** (`use_bubble_detector`): default **on** — Hinglish text
  bubble ke andar sahi jagah baithta hai.
- **Inpaint model** (`use_inpaint_model`): default **off** — purana text khaas
  model se saaf karna; bhaari hai, laptop par slow chalega aur pehli baar
  download ho sakta hai. Aam taur par off hi rakho.
- **Cache saaf karo** button: dobara-use wala cache mitata hai, project/page
  nahi mitte. Backend purana ho to button saaf error dikhayega.

## Dhyaan dene wali baatein

- Bina key ya bina model chune process karoge to app saaf error dega, nakli
  (fake) translation kabhi nahi banayega.
- Sound-effect wale shabd (DHADAM, TING) default me original rehte hain.
- Jo text pakka na padha jaye, wo region "review" me mark hota hai — editor me
  dekh kar theek kar lena.
- Upload ki gayi PDF private rehti hai. Project delete karne par uski files
  bhi delete ho jati hain.
- **Key/setting/project hamesha save:** backend par `SUPABASE_URL` +
  `SUPABASE_SERVICE_ROLE_KEY` + `MANGASUB_ENCRYPTION_SECRET` env ho to
  Gemini key (encrypted), chuna model, setting aur project Supabase ki
  `mangasub_kv` table + private `mangasub-files` bucket me save rehte hain —
  Render restart/deploy/refresh ke baad bhi nahi mitte. Ye env na ho
  (laptop) to sab local `storage/` folder me rehta hai, pehle jaisa.
- Badi PDF page-by-page process hoti hai, beech me ruke to resume ho jata hai.

## Hosting (internet par chalana ho to)

Abhi wala setup: frontend Cloudflare Pages par, backend Render (free) par,
key/project Supabase me save. Dhyaan do:

- Render free backend 15 minute na chale to so jata hai; pehli baar khulne me
  lagbhag 1 minute lag sakta hai (app "Backend jaag raha hai…" dikhata hai).
  Key/project Supabase me hone se restart par nahi mitte.
- **Login nahi hai** — link jiske paas hai, wo app aur lagi hui key use kar
  sakta hai. Link sirf apne paas rakho, public mat karo.
- Laptop mode (start.bat/start.sh/Docker) me sab data local `storage/` me
  rehta hai; hosting wala data wahan apne aap nahi aata.

## Kamiyan (saaf baat)

- Asli quality Gemini model par hai: chhota/ghana text kabhi miss ya galat
  padha ja sakta hai — "review" nishaan wale page editor me dekh lena.
- Inpaint model on karne par laptop slow ho sakta hai; default off hai.
- Cache/glossary/nayi speed settings backend ke naye version par chalti hain;
  backend purana ho to screen par saaf error/warning dikhega, chup-chaap
  galat nahi hoga.
- Free key ki limit (429) lage to kaam rukega; app khud dusri key par shift
  nahi karega (Google ke niyam) — tum khud dusri key Active karke resume karo.
- Docker mode me pehli baar image banne + `npm install` me time lagega;
  frontend dev server se chalta hai, isliye ye sirf apne laptop ke liye hai,
  public hosting ke liye nahi.

## Tests chalana

```bash
cd ~/workspace/mangasub
.venv/bin/python -m pytest tests/ -q
cd frontend && npm run build
```

Tests me synthetic sample PDF banta hai (asli manga nahi), upload/render,
bina-key error, key masking, cleaner/typesetter aur export sab verify hota hai.
Asli Gemini OCR ka test tumhari key dalne ke baad hi hoga.
