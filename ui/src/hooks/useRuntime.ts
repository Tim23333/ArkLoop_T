import { useEffect, useState } from 'react'
import type { PyWebviewApi } from './useBackend'
import type { ControlStatus, RuntimeState } from '../types/runtime'

export function useRuntime(api: PyWebviewApi | undefined, live: boolean) {
  const [runtime, setRuntime] = useState<RuntimeState>()
  const [control, setControl] = useState<ControlStatus>()
  const [error, setError] = useState('')
  const [controlError, setControlError] = useState('')
  const [changing, setChanging] = useState(false)

  useEffect(() => {
    if (!api || changing) return
    let active = true
    let timer: number
    let watchdog: number
    const poll = async () => {
      const full = live && !document.hidden
      watchdog = window.setTimeout(() => {
        if (active) {
          setRuntime(undefined)
          setError('实时状态响应超时')
        }
      }, 2000)
      try {
        const result = full ? await api.runtime_state() : await api.mcp_status()
        if (active) {
          setControl(result)
          setRuntime('clock_valid' in result ? result as RuntimeState : undefined)
          setError('')
        }
      } catch (e) {
        if (active) {
          setRuntime(undefined)
          setError('无法读取实时状态 · ' + String(e))
          // Preserve the emergency switch if only the battle endpoint failed.
          if (full) {
            const fallback = await api.mcp_status().catch(() => undefined)
            if (active && fallback) setControl(fallback)
          }
        }
      } finally {
        window.clearTimeout(watchdog)
        if (active) timer = window.setTimeout(poll, full ? 180 : 1000)
      }
    }
    void poll()
    return () => {
      active = false
      window.clearTimeout(timer)
      window.clearTimeout(watchdog)
    }
  }, [api, live, changing])

  const toggle = async (input: string) => {
    if (!api || !control || changing) return
    const pc = control.client === 'pc'
    setControlError('')
    setChanging(true)
    setRuntime(undefined)
    try {
      const next = await api.set_mcp_control(!control.enabled, !pc || input === 'helper' ? 'post' : input,
        pc && (input === 'touch' || input === 'helper'))
      setControl(next)
      setError('')
    } catch (e) {
      setControlError(String(e))
    } finally {
      setChanging(false)
    }
  }
  return { runtime, control, changing, error: controlError || error, toggle }
}
