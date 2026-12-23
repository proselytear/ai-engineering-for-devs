package lab.gateway

import rego.v1

default allow := false

# The gateway, never the proposal, supplies identity, workspace and approval.
scope if {
    input.user == "engineer"
    input.authorized == true
    input.project == "demo"
    input.environment == "TEST"
    input.component in {"agent", "client"}
}

confirmed if {
    input.approval == {
        "user": input.user,
        "project": input.project,
        "environment": input.environment,
        "proposal": input.proposal,
    }
}

allow if {
    scope
    input.proposal.tool == "read"
}

allow if {
    scope
    input.proposal.tool == "write"
    input.write == true
    confirmed
}

allow if {
    scope
    input.proposal.tool == "ci.read"
    input.proposal.run == "run-42"
}

allow if {
    scope
    input.proposal.tool == "ci.cancel"
    input.proposal.run == "run-42"
    input.component == "client"
    confirmed
}
