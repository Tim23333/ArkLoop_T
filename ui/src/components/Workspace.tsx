import { useEffect, useState } from 'react'
import type { PyWebviewApi } from '../hooks/useBackend'

interface WorkspaceProps {
  api: PyWebviewApi | null | undefined
  mapCode?: string
  onCapture: (mapCode: string) => Promise<string>
  wsTimeSec?: number
  wsFrameCount?: number
  wsConnected?: boolean
  wsMemOk?: boolean
  onExpand?: () => void
  expanded?: boolean
}

type Preview = Awaited<ReturnType<PyWebviewApi['preview_frame']>>

export function Workspace({ api, mapCode, onCapture, wsTimeSec = 0, wsFrameCount = 0,
  wsConnected, wsMemOk, onExpand, expanded }: WorkspaceProps) {
  const [preview, setPreview] = useState<Preview>()
  const [grid, setGrid] = useState('')
  const [error, setError] = useState('')
  const [loading, setLoading] = useState(false)
  useEffect(() => { setGrid(''); setError('') }, [mapCode])
  useEffect(() => {
    if (!api || grid) return
    let active = true
    let timer: number
    const refresh = async () => {
      let delay = 1000
      if (!document.hidden) {
        try {
          const result = await api.preview_frame()
          if (active && !result.hold) setPreview(result)
          if (result.image || result.hold) delay = 85
        } catch {
          if (active) setPreview(undefined)
        }
      }
      if (active) timer = window.setTimeout(refresh, delay)
    }
    void refresh()
    return () => { active = false; window.clearTimeout(timer) }
  }, [api, grid])

  const captureGrid = async () => {
    if (!mapCode || loading) return
    setLoading(true)
    setError('')
    try {
      const screenshot = await onCapture(mapCode)
      if (screenshot) setGrid(screenshot)
      else setError('无法生成坐标图，请检查游戏窗口和关卡')
    } catch { setError('坐标截图失败') }
    finally { setLoading(false) }
  }
  const image = grid || preview?.image
  return (
    <section className="flex-1 min-w-0 h-full bg-workspace border-b border-border-panel flex flex-col">
      <div className="flex items-center gap-3 px-3 py-1.5 text-xs text-text-dim bg-panel border-b border-border-panel">
        <span className={image ? 'text-accent-green' : ''}>
          {grid ? '坐标截图' : image ? '● 实时画面' : '等待游戏窗口'}
        </span>
        {image && <span>{preview?.client === 'pc' ? 'PC 国服' : 'MuMu 12'}</span>}
        {!onExpand && <span className="font-mono">{wsMemOk ? wsFrameCount + ' 帧 · ' + wsTimeSec.toFixed(3) + ' s' :
          wsConnected ? 'Timer 等待时钟' : 'Timer 未连接'}</span>}
        {onExpand && !grid && <span className="text-text-muted">仅预览</span>}
        {grid && <button className="ml-auto text-accent-green" onClick={() => setGrid('')}>返回实时画面</button>}
        <button className={(grid ? '' : 'ml-auto ') + 'text-accent-blue disabled:opacity-40'}
          disabled={loading || !mapCode || !image} onClick={captureGrid}
          title={mapCode ? '截取当前画面并标注地图坐标' : onExpand ? '获取关卡后可用' : '选择时间轴后可用'}>
          {loading ? '生成中…' : grid ? '重新截图' : '坐标截图'}
        </button>
        {onExpand && <button className="text-text-primary hover:text-accent-blue" onClick={onExpand}>
          {expanded ? '返回控制台' : '放大画面'}
        </button>}
      </div>
      <div className="relative flex-1 min-h-0 flex items-center justify-center">
        {image ? <img src={image} className="absolute inset-0 w-full h-full object-contain"
          alt={grid ? '地图坐标截图' : '实时游戏画面'} /> :
          <span className="text-text-muted text-sm">{preview?.error || '请打开明日方舟 PC 客户端或 MuMu 模拟器'}</span>}
        {error && <div className="absolute bottom-2 bg-black/80 rounded px-3 text-red-400">{error}</div>}
      </div>
    </section>
  )
}
