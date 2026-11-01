# Team Contributions & Responsibility Breakdown



This document summarizes the file ownership, commit history, and architectural contributions for the MobileForce Rule Copilot project, derived directly from the repository's Git history and `TEAM_WORKFLOW.txt`.



---



## 1. Responsibility Split & File Ownership



| Teammate | Assigned Branch | Owned Files | Core Responsibilities |

|:---|:---|:---|:---|

| **Member A**<br>`Adarsh Anand (@AdarshanandIITBHU)` | `feat/member-a-engine` | `copilot/__main__.py`<br>`copilot/orchestrator.py`<br>`copilot/self_test.py`<br>`docs/user_guide.md`<br>`docs/developer_guide.md` | Engine and runtime integration, synthetic quote generator for simulator checks, pipeline orchestration, CLI runner, and end-user guides. |

| **Member B**<br>`Kushagra Baiswar (@kushagra-baiswar)` | `feat/member-b-prompts` | `copilot/triage.py`<br>`copilot/rule_gen.py`<br>`tests/test_triage_b.py`<br>`tests/test_rule_gen_b.py`<br>`docs/design_document.md`<br>`docs/contributions.md` | Semantic classification and triage routing, MFEL rule drafting and repair loop, entity resolution, prompt design, score diagnostics, and design documentation. |

| **Shared**<br>(Joint) | Coordinated on `main` | `copilot/contracts.py`<br>`copilot/llm.py`<br>`copilot/context_builder.py` | Data contracts connecting modules (`TriageDecision`, `RuleDraft`), unified LLM client interface, and catalog/template prompt context builder. |



---



## 2. Commit and Implementation Summary



### Member A (`Adarsh Anand (@AdarshanandIITBHU)`)

* **Initial Package & Architecture Setup:** Authored the repository foundation (`c836a87`), establishing the directory structure, package scaffolding, and baseline configuration.

* **Team Governance:** Established the 48-hour team parallel workflow guide (`45e223a`) defining branch boundaries, interface signatures, and non-overlapping responsibilities.

* **Engine & CLI Pipeline:** Responsible for the pipeline CLI entrypoint (`copilot/__main__.py`), orchestrator loops, synthetic boundary quote generation (`copilot/self_test.py`), and documentation guides.



> **3-Line Summary:**

> 1. Initialized the project repository, package architecture, requirements, and collaborative git workflow guidelines.

> 2. Owned the orchestrator pipeline, boundary quote synthesis, and in-process simulator execution loop.

> 3. Authored end-user operational documentation and developer onboarding guides.



---



### Member B (`Kushagra Baiswar (@kushagra-baiswar)`)

* **Triage & Clarification Router (`copilot/triage.py`):** Built the semantic classification router separating `rules`, `unsupported`, and `already_covered` outcomes, extracting template rule names, and implementing clarification guards that achieved 100% triage accuracy on the development set.

* **Rule Generation & Deterministic Hard Fixes (`copilot/rule_gen.py`):** Developed LLM prompting for CPQ rule generation, root-level JSON unpacking, MFEL syntax normalization (`AND`/`OR` $\to$ `&&`/`||`), canonical actionType mapping, catalog code resolution (`_resolve_product_code`), and pricing stage bindings.

* **Validation & Testing:** Implemented automated test suites (`test_triage_b.py`, `test_rule_gen_b.py` with 17 passing unit tests), executed evaluation benchmarks against `rulesim score`, and authored the formal Design Document (`docs/design_document.md`).



> **3-Line Summary:**

> 1. Implemented the triage and clarification engine with deterministic guards, achieving 100% outcome and clarification precision on the dev set.

> 2. Engineered MFEL rule generation, iterative error repair, and catalog entity resolution in `copilot/rule_gen.py`.

> 3. Authored comprehensive unit tests (`tests/test_*_b.py`), evaluation logs (`eval/score_log.md`), and the 5-page system architecture design document.

