============ A-Z SETUP GUIDE ============

STEP 1: BOT TOKEN
  Telegram e @BotFather > /newbot > naam + username dilen > BOT_TOKEN pabenn.

STEP 2: ADMIN CHAT ID
  Telegram e @userinfobot e /start dilen > "Id" er number ta holo ADMIN_CHAT_ID.
  (Admin panel shudhu ei ID er chat e kaj korbe)

STEP 3: CHANNEL
  2 ta channel/group banan (ba apnar ache). Invite link ready rakhun (code e 2 ta link already boshano ache).
  Bot ke prottek channel e ADMIN banan (Add Administrators > bot).
  Join request link hole bot request ke join dhore.

STEP 4: HOSTING (24 ghonta cholar jonno) - HTTPS URL dorkar
  Option A (test, free): PC te ngrok.  `ngrok http 8080` -> https://xxxx.ngrok-free.app link pabenn = WEBAPP_URL
  Option B (live): Railway / Render / VPS e ei folder upload kore deploy korun.
     Start command: python bot.py
     Environment variables e .env er shob value boshan.
     Hosting er deya https domain = WEBAPP_URL. PORT hosting er deya PORT.
  Note: bot.db file (SQLite) e shob data thake. Hosting e persistent disk/volume dite hobe,
        na hole restart dile user/video data haray.

STEP 5: .env FILE
  .env.example copy kore .env naam din, value gulo boshan:
  BOT_TOKEN, ADMIN_CHAT_ID, WEBAPP_URL

STEP 6: MINI APP
  Alada kichu register korte hobe na. Mini App bot er bhitorei thake:
  chat er side menu te "Open App" button + bot er menu te "📱 Open App" button auto set hoy (WEBAPP_URL dile).
  Mini App e unlimited video, prottek video te 3 ta ad. Refer lagbe na.

STEP 7: RUN
  pip install -r requirements.txt
  python bot.py

STEP 8: CHANNEL BIND
  Bot ke channel e admin banale ADMIN chat e button ashbe -> oi channel er link chap din.
  Chat ID auto set hobe. Duto channel er jonno duibar.

STEP 9: CATEGORY + VIDEO UPLOAD
  /admin > Categories: notun category add / naam change / delete (bot ar Mini App e auto ashbe).
  /admin > Upload Video > category select > video forward/upload > Done.
  Prottek category te onek video dian (bot e ek tip e 50 ta jabe).

STEP 10: AD (income)
  Ekhon DEMO ad (5 sec) cholche.
  Monetag/Adsgram e account khule Telegram Mini App zone banan (WEBAPP_URL dye app add korun).
  Tader script tag webapp/index.html e (AD SDK comment er jaygay), ar
  webapp/ads.js e window.showAd e tader "show ad" call boshan (docs theke copy korun).
  Network er policy: adult/leaked/ainbiruddho content hole account ban.

============ NIYOM ============
BOT:      4 ta free tip (1 tip = 1 category = 50 video). 1 refer = 1 coin = 1 tip. 5 refer = VIP.
MINI APP: bot er bhitore. Unlimited video, prottek video te 3 ta ad. Refer lagbe na.
REFER:    Shudhu bot er jonno. Refer count hoy bondhu /start diye sob channel join + Verify korle.
VIDEO:    Bot e upload dile Mini App e auto dekhabe (same database).
Video 3 ghonta por user er chat theke auto delete.
