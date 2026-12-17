# Deploying PhoText Local on aaPanel

This guide sets up both the Python FastAPI backend (`127.0.0.1:8000`) and the Next.js frontend (`127.0.0.1:3001`) behind aaPanel's Nginx reverse proxy.

## 1. Server Prerequisites (via aaPanel App Store & Terminal)
- **Nginx** (installed via aaPanel)
- **Node.js** 20+ and **PM2 Manager** (or `npm install -g pm2`)
- **Python 3.12** (`python3.12` + `python3.12-venv`)
- OpenCV system libraries (Ubuntu/Debian):
  ```bash
  sudo apt-get update && sudo apt-get install -y libgl1 libglib2.0-0
  ```

## 2. Clone & Install
```bash
cd /www/wwwroot
git clone https://github.com/twizitechsolution/telegram-payment-bot.git phototext
cd /www/wwwroot/phototext
```

### Backend setup
```bash
cd /www/wwwroot/phototext/backend
python3.12 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt
```

### Frontend setup
```bash
cd /www/wwwroot/phototext/frontend
cp .env.production.example .env.production
npm ci
npm run build
```

## 3. Start Services with PM2
From `/www/wwwroot/phototext`:
```bash
pm2 start ecosystem.config.js
pm2 save
pm2 startup
```
Verify both services locally on the server:
```bash
curl http://127.0.0.1:8000/health
curl -I http://127.0.0.1:3001
```

## 4. Configure Nginx in aaPanel
1. In aaPanel, go to **Website -> Add site** for your domain (PHP version: **Pure Static**).
2. Open **Site Settings -> Config** and replace/add the `location` blocks from `deploy/nginx-aapanel.conf` inside `server { ... }`:
   - `/api/` and `/health` proxy to `http://127.0.0.1:8000`
   - `/` proxies to `http://127.0.0.1:3001`
   - `client_max_body_size 50M;` allows large image uploads.
3. Enable SSL in **Site Settings -> SSL** (Let's Encrypt).

## 5. Automation & Telegram Config
- Open your site in the browser and configure the **Automation & Telegram** panel in the UI (stored locally in `backend/automation_data/config.json`, which is gitignored).
- Use Linux paths on the server for Inbox and Backup, e.g.:
  - Inbox: `/www/wwwroot/phototext/automation/inbox`
  - Backup: `/www/wwwroot/phototext/automation/backup`
