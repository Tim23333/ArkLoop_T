import { useState } from 'react'
import type { PyWebviewApi } from '../hooks/useBackend'
import type { Command, RuntimeAction, RuntimeState } from '../types/runtime'
import type { OperatorInfo } from '../types'
import { Pause, Play } from './Icons'

interface Props {
  api?: PyWebviewApi
  runtime?: RuntimeState
  manual: boolean
  operators: OperatorInfo[]
}

const actionNames: Record<RuntimeAction, string> = {
  pause: '暂停', resume: '恢复', deploy: '部署', skill: '技能', retreat: '撤退',
}
const statuses: Record<string, string> = {
  queued: '排队中', running: '执行中', cancelling: '取消中', completed: '完成',
  missed: '错过目标', cancelled: '已取消', invalidated: '已失效', failed: '失败', uncertain: '待核验',
}
const phases: Record<string, string> = {
  preparing: '准备中', waiting_slow: '等待减速', selecting: '选中干员', slowing: '减速中',
  pausing: '暂停中', stepping: '逐帧逼近', settling: '等待暂停稳定', executing: '输入中', verifying: '核验中', resuming: '恢复中',
}
const operations: Record<string, string> = { SPAWN: '部署', SKILL: '技能', WITHDRAW: '撤退' }

function statusText(status: string, phase?: string) {
  if (status === 'running' && phase && phases[phase]) return phases[phase]
  return statuses[status] ?? status
}

function describe(c: Command) {
  const a = c.action
  return c.run_until ? '运行至暂停' : [actionNames[a.kind], a.operator, a.tile, a.direction].filter(Boolean).join(' ')
}

function acknowledgement(c: Command) {
  if (c.error) return c.error
  if (c.result?.reason) return c.result.reason
  const confirmed = c.result?.paused_frame ?? c.result?.confirmed_frame
  const effect = c.result?.event_frame ?? c.result?.event?.frame
  const source = c.result?.event_frame_source ?? c.result?.event?.frameSource
  const parts = []
  if (confirmed != null) parts.push('确认 ' + confirmed)
  if (c.result?.frame_error != null) {
    const diff = c.result.frame_error
    parts.push(diff === 0 ? '暂停帧命中' : (diff > 0 ? '晚 ' : '早 ') + Math.abs(diff) + ' 帧')
  }
  if (c.result?.slow_confirmed_frame != null) parts.push('减速 ' + c.result.slow_confirmed_frame)
  if (c.result?.step_frames?.length) parts.push('步进 ' + c.result.step_frames.join(' → '))
  if (c.result?.result === 'skill_not_ready') parts.push('技力未就绪')
  if (c.result?.result === 'timer_verified') parts.push('仅时钟确认')
  if (c.result?.result === 'input_sent') parts.push('已发出，待核验')
  if (c.result?.event || effect != null) {
    parts.push(effect == null ? '事件帧未定' : (source === 'timerCacheExact' ? '事件 ' : '估算 ') + effect)
  }
  return parts.join(' · ')
}

function inputBlock(r?: RuntimeState, manual?: boolean) {
  if (manual || r?.manual_busy) return '作战轴正在录制或回放'
  if (!r) return '正在等待控制服务'
  if (!r.enabled) return '启用 MCP 控制后可发送指令'
  if (r.client === 'pc' && (r.input !== 'touch' || !r.helper)) return '请先撤权，再选择后台触控并启用 MCP'
  if (!r.clock_valid || !r.session_id || !r.generation || r.state !== 'playing' || r.frame == null) return '等待有效战局和 Timer 时钟'
  if (r.client === 'pc' && r.foreground !== false) return '请让方舟保持可见并切到后台'
  if (r.stage?.isPractice !== true) return '实时控制台仅向已确认的演习发送指令'
  return ''
}

function validFrame(value: string, current?: number) {
  return /^\d+$/.test(value) && Number.isSafeInteger(+value) && +value > (current ?? 0)
}

function eventsView(runtime?: RuntimeState) {
  const events = (runtime?.events ?? []).filter(e => e.session_id === runtime?.session_id && e.generation === runtime?.generation)
  const timer = runtime?.battle_events ?? []
  return <>
    <h4>调度记录</h4>
    {events.length === 0 && <div className="line-empty">暂无调度事件</div>}
    {events.slice(-12).reverse().map(e => {
      const cmd = runtime?.commands?.find(c => c.command_id === e.command_id)
      return <div className="event-line" key={e.seq} title={e.command_id}>
        <code>{e.frame ?? '#' + e.seq}</code>
        <span className="truncate">{cmd ? describe(cmd) : e.command_id}</span>
        <span className={'status-' + e.status}>{statusText(e.status, e.phase)}</span>
      </div>
    })}
    <h4>Timer 战斗事件</h4>
    {timer.length === 0 && <div className="line-empty">暂无战斗事件</div>}
    {timer.slice().reverse().map((e, i) => <div className="event-line" key={i}>
      <code title={e.frameSource}>{e.frame == null ? '—' : (e.frameSource === 'timerCacheExact' ? '' : '≈') + e.frame}</code>
      <span className="truncate">{e.charName}</span>
      <span>{e.opName && (operations[e.opName] ?? e.opName)}</span>
    </div>)}
  </>
}

export function CommandPanel({ api, runtime: r, manual, operators }: Props) {
  const [pending, setPending] = useState(false)
  const [error, setError] = useState('')
  const [events, setEvents] = useState(false)
  const [target, setTarget] = useState('')
  const [kind, setKind] = useState<RuntimeAction>('pause')
  const [slow, setSlow] = useState('')
  const [tile, setTile] = useState('')
  const [operator, setOperator] = useState('')
  const [direction, setDirection] = useState('右')
  const [edit, setEdit] = useState<{ id: string; revision: number; value: string }>()

  const block = inputBlock(r, manual)
  const disabled = !!block || pending
  const local = (r?.commands ?? []).filter(c => c.session_id === r?.session_id && c.generation === r?.generation)
  const active = local.filter(c => ['queued', 'running', 'cancelling'].includes(c.status))
    .sort((a, b) => Number(a.status === 'queued') - Number(b.status === 'queued') || (a.target_frame ?? 0) - (b.target_frame ?? 0))
  const history = local.filter(c => !['queued', 'running', 'cancelling'].includes(c.status))
  const units = (r?.characters ?? []).flatMap(u => {
    const pos = u.position
    if (!u.alive || !u.name || u.name.startsWith('trap_') || !pos || !Number.isInteger(pos.row) || !Number.isInteger(pos.col)) return []
    return [{ id: u.id, name: u.name, tile: String.fromCharCode(65 + pos.row) + (pos.col + 1) }]
  })
  const reserve = (r?.squad ?? []).filter(m => m.charName && !units.some(u => u.name === m.charName))
  const slowUnit = units.find(u => 'field:' + u.id + ':' + u.tile === slow)
  const slowCard = reserve.find(m => 'card:' + m.charName === slow)
  const slowOptions = slowUnit ? { slow_tile: slowUnit.tile } : slowCard ? { slow_operator: slowCard.charName } : {}
  const slowChanged = !!slow && !slowUnit && !slowCard && (kind === 'pause' || kind === 'deploy')
  const map = r?.stage?.code ? { map_code: r.stage.code } : {}
  const frameOK = validFrame(target, r?.frame)
  const deploy = kind === 'deploy'
  const actionOK = kind === 'pause' || (r?.stage?.code && /^[A-Z][1-9][0-9]?$/.test(tile) && (!deploy || !!operator.trim()))

  async function send(command: string, args: Record<string, unknown>) {
    if (!api || !r?.enabled || !r.session_id || !r.generation || pending || (block && command !== 'battle.cancel')) return
    setPending(true)
    setError('')
    try {
      await api.runtime_command(command, {
        session_id: r.session_id, generation: r.generation,
        request_id: crypto.randomUUID(), ...args,
      })
      setEdit(undefined)
      setEvents(false)
      if (command === 'battle.run_until' || (command === 'battle.submit' && args.target_frame != null)) setTarget('')
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      setPending(false)
    }
  }

  function submit(action: RuntimeAction, frame?: number) {
    const fields = action === 'deploy' ? { tile, ...map, operator: operator.trim(), direction, ...slowOptions }
      : action === 'skill' || action === 'retreat' ? { tile, ...map }
      : frame != null ? { ...map, ...slowOptions } : {}
    void send('battle.submit', {
      action: { kind: action, ...fields }, ...(frame != null && { target_frame: frame }),
      practice_only: true, after: action === 'resume' ? 'resume' : 'hold',
    })
  }

  return <aside className="command-panel">
    <section className="command-composer">
      <div className="command-heading"><h3>战斗控制</h3><span>仅演习</span></div>
      <div className="command-pair">
        <button disabled={disabled || r?.paused === true} onClick={() => submit('pause')}><Pause className="w-2.5" />立即暂停</button>
        <button disabled={disabled || r?.paused === false} onClick={() => submit('resume')}><Play className="w-2.5" />恢复战斗</button>
      </div>
      <div className="command-heading"><label htmlFor="target-frame">指定逻辑帧</label>
        <span>{frameOK ? '距目标 ' + (+target - (r?.frame ?? 0)) + ' 帧' : '绝对帧'}</span>
      </div>
      <div className="command-target">
        <input id="target-frame" inputMode="numeric" value={target} placeholder="目标帧" maxLength={10}
          onChange={e => setTarget(e.target.value)} />
        {[30, 90, 300].map(n => <button key={n} disabled={!r?.clock_valid || r.frame == null}
          title={'按当前帧加 ' + n + ' 帧'} onClick={() => setTarget(String((r?.frame ?? 0) + n))}>+{n}</button>)}
      </div>
      <div className="action-options">
        <select aria-label="预约动作" value={kind} onChange={e => setKind(e.target.value as RuntimeAction)}>
          <option value="pause">暂停</option>
          <option value="deploy">部署</option>
          <option value="skill">技能</option>
          <option value="retreat">撤退</option>
        </select>
        {kind !== 'pause' && <input aria-label="目标格" placeholder="格子 D3" value={tile} maxLength={3}
          onChange={e => setTile(e.target.value.trim().toUpperCase())} />}
        {deploy && <select aria-label="朝向" value={direction} onChange={e => setDirection(e.target.value)}>
          {['右', '下', '左', '上'].map(d => <option key={d} value={d}>朝{d}</option>)}
        </select>}
        {kind === 'pause' && <button disabled={disabled || slowChanged || !frameOK}
          title="登记目标后允许恢复战斗，到帧时尝试暂停"
          onClick={() => send('battle.run_until', { target_frame: Number(target), practice_only: true, ...map, ...slowOptions })}>
          运行至此帧
        </button>}
      </div>
      {deploy && <><input list="operator-options" aria-label="部署干员" placeholder="输入干员名称" value={operator}
        onChange={e => setOperator(e.target.value)} />
        <datalist id="operator-options">{operators.map(o => <option key={o.id} value={o.name} />)}</datalist></>}
      {(kind === 'pause' || deploy) && <select aria-label="减速预选" value={slow} onChange={e => setSlow(e.target.value)}>
        <option value="">减速预选 · {deploy ? '目标干员卡' : '自动选择'}</option>
        {slowChanged && <option value={slow} disabled>预选已变化，请重新选择</option>}
        {units.map(u => <option key={u.id} value={'field:' + u.id + ':' + u.tile}>场上 · {u.tile} {u.name}</option>)}
        {reserve.map(m => <option key={m.charName} value={'card:' + m.charName}>待部署 · {m.charName}</option>)}
      </select>}
      <button className="console-primary" disabled={disabled || slowChanged || !frameOK || !actionOK}
        onClick={() => submit(kind, +target)}>{pending ? '提交中…' : '预约' + actionNames[kind]}</button>
      <div className={'command-note' + (error ? ' failure' : block ? ' blocked' : '')} role="status">
        {error || block || (target && !frameOK ? '目标帧须为大于当前帧的整数'
          : r?.paused ? (kind === 'pause' ? '预约后需恢复战斗，运行至此帧会自动恢复' : '预约后请恢复战斗，到帧执行后保持暂停')
            : '提前 10 帧选中减速，提前 5 帧尝试步进')}
      </div>
    </section>

    <div className="queue-tabs">
      <button aria-pressed={!events} onClick={() => setEvents(false)}>指令队列 <span className="console-count">{active.length}</span></button>
      <button aria-pressed={events} onClick={() => setEvents(true)}>事件日志</button>
    </div>
    <section className="queue-body">
      {events ? eventsView(r) : <>
        {!active.length && !history.length && <div className="queue-empty">
          <svg width="42" height="36" viewBox="0 0 42 36" fill="none" stroke="currentColor" aria-hidden="true">
            <rect x="2" y="3" width="38" height="30" rx="4" />
            {[11, 18, 25].map(y => <path key={y} d={'M9 ' + y + 'h3m4 0h16'} strokeWidth="2" />)}
          </svg>
          暂无指令
        </div>}
        {[...active, ...history].map((c, i) => {
          const changing = edit?.id === c.command_id && c.status === 'queued'
          const own = c.generation === r?.generation && c.session_id === r?.session_id
          const detail = acknowledgement(c)
          return <div key={c.command_id}>
            {i === active.length && <h4>执行记录</h4>}
            <article className="command-entry" title={c.command_id}>
              <div className="entry-title">
                <b className="truncate">{describe(c)}</b>
                <span className={'status-' + c.status}>{statusText(c.status, c.phase)}</span>
              </div>
              <div className="entry-meta">
                {changing ? <>
                  <input aria-label="修改目标帧" value={edit.value} inputMode="numeric" maxLength={10}
                    onChange={e => setEdit({ ...edit, value: e.target.value })} />
                  <button disabled={disabled || !validFrame(edit.value, r?.frame)}
                    onClick={() => send('battle.update', { command_id: c.command_id, expected_revision: edit.revision,
                      target_frame: +edit.value })}>保存</button>
                  <button onClick={() => setEdit(undefined)}>返回</button>
                </> : <>
                  <span>{c.target_frame != null ? '目标 ' + c.target_frame : '立即执行'} · 受理 {c.accepted_frame ?? '—'}</span>
                  {own && c.status === 'queued' && c.target_frame != null &&
                    <button disabled={disabled} onClick={() => setEdit({ id: c.command_id, revision: c.revision,
                      value: String(c.target_frame) })}>改帧</button>}
                  {own && ['queued', 'running'].includes(c.status) &&
                    <button disabled={pending || !r?.enabled} onClick={() => send('battle.cancel',
                      { command_id: c.command_id, expected_revision: c.revision })}>取消</button>}
                </>}
              </div>
              {detail && <p className={c.error ? 'failure' : ''}>{detail}</p>}
            </article>
          </div>
        })}
      </>}
    </section>
  </aside>
}
