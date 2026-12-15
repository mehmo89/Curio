# Deploying this Curio fork on a Debian home server

Runbook for an agent (or a person) who sets up Curio on Markus' Debian home server.
Read it fully before you start. Work through the steps in order and run each check.

## What you deploy

This fork of [CyberDNS/Curio](https://github.com/CyberDNS/Curio) (MIT) adds:

- **Claude instead of OpenAI.** The curation LLM and the embeddings run on AWS Bedrock
  through a small bridge (`bridge/bedrock_bridge.py`) that speaks the OpenAI API.
  Claude Sonnet 5.5 writes summaries and scores; Titan Text Embeddings v2 does duplicate detection.
  No OpenAI or Anthropic key is needed.
- **Magazine articles for YouTube videos.** Recommended videos (score at least 0.6) get an article
  written from the transcript, in English or German, default = the video's spoken language.
  They open in a reader page at `/article/<id>`.
- Fixes for Claude replies (tolerant JSON parsing) and a fallback when `libmagic` is missing.

Four containers, defined in `docker-compose.homeserver.yml`:

| Service | Purpose | Port |
|---|---|---|
| `postgres` | PostgreSQL 16 with pgvector, data in volume `postgres_data` | internal only |
| `bridge` | OpenAI-compatible bridge to Bedrock, uses the AWS key from `.env` | internal only |
| `backend` | FastAPI app, runs `alembic upgrade head` on every start, hourly feed job | internal only |
| `frontend` | nginx with the React app, proxies `/api` to the backend | `CURIO_BIND:CURIO_PORT` (default `127.0.0.1:3000`) |

## Rules for the agent

- **Never commit `.env`** or paste its values into chat, logs or tickets. Keep it at `chmod 600`.
- **Use only an AWS account that belongs to Markus personally.** Do not use ada, Isengard,
  SSO or any work-account credentials: they belong to the employer and also expire after hours.
- **Do not publish Curio to the internet.** Bind the port to `127.0.0.1`, the LAN IP or the
  Tailscale IP. No router port forwarding. Ask Markus before you open any firewall port.
- **`DEV_MODE=true` means no login at all.** Use it only with `CURIO_BIND` on `127.0.0.1` or a
  Tailscale IP. On a LAN IP, set up OAuth (step 4).
- Stop and ask Markus when: a step needs a password or a sign-in, an AWS action costs money beyond
  normal use, a check fails twice, or something would delete data (volumes, `docker compose down -v`).

## Step 0: Check the server

```bash
cat /etc/os-release | head -3      # Debian 12 or 13
nproc; free -h; df -h /            # 2 CPU, 2 GB RAM and 10 GB disk are enough (no GPU needed)
docker --version && docker compose version
```

If Docker is missing, install it from Docker's Debian repository
([official guide](https://docs.docker.com/engine/install/debian/)):

```bash
sudo apt-get update && sudo apt-get install -y ca-certificates curl
sudo install -m 0755 -d /etc/apt/keyrings
sudo curl -fsSL https://download.docker.com/linux/debian/gpg -o /etc/apt/keyrings/docker.asc
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/debian $(. /etc/os-release && echo $VERSION_CODENAME) stable" \
  | sudo tee /etc/apt/sources.list.d/docker.list > /dev/null
sudo apt-get update && sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo usermod -aG docker "$USER"    # log out and in again afterwards
```

**Check:** `docker run --rm hello-world` prints "Hello from Docker!".

## Step 1: AWS access for Bedrock (Markus does this in the AWS console)

The agent cannot do this step. Ask Markus to:

1. Sign in to **his personal AWS account**, region **us-east-1**.
2. Bedrock console > **Model access**: enable **Claude Sonnet 5.5** (Anthropic asks for a short
   use-case form once) and **Titan Text Embeddings V2**.
3. IAM > create user `curio-bedrock` with **no console access**, and attach this inline policy:

   ```json
   {
     "Version": "2012-10-17",
     "Statement": [{
       "Effect": "Allow",
       "Action": "bedrock:InvokeModel",
       "Resource": [
         "arn:aws:bedrock:*::foundation-model/anthropic.claude-sonnet-5-5*",
         "arn:aws:bedrock:*:*:inference-profile/us.anthropic.claude-sonnet-5-5*",
         "arn:aws:bedrock:*::foundation-model/amazon.titan-embed-text-v2:0"
       ]
     }]
   }
   ```

   The bridge uses the Converse API, which AWS authorizes as `bedrock:InvokeModel`.
   The `us.` model ID is a cross-region inference profile, so the call may run in another US region:
   that is why the foundation-model ARNs use `*` for the region.
4. Create an **access key** for this user (use case "Application running outside AWS") and hand
   it over in a safe way (password manager), not by chat or mail.
5. Optional, recommended: AWS Budgets > a monthly budget of for example 20 USD with an e-mail alert.

**Expected cost:** about 1 to 3 cents per article summary and 2 to 5 cents per video article.
With 8 feeds this is a few USD per month.

## Step 2: Get the code

```bash
sudo mkdir -p /opt/curio && sudo chown "$USER" /opt/curio
git clone https://github.com/mehmo89/Curio.git /opt/curio
cd /opt/curio
git checkout main            # the fork's main contains all custom changes
git log --oneline -3
```

## Step 3: Configuration

```bash
cp .env.homeserver.example .env
chmod 600 .env
openssl rand -hex 24          # -> POSTGRES_PASSWORD
openssl rand -hex 32          # -> SECRET_KEY
```

Fill in `.env`:

- `POSTGRES_PASSWORD`, `SECRET_KEY`: the two random values.
- `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`: from step 1.
- `CURIO_BIND`, `CURIO_URL`: how Markus opens Curio, for example
  - only on the server: `CURIO_BIND=127.0.0.1`, `CURIO_URL=http://127.0.0.1:3000`
  - via Tailscale (recommended): `CURIO_BIND=<tailscale ip>`, `CURIO_URL=http://<tailscale ip>:3000`
    (`tailscale ip -4` shows it)
  - in the home LAN: `CURIO_BIND=<lan ip>`, `CURIO_URL=http://<lan ip>:3000`, OAuth required
- `OAUTH_REDIRECT_URI`: `${CURIO_URL}/api/auth/callback` written out in full.

**Check:** `grep -c '=$' .env` lists how many values are still empty. Only the unused login option may stay empty.

## Step 4: Login

Pick one and ask Markus if unsure:

- **Tailscale or localhost only:** `DEV_MODE=true`, leave the `OAUTH_*` values empty.
  Everyone who reaches the port is logged in as "Development User".
- **Reachable in the LAN:** OAuth/OIDC with any provider that offers a discovery URL, for example
  Google (`https://accounts.google.com/.well-known/openid-configuration`) or a self-hosted
  Pocket ID or Authentik. Register `OAUTH_REDIRECT_URI` as the redirect URL at the provider,
  then set `DEV_MODE=false` and all four `OAUTH_*` values.
- **HTTPS through a reverse proxy** (Caddy, Traefik): also `COOKIE_SECURE=true`, `ENABLE_HSTS=true`,
  and use the https URL in `CURIO_URL` and `OAUTH_REDIRECT_URI`.

## Step 5: Start

```bash
cd /opt/curio
docker compose -f docker-compose.homeserver.yml up -d --build
docker compose -f docker-compose.homeserver.yml ps
```

The first build takes 3 to 8 minutes. All four services must show `running` (postgres `healthy`).

## Step 6: Verify

Run these in order. Stop at the first failure and use the table in "Troubleshooting".

```bash
C="docker compose -f docker-compose.homeserver.yml"

# 1. Migrations ran and the API is up
$C logs backend | grep -E "Running upgrade|Uvicorn running" | tail -3

# 2. The bridge reaches Bedrock: chat and embeddings
$C exec backend python -c "
from openai import OpenAI
c = OpenAI(api_key='x', base_url='http://bridge:8765/v1')
r = c.chat.completions.create(model='x', messages=[{'role':'user','content':'Reply with: ok'}], max_tokens=10)
print('chat:', r.choices[0].message.content)
print('embedding dims:', len(c.embeddings.create(model='x', input='test').data[0].embedding))"
# expected: "chat: ok" and "embedding dims: 1536"

# 3. The frontend answers
curl -s -o /dev/null -w "%{http_code}\n" "$(grep ^CURIO_URL .env | cut -d= -f2)/"   # 200
```

Then in the browser at `CURIO_URL`: log in, add one feed (Settings > Feeds), then open **All** and press **Update & Regenerate Today**.
After a minute or two the articles must show a summary and a score above 0. A score of exactly 0
on every article means the LLM call failed: check `$C logs backend | grep "LLM API error"`.

## Step 7: Move Markus' setup over

Enter these in Settings (or ask Markus to export them from his test instance).

**Feeds:**

| Feed | URL |
|---|---|
| MillernTon (FC St. Pauli) | https://millernton.de/feed/ |
| Golem | https://rss.golem.de/rss.php?feed=RSS2.0 |
| heise | https://www.heise.de/rss/heise-atom.xml |
| AI Engineer (YouTube) | https://www.youtube.com/feeds/videos.xml?channel_id=UCLKPca3kwwd-B59HNr-_lvA |
| Spotify Engineering | https://engineering.atspotify.com/feed |
| Netflix TechBlog | https://netflixtechblog.com/feed |
| Airbnb Tech Blog | https://medium.com/feed/airbnb-engineering |
| Latent Space | https://latent.space/feed |

Use the URLs exactly as written: Curio does not follow redirects, so `.../feed/` versus `.../feed`
matters for some sites.

**Categories** (name, slug, description):

1. KI-Praxis & Case Studies, `ki-praxis`, how companies use AI and agents: architecture, numbers, lessons learned
2. AI Engineering, `ai-engineering`, agents, MCP, RAG, evals, coding agents, LLM operations
3. AWS & Cloud, `aws-cloud`, AWS services, Bedrock, AgentCore, cloud architecture
4. Tech & Netzpolitik, `tech`, security, open source, privacy, net politics, general IT news
5. FC St. Pauli, `st-pauli`, matches, analysis and club news
6. HiFi & Audio, `hifi`, vintage hi-fi, speakers, DIY builds, tests with measurements
7. Energie & Zuhause, `energie`, heating, energy prices, efficiency, home server and self-hosting

**Interest prompt** (Settings > AI Content Curation): copy it from the test instance
(`GET /api/settings/llm_selection_prompt`) rather than retyping it.

Finally press **Update & Regenerate Today** (page **All**) once. Video articles for recommended videos are written in the same run.

## Operations

```bash
C="docker compose -f docker-compose.homeserver.yml"
$C logs -f backend                       # live log
$C restart backend                       # after changing .env
git pull && $C up -d --build             # update to a new version of the fork
```

**Backup** (daily, keep 14 days). Ask Markus where backups should go (second disk or NAS), then:

```bash
sudo mkdir -p /var/backups/curio
cat <<'EOF' | sudo tee /etc/cron.daily/curio-backup > /dev/null
#!/bin/sh
cd /opt/curio && docker compose -f docker-compose.homeserver.yml exec -T postgres \
  pg_dump -U curio curio | gzip > /var/backups/curio/curio-$(date +%F).sql.gz
find /var/backups/curio -name 'curio-*.sql.gz' -mtime +14 -delete
EOF
sudo chmod +x /etc/cron.daily/curio-backup && sudo /etc/cron.daily/curio-backup && ls -lh /var/backups/curio
```

Restore test (once): `gunzip -c <file> | head -5` shows SQL. A full restore goes into an empty
database only, ask Markus first.

**Rotating the AWS key:** create a second key for `curio-bedrock`, put it in `.env`,
`$C up -d bridge`, run check 2 from step 6, then deactivate and delete the old key.

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| Every article has score 0, log shows `LLM API error` | Bridge cannot call Bedrock | `$C logs bridge`. `AccessDenied`: model access not enabled or policy wrong (step 1). `UnrecognizedClient`: wrong key in `.env` |
| `expected 1536 dimensions` in the backend log | Bridge padding off | Do not set `BRIDGE_PAD_DIMS`; restart the bridge |
| A feed stays empty, log shows `Redirect response '301'` or `'308'` | Curio does not follow redirects | Change the feed URL to the redirect target (`curl -sI <url> \| grep -i location`) |
| Video shows no magazine article | No transcript yet (new upload) or score below 0.6 | Retried on every run; check `$C logs backend \| grep -i transcript` |
| YouTube transcripts fail for all videos | YouTube blocks the server's IP (happens with some hosting IPs) | Usually fine on a home connection; otherwise wait and retry, do not add proxies without asking |
| Login loops back to the login page | Cookie or redirect mismatch | `CURIO_URL` and `OAUTH_REDIRECT_URI` must match the URL in the browser exactly; `COOKIE_SECURE=false` on plain http |
| `502 Bad Gateway` in the browser | Backend not running | `$C ps`, `$C logs backend \| tail -50` |
| Video article request times out | Writing takes 25 to 60 s | nginx allows 300 s; check the bridge log for Bedrock throttling |

## Security summary

- Only the frontend port is published, on one address. Postgres, backend and bridge stay internal.
- The AWS key can only call two Bedrock models. A leaked key cannot touch anything else,
  and the budget alert caps the surprise.
- `.env` holds all secrets, `chmod 600`, never in git. Backups contain the article database but no keys.
- Upstream Curio has been inactive since November 2025. Security updates for FastAPI and the other
  dependencies come from this fork; check `pip list --outdated` in the backend container now and then.
