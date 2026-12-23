package ci
import rego.v1
sample := {"subject":"author","project":"ci","tool":"workspace","action":"write","target":"client/request.py","revision":"r2","approved":"r2","state_version":2,"expected":2}
test_permit if { allow with input as sample }
test_stale if { not allow with input as object.union(sample, {"state_version":3}) }
test_deny_path if { not allow with input as object.union(sample, {"target":"tests/client_test.py"}) }
