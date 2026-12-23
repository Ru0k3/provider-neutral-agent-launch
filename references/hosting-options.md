# Hosting options for an agent

Last verified: 23 Dec 2026, against the official pages listed at the end.

This is a decision reference, not a catalogue. It keeps a short list of hosts whose key claims were checked on that
date, and deletes the rest. Hosting prices and free tiers change often, and a stale number is worse than no number.

Freshness rule: any price, limit, or allowance in this file is only as good as its date. If a claim here has no date,
or the date is old, recheck it on the official page before you rely on it. Do not copy a number from here into a
budget without that recheck.

Model API cost is separate from hosting cost throughout. An agent can have free hosting and still have a large model
bill.

Read when: choosing where the agent runs, pricing a deployment, or planning an exit from a host. Contents:
workload shapes, the shortlist, more verified hosts, timeout/streaming matrix, Oracle recipe, data services,
queues and schedulers, storage, secrets, observability, India checklist, total-cost examples, backup and exit,
security gate, CI/CD, tunnels and self-hosted PaaS, discontinued platforms, sources.

## Start with the workload, not the platform

Pick the row that matches what your agent actually does. Most real agents need two rows: a front door that answers
quickly, and a queue or worker that does the slow work.

| Workload | Shape that fits | Watch out for |
|---|---|---|
| Interactive chat, streaming reply | A web service or function that can stream (SSE or chunked response) for the full length of a model call | Function time limits; proxies that buffer the stream |
| Webhook receiver | A small always-reachable endpoint that verifies the signature, stores the event, and returns fast | Doing the agent work inside the webhook request; duplicate deliveries |
| Scheduled job | A scheduler/cron that enqueues work, plus a worker that runs it | Schedulers that only fire while a service is awake; missed runs after downtime |
| Long-running job (minutes or more) | A queue plus a worker or durable workflow, with progress saved to a database | Holding one HTTP request open; no retry or dead-letter path |
| WebSocket / live session | A persistent process (VPS, container service) or a platform built for stateful connections | Serverless functions that end the connection when the invocation ends |
| Browser automation | A worker with enough memory for a browser, run as a queued job | Tiny free instances; sites blocking datacentre traffic; session time limits |
| GPU or local model | A machine you control, or a GPU host checked separately for the exact card and region | Assuming a free CPU tier can run a useful local model well |
| Always-on bot (Telegram, Discord, polling) | A small persistent process that does not sleep | Free tiers that sleep when idle; the bot silently going offline |

Two rules follow from the table:

- If the work can outlast one HTTP request, it belongs in a queue, not in the request handler.
- If the process must stay connected or keep polling, it needs a host that does not sleep. Check that first; it
  removes most free tiers.

## The shortlist, with only verified claims

Everything below was checked on 23 Dec 2026. Where a number could not be verified from an official page, it is not
here.

### Oracle Cloud Always Free — the free 24/7 option

- Always Free Ampere compute is the equivalent of 2 OCPUs and 12 GB RAM, with 200 GB of block storage. Older guides
  saying 4 cores and 24 GB are stale.
- Always Free compute and Autonomous Database can be provisioned only in your home region. Choose the home region
  deliberately; do not assume it can be changed later.
- Idle reclamation: Oracle applies a 7-day test involving 95th-percentile CPU utilisation, network utilisation, and —
  for A1 instances — memory utilisation below 20%. A genuinely idle instance can be reclaimed. Do not fake load to
  dodge this; instead keep backups and a named exit host.
- Real risks, stated plainly: Arm capacity in your home region may be unavailable when you try, signup needs card
  verification, and losing access to the account means losing the host. This is a good free host, not a guaranteed
  one.


### Render

- Hobby includes 5 GB of bandwidth, with overage pricing beyond that. Older "100 GB free" claims are stale. Keep the
  workspace plan and the service instance type separate in your head; they are billed differently.
- Free Postgres expires after 30 days, with a 14-day grace period, a 1 GB cap, and no backups. Treat it as demo-only:
  export before day 30 and never keep the only copy of anything there.
- An always-on agent usually needs more than a web service — a worker, a cron job, Postgres, and a key-value store
  each add cost. Price the whole stack on the day you deploy, not just the web service.

### Fly.io

- There is a Free plan: $5 of monthly usage for a personal organization with a card on file, subject to Machine and
  volume limits. Usage beyond the allowance moves you to paid Developer usage, so set a billing alert before you rely
  on "free".
- Egress depends on region. Outbound data for India/Africa is $0.12/GB, higher than North America/Europe rates. For an
  India-based user this belongs in every Fly cost estimate: 100 GB of India egress alone is $12.

### Koyeb

- The free web instance has 512 MB RAM, 0.1 vCPU, and 2 GB SSD, in Frankfurt or Washington, D.C. only. That is a demo
  size, and Koyeb itself positions it as not for production.
- Paid pricing is per named instance size (nano, micro, and up) and a plan fee may also apply. Quote the exact
  instance and plan together; a single "from about $X" figure misleads.

### Railway

- The $0 Free plan includes $5 of monthly usage, for services that sleep when idle. There is also a separate 30-day
  trial grant. Free, Trial, and Hobby are three different things.
- Always-on needs Hobby or above. Hobby includes $5 of usage; usage beyond that is billed on top. So "$5/month" is a
  floor with included usage, not a flat rate for any workload.

### Vercel

- Function duration depends on plan: Hobby caps at 300 seconds, Pro/Enterprise normally cap at 800 seconds, and an
  eligible 1,800-second beta exists. Check which of these your runtime and plan actually get before designing a long
  tool loop around it.
- Check the commercial-use restrictions on the free tier before putting a paid product on it.

### Cloudflare

Keep the pieces separate; they are different products with different limits and programming models:

- Static frontend: Pages.
- Edge API: Workers. On the Free plan, Workers allow 10 ms of CPU time per invocation and 128 MB of memory. That CPU
  budget decides whether an agent tool loop fits at all — most orchestration code will not, even though waiting on a
  model API is not CPU time.
- Stateful agent/session: Durable Objects.
- Background work: Queues and Workflows.
- Data: D1 for SQL, R2 for object storage.

Verify subrequest, script-size, and duration limits on the official pricing page for your plan before building on
Workers.

### Cloud Run

- Billing has two modes, and the free allowance differs by mode. Request-based billing charges around requests and
  suits bursty, scale-to-zero APIs. Instance-based billing charges for the instance while it runs and is what you need
  when work continues outside a request, or when you keep minimum instances warm.
- Minimum instances remove cold starts but also remove "free when idle". Decide that trade-off on purpose, and check
  egress and region pricing for the region you pick.

### GitHub Actions and Pages

- Standard hosted runners are free for public repositories; private repository usage draws from included compute.
  (Older text had this backwards.)
- Actions is CI and scheduled automation, not a general-purpose production host. Using it as an always-on agent
  backend fights its design and its terms.
- Pages is fine for a static frontend or docs. Its current bandwidth, site-size, build, and plan restrictions were not
  verified for this revision, so no numbers are quoted here — check GitHub Docs before relying on a limit.

### AWS, for new accounts

- The free model changed. New customers get credits of up to $200 over six months, with Always Free services separate
  from that. Old "12-month free EC2/RDS" assumptions may not apply to a new account.
- Label every AWS service you plan to use as Always Free, credit-funded, or legacy trial, based on your account's
  creation date and plan, before you design around it.


### More verified hosts (checked 23 Dec 2026, official docs/pricing)

Shortlist additions first, then the rest. A figure is quoted only where the official page stated it on that date;
anything else says check current pricing.

- **Northflank** — container PaaS, or bring your own cloud. Sandbox is free and always-on (2 services, 2 jobs,
  1 database, up to $20/month of resources), but a payment method is required and it is positioned for evaluation,
  not production. Persistent volumes exist; bring-your-own-cloud can land in GCP Mumbai/Delhi. Exit cost is low to
  medium: it is plain containers. A real shortlist option when free tiers that sleep do not fit.
- **Modal** — Python serverless, good for GPU, batch, sandboxes, and cron. Starter has no monthly fee and includes
  $30/month of compute and 1 TiB egress; model APIs bill separately. Scale-to-zero with roughly 1-2 s spin-up, and
  about 60 s of idle tail is billed. Volumes give persistent storage; durable storage is US-based and no India compute
  was verified. Medium exit cost: your code adopts Modal's decorators.
- **Hetzner Cloud** — paid VPS, no free tier shown. On 23 Dec 2026 the official Regular Performance page showed every
  plan as currently unavailable and prices did not render, so do not name it as your exit host without rechecking
  availability and current pricing. No India region; Singapore is nearest, with much lower included traffic.
  Persistent NVMe, easy exit.
- **DigitalOcean App Platform** — services, workers, and jobs. Free is static sites only (up to 3 apps, 1 GiB each);
  paid compute starts at $5/month. Dynamic apps run in Bangalore (BLR) and Singapore. Persistent disk was not
  verified, so plan on an external database/storage. Autoscaling on dedicated CPU starts at $29/month.
- **Azure Container Apps** — Consumption plan free grant per subscription per month: 180,000 vCPU-seconds,
  360,000 GiB-seconds, 2M requests. Scale-to-zero, plus scheduled/event jobs. India regions exist; verify this
  service is available in the region you pick. Persistent disk and egress were not verified; check current pricing.
- **Azure Functions** — for new work use Flex Consumption: 250,000 executions plus 100,000 GB-seconds free per month
  per subscription, paid subscriptions only. The legacy Consumption grant is larger but Linux there is retired/legacy;
  do not quote it for a new Linux agent. HTTP responses cap at 230 seconds even when the function timeout is longer.
  Temp storage only.
- **AWS ECS/Fargate** — no free allowance shown. Per-second vCPU/memory billing, smallest 0.25 vCPU / 0.5 GB, Spot is
  interruptible. 20 GB ephemeral storage included, up to 200 GB paid. Mumbai, Hyderabad, and Singapore are supported.
  Price the whole stack: load balancer, NAT, public IPv4, logs, and egress often cost more than the task.
- **Amazon Lightsail** — fixed VPS bundles; Linux with public IPv4 from $5/month. A Mumbai region exists, but the
  transfer allowance there is halved. The pricing page did not state a free amount or duration, so none is quoted.
- **AWS Lambda** — 1M requests plus 400,000 GB-seconds per month free. Max timeout 900 seconds; ephemeral storage
  512 MB included, up to 10,240 MB. The surrounding services (API front door, queues, logs, egress) are not free.
- **AWS App Runner** — discontinued for new customers. Existing customers continue, with no new features. The
  replacement is ECS Express Mode: no extra Express charge, but you pay the underlying Fargate, load balancer, and
  egress. Do not start new work on App Runner.
- **Cloud Run, gaps filled** — request-based free allowance: 180k vCPU-seconds, 360k GiB-seconds, 2M requests.
  Instance-based billing and Jobs: 240k vCPU-seconds and 450k GiB-seconds. Mumbai, Delhi, and Singapore regions
  exist. Idle minimum instances still bill. Timeout, WebSocket, disk, and egress figures were not verified in this
  pass; check current pricing/docs.
- **Netlify** — credit-based pricing. Free is $0 with 300 credits/month as a hard cap; projects pause when credits run
  out. Deploys, bandwidth, requests, and compute all draw from the same pool. Background Functions run up to 15
  minutes async with no streaming; Scheduled Functions cap at 30 seconds. No persistent disk. Fine for a frontend
  plus light functions; not an always-on bot host.
- **Replit Deployments** — Autoscale sleeps after 15 minutes idle; Reserved VM is the always-on paid option; there
  are also Scheduled and Static deployments. Starter can publish 1 app, but publishing is metered and there is no
  free always-on VM. Check current docs for region and persistence before relying on either.
- **Hugging Face Spaces** — static Spaces are free. Creating Gradio/Docker compute Spaces now requires a paid plan;
  free personal accounts in good standing can have up to 2 ZeroGPU Gradio Spaces. Free hardware sleeps, disk is not
  persistent, and outbound ports are limited. Demo only, not a production host.
- **Kaggle and Colab** — batch training/evals only, not hosting. Kaggle GPU is roughly 30 hours/week and floats;
  Colab free limits are unpublished and fluctuate, max session 12 hours, with idle timeout and VM deletion. Colab
  free terms ban web-service, SSH, and UI-bypass use. Never put a live agent endpoint on either.
- **Deno Deploy** — discontinued: shutting down April 2027 after the Cloudflare announcement of 9 Oct 2026. Do not
  deploy new work there; export any KV data.
- **Alibaba Function Compute** — checked and rejected for this revision: official pricing and billing docs conflict
  on the billing model and free quota. Re-verify before recommending it.

### State and jobs layers (not hosts by themselves)

These pair with a host above; they do not replace one.

- **Supabase** — backend/state layer with a Mumbai (ap-south-1) region. Free: 2 projects, 500 MB database, 1 GB
  storage, 5 GB egress, Edge Functions 500k invocations/month. Free projects pause after about a week of low
  activity. Edge limits: 256 MB memory, 2 s CPU, 150 s wall clock on Free.
- **Convex** — reactive TypeScript backend. Free hard caps: 1M function calls, 20 GB-hours of action compute,
  0.5 GB database, 1 GB files. No sleep, but small action memory. India region not verified. Medium-high exit cost:
  your data layer is Convex-shaped.
- **Trigger.dev** — durable jobs. Free is $0 plus $5 credits, 20 concurrent production runs, 1-day logs, no max run
  duration; waits checkpoint instead of billing compute. Strong shortlist add for long agent jobs.
- **Inngest** — durable jobs. Free: 50k executions/month, 5 concurrent steps; it pauses at quota and still needs a
  host for your functions. Step ceiling is 2 hours, and your host limit wins if it is lower.
- **Coolify / Dokku / CapRover** — free, open-source self-hosted PaaS on your own VPS or Oracle instance. Persistent
  Docker volumes are node-local; region is wherever your server is, which is good for India residency control.
  Lowest exit cost of anything here, and you own patching, TLS, backups, and admin security. See the self-hosted
  PaaS section below.

## Timeout, streaming, and concurrency matrix

Only verified numbers are shown. "Check" means the limit exists, was not verified for this revision, and must be read
on the official page for your plan before you depend on it. A blank guess would be worse.

| Host | Max request / job duration | Streaming / SSE | WebSockets | Background work | Cold start / sleep | Payload / concurrency |
|---|---|---|---|---|---|---|
| Oracle A1 VM | Yours to set | Yes, your proxy config | Yes | Yes, your worker | No sleep; idle reclamation rule above | Yours to set |
| Render | Check per service type | Check | Check | Worker/cron services | Free services sleep; check current terms | Check |
| Fly.io | Machine runs until stopped | Yes, your app | Yes, your app | Separate Machine/process | Free allowance limits apply | Check Machine limits |
| Koyeb free | Check | Check | Check | Check | Demo instance, not production | 512 MB / 0.1 vCPU ceiling |
| Railway Free | Sleeps when idle | While awake | While awake | Needs always-on plan | Sleeps when idle | Check |
| Railway Hobby+ | Always-on | Yes, your app | Yes, your app | Worker service | No idle sleep | Check |
| Vercel Functions | Hobby 300 s; Pro/Ent 800 s; 1,800 s beta if eligible | Check runtime support | Not the model; use a persistent host | Queue/workflow, not the function | Cold starts possible | Check |
| Cloudflare Workers Free | 10 ms CPU per invocation; 128 MB memory | Check | Check Durable Objects model | Queues / Workflows | Edge, no sleep | Check subrequest limits |
| Cloud Run | Check timeout setting per service | Check | Check | Instance-based billing or a queue + worker | Scale-to-zero unless min instances set | Check concurrency setting |

Design rule: set your own timeouts below the platform's, and make the agent resumable. A platform timeout should be a
backstop, never the normal way a run ends.

## Oracle-first recipe

For a personal or small always-on agent, this is the default free path when signup and capacity cooperate.

1. Pick the home region first, close to your users, knowing Always Free resources live only there.
2. Create one Ampere A1 instance sized within the Always Free total of 2 OCPUs and 12 GB RAM. Leave headroom; do not
  size the agent, database, and proxy to exactly 100% of the box.
3. Use an Ubuntu Arm image. Build your container images for Arm, or build on the box; an x86-only image will not run.
4. Open only the ports you need in the security list / network security group, and mirror that in the host firewall.
  SSH from your address only where possible; 80/443 for the reverse proxy; database and admin ports never public.
5. Run the stack with Docker Compose for a single box you manage yourself, or Coolify if you want a small self-hosted
  PaaS layer (see comparison below). Either way, bind app ports to localhost and put a reverse proxy in front.
6. Terminate TLS at the reverse proxy with automatic certificates, and redirect HTTP to HTTPS. Keep the agent's own
  port private.
7. Back up off the box: database dumps and uploaded files to object storage or another provider, on a schedule, with
  at least one restore actually tested. The 200 GB block volume is not a backup.
8. Monitor from outside the box (uptime check, disk and memory alerts) so a dead or reclaimed instance tells you,
  instead of a user telling you.
9. Rotate logs. A chatty agent on a fixed disk will fill it; set container log rotation and journal limits on day one.
10. Know the exit before you need it: the same Compose stack should run on a paid VPS (for example Hetzner) or move to
  Fly.io or Render as separate services. Keep config in environment variables and data in exportable formats so the
  move is an afternoon, not a rewrite.

### Oracle bundle: Always Free vs trial

Do not mix these two columns. Trial credits end; Always Free is the only part you can plan a free host around.

| Piece | Always Free (verified 23 Dec 2026) | Trial / paid |
|---|---|---|
| Ampere A1 compute | Equivalent of 2 OCPUs, 12 GB RAM total | Larger shapes are paid |
| Block storage | 200 GB | Beyond that, paid |
| Home region | Always Free compute and Autonomous Database only in home region | Paid resources follow normal region rules |
| Autonomous Database | Exists as an Always Free service; shape/storage not re-verified here, check Oracle docs | Paid shapes beyond Always Free |
| Load balancer, object storage, Vault/secrets, egress, monitoring | Allowances not re-verified for this revision — check the Always Free page before assuming any of them are free | Assume paid until verified |
| Trial credits | Not Always Free | Time-limited; anything built only on credits stops or bills when they end |

## Data services on the shortlist

Verified 23 Dec 2026. Free database tiers pause, expire, or cap out; read the consequence column before choosing.

| Service | Verified free allowance | Consequence to plan for |
|---|---|---|
| Supabase | 500 MB database, 1 GB file storage, 5 GB egress | Pauses after one week of low activity; a paused project is downtime for a bot |
| Neon | 1 GB storage per Free project, up to 20 GB total, 100 CU-hours per project; paid is usage-based | Scale-to-zero means first-query latency; watch CU-hours and egress, not just storage |
| Turso | 100 databases, 5 GB storage, 500 million rows read, 10 million rows written; Developer $5.99/month on the monthly pricing page | Fits database-per-agent or database-per-tenant designs; check row-read costs for chatty agents |
| Upstash Redis | 250 MB data, 500K commands/month, 10 GB monthly bandwidth | Command count, not data size, is usually the ceiling; keep Redis, Vector, QStash, and Workflow as separate decisions |

Render free Postgres is covered above: 30 days, 14-day grace, 1 GB, no backups, demo only.

Whatever you pick: export regularly in an open format, and know how long a restore takes. A free tier you cannot leave
is a trap, not a saving.

## Queues, durable workflows, and schedulers

Long agent work needs a queue or a durable workflow. The pattern matters more than the vendor:

- The front door validates, stores the job, enqueues it, and returns a job id. The worker does the model calls and
  tool calls.
- Every job carries an idempotency key. Retries will happen; a retry must not send the email, charge the card, or post
  the message twice.
- Set a max duration and a max attempt count per job type, with backoff between retries.
- Failed-after-all-retries jobs go to a dead-letter queue or a dead-letter table that a human actually looks at, with
  the input and error kept for replay.
- Schedulers only enqueue; they do not do the work themselves. A missed or doubled schedule then becomes a queue
  problem, which you already handle, instead of a lost or duplicated run.
- Save progress as you go (step results, tool outputs) so a crashed worker resumes instead of restarting an expensive
  run from zero.

Options to evaluate against those points, with current pricing and max-duration limits checked on their official pages
at decision time: Cloud Tasks and Cloud Scheduler, SQS with EventBridge Scheduler, Cloudflare Queues and Workflows,
Upstash QStash and Workflow, Inngest, Trigger.dev, and Temporal. No prices are quoted here because none were verified
for this revision.

## Object storage

Files, traces, datasets, and exports belong in object storage, not on a container filesystem and not in the database.

Evaluate S3, Google Cloud Storage, Cloudflare R2, Supabase Storage, and Oracle Object Storage on: storage price,
egress price (often the real cost), request pricing, lifecycle rules for old traces/exports, signed URLs for private
downloads, and region. None of those numbers were verified for this revision, so check them on the official page for
the region you will use. Two rules regardless of vendor: private by default with signed, expiring URLs; and lifecycle
expiry for logs and traces so storage does not grow forever.

## Secrets and identity, per host class

- Never bake keys into a container image, a repo, or a build argument. Images get copied; repos get cloned.
- VPS / Oracle: secrets in a root-only env file or Docker secrets, injected at runtime, with file permissions checked.
  Prefer the cloud's secret manager (for example Oracle Vault) when you need rotation and audit logs — verify its
  current Always Free status first, per the bundle table.
- PaaS (Render, Fly.io, Railway, Koyeb): use the platform's secret / environment settings, marked secret where the
  platform supports it, and never echo environment values into logs or error pages.
- Cloud Run / AWS: use the platform secret manager plus a dedicated workload identity (service account / IAM role)
  with least privilege. Do not run as a broad default identity, and do not hand the agent cloud credentials it does
  not need for its tools.
- Edge (Cloudflare, Vercel): platform secrets, scoped per environment; preview deployments must not share production
  secrets or production data.
- Everywhere: separate keys per environment, a rotation path you have actually used once, and a per-tenant or per-user
  key for your own agent API so one leaked key can be revoked without downtime.

## Observability and budget alerts

Minimum before a public endpoint:

- Structured logs with a run id, kept somewhere that survives the container, with rotation or retention set.
- Error alerting and an uptime check from outside the host.
- Latency and error-rate visibility per route, and token/cost usage per run, so a runaway loop shows up as a number,
  not a bill.
- A billing budget with alerts on the hosting account, and a separate spend cap or alert on the model provider.
  Hosting alerts do not catch model spend, and model caps do not catch egress.
- Alerts go somewhere a human reads. An alert in an unread inbox is decoration.

## India checklist

For a user or audience in India, check these before committing:

- Region: is there an India region, or is Singapore the nearest? Measure latency to the model API as well as to your
  users; the agent talks to both.
- Egress: region-dependent egress can dominate the bill (Fly.io India/Africa outbound is $0.12/GB, verified above).
  Price egress for the region your users are in, not the cheapest region.
- Payment: does the provider accept your card, and does it require a card even for the free tier (Fly.io Free and
  Oracle signup do)? A free tier you cannot sign up for is not free for you.
- Tax: USD list prices are not the final price. Check GST/VAT treatment and whether you get an invoice your accounts
  can use.
- Data residency: if user data must stay in India, that constraint picks the region and may remove free tiers
  entirely. Decide this before choosing, not after.
- Support and recovery: account recovery and abuse-appeal paths matter more when the host is free and the account is
  your only copy.

## Total-cost worked examples

Hosting only; model API cost is always extra. Figures use only the verified claims above, dated 23 Dec 2026. Recheck
before budgeting.

1. Free demo. Oracle A1 within Always Free (2 OCPUs / 12 GB, 200 GB block) or a sleeping free tier (Railway Free $5
  usage, Koyeb free instance), plus a free data tier within its limits (Supabase, Neon, Turso, or Upstash as above).
  Hosting total: $0, inside those allowances. Costs you accept instead: sleep or pause behaviour, capacity and
  reclamation risk on Oracle, and your own time running the box.
2. Always-on personal agent. Railway Hobby at $5/month including $5 of usage, with Turso Free or Upstash Free for
  state: $5/month hosting, plus any usage beyond the included $5, plus egress, plus model API. The Oracle version of
  the same agent is $0 hosting with the operational risks listed above. That trade — money versus running your own box
  — is the real decision.
3. Small production agent. Railway Hobby $5/month (including $5 usage) plus Turso Developer $5.99/month is
  $10.99/month before overage: worker and database usage beyond the included amount, bandwidth/egress, object storage,
  logs, and model API are all extra and must be priced on the day. On Fly.io, add India egress at $0.12/GB to whatever
  Machines and volumes cost. On Render, price web + worker + cron + Postgres + Key Value + bandwidth as one stack; the
  web service alone is not the bill.

If a worked example needs a number this file does not have verified, that is deliberate: get it from the official
page, date it, and only then put it in a budget.

## Backup, disaster recovery, and exit

- Every stateful choice needs three answers: how backups happen, how a restore was tested, and how you export
  everything in an open format.
- Free tiers with expiry or pause behaviour (Render free Postgres, Supabase pause) need scheduled exports to somewhere
  you control.
- Keep the deployment reproducible: image or Compose file, environment variable list (names, not values), DNS, and TLS
  steps written down. Rebuilding on a new host should not depend on memory.
- Name the exit host in advance (Oracle to a paid VPS, Fly.io, or Render; a PaaS to a VPS) and keep data formats
  portable enough that the exit stays cheap.

## Security and abuse gate

Before a public agent endpoint goes live, confirm each of these is either provided by the platform or built into the
app. Do not assume the platform does it:

- Authentication on every route that can spend model money, with per-user or per-tenant keys and revocation.
- Rate limits per key and per IP, plus a global spend cap that stops the agent, not just alerts, when hit.
- Input size limits, output limits, and tool allowlists. The agent's tools are the blast radius.
- Tenant isolation: one user's data, memory, and files unreachable from another user's session.
- WAF / bot controls where the platform offers them, and audit logs for tool calls and admin actions.
- Secrets handling as above; no keys in images, repos, logs, or client-side code.

## CI/CD, previews, rollback, migrations

- Build one immutable image (or platform build) per commit, test it, then promote that same artefact. Rebuilding for
  production tests a different thing than you tested.
- Preview environments get their own secrets and throwaway data, never production keys or a production database copy
  with real user data.
- Rollback is a traffic shift to the previous known-good version, not a rebuild under pressure. Know the exact command
  or button before you need it.
- Database migrations run as a separate, explicit step, backwards compatible where possible, so old and new code can
  both run during a rollout. Back up before a destructive migration, every time.
- On a VPS, the same rules apply with Compose: pull the new image, migrate, restart, health-check, and keep the
  previous image tag ready to restore.

## Tunnels, shared hosting, and self-hosted PaaS

Tunnels (Cloudflare Tunnel, ngrok, and similar) expose a machine you own — often at home — to the internet. That can
be fine for a demo. For anything public: put authentication/access control in front, expose only the one service,
rate-limit it, and remember the limits are your power, your ISP, and your home network's security. A tunnel is not a
production SLA, and an unauthenticated tunnel to an agent with tools is an open door into that machine.

Shared PHP-style hosting is not recommended for agents. Most agent backends need a persistent process, WebSockets,
queues, or controlled outbound calls, and shared hosting restricts exactly those. It is fine for a static site or a
simple form; do not build an agent on it.

Self-hosted PaaS tools run on your own VPS (for example the Oracle box). They are not interchangeable:

- Coolify: a fuller PaaS layer with a web UI, Git-based deploys, and managed databases/services on your server(s).
  More convenience, more moving parts to update and secure; give it real headroom on the box.
- CapRover: a lighter Docker/Swarm-based PaaS with one-click apps. Simpler to run, smaller ecosystem; you still own
  updates, backups, and the underlying server.
- Dokku: a small, Heroku-style layer over Docker on a single host, driven from the command line. Least overhead and
  least UI; good when one box and a few apps is the whole requirement.

Whichever you choose, you own patching, backups, TLS, and the security of the PaaS itself — an exposed admin panel is
a target. Plain Docker Compose is also a valid choice and the easiest to move to another host.

## Discontinued — do not deploy new work there

- Glitch project hosting shut down on 8 July 2025.
- Cyclic shut down in 2024 (announced April, usage turned off May).
- Fauna's hosted service shut down on 30 May 2025, with accounts and data deleted.
- Deno Deploy is shutting down in April 2027 (Cloudflare announcement, 9 Oct 2026); export KV data and move.
- AWS App Runner closed to new customers on 30 Apr 2026; AWS points similar container hosting at ECS Express Mode.
  Price that from current AWS pages if you evaluate it.

These stay in the file only so old guides recommending them are recognised as stale. A platform shutting down is also
the general lesson: keep exports and an exit path for every host, including the ones above that look permanent.

## Sources

Checked 23 Dec 2026. Recheck before relying on any number.

- Oracle Always Free resources:
  https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier_topic-Always_Free_Resources.htm
- Oracle Free Tier / home region:
  https://docs.oracle.com/en-us/iaas/Content/FreeTier/freetier.htm
- Render hosting cost and free Postgres terms:
  https://render.com/articles/how-much-does-cloud-application-hosting-cost-for-small-businesses
- Fly.io pricing: https://docs.fly.io/about/pricing
- Koyeb instances: https://www.koyeb.com/docs/reference/instances
- Koyeb pricing FAQ: https://www.koyeb.com/docs/faqs/pricing
- Railway Free plan: https://docs.railway.com/pricing/free-plan
- Railway pricing: https://railway.com/pricing
- Vercel function limits:
  https://vercel.com/changelog/higher-defaults-and-limits-for-vercel-functions-running-fluid-compute
- Cloudflare Workers pricing: https://developers.cloudflare.com/workers/platform/pricing
- GitHub Actions billing: https://docs.github.com/en/billing/concepts/product-billing/github-actions
- Cloud Run pricing: https://cloud.google.com/run/pricing
- Supabase pricing: https://supabase.com/pricing
- Neon plans: https://neon.com/docs/introduction/plans
- Turso pricing: https://turso.tech/pricing
- Upstash Redis pricing: https://upstash.com/pricing/redis
- AWS Free Tier: https://aws.amazon.com/free/
- Glitch shutdown: https://blog.glitch.com/post/changes-are-coming-to-glitch
- AWS App Runner availability change:
  https://docs.aws.amazon.com/apprunner/latest/dg/apprunner-availability-change.html
- More verified hosts and layers (23 Dec 2026): official pricing/docs pages of Hetzner Cloud
  (hetzner.com/cloud/regular-performance, docs.hetzner.cloud/whats-new), DigitalOcean App Platform,
  Azure Container Apps, Azure Functions, AWS ECS/Fargate, Amazon Lightsail, AWS Lambda, Netlify, Modal,
  Replit Deployments, Northflank, Hugging Face Spaces, Kaggle, Google Colab, Supabase, Convex,
  Trigger.dev, and Inngest. Figures quoted above are only those those pages stated on that date.
