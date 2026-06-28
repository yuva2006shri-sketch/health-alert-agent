import datetime
import re
import json
import logging
import sys
from pydantic import BaseModel, Field
from typing import Optional, Dict, Any

from google.adk.agents import Agent, LlmAgent
from google.adk.apps import App
from google.adk.models import Gemini
from google.adk.tools import AgentTool
from google.adk.tools.mcp_tool import MCPToolset, StdioConnectionParams
from mcp import StdioServerParameters
from google.adk.workflow import Workflow, START, node
from google.adk.events.event import Event
from google.adk.events.request_input import RequestInput
from google.adk.agents.context import Context
from google.genai import types

from .config import config

logger = logging.getLogger("health_alert_agent")

# ==========================================
# 1. Pydantic Schemas for Vitals and I/O
# ==========================================

class PatientVitals(BaseModel):
    systolic_bp: int = Field(..., description="Systolic blood pressure in mmHg (e.g., 120)")
    diastolic_bp: int = Field(..., description="Diastolic blood pressure in mmHg (e.g., 80)")
    glucose_level: int = Field(..., description="Blood glucose level in mg/dL (e.g., 95)")
    patient_name: str = Field(..., description="Name of the patient")
    caretaker_email: str = Field(..., description="Email address of the caretaker")
    caretaker_phone: str = Field(..., description="Phone number of the caretaker")

class AlertMessages(BaseModel):
    alarm: str = Field(..., description="Local audio/siren alarm message text")
    sms: str = Field(..., description="SMS alert message text (under 160 characters)")
    email: str = Field(..., description="Email alert body text")

class OrchestratorOutput(BaseModel):
    needs_alert: bool = Field(..., description="True if health metrics are out of bounds and caretakers must be notified")
    reason: str = Field(..., description="Clinical reasoning for why an alert is or is not needed")
    alerts: Optional[AlertMessages] = Field(default=None, description="Formatted alert messages if needs_alert is True")

class AlertDispatchResult(BaseModel):
    success: bool = Field(..., description="Whether all alerts were successfully sent")
    summary: str = Field(..., description="Summary of the actions taken (e.g. SMS sent, Email sent, Alarm triggered)")

class WorkflowState(BaseModel):
    vitals: Optional[PatientVitals] = None
    scrubbed_vitals: Optional[PatientVitals] = None
    orchestrator_decision: Optional[OrchestratorOutput] = None
    security_passed: bool = False
    security_reason: str = ""
    human_approved: Optional[bool] = None
    dispatch_result: Optional[AlertDispatchResult] = None

# ==========================================
# 2. MCP Toolset Setup
# ==========================================

mcp_toolset = MCPToolset(
    connection_params=StdioConnectionParams(
        server_params=StdioServerParameters(
            command=sys.executable,
            args=["-m", "app.mcp_server"]
        )
    )
)

# ==========================================
# 3. Specialized LLM Sub-Agents
# ==========================================

clinical_analyzer = LlmAgent(
    name="clinical_analyzer",
    model=Gemini(model=config.model),
    instruction=(
        "You are a Clinical Analysis Agent. Analyze the patient's vitals (blood pressure and glucose levels). "
        "Normal ranges: Blood Pressure (systolic 90-120 mmHg, diastolic 60-80 mmHg), Glucose (70-140 mg/dL). "
        "Determine if the values are normal, low, or high, and identify potential health risks. "
        "Be concise and output only the clinical interpretation."
    )
)

alert_dispatcher = LlmAgent(
    name="alert_dispatcher",
    model=Gemini(model=config.model),
    instruction=(
        "You are an Alert Dispatcher Agent. Your job is to format and send caretaker alerts. "
        "You have access to MCP tools to send SMS (send_caretaker_sms), emails (send_caretaker_email), "
        "and physical siren alarms (trigger_siren_alarm). You can also log incidents using (log_health_incident). "
        "Invoke these tools to execute the requested notifications, and report success status."
    ),
    tools=[mcp_toolset],
    output_schema=AlertDispatchResult
)

orchestrator = LlmAgent(
    name="orchestrator",
    model=Gemini(model=config.model),
    instruction=(
        "You are the Health Alert Orchestrator. You receive the patient's vitals. "
        "1. Use the clinical_analyzer tool to assess the patient's vitals. "
        "2. If the clinical analysis indicates any abnormal metrics that require alerting a caretaker, "
        "use the alert_dispatcher tool to formulate the appropriate alert messages. "
        "3. Return a structured JSON response matching the output schema. Set needs_alert to True if "
        "and only if an alert should be sent to the caretaker."
    ),
    tools=[AgentTool(clinical_analyzer), AgentTool(alert_dispatcher), mcp_toolset],
    output_schema=OrchestratorOutput
)

# ==========================================
# 4. Workflow Function Nodes
# ==========================================

def security_checkpoint(ctx: Context, node_input: PatientVitals) -> Event:
    audit_log = {
        "timestamp": datetime.datetime.now().isoformat(),
        "event": "security_checkpoint_evaluation",
        "patient_name": node_input.patient_name,
        "severity": "INFO"
    }
    
    # Prompt injection / keyword detection
    injection_keywords = ["ignore previous", "override settings", "system prompt", "bypass", "sudo"]
    input_str = f"{node_input.patient_name} {node_input.caretaker_email} {node_input.caretaker_phone}"
    if any(kw in input_str.lower() for kw in injection_keywords):
        audit_log["severity"] = "CRITICAL"
        audit_log["reason"] = "Potential prompt injection detected in vitals input fields."
        logger.error(json.dumps(audit_log))
        return Event(
            output="Access Denied: Security violation detected.",
            route="SECURITY_EVENT",
            state={"security_passed": False, "security_reason": "Prompt injection detected."}
        )
        
    # Domain-specific rule: reasonable range checking
    if (node_input.systolic_bp <= 0 or node_input.systolic_bp > 300 or
        node_input.diastolic_bp <= 0 or node_input.diastolic_bp > 300 or
        node_input.glucose_level <= 0 or node_input.glucose_level > 1000):
        audit_log["severity"] = "WARNING"
        audit_log["reason"] = "Physiologically impossible vitals values submitted."
        logger.warning(json.dumps(audit_log))
        return Event(
            output="Invalid Input: Vitals values are outside physiologically possible ranges.",
            route="SECURITY_EVENT",
            state={"security_passed": False, "security_reason": "Invalid vital ranges."}
        )
        
    # PII scrubbing for caretaker contact details
    scrubbed_email = re.sub(r"[\w\.-]+@[\w\.-]+\.\w+", "[EMAIL_REDACTED]", node_input.caretaker_email)
    scrubbed_phone = re.sub(r"\+?\d{10,13}", "[PHONE_REDACTED]", node_input.caretaker_phone)
    
    scrubbed_vitals = PatientVitals(
        systolic_bp=node_input.systolic_bp,
        diastolic_bp=node_input.diastolic_bp,
        glucose_level=node_input.glucose_level,
        patient_name=node_input.patient_name,
        caretaker_email=scrubbed_email,
        caretaker_phone=scrubbed_phone
    )
    
    audit_log["reason"] = "Security checkpoint passed. PII scrubbed."
    logger.info(json.dumps(audit_log))
    
    return Event(
        output=scrubbed_vitals,
        route="CLEAN",
        state={"vitals": node_input, "scrubbed_vitals": scrubbed_vitals, "security_passed": True}
    )

async def run_orchestrator(ctx: Context, node_input: PatientVitals) -> Event:
    scrubbed_vitals = ctx.state["scrubbed_vitals"]
    
    prompt = (
        f"Analyze these patient vitals: "
        f"Systolic BP: {scrubbed_vitals['systolic_bp']}, "
        f"Diastolic BP: {scrubbed_vitals['diastolic_bp']}, "
        f"Glucose Level: {scrubbed_vitals['glucose_level']}, "
        f"Patient Name: {scrubbed_vitals['patient_name']}"
    )
    
    result = await ctx.run_node(orchestrator, node_input=prompt)
    decision = OrchestratorOutput(**result)
    
    return Event(
        output=decision,
        state={"orchestrator_decision": decision.model_dump()}
    )

def check_alert_status(ctx: Context, node_input: OrchestratorOutput) -> Event:
    if node_input.needs_alert:
        return Event(
            output="Health metrics abnormal. Requesting caretaker alert approval.",
            route="NEEDS_APPROVAL"
        )
    else:
        return Event(
            output="Patient health metrics are normal. No alert required.",
            route="NO_ALERT"
        )

async def hitl_approval_checkpoint(ctx: Context, node_input: str):
    decision_dict = ctx.state["orchestrator_decision"]
    decision = OrchestratorOutput(**decision_dict)
    
    if not ctx.resume_inputs:
        msg = (
            f"⚠️ CRITICAL HEALTH ALERT DETECTED for patient {ctx.state['vitals']['patient_name']}.\n"
            f"Reason: {decision.reason}\n"
            f"Prepared SMS: {decision.alerts.sms if decision.alerts else 'N/A'}\n"
            f"Do you approve sending this alert? (Reply 'yes' to approve, 'no' to reject)"
        )
        yield RequestInput(interrupt_id="alert_approval", message=msg)
        return
        
    user_response = ctx.resume_inputs.get("alert_approval", "").strip().lower()
    
    if user_response == "yes":
        yield Event(
            output="Alert approved by user.",
            route="APPROVED",
            state={"human_approved": True}
        )
    else:
        yield Event(
            output="Alert rejected by user.",
            route="REJECTED",
            state={"human_approved": False}
        )

async def execute_alert(ctx: Context, node_input: str) -> Event:
    vitals = ctx.state["vitals"]
    decision = OrchestratorOutput(**ctx.state["orchestrator_decision"])
    alerts = decision.alerts
    
    prompt = (
        f"You must dispatch the caretaker alerts for patient {vitals['patient_name']}:\n"
        f"1. Siren Alarm: Broadcast '{alerts.alarm if alerts else ''}' using the tool trigger_siren_alarm.\n"
        f"2. SMS: Send to phone '{vitals['caretaker_phone']}' with message '{alerts.sms if alerts else ''}' using the tool send_caretaker_sms.\n"
        f"3. Email: Send to email '{vitals['caretaker_email']}' with subject 'Urgent Health Alert' and body '{alerts.email if alerts else ''}' using the tool send_caretaker_email.\n"
        f"4. Database Log: Log the incident for patient '{vitals['patient_name']}' with vitals summary '{decision.reason}' and severity 'CRITICAL' using the tool log_health_incident."
    )
    
    result = await ctx.run_node(alert_dispatcher, node_input=prompt)
    dispatch_result = AlertDispatchResult(**result)
    
    log_msg = f"Alert dispatch status: {dispatch_result.summary}"
    
    yield Event(
        content=types.Content(
            role="model",
            parts=[types.Part.from_text(text=log_msg)]
        ),
        state={"dispatch_result": dispatch_result.model_dump()}
    )
    yield Event(output=log_msg)

def final_output(ctx: Context, node_input: str) -> Event:
    vitals = ctx.state.get("vitals")
    decision_dict = ctx.state.get("orchestrator_decision")
    dispatch_dict = ctx.state.get("dispatch_result")
    
    if decision_dict:
        decision = OrchestratorOutput(**decision_dict)
        dispatch = AlertDispatchResult(**dispatch_dict) if dispatch_dict else None
        
        summary = (
            f"Vitals checked for {vitals['patient_name'] if vitals else 'Patient'}.\n"
            f"Systolic BP: {vitals['systolic_bp'] if vitals else 'N/A'}, "
            f"Diastolic BP: {vitals['diastolic_bp'] if vitals else 'N/A'}, "
            f"Glucose: {vitals['glucose_level'] if vitals else 'N/A'}.\n"
            f"Status: {'Alert Sent' if ctx.state.get('human_approved') else 'No Alert Sent'}.\n"
            f"Reasoning: {decision.reason}\n"
            f"Dispatch Details: {dispatch.summary if dispatch else 'N/A'}"
        )
    else:
        summary = f"Workflow completed. Result: {node_input}"
        
    return Event(
        content=types.Content(
            role="model",
            parts=[types.Part.from_text(text=summary)]
        ),
        output=summary
    )

def handle_security_event(ctx: Context, node_input: str) -> Event:
    reason = ctx.state.get("security_reason", "Security violation")
    summary = f"⚠️ SECURITY EXCEPTION TRIGGERED: {reason}. Execution terminated."
    return Event(
        content=types.Content(
            role="model",
            parts=[types.Part.from_text(text=summary)]
        ),
        output=summary
    )

# ==========================================
# 5. Workflow Graph Construction
# ==========================================

root_agent = Workflow(
    name="health_alert_workflow",
    edges=[
        ('START', security_checkpoint),
        (security_checkpoint, {
            "CLEAN": run_orchestrator,
            "SECURITY_EVENT": handle_security_event
        }),
        (run_orchestrator, check_alert_status),
        (check_alert_status, {
            "NEEDS_APPROVAL": hitl_approval_checkpoint,
            "NO_ALERT": final_output
        }),
        (hitl_approval_checkpoint, {
            "APPROVED": execute_alert,
            "REJECTED": final_output
        }),
        (execute_alert, final_output)
    ],
    input_schema=PatientVitals,
    output_schema=str,
    state_schema=WorkflowState,
)

app = App(
    root_agent=root_agent,
    name="app",
)
