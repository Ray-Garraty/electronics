Workflow Specification: AI-Agent-Driven PCB Prototyping Pipeline
Document type: Agent-operable specification
Target reader: LLM-based terminal agent (e.g., DeepSeek via MCP) + human operator
Domain: Analog/mixed-signal PCB design → CNC-milled single-sided prototype
Reference project: pH/ORP electrode signal conditioning module (bipolar ±1000 mV, 0.1 mV resolution)

1. Purpose and Scope
This specification defines an end-to-end, closed-loop workflow that converts a natural-language technical specification (TS) into a milled and assembled PCB prototype. The workflow is executed by an AI agent orchestrated from the terminal, with a human operator providing strategic constraints and final approvals at defined checkpoints.

The agent MUST follow this specification as a state machine. Each stage produces artifacts and a verification verdict. A stage transition is permitted only after its verification gate returns PASS.

2. Roles and Responsibilities
Role	Actor	Responsibilities
Author	Human	Writes TS in Markdown. Approves architectural invariants, BOM, and final Gerbers/G-code. Provides tool inventory (drills, mills).
Orchestrator	AI Agent	Parses TS, derives invariants, plans task decomposition, routes work to specialized sub-agents/tools, tracks stage state, enforces verification gates.
Schematic Agent	AI Agent (sub-role)	Proposes component candidates, draws schematic, runs ERC + SPICE.
Layout Agent	AI Agent (sub-role)	Drives placement/routing, runs DRC, enforces layout invariants (guard ring, star ground).
CAM Agent	AI Agent (sub-role)	Generates millproject, produces NC files via pcb2gcode, validates G-code.
Verifier	Deterministic tools + AI	Runs ERC/DRC/simulation/G-code parsing. Returns structured PASS/FAIL with error report.
Rule: The Orchestrator MUST NOT skip a verification gate or approve its own output where a deterministic checker is available.

3. Pipeline Stages (State Machine)
Each stage is defined by: Inputs → Actions → Artifacts → Verification Gate → On-Fail behavior.

Stage 0 — Intake
Input: spec/ts.md (technical specification, Markdown).

Actions: Parse TS; extract functional blocks, electrical parameters, environmental constraints, and any pre-stated invariants.

Artifact: spec/parsed.json (structured requirement set).

Gate: All numeric parameters must be machine-readable. Ambiguities → ask operator (no silent assumptions).

Stage 1 — Architectural Invariants
Input: spec/parsed.json.

Actions: Propose a numbered list of immutable architectural invariants (e.g., differential ADC mode, buffered virtual ground, star ground, guard ring). Each invariant must cite the TS clause it derives from.

Artifact: spec/invariants.md.

Gate: Human approval required before proceeding. Agent must present invariants as a checklist.

Stage 2 — Component Selection (RU-available)
Input: spec/invariants.md.

Actions: For each functional block, propose ≥2 component options with: part number, key parameters (from datasheet), RU vendor + SKU + price + stock (chipdip.ru, ozon.ru, aliexpress.ru), and a rationale tied to an invariant.

Artifact: bom/candidates.csv, bom/selected.csv.

Gate: Every selected component must satisfy all applicable invariants. Missing stock → flag alternative. Human approval required.

Stage 3 — Schematic Capture
Input: bom/selected.csv, spec/invariants.md.

Actions: Generate KiCad schematic (.kicad_sch) programmatically or via MCP tools. Export SVG for human review. Export netlist for simulation and layout.

Artifacts: design/schematic.kicad_sch, design/schematic.svg, design/netlist.net.

Gate (ERC): kicad-cli sch erc must return zero errors and zero critical warnings. Non-critical warnings must be justified in design/erc_report.md.

Stage 4 — Simulation Verification
Input: design/netlist.net, SPICE models for selected parts.

Actions: Run ngspice via KiCad: DC operating point, AC sweep, transient. Verify: quiescent output = 1.25 V ± tolerance; ±1000 mV input stays within ADC range; noise estimate within budget.

Artifacts: sim/dc.log, sim/ac.log, sim/tran.log, sim/verdict.md.

Gate: All target metrics within spec. On fail: return to Stage 3 with a diff report (e.g., "swap op-amp, adjust bias divider, re-run").

Stage 5 — PCB Layout
Input: design/schematic.kicad_sch, spec/invariants.md.

Actions: Place components honoring signal-chain adjacency. Route (manual, or Freerouting via --mcp). Enforce: guard ring, star-ground single tie point, separation of analog/digital polygons, shielding footprint.

Artifacts: design/board.kicad_pcb, design/board_top.svg, design/board_bottom.svg.

Gate (DRC): kicad-cli pcb drc returns zero errors. Guard-ring and star-ground invariants checked by a layout linter script. Human visual approval.

Stage 6 — Manufacturing Data Export
Input: design/board.kicad_pcb.

Actions: Export Gerbers (copper, mask, silk, outline) and Excellon drill file. Generate BOM for assembly.

Artifacts: fabrication/gerbers/*.gbr, fabrication/drill/*.drl, fabrication/bom_assembly.csv, fabrication/gerber_manifest.json.

Gate: Gerber/drill file set is complete and matches board outline; no orphan layers.

Stage 7 — Tool Inventory Ingestion
Input: Operator-provided tools/inventory.yaml.

Schema:

mills:
  - id: vbit_60_0.1
    type: V-bit
    angle_deg: 60
    tip_mm: 0.1
    effective_diameter_mm: 0.2   # at target depth
    use: isolation
  - id: corn_0.8
    type: endmill
    diameter_mm: 0.8
    use: outline
drills:
  - diameter_mm: 0.8
  - diameter_mm: 1.0

Artifact: Validated tools/inventory.json.

Gate: Every mill/drill referenced in the CAM plan exists in inventory.

Stage 8 — CAM and G-Code Generation
Input: Gerbers + drill, tools/inventory.json, cam/millproject.template.

Actions: Generate millproject parameterized by inventory. Produce isolation, drill, and outline G-code via pcb2gcode (with --nog81 for GRBL compatibility). Run a G-code linter/parser to verify no unsupported codes, no Z excursions, safe retracts present.

Artifacts: gcode/isolation.nc, gcode/drill.nc, gcode/outline.nc, gcode/cam_report.md.

Gate: Parser returns zero errors; bounding box within stock; feed/plunge/depth within cam/limits.yaml.

Stage 9 — Fabrication Handoff (Human)
Input: NC files.

Actions: Agent produces a runbook (gcode/runbook.md) with: file order, tool changes, height-map procedure, zeroing instructions, and rollback steps. Operator sends files via Universal GCode Sender.

Artifact: gcode/runbook.md.

Gate: Operator confirms successful mill + assembly. Post-mortem notes stored in logs/ for the next iteration.

4. Repository Structure
The agent MUST create the following layout on initialization:

project-root/
├── AGENTS.md                     # This spec, abbreviated
├── README.md
├── spec/
│   ├── ts.md                     # Operator-written technical spec
│   ├── parsed.json
│   ├── invariants.md
│   └── decisions.md              # Log of human approvals
├── bom/
│   ├── candidates.csv
│   ├── selected.csv
│   └── sourcing_notes.md
├── design/
│   ├── schematic.kicad_sch
│   ├── board.kicad_pcb
│   ├── netlist.net
│   ├── *.svg
│   └── reports/
│       ├── erc_report.md
│       └── drc_report.md
├── sim/
│   ├── models/                   # SPICE .lib/.cir files
│   ├── *.log
│   └── verdict.md
├── fabrication/
│   ├── gerbers/
│   ├── drill/
│   ├── bom_assembly.csv
│   └── gerber_manifest.json
├── tools/
│   ├── inventory.yaml            # Operator input
│   └── inventory.json            # Validated
├── cam/
│   ├── millproject.template
│   ├── limits.yaml
│   └── pcb2gcode.mk
├── gcode/
│   ├── isolation.nc
│   ├── drill.nc
│   ├── outline.nc
│   └── runbook.md
├── scripts/                      # Agent-authored automation
│   ├── verify_erc.sh
│   ├── verify_drc.sh
│   ├── run_spice.sh
│   ├── export_gerbers.sh
│   ├── gen_gcode.sh
│   └── lint_gcode.py
├── logs/
│   └── <stage>_<timestamp>.log
└── .env.example                  # MCP endpoints, paths

Naming rules: lowercase, snake_case, no spaces. Timestamped logs use ISO-8601.

5. Toolchain and Dependencies
The agent MUST verify each dependency is present, installable, and version-compatible before proceeding. Preferred package managers: apt (system), pipx/pip (Python), cargo (if needed), npm (only for MCP bridges).

Layer	Tool	Min version	Install / Verify
EDA	KiCad	9.0	kicad-cli --version
EDA bridge	kicad-mcp-pro or dsh-kicad	latest	pipx install … / MCP config
Simulation	ngspice (KiCad-bundled)	40+	invoked via kicad-cli or ngspice
Auto-router	Freerouting	1.9+	Java jar / via MCP
CAM	pcb2gcode	latest	apt/build from source; pcb2gcode --version
G-code send	Universal GCode Sender	2.x	operator-side
Slicer-alt (fallback)	FlatCAM (legacy)	—	optional
Language	Python	≥ 3.11	python3 --version
Lang	Java (for Freerouting)	≥ 17	java -version
CLI util	jq, yq, git, make	—	which
Agent obligation: Before Stage 3, run scripts/check_deps.sh (agent-authored) that prints a DEPENDENCY_MATRIX.md with each tool, version, path, and status (OK/MISSING/VERSION_MISMATCH). Block progression on any MISSING critical dependency (KiCad, pcb2gcode, Python).

6. Configuration Contracts
6.1 cam/limits.yaml — safety envelope for CNC3020
The agent MUST treat these as hard bounds. Any generated G-code exceeding them fails Stage 8.

machine: CNC3020 / GRBL 1.1 / ATmega328P
units: mm
max_feed_xy: 400
max_feed_z: 200
safe_z: 2.0
z_change: 50.0
max_z_work: -0.15       # copper isolation depth limit
max_z_cut: -1.9         # outline depth limit (board thickness dependent)
max_spindle_rpm: 12000
require_nog81: true
require_height_map: true

6.2 cam/millproject.template
A template with {{MILL_DIAMETER}}, {{DRILL_DIAMETER}}, {{Z_WORK}} placeholders. The CAM agent MUST render it from tools/inventory.json + cam/limits.yaml, never hand-edit the output.

6.3 AGENTS.md (root)
A one-page summary the agent loads at startup:

Repo layout pointer

List of verification gates

Command entry points (make erc, make drc, make sim, make gerbers, make gcode)

Rule: "Do not proceed past a gate on FAIL. Do not modify spec/invariants.md without human approval."

7. Verification Gates (Hard Rules)
Gate	Tool	Pass criterion	On FAIL
G1 (Invariants)	Human	Checklist signed	Revise proposals
G2 (BOM)	Human + stock check	All parts RU-available, invariants satisfied	Revise
G3 (ERC)	kicad-cli sch erc	0 errors, 0 critical	Fix schematic
G4 (Simulation)	ngspice	Metrics in spec	Revise schematic (loop to G3)
G5 (DRC)	kicad-cli pcb drc + linter	0 errors, invariants verified	Re-route
G6 (Gerbers)	manifest check	Complete set, outline consistent	Re-export
G7 (Tools)	schema validation	All referenced tools present	Request from operator
G8 (G-code)	lint_gcode.py	0 errors, within limits.yaml	Regenerate
G9 (Fabrication)	Human	Physical board confirmed	Post-mortem
The agent MUST log each gate outcome to logs/gate_<id>_<timestamp>.json with: verdict, evidence path, timestamp, agent reasoning (≤200 words).

8. Failure and Rollback Policy
Single-stage failures (G3, G4, G5, G8): loop to the previous stage, with a diff report describing the hypothesis and the change attempted. Max 3 attempts per stage before escalating to the operator.

Cross-stage failures (e.g., simulation reveals topology is impossible): escalate to operator with a written proposal to revise spec/invariants.md.

Never silently downgrade a gate. If a gate is temporarily unavailable (e.g., no SPICE model), the agent MUST mark it SKIPPED_WITH_RISK and require explicit human override.

All decisions recorded in spec/decisions.md with date, actor, and rationale.

9. Invariant Enforcement in Layout (Reference Project)
For the pH/ORP module, the following layout invariants from the TS must be checked programmatically or by explicit human inspection, and logged in design/reports/drc_report.md:

Differential ADC input (AIN0/AIN1) — verified in netlist.

Virtual ground tied to BNC shield, not to GND — verified in netlist.

REF3025 output buffered by op-amp — verified in netlist.

No components on the high-Z input node except R4 — enforced by a netlist linter.

Guard ring present around the high-Z node — verified by a Pcbnew geometry script or human inspection of the SVG.

Star ground single tie point under ADS1115 — verified by copper-zone connectivity check.

PGA gain programmed in firmware — passed to firmware repo as firmware/ads1115_init.c (stub).

10. Initialization Checklist (Agent startup)
The agent, upon receiving this document, MUST:

Create the repository tree (§4).

Write AGENTS.md and README.md.

Run dependency detection → DEPENDENCY_MATRIX.md; install missing items (prefer pipx/apt/prebuilt) or produce a manual install runbook if admin rights are absent.

Create scripts/check_deps.sh, scripts/verify_erc.sh, scripts/verify_drc.sh, scripts/run_spice.sh, scripts/export_gerbers.sh, scripts/gen_gcode.sh, scripts/lint_gcode.py (stubs are acceptable; they must be executable and print TODO where implementation awaits).

Create cam/limits.yaml and cam/millproject.template from §6.

Create tools/inventory.yaml.example as an operator template.

Emit a status report (logs/init_report.md) listing: tree created, deps found/missing, next required human action (Stage 0: drop spec/ts.md).

11. Acceptance Criteria for This Specification
The workflow is considered correctly implemented when, given a valid spec/ts.md and a populated tools/inventory.yaml, the agent can:

Produce spec/invariants.md and obtain approval.

Produce a BOM with RU-sourcing evidence.

Produce a schematic passing ERC and simulation.

Produce a board passing DRC with invariants checked.

Produce Gerbers and G-code passing the linter within limits.yaml.

Produce a gcode/runbook.md that a human can follow without further explanation.

Failure to satisfy any of these is a defect in the implementation, not in this specification — and must be reported to the operator before retrying.

End of specification. The agent should treat §10 as its first executable instruction set.