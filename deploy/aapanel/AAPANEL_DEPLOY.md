# Deploying to aaPanel

This guide covers deploying **PhoText Local + Telegram Payment Proof Automation** on a Linux VPS managed by **aaPanel**.

## 1. Upload Project Files
Upload the project folder to your aaPanel web root, for example:
`/www/wwwroot/tel-payment`

Ensure the following directories exist:
- `backend/`
- `frontend/`
- `automation/inbox/` (`Application Payment/`, `Withdrawal Payment/`)
- `automation/backup/` (`originals/`, `edited/`)

## 2. Install Prerequisites in aaPanel App Store
- **Nginx** (for reverse proxy + SSL)
- **Python 3.12** (via aaPanel Python Manager or system `python3.12`)
- **Node.js 20+** (via aaPanel Node Version Manager / PM2 Manager)
- **Supervisor** (aaPanel App Store -> Supervisor, to keep the FastAPI backend running)

## 3. Run the Linux Setup Script
SSH into your server and run:
```bash
cd /www/wwwroot/tel-payment
bash deploy/aapanel/setup_linux.sh
```
This creates `backend/.venv`, installs `backend/requirements.txt`, updates `inboxDir` and `backupDir` in `backend/automation_data/config.json` to Linux paths, and builds the Next.js frontend with `NEXT_PUBLIC_API_URL=""` so `/api/*` requests route through Nginx on the same domain.

## 4. Start the Backend (aaPanel Supervisor)
In **aaPanel -> Supervisor -> Add Daemon**:
- **Name**: `photext-backend`
- **Run User**: `www` (or `root` if needed for folder permissions)
- **Run Directory**: `/www/wwwroot/tel-payment/backend`
- **Start Command**:
  ```bash
  /www/wwwroot/tel-payment/backend/.venv/bin/uvicorn main:app --host 127.0.0.1 --port 8000
  ```
- **Environment Variables** (optional, if accessing without same-origin Nginx):
  `CORS_ORIGINS=https://yourdomain.com`

Verify backend health:
```bash
curl http://127.0.0.1:8000/health
```

## 5. Start the Frontend (aaPanel Node Project / PM2)
In **aaPanel -> Website -> Node Project -> Add Node Project** (or PM2 Manager):
- **Path**: `/www/wwwroot/tel-payment/frontend`
- **Run Opt / Script**: `start` (`next start -p 3011`)
- **Port**: `3011`

Or start both backend and frontend together with PM2:
```bash
cd /www/wwwroot/tel-payment
pm2 start deploy/aapanel/ecosystem.config.js
pm2 save
```

## 6. Configure Nginx Reverse Proxy & SSL
1. In **aaPanel -> Website -> Add Site**, create a site for `yourdomain.com` (PHP version: `Pure static`).
2. Enable **SSL** (Let's Encrypt) in the site settings.
3. Open **Site -> Config** and add the location blocks from `deploy/aapanel/nginx.conf` inside `server { ... }` (this routes `/api/` and `/health` to `127.0.0.1:8000` and `/` to `127.0.0.1:3011`, and sets `client_max_body_size 50M`).

## 7. Configure & Enable Payment Proof Automation
1. Open `https://yourdomain.com` in your browser.
2. Open the **Automation Drawer** (right panel):
   - **Folders**: Confirm your `Application Payment` and `Withdrawal Payment` reference proofs are loaded.
   - **Schedule & Quotas**: Choose `Deadline Quotas (Auto-Paced)`, `Daily`, `Interval`, or `Once`, and save.
   - **Telegram**: Verify the Bot Token, recipient `@username` / User ID, click **Test Telegram**, and enable automation (`enabled: true`).
3. Keep `backend/automation_data/config.json` and `state.json` backed up; the Telegram bot (`/menu`, `/upload`, `/quota`, `/run`, `/pause`, `/resume`) will also manage the live queue directly from Telegram.
