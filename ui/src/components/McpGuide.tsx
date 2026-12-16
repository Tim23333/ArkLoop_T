/// <reference types="vite/client" />
import { useRef, useState } from 'react'
import type { PyWebviewApi } from '../hooks/useBackend'
import template from '../../../docs/ArkLoop-MCP.md?raw'

interface Props {
  api?: PyWebviewApi
  onStop?: () => void
  changing: boolean
}

export function McpGuide({ api, onStop, changing }: Props) {
  const dialog = useRef<HTMLDialogElement>(null)
  const body = useRef<HTMLTextAreaElement>(null)
  const [guide, setGuide] = useState('')
  const [local, setLocal] = useState(false)
  const [message, setMessage] = useState('')

  async function open() {
    setMessage('')
    setGuide('')
    setLocal(false)
    dialog.current?.showModal()
    if (body.current) body.current.scrollTop = 0
    try {
      if (!api) throw new Error()
      setGuide(await api.get_mcp_guide())
      setLocal(true)
    } catch {
      setGuide(template)
    }
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(guide)
    } catch {
      body.current?.select()
      if (!document.execCommand('copy')) {
        setMessage('已选中全文，请按 Ctrl+C 复制')
        return
      }
    }
    setMessage('已复制，可以粘贴给 AI')
  }

  async function save() {
    setMessage('')
    try {
      if (await api?.save_mcp_guide()) setMessage('已保存，可把文件发给 AI')
    } catch {
      setMessage('保存失败，请复制全文或另选 .md 文件')
    }
  }

  return <>
    <button className="mcp-guide-trigger" aria-haspopup="dialog" onClick={open}>MCP 接入说明</button>
    <dialog className="mcp-guide" ref={dialog} aria-labelledby="mcp-title">
      <div className="mcp-guide-head">
        <h2 id="mcp-title">MCP 服务器接入说明</h2>
        {onStop && <button className="console-stop" disabled={changing} onClick={onStop}>■ 急停并撤权</button>}
        <button className="control-settings" aria-label="关闭说明" onClick={() => dialog.current?.close()}>×</button>
      </div>
      <p>把这份说明发给 AI，让它帮你接入 ArkLoop。</p>
      <span>{!guide ? '正在读取说明…' : local ? '已填入本机程序路径，请只发给可信的 AI。' : '也可将完整解压目录交给 AI，让它先读 README.md。'}</span>
      <textarea ref={body} readOnly spellCheck={false} aria-label="发给 AI 的完整说明" value={guide} />
      <div className="mcp-guide-actions">
        <span role="status">{message}</span>
        {local && <button className="mcp-guide-trigger" onClick={save}>另存为 .md</button>}
        <button className="console-primary" disabled={!guide} onClick={copy}>复制给 AI</button>
      </div>
    </dialog>
  </>
}
