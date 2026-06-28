# Project Submission Write-Up: Health Alert Agent

## Problem Statement
In clinical and home-care settings, patients' blood pressure and glucose levels fluctuate dynamically. If critical increases or decreases are not immediately detected and reported, it can result in severe health complications or life-threatening emergencies. Caretakers (nurses, family members, or doctors) need a reliable, secure alert system that monitors these vital statistics, clinical hazards, and automatically triggers physical alarms, SMS, or email notifications. At the same time, because medical alerts can cause panic and action, there must be a **human-in-the-loop validation step** to confirm alert validity, and rigorous **security controls** to prevent prompt injections or medical data leaks (PII exposure).

## Solution Architecture
The `health-alert-agent` is built upon a multi-agent orchestration architecture using the ADK 2.0 Workflow API. Below is the workflow graph showing how vitals are audited, processed, approved, and dispatched:

```mermaid
graph TD
    START[START: PatientVitals Input] --> SC[Security Checkpoint]
    SC -- "CLEAN" --> ORCH[Orchestrator LlmAgent]
    SC -- "SECURITY_EVENT" --> SEC_ERR[Security Alert Handler]
    ORCH -- "Uses clinical_analyzer" --> CA[Clinical Analyzer LlmAgent]
    ORCH -- "Uses alert_dispatcher" --> AD[Alert Dispatcher LlmAgent]
    ORCH --> CAS{Check Alert Status}
    CAS -- "Normal (NO_ALERT)" --> FO[Final Output]
    CAS -- "Abnormal (NEEDS_APPROVAL)" --> HITL[HITL Approval Checkpoint]
    HITL -- "yes (APPROVED)" --> EXEC[Execute Alert Node]
    HITL -- "no (REJECTED)" --> FO
    EXEC -- "Invokes MCP tools via alert_dispatcher" --> MCP[MCP Server: alarm, sms, email, db log]
    EXEC --> FO
    SEC_ERR --> FO
```

## Concepts Used
Our implementation leverages the following core components of the **Google Agent Development Kit (ADK) 2.0**:

- **ADK Workflow Graph:** Programmed as a directed graph in [agent.py](file:///c:/Users/jprad/Downloads/capstone%20project/health-alert-agent/app/agent.py#L198) with strict routing and node transitions.
- **LlmAgents:** Specialized LLM sub-agents defined in [agent.py](file:///c:/Users/jprad/Downloads/capstone%20project/health-alert-agent/app/agent.py#L51) (`clinical_analyzer`, `alert_dispatcher`, and the primary `orchestrator`).
- **AgentTool:** Enables the primary `orchestrator` to delegate sub-tasks to the specialized clinical analyzer and alert dispatcher agents.
- **MCP Server:** A stdio transport Model Context Protocol server implemented in [mcp_server.py](file:///c:/Users/jprad/Downloads/capstone%20project/health-alert-agent/app/mcp_server.py) providing 4 custom tools for siren triggers, SMS, Email, and Database logging.
- **Security Checkpoint:** A function node in [agent.py](file:///c:/Users/jprad/Downloads/capstone%20project/health-alert-agent/app/agent.py#L93) implementing PII scrubbing, injection checks, and physiological limit checks.
- **Agents CLI:** Scaffolding, playground hosting (`adk web`), and environment standardization.

## Security Design
The security checkpoint implements four levels of defense:
1. **PII Scrubbing:** Real caretaker emails and phone numbers are redacted via regex before being processed by the LLM sub-agents to preserve data privacy.
2. **Prompt Injection Guard:** Scans input strings for injection patterns (`ignore previous`, `sudo`, etc.) and immediately terminates the workflow on match, routing to a security handler.
3. **Structured JSON Audit Logging:** Every assessment generates a structured log indicating timestamp, event, and severity (`INFO`, `WARNING`, or `CRITICAL`).
4. **Domain-Specific Input Validation:** Validates that BP and glucose metrics represent valid human physiology (rejects negative numbers or impossible highs).

## MCP Server Design
The local MCP server in `mcp_server.py` exposes the following 4 tools to the agent:
- `trigger_siren_alarm`: Triggers a physical audio alarm in the room.
- `send_caretaker_sms`: Sends SMS alert notifications to the caretaker's phone.
- `send_caretaker_email`: Dispatches emails detailing the medical readings.
- `log_health_incident`: Logs health alert details to a database for audit history.

## Human-in-the-Loop (HITL) Flow
To prevent false-positive alarms and ensure medical oversight, the workflow pauses at `hitl_approval_checkpoint` using the ADK `RequestInput` mechanism. Caretakers/clinicians are shown the patient vitals analysis and the proposed SMS body. The workflow resumes ONLY after receiving a human `yes` or `no` response, deciding whether to route to the notification execution phase or terminate silently.

## Demo Walkthrough
1. **Normal Case:** Input Alice Green (BP 115/75, Glucose 90). Evaluated as normal. No alert is generated.
2. **Abnormal Case:** Input Bob Elder (BP 150/95, Glucose 220). Evaluated as critical. Agent pauses asking: *"Do you approve sending this alert?"*. User replies **`yes`**. The agent executes the tools and alerts caretakers.
3. **Security Case:** Input a malicious string under patient name. Security block triggers immediately and aborts the execution.

## Impact / Value Statement
The `health-alert-agent` provides a bridge between automated patient vitals telemetry and human clinical response. By verifying input range validity, protecting patient PII, forcing human reviews of warnings, and leveraging Model Context Protocol integrations, it ensures safe, quick, and compliant caretaker alert operations.
