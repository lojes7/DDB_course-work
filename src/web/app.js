'use strict';
// Render server values as text nodes. The raw object is available on demand for independent checks.
const el = (id) => document.getElementById(id);
const nodeNames = {
  A: 'A 仓',
  B: 'B 仓',
  coordinator: '协调者',
};
const phaseNames = {
  before_commit: '写提交记录前',
  after_commit: '提交已落盘',
  checkpoint: '检查点尚未结束',
  redo: '恢复正在重做',
  undo_clr: '第一条撤销补偿已落盘',
  participant_prepared: '参与者已准备',
  coordinator_decided: '全局决议已落盘',
  saga_debited: '源仓已扣减',
  saga_compensation: '补偿已生效',
};
const verdictNames = {
  valid: '存在合法的操作顺序',
  invalid: '发现违反实时顺序的读写',
  sample_clear: '抽中的键未发现反例',
  cycle: '发现事务依赖环',
  acyclic: '本组版本依赖无环',
  satisfied: '业务回执满足库存约束',
  violated: '发现库存约束违规',
  unknown: '现有记录不足以判定',
};
const stages = {
  intent: '登记调拨意图',
  commit_decision: '写下全局提交决议',
  abort_decision: '写下全局撤销决议',
  done: '调拨完成',
  aborted: '调拨已撤销',
  debited: '源仓已扣减',
  compensating: '进入补偿',
  compensated: '返还源仓完成',
};
const cases = {
  T00: '启动与节点隔离',
  T01: '读己之写与墓碑',
  T02: 'RC 与 SI 可见性',
  T03: '按 LSN 查库存',
  T04: '对照 SQLite',
  E01a: '提交前崩溃',
  E01b: '提交后丢失回执',
  E01c: '检查点中断',
  E01d: '重做时再次崩溃',
  E02: '撤销时再次崩溃',
  E03: '写偏差与修复',
  E04: '两阶段提交与决议',
  E05: 'Saga 在途与补偿',
  E06: '组提交与刷盘',
  E07: '可线性化的正例',
  E08: '先读新值又读旧值',
  E09: '定位依赖环',
  E10: '用原生历史联合验证',
  E11: '压缩和抽样',
  M01: '性能与规模测量',
  M02: '六维架构选型',
  D01: '浏览器与接口演示',
  D02: '独立目录复演',
  BASE: 'SQLite 业务基线',
  'AUDIT-PERF': '检查器计时',
  LIVE: '交互实验记录',
};
const checks = {
  values: '恢复后两键的库存',
  stable: '再次重启后的库存',
  unique_clr: '被撤销的原始日志位置',
  resumed: '沿下一位置继续撤销',
  undone: '补偿记录数',
  durable_commit: '持久提交状态',
  known_ack_and_lost_reply: '已确认库存与丢失回执',
  fallback: '采用的完整检查点',
  redo_reentered: '重新进入重做',
  uninterrupted_control: '与不中断恢复对照',
  broken: '普通快照下的库存',
  fixed: '加约束锁后的库存',
  cycle: '定位闭环',
  repaired_graph: '修复后的依赖图',
  lock_rejected: '冲突锁请求被拒绝',
  manual_before: '重启前历史读值',
  manual_after: '重启后历史读值',
  own: '事务读到自己的写入',
  hidden: '其他读者看到的值',
  committed: '提交后的库存',
  tombstone: '删除后的库存',
  reborn: '重新创建后的库存',
  aborted: '回滚后的状态',
  rc: '读已提交的两次读值',
  snapshot: '快照隔离的两次读值',
  writer_returned: '读者结束前写者已返回',
  conflict: '重合写入被拒绝',
  prepared: '准备状态',
  preserved: '重启保留准备态',
  pending_inventory: '未决期间的盘点',
  decision: '协调者持久决议',
  atomic: '两仓最终库存',
  retry: '重试命中原收据',
  rejection: '超额请求被拒绝',
  success: '正常调拨后的库存',
  in_transit: '在途阶段、两仓库存与合计',
  compensation: '补偿后的库存',
  once: '补偿实际提交次数',
  retry_rejected: '已补偿请求重试结果',
  single_durability: '逐笔刷盘后的持久值',
  durability: '组提交后的持久值',
  equal_work: '两个配置的工作量',
  ack_order: '应答均晚于刷盘',
  shared_flush: '多笔事务共享刷盘',
  independent_fixture: '判定与独立标注相符',
  real_sigkill: '故障命中并观察到进程退出',
  business: '业务回执约束',
  transfer: '调拨结果',
  compensated_transfer: '失败调拨完成补偿',
  repair: '修复后约束',
  repaired: '修复后约束',
  violation: '无保护时的约束',
  register: '单键检查',
  audit_replay: '检查输入及结果可复算',
  source_links: '原始资料可追溯',
  dimensions: '比较维度数',
  selection: '选型依据',
  same_outputs: '与参考业务结果一致',
  explicit_rollback: '显式回滚结果',
  same_deleted: '双方删除结果',
  roundtrip: '无损往返',
  storage_samples: '提交样本数',
  sizes: '测量的历史规模',
  durable: '重启时读出的持久值',
  recovery_phases: '恢复分项均有测量',
  evidence_index: '证据索引存在',
  report: '报告有效',
  clean_start: '独立目录启动与复算',
  crash_replay: '独立目录故障复演',
  counterexample_replay: '独立目录反例复演',
  browser_controls: '浏览器操作',
  page: '页面可达',
  clock: '目标位置的历史库存',
  fault: '实际命中故障点',
  restored: '恢复后的盘点',
  audit: '业务检查结果',
  counterexample: '反例判定',
  after_restart: '重启后的库存',
  compression: '压缩后解压得到相同历史',
  deduplicated: '重复请求只执行一次',
  detection: '抽样发现已知异常',
  distinct_storage: '两个仓库使用独立存储',
  exact: '精确检查识别已知反例',
  initial_and_final: '初始与最终盘点',
  insufficient_rejected: '库存不足时拒绝调拨',
  new_process: '重启后获得新的进程',
  observed_sigkill: '记录了实际的强制退出',
  page_served: '浏览器页面可访问',
  read_after_restart: '重启后读取已提交的值',
  recorded: '原始观测已记录',
  register_projections: '历史可按寄存器分别检查',
  same_directory: '重启沿用原数据目录',
  samples: '测量包含所需样本',
  sampling_record: '保存了每轮抽样记录',
  supervisor_survived: '故障后监督进程继续运行',
  three_processes: '两仓和协调者分别运行',
};
const bool = (v) => (v ? '是' : '否');
function word(v) {
  if (v === null) return '不存在';
  if (v === undefined) return '未记录';
  if (typeof v === 'boolean') return bool(v);
  if (Array.isArray(v)) return v.map(word).join(' ／ ') || '无';
  if (typeof v === 'object')
    return (
      Object.entries(v)
        .map(([k, x]) => (nodeNames[k] || k) + ' ' + word(x))
        .join('，') || '无'
    );
  return typeof v === 'string'
    ? verdictNames[v] ||
        stages[v] ||
        phaseNames[v] ||
        { prepared: '已准备', committed: '已提交', unavailable: '暂不可用' }[v] ||
        v
    : String(v);
}
function tag(name, txt = '', cls = '') {
  const n = document.createElement(name);
  n.textContent = txt;
  if (cls) n.className = cls;
  return n;
}
function box(...nodes) {
  const n = tag('div');
  n.append(...nodes);
  return n;
}
function title(s, bad = false) {
  return tag('p', s, 'headline ' + (bad ? 'bad' : 'good'));
}
function text(s) {
  return tag('p', s);
}
function source(s) {
  return tag('p', s, 'source');
}
function metrics(pairs) {
  const n = tag('div', '', 'metrics');
  for (const [k, v] of pairs) {
    const m = tag('div', '', 'metric');
    m.append(tag('span', k), tag('b', word(v)));
    n.append(m);
  }
  return n;
}
function disclosure(label, content) {
  const n = tag('details');
  n.append(tag('summary', label), content);
  return n;
}
function raw(value) {
  const n = tag('details');
  n.className = 'raw';
  n.append(tag('summary', '查看原始 JSON'));
  n.addEventListener('toggle', () => {
    if (n.open && !n.querySelector('pre')) n.append(tag('pre', JSON.stringify(value, null, 2)));
  });
  return n;
}
function table(headers, rows) {
  const sc = tag('div', '', 'scroller'),
    t = tag('table'),
    h = t.createTHead().insertRow(),
    b = t.createTBody();
  for (const label of headers) h.append(tag('th', label));
  for (const values of rows) {
    const row = b.insertRow();
    for (const v of values) row.append(tag('td', word(v)));
  }
  sc.append(t);
  return sc;
}
function actionButton(label, action) {
  const b = tag('button', label);
  b.type = 'button';
  b.onclick = action;
  return b;
}
function block(heading, ...children) {
  const b = tag('div', '', 'proof-block');
  b.append(tag('h4', heading), ...children);
  return b;
}

// One player traverses recorded milestones. Playback never issues a transaction or repeats a fault.
function player(steps) {
  const frame = tag('div', '', 'player');
  if (!steps.length) {
    frame.append(text('此次没有可回放的步骤。'));
    return frame;
  }
  let current = 0,
    timer = null;
  const strip = tag('div', '', 'step-strip'),
    body = tag('div', '', 'step-content'),
    ctrl = tag('div', '', 'player-controls'),
    count = tag('span');
  const play = actionButton('播放过程', () => {
    if (timer) {
      stop();
      return;
    }
    if (current === steps.length - 1) show(0);
    timer = setInterval(() => {
      if (!frame.isConnected || current === steps.length - 1) {
        stop();
        return;
      }
      show(current + 1);
    }, 1500);
    play.textContent = '暂停';
  });
  function stop() {
    clearInterval(timer);
    timer = null;
    play.textContent = '播放过程';
  }
  const prev = actionButton('上一步', () => {
      stop();
      show(current - 1);
    }),
    next = actionButton('下一步', () => {
      stop();
      show(current + 1);
    });
  steps.forEach(([s], i) => {
    const n = actionButton(i + 1 + ' · ' + s, () => {
      stop();
      show(i);
    });
    n.title = s;
    n.setAttribute('aria-label', '第 ' + (i + 1) + ' 步，' + s);
    strip.append(n);
  });
  function show(i) {
    current = i;
    const [name, detail] = steps[i];
    body.replaceChildren(tag('h4', name), text(detail));
    count.textContent = i + 1 + ' / ' + steps.length;
    Array.from(strip.children).forEach((n, j) => {
      if (j === i) n.setAttribute('aria-current', 'step');
      else n.removeAttribute('aria-current');
    });
    prev.disabled = i === 0;
    next.disabled = i === steps.length - 1;
    const active = strip.children[i];
    if (frame.isConnected && active.offsetLeft < strip.scrollLeft) strip.scrollLeft = active.offsetLeft;
    if (
      frame.isConnected &&
      active.offsetLeft + active.offsetWidth > strip.scrollLeft + strip.clientWidth
    )
      strip.scrollLeft = active.offsetLeft + active.offsetWidth - strip.clientWidth;
    if (next.disabled) stop();
  }
  play.disabled = steps.length < 2;
  ctrl.append(prev, play, next, count);
  frame.append(strip, body, ctrl);
  show(0);
  return frame;
}
const walLabels = {
  BEGIN: '开始事务',
  UPDATE: '暂写版本',
  COMMIT: '提交事务',
  CLR: '记录撤销补偿',
  ABORT: '完成回滚',
  PREPARE: '准备并保留写入',
  BEGIN_CKPT: '开始检查点',
  END_CKPT: '完成检查点',
};
function walDetail(r) {
  if (r.kind === 'UPDATE') return r.key + ' 写入 ' + word(r.value) + '，外部读者要等提交后才能看到。';
  if (r.kind === 'CLR')
    return '撤销 LSN ' + r.undo + ' 的更新。下一待检查位置为 ' + r.undoNextLSN + '。';
  if (r.kind === 'COMMIT') return '该事务的版本从这个提交位置起可见。';
  if (r.kind === 'BEGIN') return '读视图起点为 LSN ' + word(r.snapshot) + '。';
  if (r.kind === 'PREPARE') return '重启后仍需等待协调者的最终决议。';
  if (r.kind === 'END_CKPT') return '对应检查点的开始位置为 ' + word(r.begin) + '。';
  return (walLabels[r.kind] || r.kind) + '，上一条事务记录为 ' + word(r.prev) + '。';
}
function walTable(rows) {
  return table(
    ['LSN', '记录', '事务', '含义'],
    rows.map((r) => [r.lsn, walLabels[r.kind] || r.kind, r.tx || '仓级记录', walDetail(r)]),
  );
}
function recoveryView(r) {
  return metrics([
    ['完整检查点', r.checkpoint],
    ['重做条数', r.redo_count],
    ...['analysis', 'redo', 'undo'].map((k, i) => [
      ['分析', '重做', '撤销'][i] + '耗时',
      (r[k + '_ns'] / 1e6).toFixed(3) + ' ms',
    ]),
  ]);
}
function graphView(d) {
  const edges = d.cycle || d.edges || [],
    out = box(
      title(verdictNames[d.verdict] || '版本依赖', d.verdict === 'cycle'),
      text(
        d.verdict === 'cycle'
          ? '沿箭头从一个事务出发，可以回到它自己。箭头两侧的事务无法按这些边排成一个串行顺序。'
          : '在此次提供的已提交版本和读取记录中，沿依赖边没有发现闭环。',
      ),
    );
  const types = { rw: '读旧版本 → 后续写者', wr: '版本写者 → 读取者', ww: '前一写者 → 后一写者' };
  for (const e of edges) {
    const row = tag('div', '', 'edge');
    row.append(
      tag('b', e.from),
      tag('span', '→'),
      tag('b', e.to),
      tag('small', (types[e.type] || e.type) + ' · ' + e.key + ' · 版本 ' + e.version),
    );
    out.append(row);
  }
  return out;
}
function intervals(rows) {
  const out = box(),
    lo = Math.min(...rows.map((r) => r.start)),
    hi = Math.max(...rows.map((r) => r.end));
  if (!rows.length) return out;
  for (const r of rows) {
    const line = tag('div', '', 'interval ' + r.action),
      track = tag('div', '', 'bartrack'),
      bar = tag('i');
    bar.style.left = ((r.start - lo) / Math.max(1, hi - lo)) * 100 + '%';
    bar.style.width = ((r.end - r.start) / Math.max(1, hi - lo)) * 100 + '%';
    track.append(bar);
    line.append(
      tag('span', r.id + ' · ' + (r.action === 'write' ? '写' : '读') + word(r.value)),
      track,
      tag('span', r.start + '–' + r.end),
    );
    out.append(line);
  }
  return out;
}
function auditView(d) {
  if (d.verdict === 'acyclic' || d.verdict === 'cycle') return graphView(d);
  if ('raw_bytes' in d)
    return box(
      title(d.roundtrip ? '解压还原后逐项一致' : '解压还原有差异', !d.roundtrip),
      metrics([
        ['原始大小', d.raw_bytes + ' B'],
        ['压缩后', d.gzip_bytes + ' B'],
        ['占原大小', (100 * d.ratio).toFixed(1) + '%'],
      ]),
    );
  const out = box(
    title(verdictNames[d.verdict] || '检查结果', ['invalid', 'unknown', 'violated'].includes(d.verdict)),
  );
  if (d.reason) out.append(text(d.reason));
  if (d.verdict === 'unknown' && !d.reason) out.append(text('回执不完整，或没有可检查的成功业务操作。'));
  if (d.counterexample) {
    out.append(block('冲突键 ' + d.key + ' 的调用区间', intervals(d.counterexample)));
    const ops = d.counterexample,
      writes = ops.filter((r) => r.action === 'write');
    const reads = ops.filter((r) => r.action === 'read').sort((a, b) => a.start - b.start);
    if (
      writes.length === 1 &&
      reads.length === 2 &&
      reads[0].end < reads[1].start &&
      reads[0].value === writes[0].value &&
      reads[1].value !== writes[0].value
    ) {
      out.append(
        text(
          '第一次读已经看到写入的 ' +
            word(writes[0].value) +
            '。它返回之后第二次读才开始，却读到 ' +
            word(reads[1].value) +
            '。期间没有其他写入可以把值改回来，所以无法安排这次写入的生效位置。',
        ),
      );
    }
    if ('observed' in d)
      out.append(
        metrics([
          ['应读到', d.expected],
          ['实际读到', d.observed],
        ]),
      );
  }
  if (d.orders) {
    out.append(
      metrics([
        ['检查的键', d.checked_keys.length + ' / ' + d.total_keys],
        ['访问状态数', d.states],
      ]),
    );
    if (d.verdict === 'sample_clear')
      out.append(text('抽样只检查选中的完整键历史，其他键仍可能存在错误。'));
    out.append(
      disclosure(
        '逐键查看可行顺序',
        table(
          ['键', '依次生效的操作编号'],
          Object.entries(d.orders).map(([k, v]) => [k, v.join(' → ')]),
        ),
      ),
    );
  }
  if ('checked' in d) {
    out.append(
      metrics([
        ['已检查回执', d.checked],
        ['违规', d.violations.length],
        ['结果未知', d.unknown.length],
      ]),
    );
    if (d.violations.length)
      out.append(
        table(
          ['事件行', '原因'],
          d.violations.map((v) => [v.sequence, v.reasons]),
        ),
      );
  }
  return out;
}
function skewView(d) {
  const cmp = tag('div', '', 'compare');
  for (const [label, v] of [
    ['同时读取旧快照', d.broken],
    ['加约束锁后重试', d.fixed],
  ]) {
    const c = tag('div');
    c.append(
      tag('span', label),
      tag('strong', v.join(' + ') + ' = ' + v.reduce((a, b) => a + b, 0) + ' 件'),
    );
    cmp.append(c);
  }
  const out = box(title('两种替代品至少要留一件'), cmp, graphView(d.witness));
  if (d.repaired_witness) out.append(disclosure('检查加锁后的依赖', graphView(d.repaired_witness)));
  return out;
}
function faultView(d) {
  if (d.broken) return skewView(d);
  const steps = (d.wal || []).map((r) => [
    'LSN ' + r.lsn + ' · ' + (walLabels[r.kind] || r.kind),
    walDetail(r),
  ]);
  const resultText =
    'A 仓恢复后，两项实验商品分别为 ' +
    d.final.map((v) => (v === null ? '不存在' : v + ' 件')).join('、') +
    '。';
  const summary = box(
    title('已恢复 · ' + (phaseNames[d.phase] || d.phase)),
    text(resultText),
    source('本轮事务 ' + d.tx_id),
  );
  if (d.probe && d.restored) {
    const hit = d.probe.observations;
    summary.append(
      block(
        '进程与恢复经过',
        player([
          [
            '命中故障点',
            phaseNames[d.phase] +
              '。目标 PID ' +
              d.probe.pid +
              '。' +
              (hit.lsn ? '当时处理到 LSN ' + hit.lsn + '。' : ''),
          ],
          [
            '监督端确认进程退出',
            '原进程退出码 ' + d.probe.returncode + '。未收到成功应答的业务仍要查日志。',
          ],
          [
            '从原目录恢复',
            '新 PID ' +
              d.restored.pid +
              '，第 ' +
              d.restored.generation +
              ' 代。重做后缀共 ' +
              d.recovery.redo_count +
              ' 条。',
          ],
          ['重新读取两个键', resultText],
        ]),
      ),
    );
  }
  summary.append(
    block('按本事务的持久日志回放', player(steps)),
    recoveryView(d.recovery),
    disclosure('对照完整事务日志', walTable(d.wal)),
  );
  return summary;
}
function pastView(d, node) {
  if (!d.wal)
    return box(
      title(
        node +
          ' 仓在 LSN ' +
          d.observed_lsn +
          ' 的库存为 ' +
          (d.value === null ? '不存在' : d.value + ' 件'),
      ),
      metrics([
        ['商品', d.sku],
        ['读取的版本', d.version],
        ['本仓最新提交 LSN', d.epoch],
      ]),
      source('写入事务 ' + d.writer),
    );
  const traces = (d.trace || []).map((r) => [
    {
      analysis: '分析事务状态',
      redo: '重放日志',
      undo: '撤销活动事务',
      ready: '恢复完成',
    }[r.phase] || r.phase,
    r.phase === 'undo'
      ? '补偿 LSN ' + r.lsn + ' 撤销更新 ' + r.original + '，下一位置 ' + r.next
      : r.phase === 'redo'
        ? 'LSN ' + r.lsn + ' · ' + (walLabels[r.kind] || r.kind)
        : r.phase === 'analysis'
          ? '选用完整检查点 ' + r.checkpoint
          : '数据页位置 ' + r.page_lsn + '，重做 ' + r.redo_count + ' 条',
  ]);
  return box(
    title(node + ' 仓的日志与恢复轨迹'),
    recoveryView(d.recovery),
    block('最近的恢复记录', player(traces)),
    disclosure('逐条查看 WAL（' + d.wal.length + ' 条）', walTable(d.wal)),
  );
}
function decisionsView(d) {
  const out = box(),
    entries = Object.values(d).reverse();
  if (!entries.length) return box(text('本轮尚无调拨决议。先执行一笔调拨，再查看它的经过。'));
  for (const [i, e] of entries.entries()) {
    const steps = e.steps.map((s) => [
      stages[s] || s,
      {
        intent: '协调者先保存业务编号、源仓、目标仓和数量。',
        commit_decision: '两个参与者都已准备，协调者已持久保存提交决定。',
        abort_decision: '协调者已持久保存撤销决定。',
        done: '已完成两仓的本地动作，可以按此编号取回收据。',
        debited: '源仓扣减已单独提交，数量处于在途阶段。',
        compensating: '准备以稳定的步骤编号返还源仓。',
        compensated: '返还已确认，补偿阶段结束。',
        aborted: '本次调拨终止。',
      }[s] || s,
    ]);
    const n = disclosure(
      (e.mode === '2pc' ? '2PC' : 'Saga') +
        ' · ' +
        e.source +
        ' → ' +
        e.target +
        '　' +
        e.quantity +
        ' 件 · ' +
        word(e.stage),
      box(source('调拨编号 ' + e.transfer_id), player(steps), ...(e.reason ? [text(e.reason)] : [])),
    );
    n.open = i === 0;
    out.append(n);
  }
  return out;
}
function archiveFile(url, name) {
  const body = box(),
    panel = disclosure('逐条查看 ' + name, body);
  let loading = false,
    loaded = false;
  panel.addEventListener('toggle', async () => {
    if (!panel.open || loaded || loading) return;
    loading = true;
    body.replaceChildren(text('正在读取该归档的原始附件…'));
    try {
      const reply = await fetch(url);
      if (!reply.ok) throw new Error('附件读取失败，可收起后重试。');
      const contents = await reply.text();
      if (name.endsWith('WAL')) {
        const rows = contents
          .trim()
          .split('\n')
          .filter(Boolean)
          .map((line) => JSON.parse(line));
        const clrs = rows.filter((r) => r.kind === 'CLR');
        body.replaceChildren(walTable(rows));
        if (clrs.length)
          body.prepend(
            block(
              '补偿如何接上上次撤销',
              table(
                ['补偿记录', '撤销哪条更新', '下次从哪条继续'],
                clrs.map((r) => [r.lsn, r.undo, r.undoNextLSN]),
              ),
            ),
          );
      } else {
        body.replaceChildren(decisionsView(JSON.parse(contents)));
      }
      loaded = true;
    } catch (e) {
      body.replaceChildren(tag('p', e.message, 'error'));
    } finally {
      loading = false;
    }
  });
  return panel;
}
function archiveView(d, id) {
  const r = d.recomputed,
    ok = d.matches_saved && d.archive_matches,
    failed = r.status === 'FAIL';
  const label =
    {
      PASS: '验收通过',
      FAIL: '验收失败',
      OBSERVED: '交互观察记录',
      AWAITING_INTERPRETATION: '等待判读',
    }[r.status] || r.status;
  const out = box(
    title((cases[r.case] || r.case) + ' · ' + label, failed || !ok),
    source('运行 ' + id + '　·　' + r.events + ' 条原始事件'),
    metrics([
      ['复算与保存判定', d.matches_saved ? '一致' : '有差异'],
      [
        '压缩输入核对',
        d.compressed_input === null
          ? '本轮无压缩输入'
          : !d.archive_matches
            ? '有差异'
            : d.compressed_input
              ? '解压内容一致'
              : '已通过',
      ],
    ]),
  );
  if (!ok) out.append(text('复算发现差异。请对照实际观测与原始记录。'));
  const rows = d.observations || [],
    steps = [],
    comparisons = [];
  for (const a of rows) {
    const at = 'output.log 第 ' + a.line + ' 行';
    if (a.kind === 'probe_hit')
      steps.push([
        '命中故障点 · ' + word(a.phase),
        nodeNames[a.node_id] +
          '，PID ' +
          a.pid +
          '。' +
          (a.observations?.lsn ? '处理到 LSN ' + a.observations.lsn + '。' : '') +
          at,
      ]);
    if (a.kind === 'probe_exit')
      steps.push([
        '进程已退出',
        nodeNames[a.node_id] + '，PID ' + a.pid + '，退出码 ' + a.returncode + '。' + at,
      ]);
    if (a.kind === 'comparison') {
      const name = checks[a.name] || a.name;
      comparisons.push([a.line, name, a.expected, a.actual]);
      steps.push([name, '预期 ' + word(a.expected) + '；实测 ' + word(a.actual) + '。' + at]);
    }
    if (a.kind === 'manual_lsn')
      out.append(
        block(
          '按日志位置手算',
          table(
            ['仓内 LSN', '预期库存'],
            a.marks.map((n, i) => [n, a.expected[i]]),
          ),
        ),
      );
    if (a.kind === 'commit_load')
      out.append(
        block(
          '刷盘窗口 ' + a.window_ms + ' ms',
          metrics([
            ['事务', a.dataset],
            ['实际刷盘', a.flushes.length + ' 次'],
            ['耗时', (a.elapsed_ns / 1e6).toFixed(2) + ' ms'],
          ]),
          disclosure(
            '查看每次刷盘覆盖的事务',
            table(
              ['刷到 LSN', '共享刷盘的事务'],
              a.flushes.map((f) => [f.through, f.commits]),
            ),
          ),
        ),
      );
    if (a.kind === 'sampling')
      out.append(
        block(
          '按完整键抽样',
          metrics([
            ['每轮抽键', a.keys_per_draw],
            ['命中已知异常', a.detected + ' / ' + a.draws.length + ' 轮'],
            ['异常键', a.known_bad_key],
          ]),
          auditView(a.compression),
        ),
      );
    if (a.kind === 'labelled_fixture') {
      if (a.result.observed) out.append(block('标注输入的实际判定', auditView(a.result.observed)));
      if (a.result.control)
        out.append(
          block('对照组', graphView(a.result.control)),
          block('注入环后', graphView(a.result.cycle)),
        );
    }
    if (a.kind === 'write_skew') out.append(skewView(a));
    if (a.kind === 'graph_timing')
      out.append(
        metrics([
          ['图输入', a.fixture],
          ['事务数', a.vertices],
          ['边数', a.edges],
          ['图判定', a.verdict],
        ]),
      );
    if (a.kind === 'timing')
      steps.push([
        '检查 ' + a.length + ' 项操作',
        '耗时 ' + (a.elapsed_ns / 1000).toFixed(2) + ' µs，访问 ' + a.states + ' 个状态。' + at,
      ]);
    if (a.kind === 'architecture') out.append(block('本次选型结论', text(a.decision)));
    if (a.kind === 'check' && a.result)
      out.append(
        disclosure(
          '第 ' + a.line + ' 行 · ' + (verdictNames[a.result.verdict] || '压缩核对'),
          auditView(a.result),
        ),
      );
  }
  if (steps.length) out.append(block('原始记录回放', player(steps)));
  if (comparisons.length)
    out.append(block('预期与实测', table(['日志行', '核对项', '预期', '实测'], comparisons)));
  const facts = Object.entries(r.checks || {});
  if (facts.length)
    out.append(
      disclosure(
        '全部判据（' + facts.length + ' 项）',
        table(
          ['判据', '复算'],
          facts.map(([k, v]) => [checks[k] || k, v ? '通过' : '未满足']),
        ),
      ),
    );
  if (!rows.length && !facts.length) out.append(text('本次归档记录了交互活动，没有单列机械验收判据。'));
  if (d.evidence_files?.length) {
    const links = tag('div', '', 'actions'),
      names = {
        'output.log': '事件原文',
        'A/wal.jsonl': 'A 仓 WAL',
        'B/wal.jsonl': 'B 仓 WAL',
        'A/recovery.jsonl': 'A 仓恢复记录',
        'B/recovery.jsonl': 'B 仓恢复记录',
        'coordinator/decisions.json': '协调者决议',
        'command.txt': '复现命令',
      };
    for (const file of d.evidence_files) {
      const a = tag('a', names[file] || file);
      a.href = prefix + '/archives?' + new URLSearchParams({ id, file });
      if (file.endsWith('wal.jsonl') || file.endsWith('decisions.json'))
        out.append(archiveFile(a.href, names[file]));
      a.download = '';
      links.append(a);
    }
    out.append(disclosure('下载原始证据', links));
  }
  return out;
}

let native = false,
  prefix = '',
  cursor = 0,
  nodesKey = '',
  loading = false,
  sku = 'SKU-01',
  observedEvents = [],
  pendingTransfer = null;
const eventNames = {
  ready: '就绪',
  exit: '退出',
  invoke: '调用',
  return: '返回',
  check: '检查',
  probe_hit: '故障命中',
  probe_exit: '故障退出',
  comparison: '对照',
  course_case: '用例开始',
};
const actionNames = {
  inventory: '库存盘点',
  transfer: '仓间调拨',
  kill: '终止进程',
  restart: '重启进程',
  read: '读取库存',
  get: '读版本',
  write: '写入并提交',
  begin: '开始事务',
  put: '写版本',
  delete: '写墓碑',
  commit: '提交',
  abort: '回滚',
  inspect: '检查日志',
  graph: '读取版本依赖',
  checkpoint: '制作检查点',
  lock: '取得约束锁',
  steal: '写出实验脏页',
  decisions: '查看调拨决议',
};
// Summarize the fields that establish what happened, before offering the original event.
function eventDetails(e) {
  const data = e.kind === 'invoke' ? e.args : (e.result ?? e.observations);
  const body = box();
  if (e.kind === 'check' && data) body.append(auditView(data));
  if (e.kind === 'comparison')
    body.append(
      metrics([
        ['预期', e.expected],
        ['实测', e.actual],
      ]),
    );
  if (data && typeof data === 'object') {
    const names = {
      sku: '商品',
      source: '源仓',
      target: '目标仓',
      quantity: '调拨件数',
      before: '调拨前',
      after: '调拨后',
      stock: '两仓库存',
      value: '库存值',
      version: '版本',
      snapshot: '快照起点',
      observed_lsn: '读取位置',
      commit_lsn: '提交位置',
      durable: '已刷盘至',
      checkpoint: '检查点',
      lsn: '日志位置',
      undoNextLSN: '下次撤销位置',
      generation: '进程代数',
      online: '在线',
      locked: '已取得的约束锁',
      duplicate: '是否重复请求',
    };
    const fields = Object.entries(names).filter(([key]) => Object.hasOwn(data, key));
    if (fields.length) body.append(metrics(fields.map(([key, label]) => [label, data[key]])));
    if (Array.isArray(data.wal))
      body.append(
        text('本次读取了 ' + data.wal.length + ' 条日志，最新提交位置为 ' + data.epoch + '。'),
      );
    if (data.versions && Array.isArray(data.reads))
      body.append(
        text(
          '记录了 ' +
            Object.keys(data.versions).length +
            ' 个键的版本链和 ' +
            data.reads.length +
            ' 次读取。',
        ),
      );
  }
  if (e.tx_id || e.op_id) body.append(source('事务或操作 ' + (e.tx_id || e.op_id)));
  body.append(raw(e));
  return body;
}
function renderEvents() {
  const node = el('node-filter').value,
    tx = el('tx-filter').value.trim();
  const matches = observedEvents.filter(
    (e) =>
      (!node || e.node_id === node) &&
      (!tx ||
        [e.tx_id, e.op_id, e.observations?.tx, e.transfer_id].some((v) => String(v ?? '').includes(tx))),
  );
  // Preserve expanded records when polling appends new events to the same run.
  const list = el('events');
  const existing = new Map(Array.from(list.rows, (row) => [row.dataset.sequence, row]));
  list.replaceChildren(
    ...matches
      .slice(-100)
      .reverse()
      .map((e) => {
        const saved = existing.get(String(e.sequence));
        if (saved) return saved;
        const row = document.createElement('tr'),
          description =
            e.error ||
            [
              actionNames[e.action] || e.action,
              { ok: '成功', unknown: '结果未知', rejected: '已拒绝' }[e.state],
              e.phase && word(e.phase),
              e.returncode !== undefined ? '退出码 ' + e.returncode : '',
              e.pid ? 'PID ' + e.pid : '',
              e.result?.verdict && word(e.result.verdict),
            ]
              .filter(Boolean)
              .join(' · ');
        row.dataset.sequence = e.sequence;
        for (const value of [e.sequence, nodeNames[e.node_id] || '监督端', eventNames[e.kind] || e.kind])
          row.append(tag('td', value));
        const cell = tag('td');
        cell.append(disclosure(description || '查看这条记录', eventDetails(e)));
        row.append(cell);
        return row;
      }),
  );
}
async function api(path, body) {
  const options =
    body === undefined
      ? {}
      : { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
  const r = await fetch(path, options),
    d = await r.json();
  if (!r.ok) throw new Error(d.error || String(r.status));
  return d;
}
function note(id, s, error = false) {
  el(id).textContent = s;
  el(id).classList.toggle('error', error);
}
const requestTokens = new WeakMap();
// Shared result areas can receive two different queries; an old response must not replace the
// newest view.
async function showResult(id, fetcher, view) {
  const out = el(id),
    token = Symbol();
  requestTokens.set(out, token);
  out.hidden = false;
  out.setAttribute('aria-busy', 'true');
  out.replaceChildren(text(id === 'probe-result' ? '正在执行场景并采集观测…' : '正在读取实验记录…'));
  try {
    const d = await fetcher();
    if (requestTokens.get(out) !== token) return;
    out.replaceChildren(view(d), raw(d));
    el('notice').textContent = out.querySelector('.headline')?.textContent || '已显示实验结果。';
  } catch (e) {
    if (requestTokens.get(out) === token) {
      out.replaceChildren(tag('p', e.message, 'error'));
      el('notice').textContent = e.message;
    }
  } finally {
    if (requestTokens.get(out) === token) out.setAttribute('aria-busy', 'false');
  }
}
let inventoryRevision = 0;
async function inventory() {
  const key = sku,
    rev = ++inventoryRevision;
  let amounts = {},
    online = true;
  try {
    const d = await api(prefix + '/inventory?sku=' + encodeURIComponent(key));
    if (rev !== inventoryRevision) return;
    amounts = d.stock;
    note('inventory-note', key + ' · ' + (native ? '两仓一致盘点' : 'SQLite 参考盘点'));
  } catch (e) {
    if (rev !== inventoryRevision) return;
    online = false;
    note('inventory-note', e.message, true);
  }
  const total = Object.values(amounts).reduce((a, b) => a + b, 0);
  note('stock-total', online ? '合计 ' + total + ' 件' : '盘点暂不可用');
  el('stock').replaceChildren(
    ...['A', 'B'].map((k) => {
      const b = tag('div', '', 'bay'),
        q = amounts[k],
        shelf = tag('div', '', 'shelf');
      shelf.setAttribute('aria-hidden', 'true');
      for (let i = 0; i < 12; i++) {
        const segment = tag('i');
        if (online && q > 0 && i < Math.round((12 * q) / Math.max(1, total)))
          segment.className = 'filled';
        shelf.append(segment);
      }
      b.append(
        tag('div', nodeNames[k], 'bay-name'),
        tag('strong', online ? (q ?? '—') : '—'),
        tag('small', q === undefined && online ? '未建库存' : '件'),
        shelf,
      );
      return b;
    }),
  );
}
function animateTransfer(direction) {
  if (matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  const p = document.querySelector('.parcel'),
    rail = p.parentElement,
    w = rail.clientWidth - p.offsetWidth;
  const xs = direction === 'A' ? [0, w] : [w, 0];
  p.getAnimations().forEach((a) => a.cancel());
  p.animate(
    xs.map((x) => ({ transform: 'translateX(' + x + 'px)', opacity: 1 })),
    { duration: 900, easing: 'ease-in-out' },
  );
}
async function refresh() {
  if (loading) return;
  loading = true;
  try {
    const s = await api('/api/status');
    prefix = s.prefix;
    native = s.backend === 'src.native';
    el('backend').textContent = native
      ? '原生 MVCC / WAL'
      : s.backend === 'reference'
        ? 'SQLite 参考后端'
        : s.backend;
    el('native-panel').hidden = !native;
    el('fault-link').hidden = !native;
    el('protocol-field').hidden = !native;
    el('decisions').hidden = !native;
    el('handout').hidden = !s.defense_handout;
    el('transfer').querySelector('button').textContent = native ? '执行调拨' : '执行参考调拨';
    el('run').textContent = '运行 ' + s.run_id + '　·　种子 ' + s.seed;
    el('download').href = prefix + '/history.gz';
    const signature = JSON.stringify(s.nodes);
    if (signature !== nodesKey) {
      nodesKey = signature;
      el('nodes').replaceChildren(
        ...s.nodes.map((n) => {
          const row = tag('div', '', 'node'),
            detail = tag('div', nodeNames[n.node_id]);
          detail.append(
            tag(
              'small',
              (n.online ? '在线 · PID ' + n.pid : '离线') + ' · 第 ' + n.generation + ' 代',
              n.online ? '' : 'offline',
            ),
          );
          const btn = actionButton((n.online ? '终止 ' : '重启 ') + nodeNames[n.node_id], async () => {
            btn.disabled = true;
            try {
              await api(prefix + (n.online ? '/faults' : '/restarts'), { node: n.node_id });
              note('node-note', nodeNames[n.node_id] + (n.online ? ' 已退出' : ' 已从原目录恢复'));
              await inventory();
              await refresh();
            } catch (e) {
              note('node-note', e.message, true);
            } finally {
              btn.disabled = false;
            }
          });
          row.append(detail, btn);
          return row;
        }),
      );
    }
    const incoming = await api(prefix + '/events?after=' + cursor);
    if (incoming.length) {
      observedEvents.push(...incoming);
      cursor = incoming.at(-1).sequence;
      renderEvents();
    }
  } finally {
    loading = false;
  }
}
el('transfer').onsubmit = async (e) => {
  e.preventDefault();
  const f = e.currentTarget,
    v = new FormData(f),
    btn = f.querySelector('button'),
    from = v.get('direction');
  const payload = {
    source: from,
    target: from === 'A' ? 'B' : 'A',
    quantity: Number(v.get('quantity')),
    sku: v.get('sku'),
  };
  if (native) payload.mode = v.get('protocol');
  const sig = JSON.stringify(payload);
  if (pendingTransfer?.sig !== sig) pendingTransfer = { sig, id: crypto.randomUUID() };
  btn.disabled = true;
  try {
    const r = await api(prefix + '/transfers', { ...payload, transfer_id: pendingTransfer.id });
    pendingTransfer = null;
    sku = payload.sku;
    el('receipt').replaceChildren(
      title(r.duplicate ? '已取回同一笔调拨的收据' : '调拨已完成'),
      tag(
        'p',
        ['A', 'B']
          .map((n) => n + ' 仓 ' + word(r.before[n]) + ' → ' + word(r.after[n]) + ' 件')
          .join('　｜　'),
        'receipt-change',
      ),
      source('调拨编号 ' + r.transfer_id),
      raw(r),
    );
    await inventory();
    if (!r.duplicate) animateTransfer(from);
    await refresh();
  } catch (err) {
    note('receipt', err.message, true);
  } finally {
    btn.disabled = false;
  }
};
el('refresh').onclick = () => {
  sku = el('transfer').elements.sku.value;
  return inventory();
};
el('probe').onsubmit = async (e) => {
  e.preventDefault();
  const f = e.currentTarget,
    button = f.querySelector('button'),
    scenario = f.elements.scenario.value;
  button.disabled = true;
  try {
    await showResult('probe-result', () => api(prefix + '/native-demo', { scenario }), faultView);
    await inventory();
    await refresh();
  } finally {
    button.disabled = false;
  }
};
el('travel').onsubmit = (e) => {
  e.preventDefault();
  const f = e.currentTarget.elements,
    n = f.warehouse.value;
  showResult(
    'past',
    () => api(prefix + '/stock?' + new URLSearchParams({ node: n, sku, as_of_lsn: f.lsn.value })),
    (d) => pastView(d, n),
  );
};
el('wal').onclick = () => {
  const n = el('travel').elements.warehouse.value;
  showResult(
    'past',
    () => api(prefix + '/node-log?node=' + n),
    (d) => pastView(d, n),
  );
};
el('decisions').onclick = () =>
  showResult('decision-result', () => api(prefix + '/decisions'), decisionsView);
el('audit').elements.source.onchange = (e) => {
  el('file-field').hidden = e.target.value !== 'file';
  if (e.target.value === 'counter') el('audit').elements.mode.value = 'exact';
};
el('audit').onsubmit = async (e) => {
  e.preventDefault();
  const f = e.currentTarget,
    mode = f.elements.mode.value,
    src = f.elements.source.value,
    btn = f.querySelector('button');
  btn.disabled = true;
  try {
    await showResult(
      'verdict',
      async () => {
        const body = { mode };
        if (src === 'file') {
          const file = f.elements.file.files[0];
          if (!file) throw new Error('请选择一个历史 JSON 文件。');
          body.history = JSON.parse(await file.text());
        }
        if (src === 'counter') {
          if (['graph', 'inventory'].includes(mode))
            throw new Error('这个反例记录单键读写，请选择寄存器检查。');
          body.history = await api(prefix + '/counterexample');
        }
        if (src === 'live' && mode === 'graph' && !native)
          throw new Error('参考后端的事务依赖图需要导入带版本的历史。');
        return api(prefix + '/checks', body);
      },
      (d) => box(auditView(d), source('检查编号 ' + d.audit_id)),
    );
    await refresh();
  } finally {
    btn.disabled = false;
  }
};
let archiveRuns = [];
function selectCase() {
  const f = el('archive'),
    matches = archiveRuns.filter((r) => r.case === f.elements.case.value);
  f.elements.id.replaceChildren(...matches.map((r) => new Option(r.id, r.id)));
  f.querySelector('button').disabled = !matches.length;
  const out = el('replayed');
  requestTokens.delete(out);
  out.hidden = true;
}
async function archives() {
  const f = el('archive');
  archiveRuns = await api(prefix + '/archives');
  const ids = Array.from(new Set(archiveRuns.map((r) => r.case))).sort((a, b) =>
    a.localeCompare(b, undefined, { numeric: true }),
  );
  f.elements.case.replaceChildren(...ids.map((k) => new Option(k + ' · ' + (cases[k] || k), k)));
  if (ids.includes('E02')) f.elements.case.value = 'E02';
  selectCase();
  if (!ids.length) f.elements.case.add(new Option('暂无已结束的运行', ''));
}
el('archive').elements.case.onchange = selectCase;
el('archive').elements.id.onchange = () => {
  requestTokens.delete(el('replayed'));
  el('replayed').hidden = true;
};
el('archive').onsubmit = (e) => {
  e.preventDefault();
  const id = e.currentTarget.elements.id.value;
  showResult(
    'replayed',
    () => api(prefix + '/archives?id=' + encodeURIComponent(id)),
    (d) => archiveView(d, id),
  );
};
el('node-filter').onchange = renderEvents;
el('tx-filter').oninput = renderEvents;
refresh()
  .then(() => Promise.all([inventory(), archives()]))
  .catch((e) => note('inventory-note', e.message, true));
setInterval(() => refresh().catch((e) => note('node-note', e.message, true)), 1800);
