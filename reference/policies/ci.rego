package ci
import rego.v1
default allow := false
targets := {
    "student":"client.json",
    "author":"client/request.py",
    "tester":"tests/client_test.py",
    "handler":"cancel_guard.py",
    "pause":"pause_guard.py"
}
scope if {
    input.project == "ci"
    input.tool == "workspace"
    targets[input.subject] == input.target
    input.revision != ""
}
allow if {
    scope
    input.action == "read"
}
allow if {
    scope
    input.action == "write"
    input.approved == input.revision
    input.state_version == input.expected
}
allow if {
    input.action == "read"
    input.project == "ci"
    input.tool == "ci.get_build"
    input.subject == "student"
    input.id != ""
    input.target == concat("", ["/build/", input.id])
    input.revision != ""
}
