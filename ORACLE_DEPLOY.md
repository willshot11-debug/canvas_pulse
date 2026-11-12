# Deploying Canvas Pulse on Oracle Cloud Always Free ($0 forever)

This is the free-forever path: a real server that never expires,
instead of a free trial that runs out. What you get, verified
against Oracle's Always Free tier: **up to 4 ARM OCPUs + 24 GB RAM**
(`VM.Standard.A1.Flex`), **two AMD micro VMs** (1/8 OCPU + 1 GB
each), **200 GB of block storage**, and **10 TB of outbound data a
month** — all $0, forever, as long as you stay inside those limits.
Canvas Pulse needs a fraction of that (one Python process, ~200 MB
RAM, a SQLite file), so one small VM runs it with room to spare.

Two things only you can do: **create the Oracle account** (needs
your identity + a card for verification) and **create the VM** (a
few clicks). Everything after that is one script.

## 0. Before you start

- **Home region is locked forever** when you sign up, and Always
  Free resources only exist in that region. Pick **US West
  (Phoenix)** — closest to San Diego and usually better ARM capacity
  than US East (Ashburn).
- New accounts also get **$300 in trial credits for 30 days**. Those
  expire. The Always Free resources don't. **Never create a paid
  shape** (E3/E4/E5 Flex) and never spend the trial credit on
  anything — after the trial, anything above Always Free gets
  deleted unless you upgrade.
- Oracle does a **small temporary card authorization (about $1)**
  at signup for identity verification. It is not a charge.

## 1. Create the Oracle Cloud account (you, ~10 minutes)

1. Go to **cloud.oracle.com** → **Sign up** (or "Start for free").
2. Enter your email, pick a password, pick your **home region: US
   West (Phoenix)**. Use your personal email (not the SDSU one —
   you keep this account after graduation).
3. Verify your email, enter your details, and add a credit/debit
   card for the ~$1 verification hold.
4. Sign in to the Oracle Cloud console. You are on the free tier.

## 2. Create the VM (you, ~10 minutes)

1. Console → **Compute → Instances → Create instance**.
2. **Name:** `canvas-pulse`. **Compartment:** the default one.
3. **Placement:** any availability domain in Phoenix (if one says
   out of capacity, try another).
4. **Image:** Canonical **Ubuntu 24.04** (minimal or regular).
5. **Shape — try ARM first, fall back to AMD:**
   - Click **Change shape** → **Ampere** → `VM.Standard.A1.Flex`
     → **1 OCPU, 6 GB RAM**. Check the **"Always Free"** badge is
     showing — if it isn't, the shape/size is wrong.
   - **ARM is often out of capacity** in popular regions. If you
     get `Out of host capacity`, try another availability domain,
     try again at an off-peak hour (early morning UTC), or fall back
     to **AMD** → `VM.Standard.E2.1.Micro` (1/8 OCPU, 1 GB RAM).
     The AMD Micro runs this app fine — it is the reliable choice
     if ARM won't provision.
6. **Boot volume:** 50 GB (inside the 200 GB free allowance).
7. **SSH:** upload your public key (or "Generate a key pair" and
   download the private key — keep it safe, it is the only way in).
   On a Mac: `ssh-keygen -t ed25519` first if you don't have one
   (`~/.ssh/id_ed25519.pub` is the public half to paste).
8. **Create.** Wait for the instance to show **Running** and note
   its **public IP**.

## 3. Open ports 80 and 443 (you, 2 minutes)

Oracle blocks everything except SSH by default, in two places.
The setup script handles the VM's own firewall; you handle the
cloud side here:

1. On the instance page → **Primary VNIC → Subnet** → the subnet's
   **Security List** → **Add Ingress Rules**:
   - Source `0.0.0.0/0`, IP Protocol **TCP**, Destination port **80**
   - Source `0.0.0.0/0`, IP Protocol **TCP**, Destination port **443**
2. Done. (SSH port 22 is already open.)

## 4. Get a free domain for HTTPS (you, 5 minutes)

Caddy (the web server) needs a domain name to issue an HTTPS
certificate automatically. Two $0 options:

- **Now: DuckDNS (free subdomain).** Go to **duckdns.org**, sign
  in with GitHub, create e.g. `canvaspulse.duckdns.org`, point it
  at your VM's public IP. Free, instant, and you can switch to
  your real domain later.
- **Later: your Student Pack domain** (`canvaspulse.me` from
  Namecheap). Point its A record at the same public IP, then
  re-run the setup script with the new domain.

Pick one now — the setup script needs it as `DOMAIN`.

## 5. Run the setup script (one command)

SSH into the VM, then:

```bash
ssh -i ~/.ssh/id_ed25519 ubuntu@<VM_PUBLIC_IP>
git clone https://github.com/willshot11-debug/canvas_pulse.git ~/canvas-pulse
cd ~/canvas-pulse
DOMAIN=canvaspulse.duckdns.org bash scripts/setup-oracle.sh
```

That installs Python 3.12, Caddy, the app's dependencies, generates
your secrets (`CANVAS_PULSE_KEY` + `CRON_SECRET`, stored
root-owned at `/etc/canvas-pulse.env`), starts the app as a systemd
service, wires Caddy for HTTPS, opens the VM firewall, sets the
timezone to America/Los_Angeles, and adds a daily 8:00 AM PT cron
job that pre-builds everyone's morning report.

Wait a minute for the certificate, then open **`https://<DOMAIN>`**.
You should see the Canvas Pulse landing page. Check the app with
`systemctl status canvas-pulse` and `journalctl -u canvas-pulse -f`.

## 6. Before you share the link

- [ ] `https://<DOMAIN>` loads, sample report works, sign-up works.
- [ ] Back up `/etc/canvas-pulse.env` somewhere safe (not in the
      repo). Losing `CANVAS_PULSE_KEY` means every user must
      re-sign-in.
- [ ] `SESSION_COOKIE_SECURE=1` is already set by the script.
- [ ] The SSO "Sign in with SDSU Microsoft" button needs the SDSU
      developer key first — until then, classmates use the token
      option behind "Having trouble signing in?"
- [ ] Optional: add your free `GEMINI_API_KEY` — `sudo nano
      /etc/canvas-pulse.env`, add the line, `sudo systemctl restart
      canvas-pulse`.

## 7. Keeping it running

- **Update the app:** `bash ~/canvas-pulse/scripts/update-oracle.sh`
  (git pull + restart). Run it after every push to main.
- **Logs:** `journalctl -u canvas-pulse -f` and
  `journalctl -u caddy -f`.
- **Restart everything:** `sudo systemctl restart canvas-pulse caddy`.
- **If the VM is ever replaced:** the database file lives at
  `~/canvas-pulse/app/canvas_pulse.db` — back it up before
  terminating an instance, or users have to sign in again.

## Costs and traps

- **$0/month** as long as the VM stays inside Always Free (1 ARM
  OCPU / 6 GB, or 1 AMD Micro) and you create nothing paid.
- **Do not click "Upgrade to Pay-As-You-Go"** and do not create
  E3/E4/E5 Flex shapes — those bill your card.
- **Don't spend the $300 trial credit.** It expires in 30 days and
  anything it bought starts billing.
- **Keep the account active.** An untouched free-tier account can
  be reclaimed — sign in now and then, and keep the app running.
