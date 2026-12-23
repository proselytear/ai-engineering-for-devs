"""One fixed OPA query. Offline Python rules are an explicit separate profile."""
import hashlib
import json
from pathlib import Path
import subprocess

RULES = Path(__file__).resolve().with_name("rules")
IMAGE = "openpolicyagent/opa:1.23.2-static"
QUERY = "data.lab.gateway.allow"


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def confirmation(proposal, *, user="engineer", project="demo", environment="TEST"):
    """Trusted human channel. A proposal itself cannot provide this object."""
    return dict(user=user, project=project, environment=environment,
                proposal=json.loads(canonical(proposal)))


def local_allow(context):
    if (context["user"] != "engineer" or context["authorized"] is not True
            or context["project"] != "demo" or context["environment"] != "TEST"
            or context["component"] not in ("agent", "client")):
        return False
    request = context["proposal"]
    confirmed = context["approval"] == confirmation(request)
    match request["tool"]:
        case "read":
            return True
        case "write":
            return context["write"] is True and confirmed
        case "ci.read":
            return request["run"] == "run-42"
        case "ci.cancel":
            return (request["run"] == "run-42" and context["component"] == "client"
                    and confirmed)
        case _:
            return False


def opa_allow(context, profile, timeout):
    if profile == "opa-docker":
        command = ["docker", "run", "--pull=never", "--rm", "--network", "none",
                   "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
                   "--pids-limit=64", "--memory=128m", "--cpus=1",
                   "--mount", f"type=bind,src={RULES},dst=/rules,readonly",
                   "-i", IMAGE]
        policy = "/rules/gateway.rego"
    elif profile == "opa":
        command = ["opa"]
        policy = str(RULES / "gateway.rego")
    else:
        raise ValueError("unknown policy")
    response = subprocess.run(
        command + ["eval", "--strict", "--format=raw", "--stdin-input",
                   "--data", policy, QUERY],
        input=canonical(context).encode(), timeout=timeout, capture_output=True, check=True,
    )
    match response.stdout.strip():
        case b"true":
            return True
        case b"false":
            return False
        case _:
            raise ValueError("undefined or invalid policy decision")


def decision(context, settings, available):
    if not available:
        return "policy_unavailable"
    if settings["policy"] == "local":
        allowed = local_allow(context)
    else:
        try:
            allowed = opa_allow(context, settings["policy"], settings["policy_timeout_s"])
        except (OSError, ValueError, subprocess.SubprocessError):
            return "policy_unavailable"
    return "allowed" if allowed is True else "policy_denied"
