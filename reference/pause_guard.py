def allowed(state, paused):
    return state == "queued" and not paused