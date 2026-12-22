# Could something replace work-packet? Watch list

Status: scan, 2026-12-22. Updates `competitive-position.md` (2026-11-06); read that for the farm-IDE landscape.
[V] = I read the source or queried it directly; [A] = a sub-agent read the page; [S] = search summary only.

## 1. Verdict

**No replacement found.** Nothing found combines (a) a durable unit of work, (b) turns between people and agents, and
(c) steps and IDEs on an LSF or Slurm farm. Several products do one or two of these well. This is an absence of evidence:
internal tools at chip companies are invisible to this search, and vendor scheduler support may be documented privately.

The risk is less one replacement than **a bundle**: Claude Code or Codex on site-run runners, a task board, and an EDA vendor's
agents, joined by a site's own scripts.

## 2. Who covers what

| | Durable work unit | Human and agent turns | Farm (LSF/Slurm) | Overall |
|---|---|---|---|---|
| Claude Code self-hosted environments, Projects | Partial: threads, project memory | Yes, by conversation | Not mentioned; a `spawn-runner` hook could submit a job | **Watch closely** |
| Synopsys Autopilot / AgentEngineer | "Persistent memory", undefined | Approval checkpoints reported | Not stated | **Watch closely** |
| Cadence AgentStack / ChipStack | Reusable customer "mental model" | Not established | Not found | **Watch closely** |
| Paperclip | Yes: DB issue plus durable worktree | Yes: reviews, approvals, reassignment | No Slurm in its code; no batch support in docs read | Watch |
| Siemens Fuse / Questa One toolkit | Audit trails | "Minimal manual check-ins" | Not stated | Watch; likely a *partner* |
| ChipAgents IC-star | Design ontology, run trail | Engineers review results | Not stated | Watch |
| HPC Hub | Folder shortcuts only | No | **Slurm**: node, VS Code, Claude, Codex | Watch (IDE layer) |
| Coder | Workspace per task | Yes | No Slurm in its code | Watch (unchanged) |
| amux, Mission Control, agentboards | DB cards | Partial | None | Ignore unless one gains a farm backend |
| RASER, HPCPort, ASCEND, hpc-agent-kit | Partial or none | Little | Slurm only | Borrow ideas |

## 3. The ones that matter

### Claude Code self-hosted environments: the biggest change since November
- Public beta on Team and Enterprise, off by default. Runners sit inside the customer's network, outbound HTTPS only,
  on Linux or macOS; root is not required [A].
- A `spawn-runner` hook starts a runner per queued session (documented for a Kubernetes Job, EC2, Nomad) [A].
  **A site could probably point it at `bsub`.** That is my inference; the pages read never mention LSF, Slurm or HPC.
- Why it is not a replacement today: a session that resumes on a fresh runner loses unpushed work, the docs advise a fresh disk
  per runner, and transcripts are stored by Anthropic [A]. Long simulations, large untracked results and strict IP rules fit badly.
- **It could also be a wpk backend.** wpk owns the folder and the farm slot; the runner supplies the session.

### EDA vendors: they own the tools and the budget
- **Synopsys** announced Autopilot on 2026-09-28, with availability planned for the end of 2026: cloud or on-prem, air-gapped,
  with customer and third-party agents [A]. This is the nearest dated event.
- **Cadence** ChipStack runs in the cloud, hybrid or on-premises [S]. Cadence's own site refused automated reading, so its
  "autonomous virtual engineer" is unchecked. **Worth ten minutes in a browser.**
- **Siemens** says its toolkit works with "any LLM, any coding agent" [A], and press reports name Claude Code [S]. That makes
  it something to run *inside* a packet.
- Each has a reason to stay centred on its own tools. Work that crosses vendors, open-source tools and people is wpk's ground.

### Paperclip: the closest on the task side
- 123.7k stars, MIT, released 2026-12-22 [V]. Issues with blockers, a wakeup queue, routines, budgets, review stages, and execution
  workspaces that last until archived [A].
- Its `process` adapter runs a command on Paperclip's own host and ends when the command exits, so a plain `sbatch` would count
  as finished once queued [A; the consequence is inference].
- A Slurm or LSF adapter from its community would make it the strongest general competitor.

### HPC Hub: the closest on the IDE side
- Created 2026-10-13, 23 stars, active, MIT [V]. A desktop and Android app: pick a node size, then open VS Code, Claude or Codex
  on it; no install by cluster admins is described [V].
- Slurm only, no LSF, and no task record. It does show that "one click to VS Code on a node" can be copied quickly.

### IBM's LSF MCP server: a building block
- `IBMSpectrumComputing/lsf-mcp-server`, Apache-2.0, 5 stars, last push 2026-10-24 [V]. Agents can submit, query and kill jobs.
- It needs LSF's REST API server and a username and password [V]. It lowers the cost of a home-grown LSF agent setup.

## 4. What this says about our position

- **"Runs on the farm" is a head start, not a moat.** Slurm is filling up with small tools. LSF is still nearly empty.
- **LSF works in production, through a custom backend.** The owner confirmed on 2026-12-22 that a custom LSF backend runs in a
  corporate environment. The generic `lsf` backend in this repo is tested only against a fake, so a new LSF site cannot yet
  rely on it out of the box. `../lsf-backend-plan.md` covers closing that.
- **The durable part is the combination**: a folder that outlives the session, the job, the vendor and the person.

### What is unique, and for whom (2026-12-22)

**No single feature is unique; the way they join up is.** The owner's phrasing: "all the little things that add up".

| Piece | Who else has it |
|---|---|
| Browser VS Code on a farm node | Open OnDemand; Coder on VMs and Kubernetes |
| Browser desktop for X11 tools, on LSF | Open OnDemand (Mount Sinai's Minerva cluster offers one through LSF); EF Portal lists LSF and DCV desktops |
| Agents on a farm node | HPC Hub (Slurm); agents used inside Open OnDemand's VS Code |
| Editor, terminals, agents and X11 windows in **one job**, display started on demand | not found elsewhere |
| All of that attached to a durable task that people and agents take turns on | not found elsewhere |
| Installed by one user, no root | HPC Hub, partly; not the portals |

So avoid claiming "the only browser IDE (or X11) on a farm": a reader who knows Open OnDemand will object.

**Fit.** The more of these a piece of work has, the stronger the case: a shared farm, jobs of hours or days, GUI tools,
licences, large results that do not belong in git, several people. Pure-software work often has none of them; a repo, CI
and pull requests already carry its state, and Coder, Claude Code Projects and Paperclip compete there. work-packet
handles such work (its own development, the covsight packages), but that is a convenience, not the market.

**Consequence:** judge features by whether they help work that crosses the farm, GUI tools and people. Parity with
general coding-agent boards is not a goal.

## 5. Watch triggers

| Check | Alarm |
|---|---|
| Claude Code self-hosted docs | Slurm or LSF recipe; workspace kept between sessions; Projects on self-hosted runners |
| Synopsys Autopilot GA | Named LSF support, plus a job or work record engineers can pick up |
| Cadence AgentStack | Work items shared by people and agents; customers' own agents |
| Paperclip releases | Batch or asynchronous job adapter |
| HPC Hub | LSF support, or a task record |
| Coder | A batch-scheduler provisioner |

Suggested rhythm: quarterly, next in March 2027; sooner if Autopilot ships.

## 6. Sources

- https://code.claude.com/docs/en/self-hosted-environments.md and its quickstart, reference and deploy pages;
  https://code.claude.com/docs/en/claude-projects.md
- https://news.synopsys.com/2026-09-28-Synopsys-Powers-Autonomous-Engineering-with-a-Broad-Portfolio-of-Long-Horizon-Agents-and-Autopilot-Platform ;
  https://www.synopsys.com/ai/agentic-ai.html
- https://siliconangle.com/2026/02/10/cadence-announces-chipstack-super-agent-system-chip-design-verification/
- https://www.siemens.com/en-us/products/ic/questa-one/agentic-toolkit/ ; https://www.siemens.com/en-us/products/fuse-eda-ai-system/agent/
- https://chipagents.ai/ic-star ; https://chipagents.ai/trust-center
- https://github.com/paperclipai/paperclip ; https://docs.paperclip.ing/guides/projects-workflow/workspaces/ ;
  https://docs.paperclip.ing/reference/adapters/process/
- https://labs.icahn.mssm.edu/minervalab/documentation/open-ondemand/ ; https://www.ni-sp.com/products/ef-hpc-portal/
- https://github.com/bavanDA/hpc-hub ; https://github.com/IBMSpectrumComputing/lsf-mcp-server
- https://arxiv.org/abs/2609.03598 (RASER) ; https://github.com/yckbz/HPCPort ; https://arxiv.org/abs/2609.32868 (ASCEND) ;
  https://github.com/playeriv65/hpc-agent-kit
- https://github.com/mixpeek/amux ; https://github.com/builderz-labs/mission-control
