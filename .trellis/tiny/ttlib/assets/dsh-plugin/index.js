/**
 * Native DeepSeek Harness (>=0.2.2-rc.5) Cordis plugin for tiny-trellis.
 *
 * Bridges DeepSeek Harness agent lifecycle events to the workspace's own
 * `.trellis/tiny/tt.py` script:
 * - `agent/created`: injects the tiny-trellis SessionStart status line for root agents.
 * - `agent/pre-step`: restores the status line if conversation compaction shadowed it.
 * - `agent/turn-stopping`: runs registered project checks (`tt.py check --hook`)
 *   and steers the agent on exit code 2, tracking `stop_hook_active` per turn.
 *
 * Zero external dependencies: uses only Node.js built-ins and Cordis host events.
 */

import { spawn } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import fs from 'node:fs'
import path from 'node:path'

export const name = 'tiny-trellis'
export const inject = ['agents', 'workingDirectory']

const STATUS_TIMEOUT_MS = 30_000
const CHECK_TIMEOUT_MS = 300_000
const PROBE_TIMEOUT_MS = 15_000
const MAX_OUTPUT_BYTES = 256 * 1024
const CONTEXT_SUMMARY_MAX_CHARS = 120
const INTERPRETER_CANDIDATES = [
  ['python3'],
  ['python'],
  ['py', '-3'],
]
const VERSION_PROBE = 'import sys; print(sys.version_info >= (3, 9))'

function logWarn(ctx, message) {
  if (typeof ctx?.logger?.warn === 'function') {
    ctx.logger.warn(`tiny-trellis: ${message}`)
  }
}

export function isRootAgent(agent) {
  const header = agent?.session?.header
  if (!header || typeof header !== 'object') return true
  if (header.origin === 'subagent') return false
  if (typeof header.delegationDepth === 'number' && header.delegationDepth > 0) return false
  return true
}

/**
 * Walk upward from `workdir` to the nearest Git root (supports both `.git` dirs
 * and Git worktree `.git` files) and check whether `.trellis/tiny/tt.py` exists.
 */
export function findTinyProject(workdir) {
  if (typeof workdir !== 'string' || workdir.trim() === '') return null
  let current = path.resolve(workdir)
  for (;;) {
    if (fs.existsSync(path.join(current, '.git'))) {
      const scriptPath = path.join(current, '.trellis', 'tiny', 'tt.py')
      try {
        if (fs.statSync(scriptPath).isFile()) {
          return { root: current, scriptPath }
        }
      } catch {
        // Not installed in this repository.
      }
      return null
    }
    const parent = path.dirname(current)
    if (parent === current) return null
    current = parent
  }
}

/** Match src/ttlib/checks.py: active `.py` files in `.trellis/tiny/checks/` not starting with `_`. */
export function hasRegisteredChecks(projectRoot) {
  const checksDir = path.join(projectRoot, '.trellis', 'tiny', 'checks')
  let entries
  try {
    entries = fs.readdirSync(checksDir, { withFileTypes: true })
  } catch {
    return false
  }
  for (const entry of entries) {
    if (!entry.name.endsWith('.py') || entry.name.startsWith('_')) continue
    if (entry.isFile()) return true
    if (entry.isSymbolicLink()) {
      try {
        if (fs.statSync(path.join(checksDir, entry.name)).isFile()) return true
      } catch {
        // Ignore broken symlinks.
      }
    }
  }
  return false
}

export function readLocalInterpreter(projectRoot) {
  const localPath = path.join(projectRoot, '.trellis', 'tiny', '.runtime', 'local.json')
  try {
    const data = JSON.parse(fs.readFileSync(localPath, 'utf8'))
    if (
      data
      && typeof data === 'object'
      && Array.isArray(data.interpreter)
      && data.interpreter.length > 0
      && data.interpreter.every(item => typeof item === 'string' && item.trim() !== '')
    ) {
      return [...data.interpreter]
    }
  } catch {
    // Missing or unreadable local.json falls back to PATH probe.
  }
  return null
}

function combineSignals(first, second) {
  if (!first && !second) return { signal: undefined, cleanup() {} }
  if (!first) return { signal: second, cleanup() {} }
  if (!second) return { signal: first, cleanup() {} }
  if (typeof AbortSignal !== 'undefined' && typeof AbortSignal.any === 'function') {
    return { signal: AbortSignal.any([first, second]), cleanup() {} }
  }
  const controller = new AbortController()
  const onAbort = () => {
    if (!controller.signal.aborted) {
      controller.abort(first.aborted ? first.reason : second.reason)
    }
  }
  if (first.aborted || second.aborted) {
    onAbort()
    return { signal: controller.signal, cleanup() {} }
  }
  first.addEventListener('abort', onAbort, { once: true })
  second.addEventListener('abort', onAbort, { once: true })
  return {
    signal: controller.signal,
    cleanup() {
      first.removeEventListener('abort', onAbort)
      second.removeEventListener('abort', onAbort)
    },
  }
}

function execProcess(executable, args, options = {}) {
  return new Promise((resolve) => {
    const { cwd, stdin, timeoutMs = STATUS_TIMEOUT_MS, signal } = options
    if (signal?.aborted) {
      resolve({ exitCode: null, stdout: '', stderr: '', timedOut: false, aborted: true, spawnError: null })
      return
    }

    let child
    try {
      child = spawn(executable, args, {
        cwd,
        shell: false,
        windowsHide: true,
        stdio: ['pipe', 'pipe', 'pipe'],
      })
    } catch (error) {
      resolve({
        exitCode: null,
        stdout: '',
        stderr: '',
        timedOut: false,
        aborted: false,
        spawnError: error,
      })
      return
    }

    let settled = false
    let timedOut = false
    let aborted = false
    let stdoutBytes = 0
    let stderrBytes = 0
    const stdoutChunks = []
    const stderrChunks = []

    const finish = (exitCode, spawnError = null) => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      if (signal) signal.removeEventListener('abort', onAbort)
      resolve({
        exitCode,
        stdout: Buffer.concat(stdoutChunks).toString('utf8'),
        stderr: Buffer.concat(stderrChunks).toString('utf8'),
        timedOut,
        aborted,
        spawnError,
      })
    }

    const terminate = () => {
      try {
        child.kill()
      } catch {
        // Process already exited.
      }
    }

    const onAbort = () => {
      aborted = true
      terminate()
    }

    const timer = setTimeout(() => {
      timedOut = true
      terminate()
    }, timeoutMs)

    if (signal) signal.addEventListener('abort', onAbort, { once: true })

    child.stdout.on('data', (chunk) => {
      if (stdoutBytes >= MAX_OUTPUT_BYTES) return
      const remaining = MAX_OUTPUT_BYTES - stdoutBytes
      const slice = chunk.length > remaining ? chunk.subarray(0, remaining) : chunk
      stdoutChunks.push(slice)
      stdoutBytes += slice.length
    })

    child.stderr.on('data', (chunk) => {
      if (stderrBytes >= MAX_OUTPUT_BYTES) return
      const remaining = MAX_OUTPUT_BYTES - stderrBytes
      const slice = chunk.length > remaining ? chunk.subarray(0, remaining) : chunk
      stderrChunks.push(slice)
      stderrBytes += slice.length
    })

    child.stdin.on('error', () => {
      // Child exited before consuming stdin.
    })

    child.on('error', (error) => {
      finish(null, error)
    })

    child.on('close', (code) => {
      finish(code, null)
    })

    if (typeof stdin === 'string') {
      child.stdin.end(stdin, 'utf8')
    } else {
      child.stdin.end()
    }
  })
}

async function probePythonInterpreter(signal) {
  for (const candidate of INTERPRETER_CANDIDATES) {
    if (signal?.aborted) return null
    const [executable, ...leading] = candidate
    const result = await execProcess(executable, [...leading, '-c', VERSION_PROBE], {
      timeoutMs: PROBE_TIMEOUT_MS,
      signal,
    })
    if (!result.spawnError && !result.timedOut && !result.aborted && result.exitCode === 0 && result.stdout.trim() === 'True') {
      return [...candidate]
    }
  }
  return null
}

function boundSummary(text) {
  const firstLine = text.split(/\r?\n/, 1)[0].trim() || 'tiny-trellis'
  return firstLine.length <= CONTEXT_SUMMARY_MAX_CHARS
    ? firstLine
    : `${firstLine.slice(0, CONTEXT_SUMMARY_MAX_CHARS - 1)}…`
}

export function createNoticeMessage(text, event) {
  return Object.freeze({
    id: randomUUID(),
    role: 'user',
    content: Object.freeze([Object.freeze({ type: 'text', text })]),
    source: Object.freeze({
      kind: 'tiny-trellis',
      form: 'notice',
      summary: boundSummary(text),
      event,
    }),
  })
}

function isStatusMessage(message) {
  return message?.role === 'user'
    && message?.source?.kind === 'tiny-trellis'
    && message?.source?.event === 'session-start'
}

function hasVisibleStatusMessage(agent, extraMessages = []) {
  for (const message of extraMessages) {
    if (isStatusMessage(message)) return true
  }
  const pending = agent?.inbox?.nextStep
  if (Array.isArray(pending)) {
    for (const message of pending) {
      if (isStatusMessage(message)) return true
    }
  }
  if (typeof agent?.session?.deriveMessages === 'function') {
    const derived = agent.session.deriveMessages()
    for (let i = derived.length - 1; i >= 0; i -= 1) {
      if (isStatusMessage(derived[i])) return true
    }
    return false
  }
  const nodes = agent?.session?.surface?.nodes
  if (Array.isArray(nodes) && typeof agent?.session?.eventAt === 'function') {
    for (let i = nodes.length - 1; i >= 0; i -= 1) {
      const event = agent.session.eventAt(nodes[i])
      if (event?.type === 'user/message' && isStatusMessage(event.data)) return true
    }
  }
  return false
}

function surfaceGeneration(agent) {
  const gen = agent?.session?.surface?.contentGeneration
  return typeof gen === 'number' ? gen : 0
}

export function apply(ctx) {
  const lifecycle = new AbortController()
  const activeRuns = new Set()
  const forcedTurnByAgent = new Map()
  const failedStatusGen = new WeakMap()
  let cachedProbedInterpreter = null

  const track = (promise) => {
    activeRuns.add(promise)
    promise.finally(() => activeRuns.delete(promise))
    return promise
  }

  ctx.effect(() => () => {
    lifecycle.abort(new Error('tiny-trellis plugin disposed'))
    forcedTurnByAgent.clear()
    return Promise.allSettled([...activeRuns]).then(() => undefined)
  }, 'tiny-trellis: drain hook runs')

  const runTiny = async (project, args, { cwd, payload, timeoutMs, signal }) => {
    const stdin = `${JSON.stringify(payload)}\n`
    const configured = readLocalInterpreter(project.root)
    if (configured) {
      const [executable, ...leading] = configured
      const first = await execProcess(executable, [...leading, project.scriptPath, ...args], {
        cwd,
        stdin,
        timeoutMs,
        signal,
      })
      if (!first.spawnError || first.spawnError.code !== 'ENOENT') {
        return first
      }
    }

    if (!cachedProbedInterpreter) {
      cachedProbedInterpreter = await probePythonInterpreter(signal)
    }
    if (!cachedProbedInterpreter) {
      return {
        exitCode: null,
        stdout: '',
        stderr: '',
        timedOut: false,
        aborted: Boolean(signal?.aborted),
        spawnError: new Error('no Python 3.9+ interpreter found on PATH (tried python3, python, py -3)'),
      }
    }

    const [executable, ...leading] = cachedProbedInterpreter
    const result = await execProcess(executable, [...leading, project.scriptPath, ...args], {
      cwd,
      stdin,
      timeoutMs,
      signal,
    })
    if (result.spawnError?.code === 'ENOENT') {
      cachedProbedInterpreter = null
    }
    return result
  }

  const fetchStatusLine = async (agent, source, signal) => {
    const workdir = await ctx.workingDirectory.ensure(agent, signal)
    const project = findTinyProject(workdir)
    if (!project) return { applicable: false, text: null }
    const result = await runTiny(project, ['status', '--hook'], {
      cwd: workdir,
      payload: { cwd: workdir, source },
      timeoutMs: STATUS_TIMEOUT_MS,
      signal,
    })
    if (result.aborted) return { applicable: true, text: null, aborted: true }
    if (result.spawnError || result.timedOut || result.exitCode !== 0) {
      const detail = result.spawnError
        ? String(result.spawnError.message || result.spawnError)
        : result.timedOut
          ? `timed out after ${STATUS_TIMEOUT_MS}ms`
          : `exit ${result.exitCode}: ${result.stderr.trim()}`
      logWarn(ctx, `SessionStart status hook failed: ${detail}`)
      return { applicable: true, text: null, failed: true }
    }
    const text = result.stdout.trim()
    return { applicable: true, text: text.length > 0 ? text : null }
  }

  ctx.on('agent/disposed', ({ agent }) => {
    if (agent?.id !== undefined) forcedTurnByAgent.delete(agent.id)
  })

  ctx.on('agent/created', async ({ agent, source, signal }) => {
    if (!isRootAgent(agent) || lifecycle.signal.aborted) return
    const combined = combineSignals(signal, lifecycle.signal)
    const run = (async () => {
      try {
        const outcome = await fetchStatusLine(agent, source ?? 'startup', combined.signal)
        if (outcome.text) {
          if (agent.session) failedStatusGen.delete(agent.session)
          agent.inject(createNoticeMessage(outcome.text, 'session-start'))
        } else if (outcome.failed && agent.session) {
          failedStatusGen.set(agent.session, surfaceGeneration(agent))
        }
      } catch (error) {
        if (!combined.signal?.aborted) {
          logWarn(ctx, `SessionStart hook error: ${String(error)}`)
        }
      } finally {
        combined.cleanup()
      }
    })()
    await track(run)
  })

  ctx.on('agent/pre-step', async ({ agent, messages, step, signal }, next) => {
    const decision = await next()
    if (decision.kind !== 'enter') return decision
    if (step === 1 && decision.messages.length === 0) return decision
    if (!isRootAgent(agent) || lifecycle.signal.aborted) return decision
    if (hasVisibleStatusMessage(agent, [...(messages ?? []), ...decision.messages])) {
      return decision
    }
    const gen = surfaceGeneration(agent)
    if (agent.session && failedStatusGen.get(agent.session) === gen) {
      return decision
    }

    const combined = combineSignals(signal, lifecycle.signal)
    try {
      const outcome = await track(fetchStatusLine(agent, 'compact', combined.signal))
      if (outcome.text) {
        if (agent.session) failedStatusGen.delete(agent.session)
        const claimed = Array.isArray(messages) ? messages : []
        let insertAt = 0
        for (let i = decision.messages.length - 1; i >= 0; i -= 1) {
          if (claimed.includes(decision.messages[i])) {
            insertAt = i + 1
            break
          }
        }
        const entered = [...decision.messages]
        entered.splice(insertAt, 0, createNoticeMessage(outcome.text, 'session-start'))
        return {
          ...decision,
          messages: entered,
        }
      }
      if (outcome.failed && agent.session) {
        failedStatusGen.set(agent.session, gen)
      }
    } catch (error) {
      if (!combined.signal?.aborted) {
        logWarn(ctx, `pre-step status recovery error: ${String(error)}`)
      }
    } finally {
      combined.cleanup()
    }
    return decision
  })

  ctx.on('agent/turn-stopping', async ({ agent, turn, signal }) => {
    if (!isRootAgent(agent) || lifecycle.signal.aborted) return
    const combined = combineSignals(signal, lifecycle.signal)
    const run = (async () => {
      try {
        const workdir = await ctx.workingDirectory.ensure(agent, combined.signal)
        const project = findTinyProject(workdir)
        if (!project || !hasRegisteredChecks(project.root)) return

        const stopHookActive = forcedTurnByAgent.get(agent.id) === turn
        const result = await runTiny(project, ['check', '--hook'], {
          cwd: workdir,
          payload: { cwd: workdir, stop_hook_active: stopHookActive },
          timeoutMs: CHECK_TIMEOUT_MS,
          signal: combined.signal,
        })
        if (result.aborted) return

        if (result.spawnError || result.timedOut) {
          const detail = result.spawnError
            ? String(result.spawnError.message || result.spawnError)
            : `timed out after ${CHECK_TIMEOUT_MS}ms`
          if (stopHookActive) {
            forcedTurnByAgent.delete(agent.id)
            logWarn(ctx, `Stop check hook failed twice in a row (${detail}); allowing stop.`)
            return
          }
          forcedTurnByAgent.set(agent.id, turn)
          const reason = `tiny-trellis: the end-of-turn check could not run (${detail}), so this stop is blocked until the problem above is fixed.`
          agent.steer(createNoticeMessage(reason, 'stop-block'))
          return
        }

        if (result.exitCode === 2) {
          forcedTurnByAgent.set(agent.id, turn)
          const reason = result.stderr.trim()
            || 'tiny-trellis checks failed; fix the reported issues, then finish the turn again.'
          agent.steer(createNoticeMessage(reason, 'stop-block'))
          return
        }

        forcedTurnByAgent.delete(agent.id)
        const trimmedOut = result.stdout.trim()
        if (result.exitCode === 0 && trimmedOut.startsWith('{')) {
          try {
            const parsed = JSON.parse(trimmedOut)
            if (typeof parsed?.systemMessage === 'string' && parsed.systemMessage.trim()) {
              logWarn(ctx, parsed.systemMessage.trim())
            }
          } catch {
            // Non-JSON stdout is ignored on clean stop.
          }
        } else if (result.exitCode !== 0) {
          logWarn(ctx, `Stop check hook exited with code ${result.exitCode}: ${result.stderr.trim()}`)
        }
      } catch (error) {
        if (!combined.signal?.aborted) {
          logWarn(ctx, `Stop check hook error: ${String(error)}`)
        }
      } finally {
        combined.cleanup()
      }
    })()
    await track(run)
  })
}
