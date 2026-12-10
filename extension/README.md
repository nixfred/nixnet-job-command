# NixNet Job Command Autofill Extension (Chrome / Brave / Chromium, MV3)

Runs on **any machine on your Tailscale network** (macOS, Linux, Windows) and talks directly to your single NixNet Job Command server.

## Install in 30 seconds on any client

1. Open your NixNet Job Command server in Chrome, Brave, or Chromium and go to **Settings → 1Password & Autofill** (`/identity`).
2. Click **Download Autofill Extension (.zip)** — the server pre-populates `config.json` with your exact Tailscale URL.
3. Unzip the folder, open `chrome://extensions` (or `brave://extensions`), turn on **Developer mode**, click **Load unpacked**, and select the unzipped `nixnet-autofill-extension/` folder.

## How it works

- Click **Prepare & Autofill** on any role in Job Command Center.
- The server probes the live ATS form, builds a tailored **CV PDF** and tailored **Cover Letter PDF**, and hands the role to the extension.
- The extension opens the real ATS tab, downloads both PDFs over Tailscale, attaches them via the native browser `DataTransfer` API, waits for async ATS resume parsers to settle, fills & verifies every field (including React-Select, Ashby toggles, Workday listboxes, Shadow DOM, and iframes), and posts a strict readback report back to JCC.
- If **any** field fails verification, a required fact is missing, or a login/CAPTCHA wall blocks autofill, the extension **fails loudly** in both its on-page HUD and JCC (flagging the role as **Hand Fill Needed**).
- **Safety guarantee:** never clicks Submit, never checks legal/privacy/arbitration consents, never fills voluntary EEO fields, and never bypasses CAPTCHAs.
