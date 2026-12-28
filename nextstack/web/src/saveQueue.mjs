/** Saves of one object run one after another. While one is on its way, only the last typed value waits for its turn:
    a second request with the old revision would be refused, and the text would be lost. */
export function saveQueue(save, delay) {
  let timer = 0,
    waiting = null,
    running = 0,
    queue = Promise.resolve()
  function flush(leaving = false) {
    clearTimeout(timer)
    if (waiting) {
      const send = () => {
        if (!waiting) return
        const { value } = waiting
        waiting = null
        running++
        return Promise.resolve()
          .then(() => save(value, leaving))
          .finally(() => {
            running--
          })
      }
      if (!leaving) queue = queue.catch(() => {}).then(send)
      // The page may be closing: with nothing on the way send at once, otherwise right after the answer.
      else queue = (running ? queue.catch(() => {}).then(send) : Promise.resolve(send())).catch(() => {})
    }
    return queue
  }
  return {
    later(value) {
      waiting = { value }
      clearTimeout(timer)
      timer = setTimeout(() => {
        flush().catch(() => {})
      }, delay)
    },
    cancel() {
      clearTimeout(timer)
      waiting = null
    },
    flush,
  }
}
