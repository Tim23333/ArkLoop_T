import { useState } from 'react'
import type { ControlStatus } from '../types/runtime'
import { version } from '../../package.json'
import type { PyWebviewApi } from '../hooks/useBackend'
import { McpGuide } from './McpGuide'
import { Settings } from './Icons'

interface Props {
  api?: PyWebviewApi
  live: boolean
  onSwitch: (live: boolean) => void
  onSettings: () => void
  manual: boolean
  control?: ControlStatus
  changing: boolean
  onToggle: (input: string) => void
}

export function ControlHeader({ api, live, onSwitch, onSettings, manual, control, changing, onToggle }: Props) {
  const [input, setInput] = useState('touch')
  const pc = control?.client === 'pc'
  return (
    <header className="control-header">
      <div className="control-brand">
        <svg viewBox="0 0 32 32" width="27" height="27" fill="currentColor" aria-hidden="true">
          <path d="M2 27 14 5h5L7 27zm9 0 5.5-10 3 5.5-2.5 4.5zm10-19 10 19h-6l-7-13z" />
        </svg>
        ArkLoop <small>v{version}</small>
      </div>
      <nav aria-label="工作区">
        <button aria-pressed={live} onClick={() => onSwitch(true)}>实时控制</button>
        <button aria-pressed={!live} onClick={() => onSwitch(false)}>作战轴{manual && ' · 进行中'}</button>
      </nav>
      <div className="control-connections">
        {control && <>
          {live && control.avatar_mode && <span title="当前头像识别模式">{control.avatar_mode.toUpperCase()} 识别</span>}
          <span>{pc ? 'PC 国服' : 'MuMu 12'}</span>
          {control.enabled ? (
            <>
              {pc && <span title={control.input === 'touch' ? '请保持游戏在后台且画面无遮挡' : '窗口消息输入'}>
                {control.input === 'touch' ? '后台触控' : control.input === 'post' ? 'PostMessage' : 'SendMessage'}
                <span className="control-helper">{control.helper ? ' · 助手已连接' : ' · 普通权限'}</span>
              </span>}
              <span className="console-ready" title="已授权本机 AI 查看画面并向游戏发送输入">● MCP 已授权</span>
            </>
          ) : pc && (
            <select aria-label="PC 窗口输入方式" value={input} onChange={e => setInput(e.target.value)}>
              <option value="touch">后台触控 · 无遮挡 · UAC</option>
              <option value="helper">窗口消息 · UAC</option>
              <option value="post">后台消息 · PostMessage</option>
              <option value="send">后台消息 · SendMessage</option>
            </select>
          )}
        </>}
      </div>
      <McpGuide api={api} onStop={control?.enabled ? () => onToggle(input) : undefined} changing={changing} />
      <button className="control-settings" title="设置" aria-label="设置" onClick={onSettings}>
        <Settings className="w-[17px] h-[17px]" />
      </button>
      {control && (
        <button disabled={changing || (!control.enabled && manual)}
          title={control.enabled ? '中止 MCP 输入并撤销本次授权' : '允许本机 AI 观察画面和控制游戏'}
          className={control.enabled ? 'console-stop' : 'console-primary'} onClick={() => onToggle(input)}>
          {changing ? '切换中…' : control.enabled ? '■ 急停并撤权' : '启用 MCP 控制'}
        </button>
      )}
    </header>
  )
}
