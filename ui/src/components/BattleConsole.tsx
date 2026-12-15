import { memo, useEffect, useState } from 'react'
import type { PyWebviewApi } from '../hooks/useBackend'
import type { RuntimeState, Unit } from '../types/runtime'
import type { OperatorInfo } from '../types'
import { formatGameTime } from '../utils/timeline'
import { CommandPanel } from './CommandPanel'
import { Workspace } from './Workspace'

interface Props {
  api?: PyWebviewApi
  runtime?: RuntimeState
  connected: boolean
  manual: boolean
  operators: OperatorInfo[]
  captureGrid: (code: string) => Promise<string>
  getAvatar: (name: string) => Promise<string>
}

function Meter({ value, max, kind }: { value?: number; max?: number; kind: 'HP' | 'SP' }) {
  const ratio = value != null && max ? Math.max(0, Math.min(1, value / max)) : null
  return <div className="unit-meter" title={ratio == null ? kind + ' 未提供' : kind + ' ' + Math.round(value!) + ' / ' + max}>
    <i className={kind === 'SP' ? 'meter-sp' : ratio != null && ratio < .3 ? 'meter-low' : 'meter-hp'}
       style={{ width: (ratio ?? 0) * 100 + '%' }} />
  </div>
}

function UnitCard({ unit, getAvatar }: { unit: Unit; getAvatar: Props['getAvatar'] }) {
  const [avatar, setAvatar] = useState('')
  useEffect(() => {
    let active = true
    getAvatar(unit.name).then(url => { if (active) setAvatar(url) }).catch(() => {})
    return () => { active = false }
  }, [getAvatar, unit.name])
  const pos = unit.position
  const tile = pos && Number.isInteger(pos.row) && Number.isInteger(pos.col)
    ? String.fromCharCode(65 + pos.row) + (pos.col + 1) : '—'
  const sp = unit.sp ?? unit.skill?.current_sp
  const maxSp = unit.maxSp ?? unit.skill?.max_sp
  const casting = unit.skill?.casting === true
  const ready = !casting && unit.skill?.ready !== false && sp != null && maxSp != null && maxSp > 0 && sp >= maxSp
  return <li>
    <span className="unit-avatar">{avatar ? <img src={avatar} alt="" /> : unit.name.slice(0, 1)}</span>
    <div className="flex-1 min-w-0">
      <div className="flex items-center gap-1 mb-1.5">
        <span className="truncate text-text-primary" title={unit.name}>{unit.name}</span>
        <span className="ml-auto font-mono text-text-muted">{tile}</span>
      </div>
      <Meter value={unit.hp} max={unit.maxHp} kind="HP" />
      <Meter value={sp} max={maxSp} kind="SP" />
      <div className="unit-caption">
        <span>{unit.hp != null ? Math.round(unit.hp) + ' HP' : 'HP —'}</span>
        <span className={ready ? 'console-gold' : ''}>{casting ? '施放中' : sp != null ? Math.floor(sp) + '/' + (maxSp ?? '—') + ' SP' : 'SP —'}</span>
      </div>
    </div>
  </li>
}

function BattleStatus({ runtime: r, connected }: Pick<Props, 'runtime' | 'connected'>) {
  const valid = r?.clock_valid
  const status = !valid ? '等待时钟' : r.state === 'finished' ? '已结束' : r.paused === true ? '已暂停'
    : r.paused === false ? '运行中' : '暂停状态未知'
  return <div className="battle-status">
    <div className="stage-id">
      <div className="flex items-center gap-2 min-w-0">
        <strong className="truncate">{r?.stage?.code ? [r.stage.code, r.stage.name].join(' ') : '等待关卡'}</strong>
        {r?.stage?.isPractice != null && <span className="stage-mode">{r.stage.isPractice ? '演习' : '非演习'}</span>}
      </div>
      <div className="flex items-center text-xs gap-2 text-text-muted">
        <span title={r?.session_id || ''} className="font-mono select-text">
          {r?.session_id ? '#' + r.session_id.replace(/^session-/, '').slice(0, 8) : '尚未绑定战局'}
        </span>
        {r?.client === 'pc' && <span>{r.foreground == null ? '焦点未知' : r.foreground ? '前台' : '后台'}</span>}
      </div>
    </div>
    <div className="battle-metric frame-value"><span>逻辑帧</span><b>{valid ? r.frame ?? '—' : '—'}</b></div>
    <div className="battle-metric"><span>游戏时间</span><b>{valid && r.seconds != null ? formatGameTime(r.seconds) : '—'}</b></div>
    <div className="battle-metric"><span>时间倍率</span>
      <b>{valid && r.time_scale != null ? Number(r.time_scale.toFixed(2)) + '×' : '—'}</b>
    </div>
    <div className="clock-status">
      <span className={valid ? 'console-ready' : ''}>● Timer {valid ? '同步' : connected ? '已连接' : '未连接'}</span>
      <b className={r?.paused ? 'console-gold' : ''}>{status}</b>
    </div>
  </div>
}

export const BattleConsole = memo(function BattleConsole({ api, runtime, manual, connected, operators, captureGrid, getAvatar }: Props) {
  const [expanded, setExpanded] = useState(false)
  const units = (runtime?.characters ?? []).filter(u => u.alive && u.name && !u.name.startsWith('trap_'))
  return <main className={'battle-console' + (expanded ? ' expanded' : '')}>
    <div className="battle-viewport">
      <BattleStatus runtime={runtime} connected={connected} />
      <Workspace api={api} mapCode={runtime?.stage?.code} onCapture={captureGrid}
        expanded={expanded} onExpand={() => setExpanded(v => !v)} />
      {!expanded && <section className="unit-strip">
        <div className="flex items-center text-xs mb-2 gap-2"><strong>在场干员</strong>
          <span className="console-count">{units.length}</span>
          <span className="ml-auto text-text-muted">生命值 <i className="meter-hp" />　技力 <i className="meter-sp" /></span>
        </div>
        {units.length ? <ul>{units.map(u => <UnitCard key={u.id} unit={u} getAvatar={getAvatar} />)}</ul>
          : <div className="unit-empty">暂无在场干员数据</div>}
      </section>}
    </div>
    {!expanded && <CommandPanel key={(runtime?.session_id ?? '') + '/' + (runtime?.generation ?? '')}
      api={api} runtime={runtime} manual={manual} operators={operators} />}
  </main>
})
