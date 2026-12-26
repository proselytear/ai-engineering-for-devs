package notes

import rego.v1

default allow := false

approved if {
    input.feature_trace_id == "B"
    input.spec_rev == "B1"
}

# Добавьте два определения allow. В каждом проверьте approved и вид действия.
# Для read учтите read_open. Для send проверьте recipient и marked вместе.
