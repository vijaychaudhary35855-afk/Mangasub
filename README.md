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
└── README.md
```

## Setup — pehli baar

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
3. Page par click karke **Editor** kholo: original aur translated dekho, region
   select karke Hinglish sudharo, text ki jagah/size badlo, undo/redo, Save karo.
4. **Export**: translated PDF (naam `..._Hinglish.pdf`), PNG pages, ZIP, ya
   original+translated side-by-side tasveer.

Settings (Preferences page): translation style (Natural / Simple / Casual /
Anime), font, font size, rang, DPI (200–300), sound-effect (SFX) original rakhna
hai ya nahi, manual review mode.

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

## Tests chalana

```bash
cd ~/workspace/mangasub
.venv/bin/python -m pytest tests/ -q
cd frontend && npm run build
```

Tests me synthetic sample PDF banta hai (asli manga nahi), upload/render,
bina-key error, key masking, cleaner/typesetter aur export sab verify hota hai.
Asli Gemini OCR ka test tumhari key dalne ke baad hi hoga.
