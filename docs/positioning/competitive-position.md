# Competitive position (2026-11)

Status: assessment, 2026-11-06. This adds to `onprem.md` (prior art, from the
agent angle) and `../positioning-survey.md` (the packet thesis) with the angle
both of them under-weighted: **a browser IDE on the compute farm, per task.**
Sources are listed in §8. [V] = checked against a primary source; [S] =
secondary source; [R] = recalled, not re-checked.

## 1. Bottom line

- **Is there an equivalent tool?** No. Every capability below exists somewhere,
  but no product combines them, and none of the pieces fit a single engineer on a
  corporate LSF farm.
- **The killer app is proven.** It runs today on a corporate LSF farm. Click a
  task on a web page and get an LSF job running VS Code in the browser, with the
  task's folder open and agents tracked in it. Setup takes one `pip install` and
  no admin.
- **Why it can't be copied easily.** It is bottom-up (no platform team), it
  treats LSF as first-class, and it is task-centred. Each competitor is missing
  at least two of those three, by design: their deployment model, their market or
  their unit of work.
- **What we're building on top of it** (`../roadmap-v2.md`): hand-offs between
  people and agents, connectors (GitHub first), and one schedule for both.
  The IDE is the way in; the hand-off layer is why people stay.

## 2. What wpk does, layer by layer

| Layer | What the user gets | Status |
|---|---|---|
| **1. Task → farm job → browser IDE** | Click a packet and get an LSF (or Slurm) job running VS Code server. It is proxied through the dashboard over mutual TLS: no ssh tunnels, no Remote-SSH config, no Microsoft relay, no open plaintext port. The job's key never leaves the node. Idle jobs are reaped. Localhost links forward to the node. | **Working** in a corporate LSF environment |
| **2. Task as a durable thing** | The packet: folder or clone, card, journal, status, history, cost. You open the *task*, not a host or a path, and come back to it days later. | Working; the human-centred view is in `../collaboration.md` |
| **3. Agents in the task** | Claude Code and Codex sessions in that IDE are attributed to the task. An autonomous runner submits steps to the same farm. Questions, notes, hand-offs. | Working for the web IDE; hand-off both ways is roadmap M1-M2 |
| **4. Work coming in, and time** | GitHub issues become packets. Triage, planning, the agenda and the daily brief are roadmap M3-M4. | Partial |

Layer 1 alone already replaces a painful status quo. Each layer above it is
something no farm portal offers.

## 3. The status quo it replaces

Today an engineer on an LSF farm who wants VS Code on a compute node usually:

1. `bsub -Is` or submits a placeholder job, then waits and finds the host;
2. sets up Remote-SSH through a jump host and fights the ssh config, or runs
   `code tunnel`, which goes through a Microsoft relay that corporate networks
   often block;
3. re-does this every time the job expires, for every task, with nothing that
   remembers which folder, branch or sim belonged to which piece of work;
4. starts Claude Code by hand, with no record of it afterwards.

HPC centres publish exactly these recipes (Utah CHPC, NIH Biowulf, SWC; scripts
such as `vscode-remote-hpc`), and almost all of them are written for Slurm
[V]. With wpk the whole sequence becomes **one click, per task, repeatable.**

## 4. The landscape

| Tool | Who installs it | LSF | Browser VS Code on a farm node | Task as the unit | Agents | Issues / tracker |
|---|---|---|---|---|---|---|
| **wpk** | **One user, `pip`, no root** | **First-class, in use** | **Yes, mTLS-proxied** | **Yes (packet)** | Sessions tracked; runner on the farm | GitHub (more planned) |
| Open OnDemand | HPC admins, root | Adapter "not actively maintained" [V] | Yes (code-server apps) [V] | No (sessions; Project Manager is for batch jobs) [V] | None | None |
| Posit Workbench | Admins, commercial | **No**: Launcher has Local, Kubernetes, Slurm only [V] | Yes (Slurm/k8s) [V] | No | Agent Activity page: Claude Code/Codex sessions and cost (Preview 2026.10) [V] | None |
| JupyterHub + batchspawner | Admins | LsfSpawner "appears to be incomplete" [V] | Via vscode-proxy [V] | No (one server per user) | None | None |
| Coder (Agents/Tasks) | Platform team (binary or k8s, Terraform templates) | No template [V] | Yes, on VMs or k8s | Yes (workspace per template/chat) | **Strong**, self-hosted [V] | GitHub Action → task [V]; native inbox still an open issue [V] |
| Codespaces, Che, Cloud Workstations, Daytona | Cloud or k8s | No | Cloud VMs or k8s only | Per repo or workspace | Copilot etc. | GitHub, Jira (Copilot) [S] |
| Ona (ex-Gitpod) | Gone: acquired by OpenAI, cloud shut down Oct 2026 [S] | n/a | n/a | n/a | n/a | n/a |
| IBM LSF Application Center | Admins, licensed | Native | No VS Code app found; job forms, VNC/DCV [V/R] | Job or flow | None | None |
| Altair Access / HPCWorks (Siemens) | Admins, licensed | Yes [R] | No (desktops; Jupyter added 2026) [V] | Job | "AI-assisted" scheduling, no coding agents [V] | None |
| AWS RES | Admins, AWS only; support ends Sep 2027 [S] | No | DCV desktops on Slurm, not a browser IDE | Desktop | None | None |
| Synopsys Cloud, Cadence OnCloud | Vendor | Their own | EDA in the browser or desktop, not VS Code [S] | Project | Separate agent products | None |
| EDA agents: AgentEngineer, ChipStack, Fuse/Questa One, ChipAgents | Vendor, on-prem options | Not stated | No (ChipAgents is a VS Code *extension*) [S] | Agent run | Core product | Not stated |
| Cursor self-hosted agents | Cursor cloud control plane, your workers | No (k8s, Coder, Daytona, Modal) [S] | No | Agent run | Core | Linear, GitHub [R] |
| DIY (`code tunnel`, Remote-SSH, scripts) | The user | By hand | Yes, but by hand each time | No | By hand | No |

Gaps worth noting:

- **LSF is neglected everywhere except IBM and Altair, who don't offer a browser
  IDE.** OOD's adapter is unmaintained, Posit dropped LSF, batchspawner's is
  incomplete. Yet LSF is still the dominant scheduler on semiconductor farms [R].
- **No tool links an issue tracker to an on-demand dev session on an HPC farm** [V,
  by absence]. Coder does issue → workspace, but only on VMs or k8s.
- **Every serious alternative needs someone other than the user to install it.**
  In a large company, that means a ticket, a budget and months of waiting.

## 5. The closest threats

| Threat | Why it matters | How likely | What keeps us ahead |
|---|---|---|---|
| **Site IT runs Open OnDemand with a working LSF code-server app** | Takes away layer 1 at that site | Medium at universities and labs; low at chip companies (LSF adapter, root install, a web portal team) | Layers 2-4. wpk could even launch *into* OOD where it exists. |
| **Coder adds a batch-scheduler provisioner** (or the community ships an LSF/Slurm Terraform template) | Coder already has the agents and the issue → task flow | Low-medium; their market is k8s platform teams | Bottom-up install; the packet as a durable record owned by the user rather than a DB; hand-offs between people and agents rather than chat sessions |
| **Posit Workbench extends Agent Activity and adds LSF back** | Commercial, admin-run, with agent tracking | Low for EDA; Posit's market is data science | Price, install model, task layer, EDA fit |
| **EDA vendors bundle agents with their own cloud or IDE** | Engineers may get "the agent" from Synopsys, Cadence or Siemens | Likely, but these are agents, not workspaces | Treat them as payloads: an EDA agent can be a worker in a packet. Siemens' gateway already "works with the coding agent you already use" [V]. |
| **Claude Code grows a project or task layer** (Agent View, Projects, scheduled tasks) | Takes some of layer 3 | High, for the session list | Farm execution, the browser IDE on the node, hand-offs, connectors, planning. Integrate through hooks and MCP rather than competing. |

## 6. What we lack (honestly)

| Gap | Who has it | Matters for | Proposed response |
|---|---|---|---|
| **GUI apps on the node** (waveform viewers: Verdi, SimVision; any X11 tool) | OOD (VNC), Altair, LSF AC, RES (DCV) | DV engineers daily | **Built since (2026-11-07):** an on-demand desktop tab in the IDE's own job (`../desktop.md`). That doc still lists the live check on the LSF farm with Verdi as left to do. |
| **Jira** | Coder (planned), Copilot | Most corporate silicon teams | The connector order in `../roadmap-v2.md` D4. Possibly earlier than "on demand". |
| Multi-user: SSO, RBAC, audit, quotas | Coder Premium, Posit, OOD | Team rollout, not single users | M6. Not needed for bottom-up adoption; needed for a team to adopt it officially. |
| Reproducible environments (devcontainer, modules, templates) | Coder, Codespaces, Che | Onboarding to a repo | Starters plus `ivpm`/modules per packet. A "starter = environment" story is cheap. |
| Other backends (PBS, k8s) | OOD, Altair, Posit | Reach beyond LSF and Slurm | Only on demand. |
| Institutional trust (vendor support, security review) | IBM, Altair, Posit, OOD | Getting approved by IT | §7.3: security posture as a selling point; self-hosted, no outbound relay. |
| Maturity, docs, packaging | Everyone | Outside users | Gap-closers in `../roadmap-v2.md` §5. |

## 7. Explaining why we're doing this

### 7.1 One line

> Click a task, get VS Code on the compute farm in your browser, with the task's
> history and its agents right there. No tickets, no tunnels.

### 7.2 Thirty seconds

> On an LSF farm, getting VS Code onto a compute node means a placeholder job,
> ssh config and tunnels, every time, and nothing remembers which job was for
> which piece of work. work-packet turns each piece of work into a *packet*, and
> one click gives you an LSF job with VS Code in your browser, opened on that
> packet. Agents like Claude Code work inside it, and their sessions are recorded
> against the task. You can also hand the task to an agent that runs on the farm
> while you're away, and pick it back up in the morning. It's a `pip install`;
> nobody has to approve a platform.

### 7.3 By audience

- **Colleague (engineer):** "No more `bsub -Is` and Remote-SSH dance. Click and
  you're in VS Code on a farm node, in the right folder, from any browser,
  including a laptop at home on VPN. Close the tab and come back tomorrow: same
  task, same history."
- **Manager:** "Work that moves between people, agents and long sims stays in
  one record: who did what, what's waiting on whom, what it cost. Agents work
  overnight on the farm we already pay for."
- **IT and security:** "Runs as the user, on existing LSF, with no root. No
  outbound relays (unlike `code tunnel`). The IDE traffic is mutual TLS between
  the user's dashboard and their job, with the job's key never leaving the node.
  Nothing is stored outside the user's own files. Agent sessions are recorded
  per task."
- **Open-source / HPC community:** "A per-user, task-centred alternative to an
  HPC portal, LSF-first, with agents as first-class workers."

### 7.4 Why this exists, for the record

It started as "agents as processes": durable packets that an agent works on step
by step. Day-to-day use showed that the hard, unsolved part is not running
agents. Vendors do that well. It is (a) getting a good workspace on the farm
for each task without friction, and (b) keeping the work coherent as it moves
between you, your interactive agents, unattended agents and long batch jobs.
Nobody does either for an LSF shop, and nobody does both anywhere.

## 8. Implications for the roadmap

1. **Lead with the IDE.** In `../roadmap-v2.md` §1, layer 1 should be named as the
   way in, ahead of the three pillars. In `../collaboration.md` W1, "Open in VS
   Code (web, on the farm)" should be the first button. It already is the
   default in practice.
2. **Protect layer 1's quality.** IDE job start time, reconnecting after the job
   expires ("resume this task in a new job"), and the queue wait shown while the
   job pends are the things a colleague judges on the first day. They belong in
   M1-M2's gap budget.
3. **Finish proving the desktop** (built 2026-11-07, `../desktop.md`) with real
   EDA tools on the LSF farm. It was the biggest gap for DV engineers.
4. **Move Jira earlier** if the first outside users are in silicon companies.
5. **Packaging for a colleague** (`pipx install`, `wpk setup` reaching a working
   farm IDE in under 10 minutes) is the adoption path. It's what makes "no
   platform team" true for someone who isn't the author.
6. **Watch:** Coder plus an HPC provisioner; OOD's LSF adapter; Posit's agent
   features; EDA agents' IDE integrations.

## 9. Sources

- Open OnDemand LSF adapter warning: https://osc.github.io/ood-documentation/latest/installation/resource-manager/lsf.html
- OOD Project Manager: https://osc.github.io/ood-documentation/latest/tutorials/tutorials-project-manager.html
- OOD code-server apps: https://github.com/OSC/bc_osc_codeserver
- Posit Launcher plugins: https://docs.posit.co/ide/server-pro/admin/job_launcher/configuration.html
- Posit Agent Activity (2026.10): https://posit.co/blog/govern-ai-assistants-rstudio-and-positron-posit-workbench-202610
- batchspawner spawners: https://github.com/jupyterhub/batchspawner/blob/main/SPAWNERS.md
- Coder Agents: https://coder.com/docs/ai-coder/agents/ ; create-task-action: https://github.com/coder/create-task-action ; inbox issue: https://github.com/coder/coder/issues/19237
- IBM LSF Application Center: https://www.ibm.com/docs/en/slac/10.2.0?topic=services-introduction-spectrum-lsf-application-center-web
- Altair HPCWorks 2026: https://news.siemens.com/en-us/altair-hpcworks-2026/
- Siemens Questa One Agentic Toolkit: https://www.siemens.com/en-us/products/ic/questa-one/agentic-toolkit/
- Cursor self-hosted agents: https://cursor.com/changelog/03-25-26
- HPC VS Code recipes: https://www.chpc.utah.edu/documentation/software/vscode.php ; https://hpc.nih.gov/apps/vscode.html ; https://github.com/gmertes/vscode-remote-hpc
- NERSC coding-agent guidance: https://docs.nersc.gov/development/coding-agents/
- Ona/OpenAI [S]: https://bex.co/blog/2026/07/28/ona-openai-acquisition-self-hosted-agent-infra
- Copilot coding agent for Jira [S]: https://github.blog/changelog/2026-03-05-github-copilot-coding-agent-for-jira-is-now-in-public-preview/
- AWS RES [S]: https://aws.amazon.com/blogs/hpc/on-demand-visual-login-nodes-using-res-with-aws-parallel-computing-service/
