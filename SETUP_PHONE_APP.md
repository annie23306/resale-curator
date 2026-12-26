# Set Up Your Phone App (Windows + GitHub, No Command Line Needed!)

This guide turns your **Resale Listing Curator** into a free, private, daily-updating icon on your phone's home screen — using only your web browser on Windows. No installing Python, no Git commands, and no tricky terminal steps!

---

## Step 1: Unzip the Project on Windows

1. Right-click **`resale_listing_curator_pwa.zip`** in File Explorer.
2. Click **Extract All…** and extract it to an easy folder like `Documents\resale_curator`.
3. Open the folder — you should see `config.yaml`, `main.py`, `digest.py`, `ingestors`, `sample_emails`, and `.github`.

> **Safety reminder:** Never type your password, email address, or personal notes inside `config.yaml` or any code file. Passwords only go into **GitHub Secrets** (Step 4).

---

## Step 2: Create a GitHub Repository (Web Interface)

1. Sign in (or create a free account) at [github.com](https://github.com).
2. Click the **`+`** icon in the top-right corner → **New repository**.
3. Name it something simple like `resale-curator`.
4. **Public vs. Private — Important Choice:**
   - **Recommended: Choose `Private`** so your `config.yaml` (sizes, favorite brands, saved listing history, and `data/curator.db`) stays completely hidden from the public web.
   - *Trade-off:* GitHub Pages on the **free** plan only publishes from **Public** repositories. If you want a **free locked/private URL**, skip Step 6's GitHub Pages toggle and use **Cloudflare Pages** or **Netlify** instead (see the quick tip at the bottom of this guide). If you just want the simplest one-click setup on free GitHub Pages, make sure your `config.yaml` contains only shopping preferences — zero personal info or email addresses!
5. Click **Create repository**.

---

## Step 3: Upload Your Files (No Git CLI!)

1. On your new empty repository page, click the small **uploading an existing file** link.
2. Drag and drop the **contents** of your `resale_curator` folder (everything *inside* it: `config.yaml`, `main.py`, `demo_run.py`, `digest.py`, `scorer.py`, `store.py`, `config_loader.py`, `ingestors/`, `sample_emails/`, and `.github/`).
   - *Windows tip:* If you don't see the `.github` folder, click **View → Show → Hidden items** in File Explorer.
   - *If drag-and-drop skips nested folders:* Click **Add file → Create new file**, type `.github/workflows/daily_curator.yml`, and paste the contents of that file directly.
3. Scroll down and click **Commit changes**.

---

## Step 4: Add Your Gmail App Password as a Secret (Optional for First Test)

Your workflow runs cleanly in **safe demo mode** even before you add secrets — so you can test everything right away! When you're ready for live saved-search alerts:

1. In Gmail, create a filter that applies a label called **`ResaleAlerts`** to alert emails from Vinted, Poshmark, Depop, eBay, and Mercari.
2. On your Google Account ([myaccount.google.com/security](https://myaccount.google.com/security)), make sure **2-Step Verification** is turned on, then search for **App passwords** and create one named `Resale Curator`. Copy the 16-character password.
3. Back in your GitHub repository, click **Settings** → **Secrets and variables** → **Actions** → **New repository secret**.
4. Add these secrets one by one:
   - `GMAIL_USER` → your Gmail address
   - `GMAIL_APP_PASSWORD` → the 16-character App Password
   - `GMAIL_LABEL` → `ResaleAlerts` (optional; defaults to `INBOX` if omitted)
   - *(Optional)* `EBAY_CLIENT_ID` and `EBAY_CLIENT_SECRET` if you want to also pull from eBay's official Browse API.

---

## Step 5: Run It Once Manually

1. Click the **Actions** tab at the top of your GitHub repository.
2. If prompted, click **I understand my workflows, go ahead and enable them**.
3. Click **Daily Resale Curator** on the left sidebar.
4. Click **Run workflow** → **Run workflow** (green button).
5. Wait ~30 seconds until the green checkmark appears! From now on, it runs automatically every morning around **7:00 AM Central** (`0 13 * * *` UTC; 8:00 AM during Daylight Saving Time).

---

## Step 6: Turn On Hosting

### Option A — Simplest (GitHub Pages)
1. Go to **Settings → Pages** in your repository.
2. Under **Build and deployment → Source**, choose **GitHub Actions**.
3. Re-run the workflow once from **Actions → Run workflow**.
4. When it finishes, your phone app URL appears at the top of the **deploy** job (e.g., `https://yourusername.github.io/resale-curator/`).

> Remember: On a **free** GitHub account, Pages requires a **Public** repo. Do not put sensitive info, your address, or credentials in `config.yaml` or `data/`.

### Option B — Free Private Repo Alternative (Cloudflare Pages or Netlify)
If you keep your GitHub repo **Private**:
1. Create a free account on **Cloudflare Pages** (with Cloudflare Access) or **Netlify**.
2. Connect your private `resale-curator` repository.
3. Set **Build command:** `python3 main.py --demo` *(or leave empty if you commit `output/`)* and **Publish directory:** `output`.
4. Cloudflare Access lets you lock the URL behind your own email one-time PIN for free!

---

## Step 7: Add to Your Phone's Home Screen

Open your app URL on your phone:

- **Android (Chrome):**
  1. Tap the **⋮** menu (top right).
  2. Tap **Add to Home screen** (or **Install app**).
  3. Tap **Add** — the **Resale Curator** icon appears right on your home screen and opens full-screen without browser bars!
- **iPhone / iPad (Safari):**
  1. Open the link in **Safari** (not inside another app's browser).
  2. Tap the **Share** button (square with up arrow).
  3. Scroll down and tap **Add to Home Screen** → **Add**.

Inside the app, tap **☆ Save** or **✕ Dismiss** on any listing — your choices stay saved on your phone!

---

## Editing Your Taste Profile Later (No Downloads!)

Whenever you want to adjust your sizes, colors, preferred brands, or max total price:
1. Open your GitHub repository in any browser.
2. Click **`config.yaml`**.
3. Click the **pencil icon (Edit this file)**.
4. Make your edits (keep the indentation aligned with spaces).
5. Click **Commit changes…** → **Commit changes**.

The very next morning at 7:00 AM Central — or right away if you click **Actions → Run workflow** — your phone app will refresh with your updated taste profile.
