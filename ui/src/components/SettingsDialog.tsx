import { useEffect, useState } from 'react'
import type { AppConfig, WSStatus } from '../hooks/useBackend'

const TIMER_V2 = 'ws://127.0.0.1:8765/v2/game'

interface SettingsDialogProps {
  open: boolean
  getConfig: () => Promise<AppConfig>
  updateConfig: (patch: Partial<AppConfig>) => Promise<boolean>
  getWsStatus: () => Promise<WSStatus>
  restartWsSource: (url?: string) => Promise<boolean>
  wsStatus: WSStatus | null
  onDismiss: () => void
}

/**
 * Settings modal. Loaded lazily when ``open`` flips to true so a slow
 * filesystem read doesn't stall app startup.
 *
 * Edits the MuMu install path + instance index (the bits that were hardcoded
 * before) and the WebSocket time-source URL (the sole game-time provider).
 * New fields go here as more settings move out of `src/config.py`.
 */
export function SettingsDialog({
  open,
  getConfig,
  updateConfig,
  getWsStatus,
  restartWsSource,
  wsStatus,
  onDismiss,
}: SettingsDialogProps) {
  const [client, setClient] = useState<'auto' | 'pc' | 'mumu'>('auto')
  const [path, setPath] = useState('')
  const [instance, setInstance] = useState(0)
  const [captureType, setCaptureType] = useState<string>('auto')
  const [windowName, setWindowName] = useState('MuMu模拟器12')
  const [subWindowName, setSubWindowName] = useState('MuMuPlayer')
  const [wsUrl, setWsUrl] = useState(TIMER_V2)
  const [wsStatusSnap, setWsStatusSnap] = useState<WSStatus | null>(null)
  const [reconnecting, setReconnecting] = useState(false)
  const [loading, setLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [savedAt, setSavedAt] = useState<number | null>(null)

  useEffect(() => {
    if (!open) return
    let cancelled = false
    setLoading(true)
    getConfig()
      .then((cfg) => {
        if (cancelled) return
        setClient(cfg?.game_client ?? 'auto')
        setPath(cfg?.mumu?.install_path ?? '')
        setInstance(typeof cfg?.mumu?.instance_index === 'number' ? cfg.mumu.instance_index : 0)
        setCaptureType(cfg?.capture_type ?? 'auto')
        setWindowName(cfg?.mumu?.window_name ?? 'MuMu模拟器12')
        setSubWindowName(cfg?.mumu?.sub_window_name ?? 'MuMuPlayer')
        setWsUrl(cfg?.time_source?.ws_url ?? TIMER_V2)
      })
      .catch(() => {})
      .finally(() => { if (!cancelled) setLoading(false) })
    getWsStatus().then((s) => { if (!cancelled) setWsStatusSnap(s) }).catch(() => {})
    return () => { cancelled = true }
  }, [open, getConfig, getWsStatus])

  // Live-update the connection badge from the pushed ws_status events.
  useEffect(() => { setWsStatusSnap(wsStatus) }, [wsStatus])

  if (!open) return null

  const handleSave = async () => {
    setSaving(true)
    try {
      const ok = await updateConfig({
        game_client: client,
        capture_type: captureType,
        mumu: {
          install_path: path.trim(),
          instance_index: Number.isFinite(instance) ? instance : 0,
          window_name: windowName.trim() || 'MuMu模拟器12',
          sub_window_name: subWindowName.trim() || 'MuMuPlayer',
        },
        time_source: {
          ws_url: wsUrl.trim() || TIMER_V2,
        },
      })
      if (ok) setSavedAt(Date.now())
    } finally {
      setSaving(false)
    }
  }

  const handleReconnect = async () => {
    setReconnecting(true)
    try {
      await restartWsSource(wsUrl.trim() || undefined)
    } finally {
      setReconnecting(false)
    }
  }

  return (
    <div
      className="fixed inset-0 z-[9100] flex items-center justify-center"
      style={{ background: 'rgba(0,0,0,0.6)' }}
      onMouseDown={onDismiss}
    >
      <div
        className="w-[490px] max-h-[92vh] overflow-y-auto rounded-lg border border-border-panel bg-panel shadow-2xl p-5 flex flex-col gap-4"
        onMouseDown={(e) => e.stopPropagation()}
      >
        <div className="text-text-primary text-sm font-medium">设置</div>

        {loading ? (
          <div className="text-xs text-text-dim italic">读取配置中…</div>
        ) : (
          <>
            <div className="flex flex-col gap-1.5">
              <label className="text-xs text-text-dim" htmlFor="game-client">游戏客户端</label>
              <select id="game-client" value={client}
                onChange={e => setClient(e.target.value as typeof client)}
                className="bg-[#0B0F13] border border-border-panel rounded px-3 py-2 text-sm">
                <option value="auto">自动选择 · PC 优先，其次 MuMu</option>
                <option value="mumu">MuMu 模拟器 12</option>
                <option value="pc">明日方舟 PC 国服（实验性）</option>
              </select>
            </div>
            {client === 'pc' ? (
              <p className="text-xs text-text-dim leading-relaxed">
                自动识别明日方舟窗口，使用 Windows 图形捕获。PC 时间轴回放和 MCP 通过窗口消息输入，不移动系统鼠标。
                仅向游戏窗口发送消息，不移动或切换窗口。建议使用 16∶9 窗口，并在微风的工具包中选择 PC。
              </p>
            ) : <>
            <div className="flex flex-col gap-1.5">
              <label className="text-xs text-text-dim">MuMu 模拟器安装目录</label>
              <input
                value={path}
                onChange={(e) => setPath(e.target.value)}
                placeholder={'例：D:\\Program Files\\Netease\\MuMu Player 12'}
                className="w-full bg-[#0B0F13] border border-border-panel rounded px-3 py-1.5 text-sm text-text-primary font-mono outline-none focus:border-accent-blue/60"
              />
              <div className="text-[11px] text-text-dim leading-relaxed">
                指向 MuMu Player 12 的根目录（包含 <span className="font-mono">nx_device</span> /
                <span className="font-mono"> nx_main</span> /
                <span className="font-mono"> shell</span> 子目录中的任一）。修改后需重启 ArkLoop——
                MuMu DLL 句柄在首次截图时缓存。
              </div>
            </div>

            <div className="flex gap-3">
              <div className="flex flex-col gap-1.5 flex-1">
                <label className="text-xs text-text-dim">MuMu 父窗口标题</label>
                <input
                  value={windowName}
                  onChange={(e) => setWindowName(e.target.value)}
                  placeholder="MuMu模拟器12"
                  className="w-full bg-[#0B0F13] border border-border-panel rounded px-3 py-1.5 text-sm text-text-primary font-mono outline-none focus:border-accent-blue/60"
                />
              </div>
              <div className="flex flex-col gap-1.5 flex-1">
                <label className="text-xs text-text-dim">渲染子窗口标题</label>
                <input
                  value={subWindowName}
                  onChange={(e) => setSubWindowName(e.target.value)}
                  placeholder="MuMuPlayer"
                  className="w-full bg-[#0B0F13] border border-border-panel rounded px-3 py-1.5 text-sm text-text-primary font-mono outline-none focus:border-accent-blue/60"
                />
              </div>
            </div>
            <div className="text-[11px] text-text-dim leading-relaxed -mt-2">
              如果 MuMu 改名 / 多开 / 海外版导致窗口找不到，按 Win+R 输入
              <span className="font-mono"> spy++ </span>或运行下面这条命令把真实标题填进来：
              <div className="font-mono text-[10px] bg-[#0B0F13] px-2 py-1 rounded mt-1 border border-border-panel break-all">
                python -c "import win32gui; p=win32gui.FindWindow(None,'MuMu模拟器12'); c=[]; win32gui.EnumChildWindows(p, lambda h,l: l.append((h, win32gui.GetClassName(h), win32gui.GetWindowText(h))), c); [print(x) for x in c]"
              </div>
              现在只按填写的标题精确匹配，若找不到会直接报错，不再回退到类名 / 最大子窗口启发式。
            </div>

            <div className="flex gap-3">
              <div className="flex flex-col gap-1.5 flex-1">
                <label className="text-xs text-text-dim">实例索引</label>
                <input
                  type="number"
                  min={0}
                  value={instance}
                  onChange={(e) => {
                    const v = parseInt(e.target.value, 10)
                    setInstance(Number.isFinite(v) && v >= 0 ? v : 0)
                  }}
                  className="w-full bg-[#0B0F13] border border-border-panel rounded px-3 py-1.5 text-sm text-text-primary font-mono outline-none focus:border-accent-blue/60"
                />
              </div>
              <div className="flex flex-col gap-1.5 flex-1">
                <label className="text-xs text-text-dim">截图后端</label>
                <select
                  value={captureType}
                  onChange={(e) => setCaptureType(e.target.value)}
                  className="w-full bg-[#0B0F13] border border-border-panel rounded px-3 py-1.5 text-sm text-text-primary outline-none focus:border-accent-blue/60"
                >
                  <option value="auto">auto（DLL 失败回退 Win32）</option>
                  <option value="mumu">mumu（强制 DLL）</option>
                  <option value="win32">win32（强制 BitBlt）</option>
                </select>
              </div>
            </div>

            </>}
            <div className="flex flex-col gap-1.5">
              <div className="flex items-center justify-between">
                <label className="text-xs text-text-dim">时间源 WebSocket 地址</label>
                <span
                  className={`text-[11px] font-mono px-2 py-0.5 rounded border ${
                    wsStatusSnap?.connected
                      ? 'text-accent-green border-accent-green/40 bg-accent-green/10'
                      : 'text-text-dim border-border-panel bg-[#0B0F13]'
                  }`}
                >
                  {wsStatusSnap?.connected ? '已连接' : '未连接'}
                  {wsStatusSnap && !wsStatusSnap.mem_ok && wsStatusSnap.connected ? '（无有效时钟）' : ''}
                </span>
              </div>
              <div className="flex gap-2">
                <input
                  value={wsUrl}
                  onChange={(e) => setWsUrl(e.target.value)}
                  placeholder={TIMER_V2}
                  className="flex-1 bg-[#0B0F13] border border-border-panel rounded px-3 py-1.5 text-sm text-text-primary font-mono outline-none focus:border-accent-blue/60"
                />
                <button
                  onClick={handleReconnect}
                  disabled={reconnecting}
                  className="px-3 py-1.5 rounded text-sm text-text-primary border border-border-panel hover:border-accent-blue/40 transition-colors disabled:opacity-40 whitespace-nowrap"
                >
                  {reconnecting ? '重连中…' : '测试连接'}
                </button>
              </div>
              <div className="text-[11px] text-text-dim leading-relaxed">
                <button className="text-accent-blue hover:underline" onClick={() => setWsUrl(TIMER_V2)}>
                  填入微风的工具包 v2 地址
                </button>
                <div>请启用本地 WS 服务。订阅 battle，最高 60 Hz。测试连接会立即保存地址。</div>
                {wsStatusSnap?.mem_ok && (
                  <div>当前来源 {wsStatusSnap.clock_source ?? '旧版'} ·
                    {wsStatusSnap.rate_hz ? ' ' + wsStatusSnap.rate_hz + ' Hz · ' : ' '}
                    {wsStatusSnap.paused == null ? '暂停状态未知' : wsStatusSnap.paused ? '已暂停' : '未暂停'}
                  </div>
                )}
              </div>
            </div>
          </>
        )}

        <div className="flex items-center justify-between gap-2 pt-1">
          <span className="text-xs text-accent-green">
            {savedAt ? '已保存 · 重启后生效' : ''}
          </span>
          <div className="flex gap-2">
            <button
              onClick={onDismiss}
              className="px-4 py-1.5 rounded text-sm text-text-muted border border-border-panel hover:border-accent-blue/40 hover:text-text-primary transition-colors"
            >
              关闭
            </button>
            <button
              onClick={handleSave}
              disabled={saving || loading}
              className="px-4 py-1.5 rounded text-sm text-white font-medium bg-accent-blue/80 hover:bg-accent-blue disabled:opacity-40 transition-colors"
            >
              {saving ? '保存中…' : '保存'}
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}
