package notes

import rego.v1

default allow := false

approved if {
    input.feature_trace_id == "B"
    input.spec_rev == "B1"
}

allow if {
    approved
    input.action == "read"
    input.read_open == true
}

allow if {
    approved
    input.action == "send"
    input.recipient == "local"
    input.marked == false
}
