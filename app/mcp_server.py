from mcp.server.fastmcp import FastMCP
import sys
import logging

# Ensure logs go to stderr so they do not corrupt stdout (which is used for stdio JSON-RPC transport)
logging.basicConfig(level=logging.INFO, stream=sys.stderr)
logger = logging.getLogger("health_mcp_server")

mcp = FastMCP("health-alert-mcp-server")

@mcp.tool()
def trigger_siren_alarm(message: str) -> str:
    """Trigger a physical sound alarm / siren in the patient room or nursing station.
    
    Args:
        message: The alert message to broadcast.
        
    Returns:
        Confirmation status of the alarm.
    """
    logger.info(f"SIREN ACTIVATED: {message}")
    return f"SUCCESS: Physical siren alarm triggered with message: '{message}'"

@mcp.tool()
def send_caretaker_sms(phone: str, message: str) -> str:
    """Send an SMS alert message to the caretaker's phone number.
    
    Args:
        phone: Caretaker's phone number.
        message: SMS message body (must be under 160 characters).
        
    Returns:
        SMS delivery status.
    """
    logger.info(f"SMS SENT to {phone}: {message}")
    return f"SUCCESS: SMS dispatched to {phone}."

@mcp.tool()
def send_caretaker_email(email: str, subject: str, body: str) -> str:
    """Send a detailed email alert to the caretaker's email address.
    
    Args:
        email: Caretaker's email address.
        subject: Email subject.
        body: Email body content.
        
    Returns:
        Email delivery status.
    """
    logger.info(f"EMAIL SENT to {email} | Subject: {subject}")
    return f"SUCCESS: Email sent to {email}."

@mcp.tool()
def log_health_incident(patient_name: str, vital_summary: str, severity: str) -> str:
    """Log the vital metrics event and alert dispatch in the mock medical records database.
    
    Args:
        patient_name: Patient name.
        vital_summary: Summary of the patient's blood pressure and glucose level.
        severity: Severity level (e.g., INFO, WARNING, CRITICAL).
        
    Returns:
        Database entry confirmation status.
    """
    logger.info(f"HEALTH INCIDENT LOGGED | Patient: {patient_name} | Severity: {severity}")
    return f"SUCCESS: Incident logged in database for {patient_name} with severity {severity}."

if __name__ == "__main__":
    mcp.run()
