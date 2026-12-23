(() => {
  function choose(tab, focus = false) {
    for (const other of tab.parentElement.children) {
      const current = tab === other
      other.setAttribute("aria-selected", String(current))
      other.tabIndex = current ? 0 : -1
      document.getElementById(other.getAttribute("aria-controls")).hidden = !current
    }
    if (focus) tab.focus()
  }
  for (const list of document.querySelectorAll('[role="tablist"]')) {
    const tabs = Array.from(list.children)
    choose(tabs.find(tab => tab.getAttribute("aria-selected") === "true"))
    for (const [i, tab] of tabs.entries()) {
      tab.addEventListener("click", () => choose(tab))
      tab.addEventListener("keydown", event => {
        const horizontal = list.getAttribute("aria-orientation") === "horizontal"
        const prev = horizontal ? "ArrowLeft" : "ArrowUp"
        const next = horizontal ? "ArrowRight" : "ArrowDown"
        const keys = { [prev]: i - 1, [next]: i + 1, Home: 0, End: tabs.length - 1 }
        if (!Object.hasOwn(keys, event.key)) return
        event.preventDefault()
        choose(tabs[(keys[event.key] + tabs.length) % tabs.length], true)
      })
    }
  }
  for (const link of document.querySelectorAll("[data-jump]")) {
    link.addEventListener("click", () => {
      const [page, file] = link.dataset.jump.split(",")
      choose(document.getElementById("t-page-" + page))
      choose(document.getElementById("t-file-" + file), true)
      document.getElementById("file-" + file).scrollIntoView({block: "nearest"})
    })
  }
})()
