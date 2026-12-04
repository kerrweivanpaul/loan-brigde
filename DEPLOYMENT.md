# Deployment preparation

This project has not been published. Public hosting requires a hosting provider and persistent storage; a custom domain is optional.

## Beginner route: Render

Render provides a public `onrender.com` address, so you can test without buying a domain. This app needs a **paid web-service plan and persistent disk** to retain its JSON records and uploaded documents. Render's free web services have ephemeral filesystems, spin down when idle, and don't support persistent disks; do not use one for borrower records.

1. Create a GitHub account at [github.com/signup](https://github.com/signup). This workspace is not currently a Git repository. In VS Code, open **Source Control**, choose **Initialize Repository**, review the staged files, then choose **Publish to GitHub** and select a **private** repository. The repository must contain the application source, not local records, uploads, certificates, or passwords. The project `.gitignore` excludes the `data` directory and local secrets; check the staged-file list before publishing.
2. Create a Render account at [dashboard.render.com/register](https://dashboard.render.com/register) and connect GitHub.
3. In Render, choose **New > Web Service**, select the private LoanBridge repository, and choose a region appropriate for your users and data-residency requirements. Set:
   - Build command: `pip install -r requirements.txt`
   - Start command: `waitress-serve --listen=0.0.0.0:$PORT wsgi:app`
   - A **paid** compute plan; check the current price in Render before confirming.
4. In the service's **Advanced** settings, attach a persistent disk mounted at `/var/data`. Set these environment variables in Render's dashboard (not in source control):
   - `LOANBRIDGE_ENV=production`
   - `LOANBRIDGE_DATA_DIR=/var/data/loanbridge-data`
   - `LOANBRIDGE_STATE_DIR=/var/data/loanbridge-state`
   - `LOANBRIDGE_PROXY_HOPS=1` for Render's single trusted proxy hop
   - `LOANBRIDGE_PUBLIC_URL=https://<the-exact-service-hostname>.onrender.com`

   If you don't know the exact `onrender.com` hostname until the service is created, set the other values first and keep production mode enabled. The app will deliberately refuse to start until `LOANBRIDGE_PUBLIC_URL` is set. Copy the assigned hostname from Render, set the full HTTPS origin, then save and deploy.
5. Wait for a successful deploy. In the paid service's **Shell** page, run `python set_lender_password.py`; enter a strong lender password when prompted. It is not echoed. Do not put it in GitHub or Render's ordinary environment-variable list.
6. Open `https://<exact-service-hostname>.onrender.com/lender`, sign in, and test a borrower application with dummy data. From the borrower form, use **Copy private link** and open that link on a phone over mobile data.
7. A custom domain is optional. If you want one, buy it from a registrar such as Cloudflare or Namecheap, add it under the Render service's **Settings > Custom Domains**, follow Render's exact DNS instructions at your registrar, and verify it. Render then provisions TLS. Update `LOANBRIDGE_PUBLIC_URL` to the custom HTTPS origin and redeploy.

Official guides: [Render Flask deployment](https://render.com/docs/deploy-flask), [web services and port binding](https://render.com/docs/web-services), [persistent disks](https://render.com/docs/disks), [environment variables](https://render.com/docs/configure-environment-variables), [shell access](https://render.com/docs/ssh), and [custom domains/TLS](https://render.com/docs/custom-domains).

## Production settings

Set these environment variables on the host. Use absolute paths outside the application checkout, on persistent storage:

- `LOANBRIDGE_ENV=production`
- `LOANBRIDGE_PUBLIC_URL=https://your-domain.example`
- `LOANBRIDGE_DATA_DIR` for application records and uploaded files
- `LOANBRIDGE_STATE_DIR` for the Flask session key and lender password hash
- `LOANBRIDGE_PROXY_HOPS` set to the exact number of trusted HTTPS reverse proxies in front of Waitress

Production mode refuses to start without these settings, refuses data/state paths inside the code directory or overlapping each other, and disables first-time lender setup over the web. Configure the lender password from a private server terminal:

```powershell
python .\set_lender_password.py
```

The script prompts for the password without echoing it and stores only a password hash. Do not put passwords, API keys, or the session key in source control.

Using new data/state paths does not migrate the existing local applications or lender password. Move any existing records and uploads only through a controlled, encrypted transfer; never copy them into the source repository.

## Run behind HTTPS

Install dependencies and run the WSGI app on loopback behind a reverse proxy that terminates HTTPS:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
waitress-serve --listen=127.0.0.1:8000 wsgi:app
```

Do not expose Waitress directly to the internet. Configure the reverse proxy and firewall to accept public HTTPS traffic and forward it to the loopback listener. Set `LOANBRIDGE_PROXY_HOPS` only to match the actual trusted proxy chain; forwarded client addresses are used for lender-login throttling. The public URL setting is used to create borrower links; it must be the HTTPS origin, without a path.

## Before using real borrower data

Application records and uploaded documents are stored as ordinary local files, not encrypted by the application. Use encrypted persistent storage and encrypted backups with restricted access, and establish retention and recovery procedures before handling real identity documents. The JSON store, event stream, and in-memory locks are designed for a single application process; do not run multiple workers or replicas. Public deployment of real borrower data also requires a privacy and regulatory review.

On POSIX hosts, production startup restricts the data and state directories to the service account. On Windows, set equivalent NTFS permissions for the service account and administrators only.
